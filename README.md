# 实时睡眠监测系统 (Realtime Sleep System)

一个全栈 Web 应用，通过串口连接硬件传感器，实时监测和记录睡眠数据，提供数据分析与可视化功能。

## 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | Vue 3 + Vue Router + Vuex + Axios + Chart.js |
| 后端 | Python Flask + Flask-SQLAlchemy |
| 数据库 | SQLite |
| 实时通信 | WebSocket (flask-sock) |
| 串口通信 | pyserial |
| 数据分析 | matplotlib, pandas, numpy |

## 项目结构

```
├── backend/
│   ├── app.py              # Flask 主应用（路由、WebSocket、串口管理）
│   ├── config.py           # 数据库配置
│   ├── models.py           # 数据模型（User, SleepRecord）
│   ├── utils.py            # 工具函数（串口读取、数据解析）
│   └── requirements.txt    # Python 依赖
│
└── frontend/vue_auth/
    └── src/
        ├── router/index.js # 路由配置
        └── views/
            ├── Auth.vue    # 登录/注册页
            └── Home.vue    # 主面板（实时监测、睡眠分析、数据管理）
```

## 快速开始

### 后端

```bash
cd backend
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
python app.py                # 启动于 http://0.0.0.0:5000
```

### 前端

```bash
cd frontend/vue_auth
npm install
npm run serve                # 启动于 http://localhost:8080
```

## 功能特性

- **用户认证** — 注册/登录，密码哈希存储
- **实时监测** — 通过串口连接传感器，WebSocket 实时推送睡眠状态和呼吸频率
- **睡眠状态识别** — 无人/上床/大幅活动/轻微活动/睡眠/离床
- **数据记录** — 批量写入数据库，支持开始/停止录制
- **睡眠分析** — 上传 CSV 文件生成分析图表（状态时间线、呼吸曲线、阶段分布、呼吸频率分布）
- **统计信息** — 入睡时间、醒来时间、总睡眠时长、平均呼吸频率、各阶段时长
- **数据管理** — 查看、筛选、分页、批量删除、CSV 导出

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/register` | 用户注册 |
| POST | `/login` | 用户登录 |
| POST | `/logout` | 登出 |
| DELETE | `/user/<user_id>` | 删除用户 |
| GET | `/user/<user_id>/stats` | 用户统计 |
| POST | `/sleep/add` | 添加睡眠记录 |
| GET | `/sleep/records` | 查询记录（支持时间范围筛选） |
| GET | `/sleep/records/<id>` | 查询单条记录 |
| PUT | `/sleep/records/<id>` | 更新记录 |
| DELETE | `/sleep/records/<id>` | 删除记录 |
| DELETE | `/sleep/records/batch` | 批量删除 |
| GET | `/sleep/export` | 导出 CSV |
| POST | `/sleep/analyze` | 上传 CSV 进行分析 |
| GET | `/serial/ports` | 列出可用串口 |
| POST | `/serial/connect` | 连接串口 |
| POST | `/serial/disconnect` | 断开串口 |
| GET | `/serial/status` | 串口状态 |
| POST | `/recording/start` | 开始录制 |
| POST | `/recording/stop` | 停止录制 |
| WS | `/ws/sleep-data?user_id=X` | 实时数据推送 |
