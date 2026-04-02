# ==================== 必须在所有导入之前设置环境变量 ====================
import os
import sys

# 设置 matplotlib 后端为 Agg（必须在导入 matplotlib 之前）
os.environ['MPLBACKEND'] = 'Agg'

# 禁用 Tkinter
os.environ['TK_SILENCE_DEPRECATION'] = '1'

# 在 Windows 上也禁用 Tkinter
if sys.platform == 'win32':
    import ctypes
    try:
        # 尝试禁用 Tkinter
        ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 0)
    except:
        pass

# 现在才导入其他模块
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from config import Config
from models import db, User, SleepRecord
from werkzeug.security import generate_password_hash, check_password_hash
import threading
import serial
import time
from datetime import datetime, timezone
import serial.tools.list_ports
import json
import pandas as pd

# 导入 matplotlib（此时环境变量已设置）
import matplotlib
matplotlib.use('Agg')  # 确保使用非交互式后端
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np  
import io
import base64
import platform
import warnings

# 忽略 matplotlib 的字体警告
warnings.filterwarnings('ignore', category=UserWarning, module='matplotlib')

app = Flask(__name__)
app.config.from_object(Config)

CORS(app)  # 允许跨域

db.init_app(app)

# 初始化数据库
with app.app_context():
    db.create_all()

# 全局变量
serial_connections = {}  # 存储用户ID和串口连接的映射
serial_threads = {}      # 存储用户ID和读取线程的映射
recording_status = {}    # 存储用户ID的录制状态
last_sent_data = {}      # 存储每个用户最后发送的数据时间，用于避免重复发送

# WebSocket 客户端存储
ws_clients = {}

# ==================== 中文字体设置（全局只执行一次） ====================
def setup_chinese_font():
    """设置中文字体 - 在应用启动时执行一次"""
    system = platform.system()
    
    # 根据操作系统选择字体
    if system == 'Windows':
        font_names = ['Microsoft YaHei', 'SimHei', 'KaiTi', 'FangSong']
    elif system == 'Darwin':  # macOS
        font_names = ['PingFang SC', 'Heiti SC', 'STHeiti', 'Arial Unicode MS']
    else:  # Linux
        font_names = ['WenQuanYi Zen Hei', 'Noto Sans CJK SC', 'DejaVu Sans']
    
    # 尝试设置中文字体
    for font_name in font_names:
        try:
            plt.rcParams['font.sans-serif'] = [font_name] + plt.rcParams.get('font.sans-serif', [])
            plt.rcParams['axes.unicode_minus'] = False
            # 测试
            fig, ax = plt.subplots(figsize=(1, 1))
            ax.text(0.5, 0.5, '测试', fontsize=8)
            plt.close(fig)
            print(f"成功设置中文字体: {font_name}")
            return True
        except:
            continue
    
    plt.rcParams['axes.unicode_minus'] = False
    print("警告: 无法设置中文字体，中文可能显示为方块")
    return False

# 在应用启动时设置字体
setup_chinese_font()

# 修复 datetime.utcnow() 弃用警告
def get_utc_now():
    """获取当前UTC时间（带时区）"""
    return datetime.now(timezone.utc)


class SerialReader:
    def __init__(self, user_id, port, baudrate=115200):
        self.user_id = user_id
        self.port = port
        self.baudrate = baudrate
        self.ser = None
        self.is_running = False
        self.thread = None
        self.buffer = []  # 用于缓存数据，实现批量插入
        
    def connect(self):
        """连接串口"""
        try:
            self.ser = serial.Serial(self.port, self.baudrate, timeout=0.5)
            self.is_running = True
            return True, "连接成功"
        except Exception as e:
            return False, str(e)
    
    def disconnect(self):
        """断开串口"""
        self.is_running = False
        if self.ser and self.ser.is_open:
            self.ser.close()
    
    def start_reading(self):
        """开始读取数据线程"""
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._read_loop)
            self.thread.daemon = True
            self.thread.start()
    
    def _read_loop(self):
        """读取数据的循环"""
        from utils import process_status
        
        with app.app_context():
            while self.is_running and self.ser and self.ser.is_open:
                try:
                    if self.ser.in_waiting:
                        data = self.ser.readline().decode('utf-8', errors='ignore').strip()
                        status_code, bpm = process_status(data)
                        
                        if status_code == -1:
                            continue
                        # 处理接收到的数据
                        self._process_data(status_code, bpm)
                        
                        if recording_status.get(self.user_id, False):
                            self.buffer.append((status_code, bpm, get_utc_now()))
                            if len(self.buffer) >= 10:
                                self._batch_insert()
                    
                    time.sleep(0.01)  # 避免CPU占用过高
                    
                except serial.SerialException as e:
                    print(f"串口错误 (用户{self.user_id}): {e}")
                    break
                except Exception as e:
                    print(f"读取线程异常 (用户{self.user_id}): {e}")
                    time.sleep(0.1)
            
            # 线程结束时，确保缓冲区中的数据被写入
            if self.buffer:
                self._batch_insert()
    
    def _process_data(self, status_code, bpm):
        """处理单条数据（实时推送）"""
        try:
            data = {
                "sleep_state": status_code,
                "respiratory_rate": bpm if bpm is not None else 0,
                "record_time": get_utc_now().isoformat()
            }

            # 推送给前端
            if self.user_id in ws_clients:
                try:
                    ws_clients[self.user_id].send(json.dumps(data))
                except Exception as e:
                    print(f"WebSocket发送失败: {e}")

        except Exception as e:
            print(f"实时推送失败 (用户{self.user_id}): {e}")
    
    def _batch_insert(self):
        """批量插入数据"""
        try:
            if not self.buffer:
                return
            
            user = User.query.filter_by(user_id=self.user_id).first()
            if not user:
                self.buffer.clear()
                return
            
            records = []
            for status_code, bpm, record_time in self.buffer:
                record = SleepRecord(
                    user_id=user.id,
                    record_time=record_time,
                    sleep_state=status_code,
                    respiratory_rate=bpm if bpm is not None else 0
                )
                records.append(record)
            
            db.session.bulk_save_objects(records)
            db.session.commit()
            
            print(f"用户 {self.user_id} 批量保存 {len(records)} 条数据成功")
            self.buffer.clear()
            
        except Exception as e:
            print(f"批量保存失败 (用户{self.user_id}): {e}")
            db.session.rollback()

# ==================== 登录注册 ====================
@app.route('/register', methods=['POST'])
def register():
    data = request.json
    print("收到注册请求：", data)

    user_id = data.get('user_id')
    password = data.get('password')

    if not user_id or not password:
        return jsonify({"message": "参数不完整"}), 400

    if User.query.filter_by(user_id=user_id).first():
        return jsonify({"message": "用户已存在"}), 400

    hashed_password = generate_password_hash(password)

    new_user = User(
        user_id=user_id,
        password_hash=hashed_password
    )

    db.session.add(new_user)
    db.session.commit()

    return jsonify({
            "message": "注册成功",
            "user": {
                "id": new_user.id,
                "user_id": new_user.user_id,
                "created_at": new_user.created_at.isoformat() if new_user.created_at else None
            }
        }), 200


@app.route('/login', methods=['POST'])
def login():
    data = request.json
    print("收到登录请求：", data)

    user_id = data.get('user_id')
    password = data.get('password')

    user = User.query.filter_by(user_id=user_id).first()

    if user and check_password_hash(user.password_hash, password):
        return jsonify({
            "message": "登录成功",
            "user": {
                "id": user.id,
                "user_id": user.user_id,
                "created_at": user.created_at.isoformat() if user.created_at else None
            }
        }), 200
    else:
        print("用户名或密码错误")
        return jsonify({"message": "用户名或密码错误"}), 401

# ==================== 实时数据显示 ====================
@app.route('/sleep/add', methods=['POST'])
def add_sleep_record():
    """手动添加睡眠记录"""
    data = request.json
    print("收到睡眠数据：", data)

    user_id = data.get('user_id')
    record_time = data.get('record_time')
    sleep_state = data.get('sleep_state')
    respiratory_rate = data.get('respiratory_rate')

    user = User.query.filter_by(user_id=user_id).first()
    if not user:
        return jsonify({"message": "用户不存在"}), 404

    record = SleepRecord(
        user_id=user.id,
        record_time=datetime.fromisoformat(record_time),
        sleep_state=sleep_state,
        respiratory_rate=respiratory_rate
    )

    db.session.add(record)
    db.session.commit()

    return jsonify({"message": "记录成功", "record_id": record.id}), 200


@app.route('/serial/ports', methods=['GET'])
def get_serial_ports():
    """获取可用的串口列表"""
    try:
        from utils import get_USB_device_list
        ports = get_USB_device_list()
        print(ports)
        return jsonify({"ports": ports}), 200
    except Exception as e:
        return jsonify({"message": f"获取串口列表失败: {str(e)}"}), 500


@app.route('/serial/connect', methods=['POST'])
def connect_serial():
    """连接串口"""
    data = request.json
    user_id = data.get('user_id')
    port = data.get('port')
    
    if not user_id or not port:
        return jsonify({"message": "参数不完整"}), 400
    
    # 检查用户是否存在
    user = User.query.filter_by(user_id=user_id).first()
    if not user:
        return jsonify({"message": "用户不存在"}), 404
    
    # 如果用户已经有串口连接，先断开
    if user_id in serial_connections:
        serial_connections[user_id].disconnect()
        del serial_connections[user_id]
    
    if user_id in serial_threads:
        del serial_threads[user_id]
    
    # 提取端口名称（去除描述）
    port_name = port.split(' ')[0]
    
    # 创建新的串口读取器
    reader = SerialReader(user_id, port_name)
    success, message = reader.connect()
    
    if success:
        serial_connections[user_id] = reader
        reader.start_reading()
        recording_status[user_id] = False  # 初始状态为未录制
        return jsonify({"message": "串口连接成功"}), 200
    else:
        return jsonify({"message": f"串口连接失败: {message}"}), 500


@app.route('/serial/disconnect', methods=['POST'])
def disconnect_serial():
    """断开串口"""
    data = request.json
    user_id = data.get('user_id')
    
    if not user_id:
        return jsonify({"message": "参数不完整"}), 400
    
    if user_id in serial_connections:
        serial_connections[user_id].disconnect()
        del serial_connections[user_id]
    
    if user_id in recording_status:
        recording_status[user_id] = False
    
    return jsonify({"message": "串口已断开"}), 200


@app.route('/serial/status', methods=['GET'])
def get_serial_status():
    """获取串口连接状态"""
    user_id = request.args.get('user_id')
    
    if not user_id:
        return jsonify({"message": "参数不完整"}), 400
    
    is_connected = user_id in serial_connections and serial_connections[user_id].is_running
    is_recording = recording_status.get(user_id, False)
    
    return jsonify({
        "connected": is_connected,
        "recording": is_recording
    }), 200


@app.route('/recording/start', methods=['POST'])
def start_recording():
    """开始录制数据到数据库"""
    data = request.json
    user_id = data.get('user_id')
    
    if not user_id:
        return jsonify({"message": "参数不完整"}), 400
    
    # 检查用户是否存在
    user = User.query.filter_by(user_id=user_id).first()
    if not user:
        return jsonify({"message": "用户不存在"}), 404
    
    # 检查串口是否已连接
    if user_id not in serial_connections or not serial_connections[user_id].is_running:
        return jsonify({"message": "请先连接串口"}), 400
    
    # 开始录制
    recording_status[user_id] = True
    serial_connections[user_id].buffer = []  # 清空缓冲区，开始新的录制
    
    return jsonify({"message": "开始录制"}), 200


@app.route('/recording/stop', methods=['POST'])
def stop_recording():
    """停止录制"""
    data = request.json
    user_id = data.get('user_id')
    
    if not user_id:
        return jsonify({"message": "参数不完整"}), 400
    
    if user_id in recording_status:
        recording_status[user_id] = False
    
    # 确保缓冲区中的数据被写入
    if user_id in serial_connections:
        serial_connections[user_id]._batch_insert()
    
    return jsonify({"message": "停止录制"}), 200


@app.route('/sleep/records', methods=['GET'])
def get_sleep_records():
    """获取用户的睡眠记录"""
    user_id = request.args.get('user_id')
    start_time = request.args.get('start_time')
    end_time = request.args.get('end_time')
    limit = request.args.get('limit', 1000, type=int)
    
    if not user_id:
        return jsonify({"message": "参数不完整"}), 400
    
    user = User.query.filter_by(user_id=user_id).first()
    if not user:
        return jsonify({"message": "用户不存在"}), 404
    
    # 构建查询
    query = SleepRecord.query.filter_by(user_id=user.id)
    
    if start_time:
        query = query.filter(SleepRecord.record_time >= datetime.fromisoformat(start_time))
    
    if end_time:
        query = query.filter(SleepRecord.record_time <= datetime.fromisoformat(end_time))
    
    # 按时间倒序排列，限制数量
    records = query.order_by(SleepRecord.record_time.desc()).limit(limit).all()
    
    result = []
    for record in records:
        result.append({
            "id": record.id,
            "record_time": record.record_time.isoformat(),
            "sleep_state": record.sleep_state,
            "respiratory_rate": record.respiratory_rate,
            "created_at": record.created_at.isoformat() if record.created_at else None
        })
    
    return jsonify({
        "user_id": user_id,
        "total": len(result),
        "records": result
    }), 200

# 添加 WebSocket 支持
from flask_sock import Sock
sock = Sock(app)

@sock.route('/ws/sleep-data')
def sleep_data_ws(ws):
    user_id = request.args.get('user_id')

    if not user_id:
        ws.close()
        return

    print(f"WebSocket连接建立: 用户 {user_id}")
    ws_clients[user_id] = ws

    try:
        while True:
            # 保持连接
            message = ws.receive()
            if message is None:
                break
    except Exception as e:
        print(f"WebSocket异常: {e}")
    finally:
        print(f"WebSocket连接关闭: 用户 {user_id}")
        if user_id in ws_clients:
            del ws_clients[user_id]

# ==================== 睡眠记录的增删改查操作 ====================

@app.route('/sleep/records/<int:record_id>', methods=['GET'])
def get_sleep_record(record_id):
    """获取单条睡眠记录详情"""
    try:
        record = SleepRecord.query.get(record_id)
        if not record:
            return jsonify({"message": "记录不存在"}), 404
        
        user = User.query.get(record.user_id)
        
        return jsonify({
            "record": {
                "id": record.id,
                "user_id": user.user_id if user else None,
                "record_time": record.record_time.isoformat(),
                "sleep_state": record.sleep_state,
                "respiratory_rate": record.respiratory_rate,
                "created_at": record.created_at.isoformat() if record.created_at else None
            }
        }), 200
    except Exception as e:
        return jsonify({"message": f"获取记录失败: {str(e)}"}), 500


@app.route('/sleep/records/<int:record_id>', methods=['PUT'])
def update_sleep_record(record_id):
    """更新睡眠记录"""
    try:
        data = request.json
        record = SleepRecord.query.get(record_id)
        
        if not record:
            return jsonify({"message": "记录不存在"}), 404
        
        # 更新字段
        if 'record_time' in data:
            try:
                record.record_time = datetime.fromisoformat(data['record_time'])
            except ValueError:
                return jsonify({"message": "记录时间格式错误"}), 400
        
        if 'sleep_state' in data:
            sleep_state = data['sleep_state']
            if not isinstance(sleep_state, int) or sleep_state < 0:
                return jsonify({"message": "睡眠状态必须是有效的整数"}), 400
            record.sleep_state = sleep_state
        
        if 'respiratory_rate' in data:
            respiratory_rate = data['respiratory_rate']
            if not isinstance(respiratory_rate, (int, float)) or respiratory_rate < 0:
                return jsonify({"message": "呼吸率必须是有效的数字"}), 400
            record.respiratory_rate = respiratory_rate
        
        db.session.commit()
        
        return jsonify({
            "message": "更新成功",
            "record": {
                "id": record.id,
                "record_time": record.record_time.isoformat(),
                "sleep_state": record.sleep_state,
                "respiratory_rate": record.respiratory_rate
            }
        }), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"message": f"更新失败: {str(e)}"}), 500


@app.route('/sleep/records/<int:record_id>', methods=['DELETE'])
def delete_sleep_record(record_id):
    """删除单条睡眠记录"""
    try:
        record = SleepRecord.query.get(record_id)
        if not record:
            return jsonify({"message": "记录不存在"}), 404
        
        db.session.delete(record)
        db.session.commit()
        
        return jsonify({"message": "删除成功"}), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"message": f"删除失败: {str(e)}"}), 500


@app.route('/sleep/records/batch', methods=['DELETE'])
def batch_delete_sleep_records():
    """批量删除睡眠记录"""
    try:
        data = request.json
        user_id = data.get('user_id')
        record_ids = data.get('record_ids', [])
        start_time = data.get('start_time')
        end_time = data.get('end_time')
        
        if not user_id:
            return jsonify({"message": "参数不完整"}), 400
        
        user = User.query.filter_by(user_id=user_id).first()
        if not user:
            return jsonify({"message": "用户不存在"}), 404
        
        # 构建删除查询
        query = SleepRecord.query.filter_by(user_id=user.id)
        
        # 按ID列表删除
        if record_ids:
            query = query.filter(SleepRecord.id.in_(record_ids))
        
        # 按时间范围删除
        if start_time:
            query = query.filter(SleepRecord.record_time >= datetime.fromisoformat(start_time))
        if end_time:
            query = query.filter(SleepRecord.record_time <= datetime.fromisoformat(end_time))
        
        # 如果没有指定条件，不允许删除所有
        if not record_ids and not start_time and not end_time:
            return jsonify({"message": "请指定删除条件"}), 400
        
        # 执行删除
        deleted_count = query.delete(synchronize_session=False)
        db.session.commit()
        
        return jsonify({
            "message": f"成功删除 {deleted_count} 条记录",
            "deleted_count": deleted_count
        }), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"message": f"批量删除失败: {str(e)}"}), 500


# ==================== 数据导出功能 ====================
@app.route('/sleep/export', methods=['GET'])
def export_sleep_data():
    """导出睡眠数据为CSV格式"""
    try:
        user_id = request.args.get('user_id')
        start_time = request.args.get('start_time')
        end_time = request.args.get('end_time')
        
        if not user_id:
            return jsonify({"message": "参数不完整"}), 400
        
        user = User.query.filter_by(user_id=user_id).first()
        if not user:
            return jsonify({"message": "用户不存在"}), 404
        
        query = SleepRecord.query.filter_by(user_id=user.id)
        
        if start_time:
            query = query.filter(SleepRecord.record_time >= datetime.fromisoformat(start_time))
        if end_time:
            query = query.filter(SleepRecord.record_time <= datetime.fromisoformat(end_time))
        
        records = query.order_by(SleepRecord.record_time).all()
        
        import csv
        from io import StringIO
        
        output = StringIO()
        writer = csv.writer(output)
        
        writer.writerow(["时间", "状态码", "呼吸率"])
        for record in records:
            time_str = record.record_time.strftime("%Y/%m/%d %H:%M")
            writer.writerow([
                time_str,
                record.sleep_state,
                record.respiratory_rate if record.respiratory_rate is not None else ""
            ])
        return jsonify({
            "format": "csv",
            "data": output.getvalue()
        }), 200
    except Exception as e:
        return jsonify({"message": f"导出失败: {str(e)}"}), 500


# ==================== 用户数据管理 ====================

@app.route('/user/<string:user_id>', methods=['DELETE'])
def delete_user(user_id):
    """删除用户及其所有睡眠记录"""
    try:
        data = request.json or {}
        password = data.get('password')
        
        user = User.query.filter_by(user_id=user_id).first()
        if not user:
            return jsonify({"message": "用户不存在"}), 404
        
        # 验证密码
        if not check_password_hash(user.password_hash, password):
            return jsonify({"message": "密码错误"}), 401
        
        # 获取要删除的记录数
        record_count = SleepRecord.query.filter_by(user_id=user.id).count()
        
        # 删除用户
        db.session.delete(user)
        db.session.commit()
        
        # 清理相关资源
        if user_id in serial_connections:
            serial_connections[user_id].disconnect()
            del serial_connections[user_id]
        
        if user_id in recording_status:
            del recording_status[user_id]
        
        if user_id in ws_clients:
            del ws_clients[user_id]
        
        return jsonify({
            "message": "用户删除成功",
            "deleted_records": record_count
        }), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"message": f"删除用户失败: {str(e)}"}), 500


@app.route('/user/<string:user_id>/stats', methods=['GET'])
def get_user_stats(user_id):
    """获取用户统计信息"""
    try:
        user = User.query.filter_by(user_id=user_id).first()
        if not user:
            return jsonify({"message": "用户不存在"}), 404
        
        # 获取总记录数
        total_records = SleepRecord.query.filter_by(user_id=user.id).count()
        
        # 获取最早和最晚的记录时间
        first_record = SleepRecord.query.filter_by(user_id=user.id).order_by(SleepRecord.record_time.asc()).first()
        last_record = SleepRecord.query.filter_by(user_id=user.id).order_by(SleepRecord.record_time.desc()).first()
        
        # 获取今日记录数
        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        today_records = SleepRecord.query.filter(
            SleepRecord.user_id == user.id,
            SleepRecord.record_time >= today_start
        ).count()
        
        return jsonify({
            "user_id": user_id,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "statistics": {
                "total_records": total_records,
                "today_records": today_records,
                "first_record_time": first_record.record_time.isoformat() if first_record else None,
                "last_record_time": last_record.record_time.isoformat() if last_record else None
            }
        }), 200
        
    except Exception as e:
        return jsonify({"message": f"获取统计信息失败: {str(e)}"}), 500


# ==================== 整晚睡眠分析报告 ====================

def generate_chart_safe(func):
    """装饰器：确保图表生成在安全的线程中执行"""
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            print(f"图表生成失败: {e}")
            import traceback
            traceback.print_exc()
            return None
    return wrapper


@generate_chart_safe
def generate_sleep_state_chart(df, sleep_states, colors, state_order_mapping, sleep_start_time, wakeup_time):
    """生成睡眠状态变化图"""
    df_sorted = df.sort_values('时间').reset_index(drop=True)
    df_sorted['状态码_映射'] = df_sorted['状态码'].map(state_order_mapping)
    
    fig, ax = plt.subplots(figsize=(12, 6))
    
    ax.plot(df_sorted['时间'], df_sorted['状态码_映射'],
            marker='o', markersize=4, linewidth=1.5, color='blue', alpha=0.7)
    
    for state, color in colors.items():
        mask = df_sorted['状态码'] == state
        if mask.any():
            ax.scatter(df_sorted.loc[mask, '时间'],
                       df_sorted.loc[mask, '状态码_映射'],
                       color=color, s=20, zorder=5)
    
    ax.set_title("睡眠状态变化", fontsize=14, fontweight='bold')
    ax.set_ylabel('睡眠状态', fontsize=12)
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M\n%m/%d'))
    ax.tick_params(axis='x', rotation=45)
    ax.grid(True, alpha=0.3, linestyle='--')
    
    # 设置y轴刻度
    y_ticks_positions = [0, 1, 2, 3, 4, 5]
    y_tick_labels = [
        sleep_states[0],
        sleep_states[1],
        sleep_states[4],
        sleep_states[3],
        sleep_states[2],
        sleep_states[5]
    ]
    ax.set_yticks(y_ticks_positions)
    ax.set_yticklabels(y_tick_labels)
    
    # 添加入睡和清醒时间线
    if sleep_start_time:
        ax.axvline(x=sleep_start_time, color='red', linestyle='--', linewidth=2, alpha=0.8, label='入睡时间')
    if wakeup_time:
        ax.axvline(x=wakeup_time, color='green', linestyle='--', linewidth=2, alpha=0.8, label='清醒时间')
    
    ax.legend(loc='upper right')
    plt.tight_layout()
    
    return fig


@generate_chart_safe
def generate_breathing_chart(df, breathing_data, sleep_start_time, wakeup_time):
    """生成呼吸率变化图"""
    fig, ax = plt.subplots(figsize=(12, 6))
    
    if not breathing_data.empty:
        breathing_data = breathing_data.sort_values('时间')
        ax.scatter(breathing_data['时间'], breathing_data['呼吸率'], s=20, color='blue', label='呼吸率点')
        ax.set_ylim(0, 30)
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M\n%m/%d'))
        ax.tick_params(axis='x', rotation=45)
        ax.set_xlabel('时间', fontsize=12)
        ax.set_ylabel('呼吸率 (次/分钟)', fontsize=12)
        ax.set_title("睡眠期呼吸率变化", fontsize=14, fontweight='bold')
        ax.grid(True, alpha=0.3, linestyle='--')
        
        avg_breathing = breathing_data['呼吸率'].mean()
        ax.axhline(y=avg_breathing, color='red', linestyle='--', alpha=0.5,
                   label=f'平均值: {avg_breathing:.1f}')
        
        # 绘制连续线段
        breathing_data = breathing_data.sort_values('时间').reset_index(drop=True)
        breathing_data['时间差'] = breathing_data['时间'].diff().dt.total_seconds()
        time_threshold = 60
        
        segments = []
        current_segment = []
        
        for i in range(len(breathing_data)):
            if i == 0:
                current_segment.append(i)
            else:
                time_diff = breathing_data.loc[i, '时间差']
                if time_diff <= time_threshold:
                    current_segment.append(i)
                else:
                    if len(current_segment) >= 2:
                        segments.append(current_segment.copy())
                    current_segment = [i]
        if len(current_segment) >= 2:
            segments.append(current_segment)
        
        for segment in segments:
            if len(segment) >= 2:
                segment_data = breathing_data.loc[segment]
                segment_data = segment_data.sort_values('时间')
                ax.plot(segment_data['时间'], segment_data['呼吸率'],
                        linewidth=2, color='blue', alpha=0.7, zorder=4)
        
        ax.legend(loc='best')
    
    plt.tight_layout()
    return fig


@generate_chart_safe
def generate_pie_chart(df, sleep_start_time, wakeup_time, colors, time_interval_sec):
    """生成环状饼图"""
    fig, ax = plt.subplots(figsize=(10, 10))
    
    if sleep_start_time and wakeup_time:
        sleep_mask = (df['时间'] >= sleep_start_time) & (df['时间'] <= wakeup_time)
        df_sleep = df[sleep_mask].sort_values('时间').reset_index(drop=True)
        
        if len(df_sleep) > 1:
            df_sleep['time_diff'] = df_sleep['时间'].shift(-1) - df_sleep['时间']
            df_sleep.loc[df_sleep.index[-1], 'time_diff'] = pd.Timedelta(seconds=time_interval_sec)
            
            durations = {
                2: df_sleep[df_sleep['状态码']==2]['time_diff'].sum().total_seconds()/60,
                3: df_sleep[df_sleep['状态码']==3]['time_diff'].sum().total_seconds()/60,
                4: df_sleep[df_sleep['状态码']==4]['time_diff'].sum().total_seconds()/60,
            }
            
            total_sleep_duration = (wakeup_time - sleep_start_time).total_seconds() / 60
            
            labels = ["大幅活动", "轻微活动", "睡眠"]
            values = [durations[2], durations[3], durations[4]]
            pie_colors = [colors[2], colors[3], colors[4]]
            
            filtered_categories = []
            filtered_durations = []
            filtered_colors = []
            
            for c, d, col in zip(labels, values, pie_colors):
                if d > 0:
                    filtered_categories.append(c)
                    filtered_durations.append(d)
                    filtered_colors.append(col)
            
            if filtered_durations:
                wedges, texts, autotexts = ax.pie(
                    filtered_durations,
                    labels=filtered_categories,
                    colors=filtered_colors,
                    autopct='%1.1f%%',
                    startangle=90,
                    wedgeprops=dict(width=0.3, edgecolor='white'),
                    pctdistance=0.85
                )
                
                centre_circle = plt.Circle((0, 0), 0.50, fc='white', edgecolor='gray')
                ax.add_artist(centre_circle)
                
                total_hours = int(total_sleep_duration // 60)
                total_mins = int(total_sleep_duration % 60)
                center_text = f'总时长\n{total_hours}小时{total_mins}分钟' if total_hours > 0 else f'总时长\n{total_mins}分钟'
                ax.text(0, 0, center_text, ha='center', va='center', fontsize=15, fontweight='bold')
                
                detail_text = "详细数据:\n"
                for cat, dur in zip(filtered_categories, filtered_durations):
                    h = int(dur // 60)
                    m = int(dur % 60)
                    pct = dur / total_sleep_duration * 100
                    if h > 0:
                        detail_text += f"{cat}: {h}小时{m}分钟 ({pct:.1f}%)\n"
                    else:
                        detail_text += f"{cat}: {m}分钟 ({pct:.1f}%)\n"
                
                ax.text(0, -1.3, detail_text, ha='center', va='center', fontsize=12,
                        bbox=dict(boxstyle='round', facecolor='lightyellow', alpha=0.8))
                
                ax.set_title('睡眠阶段分布（环状饼图）', fontsize=14, fontweight='bold')
                ax.set_aspect('equal')
    
    plt.tight_layout()
    return fig


@generate_chart_safe
def generate_distribution_chart(breathing_data):
    """生成呼吸率分布图"""
    fig, ax = plt.subplots(figsize=(10, 6))
    
    if not breathing_data.empty:
        max_rate = int(breathing_data['呼吸率'].max())
        bins_start = 0
        bins_end = ((max_rate // 3) + 1) * 3
        
        bins = range(bins_start, bins_end + 3, 3)
        bin_labels = [f'{i}-{i+2}' for i in range(bins_start, bins_end, 3)]
        breathing_data['区间'] = pd.cut(breathing_data['呼吸率'], bins=bins, right=False, labels=bin_labels)
        freq = breathing_data['区间'].value_counts().sort_index()
        
        bars = ax.bar(range(len(freq)), freq.values, color='skyblue', edgecolor='black')
        ax.set_xticks(range(len(freq)))
        ax.set_xticklabels(freq.index, rotation=45)
        ax.set_xlabel('呼吸率区间 (次/分钟)', fontsize=12)
        ax.set_ylabel('频率', fontsize=12)
        ax.set_title("呼吸率频率分布", fontsize=14, fontweight='bold')
        ax.grid(True, alpha=0.3, linestyle='--', axis='y')
        
        for bar in bars:
            height = bar.get_height()
            ax.text(bar.get_x() + bar.get_width()/2., height,
                    f'{height/freq.sum():.2%}', ha='center', va='bottom', fontsize=9)
        
        # 统计信息
        mean_rate = breathing_data['呼吸率'].mean()
        median_rate = breathing_data['呼吸率'].median()
        std_rate = breathing_data['呼吸率'].std()
        
        stats_text = f'统计信息:\n平均值: {mean_rate:.1f}\n中位数: {median_rate:.1f}\n标准差: {std_rate:.1f}\n样本数: {len(breathing_data)}'
        ax.text(0.95, 0.95, stats_text, transform=ax.transAxes,
                fontsize=10, verticalalignment='top', horizontalalignment='right',
                bbox=dict(boxstyle='round,pad=0.5', facecolor='wheat', alpha=0.8))
    
    plt.tight_layout()
    return fig


@app.route('/sleep/analyze', methods=['POST'])
def analyze_sleep_data():
    """睡眠数据分析接口"""
    try:
        # 获取上传的文件
        file = request.files.get('file')
        if not file:
            return jsonify({'error': '未提供文件'}), 400
        
        # 读取CSV文件
        df = pd.read_csv(file)
        
        # 检查必要字段
        required_columns = ['时间', '状态码', '呼吸率']
        for col in required_columns:
            if col not in df.columns:
                return jsonify({'error': f'文件缺少必要字段: {col}'}), 400
        
        # 时间转换
        df['时间'] = pd.to_datetime(df['时间'])
        
        # 时间筛选
        start_time_str = request.form.get('start_time')
        end_time_str = request.form.get('end_time')
        
        if start_time_str:
            start_time = pd.Timestamp(start_time_str)
            df = df[df['时间'] >= start_time]
        if end_time_str:
            end_time = pd.Timestamp(end_time_str)
            df = df[df['时间'] <= end_time]
        
        if df.empty:
            return jsonify({'error': '筛选后无数据'}), 400
        
        # 睡眠状态映射
        sleep_states = {
            0: "无人/框外有人",
            1: "上床",
            2: "大幅活动", 
            3: "轻微活动",
            4: "睡眠",
            5: "离床"
        }
        
        colors = {
            0: 'lightgray',
            1: 'lightblue',
            2: 'yellow',
            3: 'orange',
            4: 'red',
            5: 'green'
        }
        
        state_order_mapping = {0:0, 1:1, 4:2, 3:3, 2:4, 5:5}
        time_interval_sec = 20
        points_3min = int(np.ceil(180/time_interval_sec))
        
        df_sorted = df.sort_values('时间').reset_index(drop=True)
        
        # 计算入睡和清醒时间
        sleep_start_time = None
        for i in range(len(df_sorted)-points_3min+1):
            if (df_sorted['状态码'].iloc[i:i+points_3min] == 4).all():
                sleep_start_time = df_sorted['时间'].iloc[i]
                break
        
        wakeup_time = None
        leave_indices = df_sorted.index[df_sorted['状态码']==5]
        if not leave_indices.empty:
            last_leave_idx = leave_indices[-1]
            i = last_leave_idx - points_3min + 1
            while i >= 0:
                if (df_sorted['状态码'].iloc[i:i+points_3min] == 4).all():
                    wakeup_time = df_sorted['时间'].iloc[i+points_3min-1]
                    break
                i -= 1
        
        if wakeup_time is None:
            sleep_times = df_sorted[df_sorted['状态码']==4]['时间']
            wakeup_time = sleep_times.iloc[-1] if not sleep_times.empty else None
        
        # 准备呼吸率数据
        breathing_data = df[(df['状态码']==4) & (df['呼吸率'].notna())].copy()
        breathing_data['呼吸率'] = pd.to_numeric(breathing_data['呼吸率'], errors='coerce')
        
        images = []
        
        # 生成子图1：睡眠状态变化图
        fig1 = generate_sleep_state_chart(df, sleep_states, colors, state_order_mapping, sleep_start_time, wakeup_time)
        if fig1:
            img_buffer = io.BytesIO()
            fig1.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
            img_buffer.seek(0)
            img_base64 = base64.b64encode(img_buffer.getvalue()).decode()
            plt.close(fig1)
            images.append(f'data:image/png;base64,{img_base64}')
        
        # 生成子图2：呼吸率变化图
        fig2 = generate_breathing_chart(df, breathing_data, sleep_start_time, wakeup_time)
        if fig2:
            img_buffer = io.BytesIO()
            fig2.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
            img_buffer.seek(0)
            img_base64 = base64.b64encode(img_buffer.getvalue()).decode()
            plt.close(fig2)
            images.append(f'data:image/png;base64,{img_base64}')
        
        # 生成子图3：环状饼图
        fig3 = generate_pie_chart(df, sleep_start_time, wakeup_time, colors, time_interval_sec)
        if fig3:
            img_buffer = io.BytesIO()
            fig3.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
            img_buffer.seek(0)
            img_base64 = base64.b64encode(img_buffer.getvalue()).decode()
            plt.close(fig3)
            images.append(f'data:image/png;base64,{img_base64}')
        
        # 生成子图4：呼吸率分布图
        fig4 = generate_distribution_chart(breathing_data)
        if fig4:
            img_buffer = io.BytesIO()
            fig4.savefig(img_buffer, format='png', dpi=150, bbox_inches='tight')
            img_buffer.seek(0)
            img_base64 = base64.b64encode(img_buffer.getvalue()).decode()
            plt.close(fig4)
            images.append(f'data:image/png;base64,{img_base64}')
        
        # 计算统计数据
        statistics = calculate_statistics(df, sleep_start_time, wakeup_time, time_interval_sec)
        
        return jsonify({
            'images': images,
            'statistics': statistics
        })
        
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


def calculate_statistics(df, sleep_start_time, wakeup_time, time_interval_sec):
    """计算统计数据"""
    statistics = {}
    
    if sleep_start_time:
        statistics['sleep_start_time'] = sleep_start_time.strftime('%Y-%m-%d %H:%M:%S')
    if wakeup_time:
        statistics['wakeup_time'] = wakeup_time.strftime('%Y-%m-%d %H:%M:%S')
    
    # 睡眠总时长
    if sleep_start_time and wakeup_time:
        total_minutes = (wakeup_time - sleep_start_time).total_seconds() / 60
        hours = int(total_minutes // 60)
        minutes = int(total_minutes % 60)
        statistics['total_sleep_duration'] = f'{hours}小时{minutes}分钟'
    
    # 平均呼吸率
    breathing_data = df[(df['状态码']==4) & (df['呼吸率'].notna())]
    if not breathing_data.empty:
        breathing_data['呼吸率'] = pd.to_numeric(breathing_data['呼吸率'], errors='coerce')
        avg_rate = breathing_data['呼吸率'].mean()
        statistics['avg_breathing_rate'] = round(avg_rate, 1)
    
    # 睡眠阶段时长
    if sleep_start_time and wakeup_time:
        sleep_mask = (df['时间'] >= sleep_start_time) & (df['时间'] <= wakeup_time)
        df_sleep = df[sleep_mask].sort_values('时间').reset_index(drop=True)
        
        if len(df_sleep) > 1:
            df_sleep['time_diff'] = df_sleep['时间'].shift(-1) - df_sleep['时间']
            df_sleep.loc[df_sleep.index[-1], 'time_diff'] = pd.Timedelta(seconds=time_interval_sec)
            
            sleep_minutes = df_sleep[df_sleep['状态码']==4]['time_diff'].sum().total_seconds() / 60
            light_minutes = df_sleep[df_sleep['状态码']==3]['time_diff'].sum().total_seconds() / 60
            heavy_minutes = df_sleep[df_sleep['状态码']==2]['time_diff'].sum().total_seconds() / 60
            
            def format_minutes(minutes):
                h = int(minutes // 60)
                m = int(minutes % 60)
                return f'{h}小时{m}分钟' if h > 0 else f'{m}分钟'
            
            statistics['sleep_duration'] = format_minutes(sleep_minutes)
            statistics['light_activity_duration'] = format_minutes(light_minutes)
            statistics['heavy_activity_duration'] = format_minutes(heavy_minutes)
    
    return statistics


@app.route('/logout', methods=['POST'])
def logout():
    """退出登录"""
    data = request.json
    user_id = data.get('user_id')
    
    # 清理用户相关资源
    if user_id in serial_connections:
        serial_connections[user_id].disconnect()
        del serial_connections[user_id]
    
    if user_id in recording_status:
        del recording_status[user_id]
    
    if user_id in ws_clients:
        del ws_clients[user_id]
    
    return jsonify({"message": "退出成功"}), 200


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)