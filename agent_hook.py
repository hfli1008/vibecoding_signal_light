import json
import logging
import os
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import signal_light
import config

# logging 内部出错时不要抛异常、也不要打到 stderr，避免干扰宿主智能体。
logging.raiseExceptions = False

BASE_DIR = Path(__file__).resolve().parent
# hook 日志统一放在 logs/ 子目录下；可用环境变量 VIBE_SIGNAL_LIGHT_LOG_FILE 重定向到其他文件。
LOG_FILE = Path(os.environ.get("VIBE_SIGNAL_LIGHT_LOG_FILE", BASE_DIR / "logs" / "hook.log"))
# hook 日志按天轮转，保留天数从 config.json 读取（默认 7 天），更早的在轮转时自动删除。
LOG_RETENTION_DAYS = config.load()["log_retention_days"]

# Claude Code 的失败 / 拒绝类事件直接映射为 blocked 灯态。
CLAUDE_BLOCKED_EVENTS = {
    "StopFailure",
    "PermissionDenied",
    "PostToolUseFailure",
}

_logger = None


def _safe_text(value):
    """
    清洗字符串中的非法代理字符，避免写日志或持久化状态时触发编码异常。

    参数：
    value：任意待转成文本的对象。
    返回值：可安全写入 utf-8 文件的字符串。
    """
    text = str(value)
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _get_logger():
    """
    懒加载按天轮转的 hook 日志记录器。

    参数：无。
    返回值：配置好 TimedRotatingFileHandler 的 logging.Logger 实例。
    """
    global _logger

    if _logger is not None:
        return _logger

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("vibe_signal_light_hook")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # 同一进程内复用 handler，避免重复添加导致一条日志写多行。
    if not logger.handlers:
        # when="midnight" 每天 0 点切一个新文件，旧文件名形如 hook.log.2026-06-17；
        # backupCount 控制只保留最近 N 天，更早的在轮转时自动删除。
        handler = TimedRotatingFileHandler(
            LOG_FILE,
            when="midnight",
            backupCount=LOG_RETENTION_DAYS,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        logger.addHandler(handler)

    _logger = logger
    return _logger


def log(msg):
    """
    向 hook 日志写入一行（按天轮转，自动清理过期文件）。

    参数：
    msg：需要记录的文本内容。
    返回值：无。
    """
    _get_logger().info(_safe_text(msg))


def _extract_context(event, payload):
    """
    从 hook 载荷中提取通知所需的上下文字段。

    参数：
    event：hook 事件名称。
    payload：完整事件载荷。
    返回值：包含 event、cwd、tool_name、tool_input（摘要）等键的字典，仅收集存在的字段。
    """
    ctx = {"event": event}

    cwd = payload.get("cwd")
    if cwd:
        ctx["cwd"] = _safe_text(cwd)

    tool_name = payload.get("tool_name")
    if tool_name:
        ctx["tool_name"] = _safe_text(tool_name)

    # 工具输入可能很大，只取最有信息量的关键字段并截断，避免状态文件膨胀。
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        summary = (
            tool_input.get("command")
            or tool_input.get("file_path")
            or tool_input.get("description")
        )
        if summary:
            ctx["tool_input"] = _safe_text(summary)[:200]

    return ctx


def process_event(agent, event, session_id, payload):
    """
    在当前进程内直接调用 signal_light 完成一次状态更新。

    相比子进程调用 signal_light.py，这里直接 import 调用，
    每个 hook 事件少启动一个 Python 进程，降低对宿主智能体的延迟。

    参数：
    agent：智能体名称（claude / codex）。
    event：hook 事件名称。
    session_id：会话 ID。
    payload：完整事件载荷，用于辅助判断（如 Claude Stop 的停止原因）。
    返回值：更新后聚合出的灯态字符串；事件无对应信号时返回 None。
    """
    # Claude 的失败 / 拒绝类事件直接置为 blocked，与原 hook 特判保持一致。
    if agent == "claude" and event in CLAUDE_BLOCKED_EVENTS:
        signal = "blocked"
    else:
        signal = signal_light.event_to_signal(agent, event, payload)

    if not signal:
        return None

    # update_state 内部按 "{agent}:{session_id}" 建键，这里先规范化 agent，
    # 与 signal_light 的事件映射保持同一套 agent 名称。
    normalized_agent = signal_light.normalize_agent(agent)
    extra = _extract_context(event, payload)
    state = signal_light.update_state(normalized_agent, session_id, signal, extra)

    return signal_light.lamp_state(signal_light.aggregate_signal(state))


def main():
    """
    hook 入口，读取智能体事件并更新信号灯状态。

    参数：无。智能体名称从命令行第一个参数读取，事件载荷从 stdin 读取。
    返回值：进程退出码；正常处理或主动忽略事件时返回 0。
    """
    if len(sys.argv) < 2:
        return 0

    agent = sys.argv[1].lower().strip()

    raw = sys.stdin.read().strip()

    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        # hook 载荷异常时仍然保持静默成功，避免影响 Codex / Claude 主流程。
        payload = {}

    event = payload.get("hook_event_name") or payload.get("event") or ""
    session_id = payload.get("session_id") or "default"

    if not event:
        log(f"NO_EVENT agent={agent} payload={payload}")
        return 0

    try:
        # 直接在本进程内更新状态，不再 subprocess 拉起 signal_light.py。
        lamp = process_event(agent, event, session_id, payload)

        if lamp is None:
            log(f"NO_SIGNAL agent={agent} event={event} session={session_id}")
        else:
            log(f"agent={agent} event={event} session={session_id} lamp={lamp}")
    except Exception as e:
        # 任何处理异常只记录日志，不抛给宿主智能体。
        log(f"ERROR agent={agent} event={event} session={session_id} error={e}")

    # 重要：hook 不要往 stdout 输出内容
    # 避免 Codex / Claude 把输出当成上下文或 Stop hook JSON 解析
    return 0


if __name__ == "__main__":
    sys.exit(main())
