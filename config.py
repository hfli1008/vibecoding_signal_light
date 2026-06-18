import json
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"


# 所有可配置项及默认值；config.json 缺失、解析失败或某字段缺省时回退到这里。
DEFAULTS = {
    "notify_provider": "ntfy",      # 通知通道：ntfy 或 wecom；默认走 ntfy
    "wecom_webhook": "",            # 企业微信群机器人地址，空则不发通知（dry-run）
    "ntfy_url": "",  # 自建 ntfy 服务地址，不带 topic 后缀
    "ntfy_topic": "",  # ntfy topic 名称
    "ntfy_username": "",            # ntfy Basic Auth 用户名
    "ntfy_password": "",            # ntfy Basic Auth 密码
    "serial_port": "auto",          # ESP32 串口，auto 自动发现，或填具体端口如 COM3
    "baud_rate": 115200,            # 串口波特率，需与固件一致
    "poll_interval_seconds": 0.5,   # 守护进程轮询状态、刷新灯态与通知的间隔（秒）
    "reconnect_seconds": 2,         # 串口异常 / 未发现设备时的重试间隔（秒）
    "web_host": "127.0.0.1",        # 网页管理台监听地址
    "web_port": 8787,               # 网页管理台端口
    "log_retention_days": 7,        # hook 日志按天轮转的保留天数
}


def load():
    """
    读取 config.json 并与默认值合并。

    参数：无。
    返回值：完整配置字典；文件缺失 / 解析失败 / 字段缺省时对应项回退默认值。
    """
    config = dict(DEFAULTS)

    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as f:
            user = json.load(f)
    except Exception:
        # 没有配置文件或内容损坏时，全部使用默认值。
        return config

    if isinstance(user, dict):
        # 只覆盖非 None 的字段，避免 config.json 里写 null 把默认值清掉。
        for key, value in user.items():
            if value is not None:
                config[key] = value

    return config
