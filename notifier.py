import json
import base64
import urllib.request
from urllib.parse import quote

import config


# 启动时从 config.json 读取一次；修改配置后重启守护进程即可生效。
_CFG = config.load()
NOTIFY_PROVIDER = str(_CFG.get("notify_provider", "ntfy")).strip().lower() or "ntfy"
WECOM_WEBHOOK = str(_CFG.get("wecom_webhook", "")).strip()
NTFY_URL = str(_CFG.get("ntfy_url", "")).strip().rstrip("/")
NTFY_TOPIC = str(_CFG.get("ntfy_topic", "")).strip()
NTFY_USERNAME = str(_CFG.get("ntfy_username", "")).strip()
NTFY_PASSWORD = str(_CFG.get("ntfy_password", "")).strip()

# 没人时需要发通知的内部信号（告警 / 完成类）；working、idle 等不通知。
NOTIFY_SIGNALS = {"permission", "blocked", "attention", "done"}

# agent 名称的展示文案。
AGENT_LABELS = {
    "codex": "Codex",
    "claude": "Claude Code",
}

# hook 事件 → （中文标题, 图标）。优先用事件判断，文案最精确。
EVENT_LABELS = {
    "PermissionRequest": ("需要权限确认", "🚨"),
    "PermissionDenied": ("权限被拒绝", "🚨"),
    "PostToolUseFailure": ("工具执行失败", "❌"),
    "StopFailure": ("任务异常结束", "❌"),
    "Notification": ("需要你注意", "🔔"),
    "Stop": ("任务完成", "✅"),
}

# 内部信号 → （中文标题, 图标）。事件无法匹配时的兜底。
SIGNAL_LABELS = {
    "permission": ("需要权限确认", "🚨"),
    "blocked": ("已阻塞 / 失败", "❌"),
    "attention": ("需要你注意", "🔔"),
    "done": ("任务完成", "✅"),
}

# ntfy 的标题、优先级和 tags 风格配置。tags 使用官方 emoji short code。
NTFY_META = {
    "permission": {
        "title": "Needs Permission",
        "priority": "high",
        "tags": "warning,robot",
    },
    "blocked": {
        "title": "Blocked / Failed",
        "priority": "urgent",
        "tags": "rotating_light,skull,robot",
    },
    "attention": {
        "title": "Needs Attention",
        "priority": "default",
        "tags": "bell,robot",
    },
    "done": {
        "title": "Task Complete",
        "priority": "low",
        "tags": "white_check_mark,robot",
    },
}


def is_configured():
    """
    判断当前 provider 是否已配置完整。

    参数：无。
    返回值：True 表示已配置可真正发送；False 表示走 dry-run。
    """
    if NOTIFY_PROVIDER == "wecom":
        return bool(WECOM_WEBHOOK)

    if NOTIFY_PROVIDER == "ntfy":
        return bool(NTFY_URL and NTFY_TOPIC and NTFY_USERNAME and NTFY_PASSWORD)

    return False


def describe(session):
    """
    根据会话的事件 / 信号给出中文标题与图标。

    参数：
    session：单个会话字典。
    返回值：(标题, 图标) 二元组。
    """
    event = session.get("event")
    if event in EVENT_LABELS:
        return EVENT_LABELS[event]

    signal = session.get("signal", "")
    return SIGNAL_LABELS.get(signal, ("需要你处理", "🔔"))


def build_message(session, provider=None):
    """
    根据会话信息生成通知正文。

    参数：
    session：单个会话字典（含 agent/signal/event/cwd/tool 等字段）。
    provider：通知通道；None 时使用当前全局配置。
    返回值：字符串正文。wecom 走 markdown 标题，ntfy 走多行纯文本。
    """
    provider = (provider or NOTIFY_PROVIDER).strip().lower()
    title, icon = describe(session)
    agent = AGENT_LABELS.get(session.get("agent"), session.get("agent") or "Agent")

    if provider == "wecom":
        lines = [f"{icon} **{agent} {title}**", ""]
    else:
        lines = [
            f"{icon} {agent}",
            f"状态：{title}",
        ]

    if session.get("cwd"):
        lines.append(f"项目：{session['cwd']}")
    if session.get("tool_name"):
        lines.append(f"工具：{session['tool_name']}")
    if session.get("tool_input"):
        lines.append(f"命令：{session['tool_input']}")

    session_id = session.get("session_id") or ""
    if session_id:
        lines.append(f"Session：{session_id[:12]}")

    lines.append("")
    lines.append("你当前不在电脑前，请回来处理。")

    return "\n".join(lines)


def ntfy_headers(session, username=None, password=None):
    """
    根据会话构造 ntfy 请求头。

    参数：
    session：单个会话字典。
    username：可选覆盖的 ntfy 用户名。
    password：可选覆盖的 ntfy 密码。
    返回值：dict，请求头字典。
    """
    signal = session.get("signal", "")
    agent = AGENT_LABELS.get(session.get("agent"), session.get("agent") or "Agent")
    meta = NTFY_META.get(
        signal,
        {"title": "Needs Attention", "priority": "default", "tags": "bell,robot"},
    )
    auth_user = (username if username is not None else NTFY_USERNAME).strip()
    auth_pass = (password if password is not None else NTFY_PASSWORD).strip()
    basic = base64.b64encode(f"{auth_user}:{auth_pass}".encode("utf-8")).decode("ascii")

    return {
        # 你的 ntfy 站点当前经 Cloudflare 保护，实测对 urllib 默认风格请求返回 1010，
        # 而 curl 风格请求可通过，因此这里显式模拟 curl 的基础请求特征。
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "curl/8.0",
        "Authorization": f"Basic {basic}",
        "Title": f"{agent} - {meta['title']}",
        "Priority": meta["priority"],
        "Tags": meta["tags"],
    }


def send_wecom(content, webhook=None):
    """
    发送一条企业微信群机器人 markdown 消息。

    参数：
    content：markdown 文本。
    webhook：可选覆盖 webhook 地址，默认读环境变量。
    返回值：True 表示发送成功；False 表示未配置或发送失败。
    """
    url = (webhook if webhook is not None else WECOM_WEBHOOK).strip()
    if not url:
        return False

    body = json.dumps({
        "msgtype": "markdown",
        "markdown": {"content": content},
    }).encode("utf-8")

    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}
    )

    try:
        with _open_url(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        # 网络异常不应影响守护进程主循环，失败交由调用方记录日志。
        return False


def _open_url(req, timeout=5):
    """
    使用显式禁用代理的 opener 发起 HTTP 请求。

    当前运行环境里可能预置了无效的 HTTP(S)_PROXY；通知请求应直连目标服务，
    否则会先撞到错误代理地址，表现为连接被拒绝。

    参数：
    req：urllib.request.Request 对象。
    timeout：超时时间，单位秒。
    返回值：`opener.open(...)` 返回的响应对象。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def send_ntfy(session, content, url=None, topic=None, username=None, password=None):
    """
    发送一条 ntfy 通知，使用标题、优先级和 emoji tags 美化手机通知。

    参数：
    session：单个会话字典，用于生成标题、优先级和 tags。
    content：正文纯文本。
    url：可选覆盖 ntfy 服务地址。
    topic：可选覆盖 ntfy topic。
    username：可选覆盖 ntfy Basic Auth 用户名。
    password：可选覆盖 ntfy Basic Auth 密码。
    返回值：True 表示发送成功；False 表示未配置或发送失败。
    """
    base_url = (url if url is not None else NTFY_URL).strip().rstrip("/")
    topic_name = (topic if topic is not None else NTFY_TOPIC).strip()
    user = (username if username is not None else NTFY_USERNAME).strip()
    secret = (password if password is not None else NTFY_PASSWORD).strip()

    if not (base_url and topic_name and user and secret):
        return False

    full_url = f"{base_url}/{quote(topic_name, safe='')}"
    headers = ntfy_headers(session, username=user, password=secret)
    req = urllib.request.Request(
        full_url,
        data=content.encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with _open_url(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        # 网络异常不应影响守护进程主循环，失败交由调用方记录日志。
        return False


def send(session, content):
    """
    根据配置的 provider 发送通知。

    参数：
    session：单个会话字典。
    content：通知正文。
    返回值：True 表示发送成功；False 表示未配置、provider 非法或发送失败。
    """
    if NOTIFY_PROVIDER == "wecom":
        return send_wecom(content)

    if NOTIFY_PROVIDER == "ntfy":
        return send_ntfy(session, content)

    return False


def evaluate_notifications(state, notified):
    """
    根据当前状态与已通知记录，决定需要发送哪些通知。

    规则：
    - 只有“没人”（global.presence == absent）时才通知；
    - 某会话进入 permission/blocked/attention/done，且与上次已通知的信号不同时，产出一条通知；
    - 会话信号回到非告警态时清除其记录，便于再次进入时重新通知；
    - 有人时清空全部记录、不产出任何通知。

    参数：
    state：当前完整状态字典。
    notified：dict，记录每个会话上次已通知的信号；本函数会原地更新它。
    返回值：待发送的 (session, content) 列表。
    """
    pending = []

    presence = state.get("global", {}).get("presence", "present")
    sessions = state.get("sessions", {})

    # 有人时不发任何通知，并清空记录（下次没人时重新判断）。
    if presence != "absent":
        notified.clear()
        return pending

    seen_keys = set()
    for key, session in sessions.items():
        seen_keys.add(key)
        signal = session.get("signal", "idle")

        if signal in NOTIFY_SIGNALS:
            # 该会话进入新的告警态才通知，避免每轮轮询重复轰炸。
            if notified.get(key) != signal:
                pending.append((session, build_message(session)))
                notified[key] = signal
        else:
            # 回到工作 / 空闲态，清除记录，便于下次进入告警时再次通知。
            notified.pop(key, None)

    # 清理已结束（消失）的会话记录。
    for key in list(notified.keys()):
        if key not in seen_keys:
            notified.pop(key, None)

    return pending
