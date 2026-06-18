import time
import serial
import serial.tools.list_ports

import signal_light
import notifier
import config


_CFG = config.load()
# "auto" 表示自动发现 ESP32 所在串口；也可直接填具体端口（如 "COM3"）跳过扫描。
SERIAL_PORT = _CFG["serial_port"]
BAUD_RATE = _CFG["baud_rate"]                     # ESP32 串口波特率，需与固件端保持一致
INTERVAL_SECONDS = _CFG["poll_interval_seconds"]  # 轮询状态、刷新灯态与通知的间隔（秒）
RECONNECT_SECONDS = _CFG["reconnect_seconds"]     # 串口异常或未发现设备时的重试间隔（秒）

# ESP32 开发板常见 USB 转串口芯片在串口描述 / 硬件 ID 里出现的特征关键字，
# 用于在 auto 模式下从所有串口中挑出 ESP32 那一个。
ESP32_PORT_KEYWORDS = (
    "CP210",          # Silicon Labs CP2102 / CP2104
    "CH340",          # WCH CH340
    "CH910",          # WCH CH9102
    "CH343",          # WCH CH343
    "SILICON LABS",
    "USB-SERIAL",
    "USB SERIAL",
    "WCHUSBSERIAL",
    "UART",
)


def resolve_serial_port():
    """
    自动发现 ESP32 所在的串口。

    参数：无。
    返回值：
    - 若 SERIAL_PORT 显式指定了具体端口（非 auto），直接返回该端口；
    - auto 模式下返回匹配到的串口设备名（如 COM3）；
    - 找不到时返回 None，交由上层等待后重试。
    """
    # 显式指定了具体端口时不做扫描，直接使用。
    if SERIAL_PORT and SERIAL_PORT.strip().lower() != "auto":
        return SERIAL_PORT

    try:
        ports = list(serial.tools.list_ports.comports())
    except Exception:
        # 个别环境（如测试桩）没有可用的 list_ports，扫描失败时返回 None。
        return None

    for port in ports:
        # 把描述和硬件 ID 拼起来统一大写匹配，覆盖 CP2102 / CH340 等常见芯片。
        haystack = f"{getattr(port, 'description', '')} {getattr(port, 'hwid', '')}".upper()
        if any(keyword in haystack for keyword in ESP32_PORT_KEYWORDS):
            return port.device

    # 没匹配到已知芯片，但系统里只有一个串口时，大概率就是它。
    if len(ports) == 1:
        return ports[0].device

    return None


def send_to_esp32(ser, lamp_state):
    """
    将灯状态发送到 ESP32 串口。

    参数：
    ser：已经打开的 serial.Serial 实例。
    lamp_state：需要发送给 ESP32 的灯状态字符串。
    返回值：无。
    """
    ser.write((lamp_state + "\n").encode("utf-8"))
    ser.flush()


def _open_serial(serial_factory, port_resolver, sleep_func):
    """
    尝试打开 ESP32 串口。

    参数：
    serial_factory：串口构造函数。
    port_resolver：串口解析函数。
    sleep_func：等待函数，打开后用于等待 ESP32 初始化。
    返回值：成功返回已打开的 Serial；未发现端口或打开失败返回 None。
    """
    port = port_resolver()
    if not port:
        return None

    try:
        ser = serial_factory(port, BAUD_RATE, timeout=1)
    except serial.SerialException:
        return None

    print(f"Opening ESP32 serial port: {port}")
    # ESP32 重置和串口初始化需要短暂等待，否则第一条状态可能丢失。
    sleep_func(2)
    return ser


def _close_serial(ser):
    """安全关闭串口，忽略关闭时的异常。"""
    try:
        ser.close()
    except Exception:
        pass


def _dispatch_notifications(state, notified):
    """
    评估并发送通知；未配置当前 provider 时只打印 dry-run，不真正发送。

    参数：
    state：当前完整状态字典。
    notified：跨轮次保留的已通知记录，由 notifier.evaluate_notifications 原地更新。
    返回值：无。
    """
    pending = notifier.evaluate_notifications(state, notified)

    for session, content in pending:
        if notifier.is_configured():
            ok = notifier.send(session, content)
            print(f"[通知] {'已发送' if ok else '发送失败'}: "
                  f"{notifier.NOTIFY_PROVIDER} / {session.get('agent')} / {session.get('signal')}")
        else:
            print(f"[通知 DRY-RUN] 未配置 {notifier.NOTIFY_PROVIDER}，本应发送：\n{content}\n")


def _parse_presence_message(line):
    """
    解析 ESP32 主动上报的人体 presence 文本协议。

    参数：
    line：串口读取到的一整行文本。
    返回值：
    - 合法 presence 上报时返回 present 或 absent；
    - 其他文本返回 None。
    """
    normalized = (line or "").strip().upper()

    if normalized == "PRESENCE PRESENT":
        return "present"

    if normalized == "PRESENCE ABSENT":
        return "absent"

    return None


def _process_serial_input(ser, presence_updater):
    """
    读取并处理 ESP32 从串口发回的异步消息。

    当前只识别人离开 / 到场的 presence 上报；其他文本（如 ACK、调试输出）一律忽略。

    参数：
    ser：已打开的 serial.Serial 实例。
    presence_updater：presence 更新函数，接收 present 或 absent 字符串。
    返回值：无。
    """
    while getattr(ser, "in_waiting", 0):
        raw = ser.readline()
        if not raw:
            return

        line = raw.decode("utf-8", errors="ignore").strip()
        if not line:
            continue

        presence = _parse_presence_message(line)
        if presence:
            presence_updater(presence)
            print(f"[Presence] {presence}")


def run_daemon(serial_factory=serial.Serial, sleep_func=time.sleep,
               port_resolver=resolve_serial_port, max_loops=None):
    """
    守护主循环：每轮都读取状态、计算灯态、做通知决策；串口可用时同步灯态。

    与串口解耦——即使没有连接 ESP32（自动发现不到端口），通知监控依然照常运行。

    参数：
    serial_factory：串口构造函数，默认 serial.Serial。
    sleep_func：等待函数，默认 time.sleep，测试可注入替身。
    port_resolver：串口解析函数，默认 resolve_serial_port。
    max_loops：最多循环轮数，None 表示一直运行；主要供测试使用。
    返回值：无。
    """
    ser = None
    last_lamp_state = None
    notified = {}
    loops = 0

    while max_loops is None or loops < max_loops:
        loops += 1

        # 1) 串口未连接则尝试（重）连接。
        if ser is None:
            ser = _open_serial(serial_factory, port_resolver, sleep_func)
            if ser is not None:
                last_lamp_state = None  # 新连接后强制重发一次当前灯态

        # 2) 先处理 ESP32 主动上报的 presence，确保后续通知评估看到最新状态。
        if ser is not None:
            try:
                _process_serial_input(ser, signal_light.set_presence_state)
            except serial.SerialException as e:
                print(f"Serial error: {e}. Will reconnect in next loop.")
                _close_serial(ser)
                ser = None
                last_lamp_state = None

        # 3) 读取并聚合状态，得到当前灯态（与串口无关）。
        state = signal_light.load_state()
        aggregate = signal_light.aggregate_signal(state)
        lamp = signal_light.lamp_state(aggregate)

        # 4) 通知决策：没人 + 进入重要事件时发企业微信（即使没接 ESP32 也运行）。
        _dispatch_notifications(state, notified)

        # 5) 串口可用且灯态变化时下发；写失败则丢弃连接，下轮重连。
        if ser is not None and lamp != last_lamp_state:
            try:
                print(f"Signal changed: {aggregate} -> {lamp}")
                send_to_esp32(ser, lamp)
                last_lamp_state = lamp
            except serial.SerialException as e:
                print(f"Serial error: {e}. Will reconnect in next loop.")
                _close_serial(ser)
                ser = None
                last_lamp_state = None

        sleep_func(INTERVAL_SECONDS)


def main():
    """守护进程入口：持续把灯态同步到 ESP32，并在没人时按需发通知。"""
    run_daemon()


if __name__ == "__main__":
    main()
