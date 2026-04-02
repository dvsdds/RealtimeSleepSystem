# 这里主要实现对应的功能
import serial.tools.list_ports
from datetime import datetime


# 队列使用数组表示不就可以了么，为啥要用链表呢，没想明白
class FixedQueue:
    def __init__(self, capacity=55):
        self.capacity = capacity
        self.queue = []

    def enqueue(self, element):
        if len(self.queue) < self.capacity:
            self.queue.append(element)
        else:
            self.queue.pop(0)  # 弹出最先进队列的元素
            self.queue.append(element)

    def dequeue(self):
        if len(self.queue) > 0:
            return self.queue.pop(0)
        else:
            print("队列为空，无法出队！")

    def peak(self):
        if len(self.queue) > 0:
            return self.queue[0]
        else:
            print("队列为空，无法查看队首元素！")

    def clear(self):
        self.queue = []
        return self.queue

    def tail(self):
        if len(self.queue) > 0:
            return self.queue[-1]
        else:
            print("队列为空，无法查看队尾元素！")

    def is_empty(self):
        return len(self.queue) == 0

    def is_full(self):
        return len(self.queue) == self.capacity


def check_blue_light_condition(received_data):
    # 判断数组中大小是否合适，而且是否全是1和2
    queue = received_data.queue
    if received_data.is_full() and all(x != 0 for x in queue[:-1]):
        return True
    else:
        return False


def get_USB_device_list():
    # 获取连接到电脑的所有USB设备，并且返回成一个tuple
    # 同时添加一个正则判断，存在有Standard Port的端口突出显示
    all_comports = serial.tools.list_ports.comports()
    device_list = []
    for comport in all_comports:
        # print(comport.name, comport.description)
        # if comport.description.find('Standard') != -1:
        #     device_list.append(comport.name + ' ' + comport.description)
        # else:
        #     device_list.append(comport.name)
        device_list.append(comport.name + ' ' + comport.description)
    device_tuple = tuple(device_list)
    return device_tuple


# def process_status(port_line):
#     # 根据串口输出的信息，判断对应的code
#     if port_line.find('Status') != -1:
#         current_time = datetime.now().strftime("%H:%M:%S.%f")
#         # print('[', current_time, ']', "Received:", port_line[:-1])
#         return int(port_line[-3])
#     else:
#         return -1


# def process_status(port_line):
#     """
#     从串口行文本中提取状态码（纯数字）
#     :return: 整数状态码（0~5），如果无效则返回 -1
#     """
#     port_line = port_line.strip()  # 去掉空格、换行符
#     try:
#         code = int(port_line)
#         if 0 <= code <= 5:
#             print(f"[{datetime.now().strftime('%H:%M:%S.%f')}] Received: {code}")
#             return code
#         else:
#             return -1
#     except ValueError:
#         return -1


def process_status(port_line):
    """
    从串口行解析状态值。
    - 普通状态：只包含一个数字 0~5
    - 若状态=4：格式为 "4 bpm"，例如 "4 18"

    返回：
      (code, bpm) 或 (code, None)
      若无效返回 (-1, None)
    """

    port_line = port_line.strip()
    parts = port_line.split()
    if len(parts) == 1:
        try:
            code = int(parts[0])
            if 0 <= code <= 5:
                print(f"[{datetime.now().strftime('%H:%M:%S.%f')}] Received: {code}")
                return code, None
        except ValueError:
            return -1, None
        return -1, None
    elif len(parts) == 2:
        try:
            code = int(parts[0])
            bpm = int(parts[1])

            if code == 4 and bpm >= 0:
                print(f"[{datetime.now().strftime('%H:%M:%S.%f')}] Received: {code}, BPM={bpm}")
                return code, bpm
            else:
                return -1, None
        except ValueError:
            return -1, None
    else:
        return -1, None

# if __name__ == '__main__':
#     device_tuple=get_USB_device_list()
#     print(device_tuple)
