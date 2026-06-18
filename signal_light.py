import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path


# 信号灯状态目录，默认在用户主目录下；可用环境变量 VIBE_SIGNAL_LIGHT_STATE_DIR 重定向（便于测试隔离）。
STATE_DIR = Path(os.environ.get("VIBE_SIGNAL_LIGHT_STATE_DIR", Path.home() / ".vibe_signal_light"))
STATE_FILE = STATE_DIR / "state.json"   # 聚合后的跨会话状态持久化文件
LOCK_FILE = STATE_DIR / "state.lock"    # 跨进程读-改-写状态时使用的文件锁


# Codex hook 事件 → 内部信号 的映射表。
# 注意：Codex 当前没有 SessionEnd，普通结束主要靠 Stop（turn_end）把工作态恢复为空闲态。
CODEX_EVENT_TO_SIGNAL = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "thinking",
    "PreToolUse": "working",
    "PostToolUse": "tool_done",
    "PermissionRequest": "permission",
    "Stop": "turn_end",
    "SessionEnd": "session_end",
}


# Claude Code hook 事件 → 内部信号 的映射表。
# 失败 / 拒绝类事件（StopFailure、PermissionDenied）不在此表，由 agent_hook 提前转成 blocked；
# PostToolUseFailure 这里也直接映射为 blocked，与 agent_hook 的特判保持一致。
CLAUDE_EVENT_TO_SIGNAL = {
    "SessionStart": "session_start",
    "UserPromptSubmit": "thinking",
    "PreToolUse": "working",
    "PostToolUse": "tool_done",
    "PostToolUseFailure": "blocked",
    "PreCompact": "working",
    "SubagentStart": "working",
    "SubagentStop": "tool_done",
    "Notification": "attention",
    "PermissionRequest": "permission",
    "Stop": "turn_end",
    "SessionEnd": "session_end",
}


# 工作中类内部信号：会话处于这些状态时，一轮结束（turn_end）会被复位回 idle。
WORKING_SIGNALS = {
    "thinking",
    "working",
    "tool_done",
}


# 所有合法的内部信号取值，apply_signal 写入前会据此校验，拒绝未知信号。
VALID_SIGNALS = {
    "idle",
    "thinking",
    "working",
    "tool_done",
    "attention",
    "permission",
    "blocked",
    "done",
    "session_start",
    "session_end",
    "session_done",
    "turn_end",
    "off",
}


# presence 只允许两个显式状态，供命令行和串口自动上报共用。
VALID_PRESENCE_STATES = {
    "present",
    "absent",
}


def now_ms():
    """
    获取当前时间戳。

    参数：无。
    返回值：当前 Unix 时间戳，单位为毫秒。
    """
    return int(time.time() * 1000)


def ensure_state_dir():
    """
    确保信号灯状态目录存在。

    参数：无。
    返回值：无。目录不存在时会递归创建。
    """
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def load_state():
    """
    读取本地信号灯状态。

    参数：无。
    返回值：状态字典，包含全局开关信息和会话信号信息。
    """
    ensure_state_dir()

    if not STATE_FILE.exists():
        return {
            "global": {
                "off": False,
                "updated_at": now_ms(),
            },
            "sessions": {},
        }

    try:
        with STATE_FILE.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        # 状态文件可能因进程中断或手工编辑损坏，读取失败时回退到干净状态。
        return {
            "global": {
                "off": False,
                "updated_at": now_ms(),
            },
            "sessions": {},
        }


@contextmanager
def state_lock():
    """
    获取状态文件的跨进程排他锁。

    参数：无。
    返回值：上下文管理器。进入上下文后可安全执行读-改-写状态流程。
    """
    ensure_state_dir()

    with LOCK_FILE.open("a+b") as lock_file:
        lock_file.seek(0)

        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def save_state(state):
    """
    保存本地信号灯状态。

    参数：
    state：需要写入 state.json 的完整状态字典。
    返回值：无。
    """
    ensure_state_dir()

    # 先写进程独占临时文件再原子替换，避免并发写入抢同一个 .tmp 文件。
    tmp_file = STATE_FILE.with_name(
        f"{STATE_FILE.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    )

    try:
        with tmp_file.open("w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

        tmp_file.replace(STATE_FILE)
    finally:
        if tmp_file.exists():
            tmp_file.unlink()


def default_session_id(agent):
    """
    根据当前工作目录生成默认会话 ID。

    参数：
    agent：智能体名称，用于避免不同智能体在同一路径下的会话 ID 冲突。
    返回值：12 位 sha1 摘要字符串。
    """
    cwd = os.getcwd()
    raw = f"{agent}:{cwd}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def normalize_agent(agent):
    """
    规范化智能体名称。

    参数：
    agent：外部传入的智能体名称或别名。
    返回值：规范化后的智能体名称，目前只支持 codex 和 claude。
    """
    agent = (agent or "").strip().lower()

    if agent in {"codex", "openai-codex"}:
        return "codex"

    if agent in {"claude", "claude-code", "claude_code"}:
        return "claude"

    raise ValueError(f"Unknown agent: {agent}")


def event_to_signal(agent, event, extra=None):
    """
    将智能体 hook 事件转换为信号灯内部信号。

    参数：
    agent：智能体名称或别名。
    event：hook 事件名称。
    extra：事件附加信息，当前主要用于判断 Claude Stop 的停止原因。
    返回值：匹配到的内部信号字符串；没有匹配时返回 None。
    """
    agent = normalize_agent(agent)
    event = event.strip()

    if agent == "codex":
        return CODEX_EVENT_TO_SIGNAL.get(event)

    if agent == "claude":
        if event == "Stop":
            stop_reason = ""
            if extra:
                stop_reason = str(extra.get("stop_reason", "")).lower()

            # Claude 的 Stop 既可能是正常结束，也可能是错误或耗尽 token 后停止。
            if stop_reason in {"max_tokens", "error", "failed", "failure"}:
                return "blocked"

            return "turn_end"

        return CLAUDE_EVENT_TO_SIGNAL.get(event)

    return None


def apply_signal(state, agent, session_id, signal, extra=None):
    """
    将单个信号应用到全局状态。

    参数：
    state：当前完整状态字典。
    agent：已识别的智能体名称。
    session_id：当前会话 ID。
    signal：需要写入的内部信号。
    extra：可选的上下文字段（event/cwd/tool 等），仅在普通信号分支合并进会话，供通知使用。
    返回值：更新后的状态字典。
    """
    signal = signal.strip().lower()

    if signal not in VALID_SIGNALS:
        raise ValueError(f"Invalid signal: {signal}")

    state.setdefault("global", {})
    state.setdefault("sessions", {})

    state["global"]["updated_at"] = now_ms()

    if signal == "off":
        state["global"]["off"] = True
        state["sessions"] = {}
        return state

    # 收到任何非 off 信号时都恢复全局开关，避免一次 off 后永久静默。
    state["global"]["off"] = False

    key = f"{agent}:{session_id}"
    sessions = state["sessions"]

    if signal == "session_end":
        sessions.pop(key, None)
        return state

    if signal == "session_start":
        sessions[key] = {
            "agent": agent,
            "session_id": session_id,
            "signal": "idle",
            "updated_at": now_ms(),
        }
        return state

    old = sessions.get(key)

    if signal == "turn_end" and not old:
        return state

    if not old:
        old = {
            "agent": agent,
            "session_id": session_id,
            "signal": "idle",
            "updated_at": now_ms(),
        }

    old_signal = old.get("signal", "idle")

    if signal == "turn_end":
        # 关键逻辑：
        # 如果只是 working/thinking/tool_done，Stop 后回到 idle。
        # 如果已经是 permission/blocked/attention，不清掉告警。
        if old_signal in WORKING_SIGNALS:
            old["signal"] = "idle"
        else:
            old["signal"] = old_signal

        old["updated_at"] = now_ms()
        sessions[key] = old
        return state

    if signal == "session_done":
        old["signal"] = "done"
        old["updated_at"] = now_ms()
        sessions[key] = old
        return state

    old["signal"] = signal
    old["updated_at"] = now_ms()

    if extra:
        # 合并事件上下文（event/cwd/tool 等），供企业微信通知生成具体文案。
        old.update(extra)

    sessions[key] = old

    return state


def update_state(agent, session_id, signal, extra=None):
    """
    以加锁方式完成一次状态更新。

    参数：
    agent：已识别的智能体名称。
    session_id：当前会话 ID。
    signal：需要写入的内部信号。
    extra：可选的上下文字段，透传给 apply_signal 合并进会话。
    返回值：更新后的完整状态字典。
    """
    with state_lock():
        state = load_state()
        state = apply_signal(state, agent, session_id, signal, extra)
        save_state(state)
        return state


def set_presence_state(presence):
    """
    更新全局 presence 状态，供命令行和串口自动上报复用。

    参数：
    presence：有人状态，只允许 present 或 absent。
    返回值：更新后的完整状态字典。
    """
    presence = (presence or "").strip().lower()

    if presence not in VALID_PRESENCE_STATES:
        raise ValueError(f"Invalid presence state: {presence}")

    with state_lock():
        state = load_state()
        state.setdefault("global", {})
        state["global"]["presence"] = presence
        state["global"]["presence_updated_at"] = now_ms()
        save_state(state)
        return state


def aggregate_signal(state):
    """
    汇总所有会话信号，得到当前灯应展示的最高优先级信号。

    参数：
    state：当前完整状态字典。
    返回值：聚合后的内部信号字符串。
    """
    if state.get("global", {}).get("off"):
        return "off"

    sessions = state.get("sessions", {})

    active_signals = [
        s.get("signal", "idle")
        for s in sessions.values()
    ]

    if not active_signals:
        return "idle"

    # 优先级：红 > 黄 > 工作 > 空闲
    if "blocked" in active_signals:
        return "blocked"

    if "permission" in active_signals:
        return "permission"

    if "attention" in active_signals:
        return "attention"

    if "done" in active_signals:
        return "done"

    if any(s in WORKING_SIGNALS for s in active_signals):
        return "working"

    return "idle"


def lamp_state(signal):
    """
    将内部信号转换为 ESP32 端识别的灯状态。

    参数：
    signal：聚合后的内部信号。
    返回值：灯状态字符串，含义如下：
    - OFF：全局关闭信号灯（手动执行 signal --signal off）。
    - IDLE：空闲，当前没有需要提示的工作或告警。
    - WORKING：智能体正在思考、处理请求或调用工具。
    - ATTENTION：需要用户注意，但不是阻塞错误（如完成提醒、Claude 通知）。
    - BLOCKED：需要用户批准、权限被拒、工具失败或任务卡住（最高优先级告警）。
    """
    if signal == "off":
        return "OFF"            # 全局关闭

    if signal == "idle":
        return "IDLE"           # 空闲

    if signal == "working":
        return "WORKING"        # 工作中（思考 / 调用工具）

    if signal in {"attention", "done"}:
        return "ATTENTION"      # 需要注意，但非阻塞

    if signal in {"permission", "blocked"}:
        return "BLOCKED"        # 阻塞：等待批准 / 失败 / 卡住

    # 其余未知信号一律回退到空闲，避免点亮误导性的灯态。
    return "IDLE"


def print_status(state):
    """
    打印当前完整状态和聚合结果。

    参数：
    state：当前完整状态字典。
    返回值：无。结果会以 JSON 格式输出到 stdout。
    """
    agg = aggregate_signal(state)
    lamp = lamp_state(agg)

    result = {
        "aggregate_signal": agg,
        "lamp_state": lamp,
        "sessions": state.get("sessions", {}),
    }

    print(json.dumps(result, ensure_ascii=False, indent=2))


def handle_event(args):
    """
    处理 event 子命令，将外部 hook 事件写入状态文件。

    参数：
    args：argparse 解析出的命令行参数，包含 agent、event、session、extra。
    返回值：无。执行成功时向 stdout 输出灯状态。
    """
    agent = normalize_agent(args.agent)
    session_id = args.session or default_session_id(agent)

    extra = {}
    if args.extra:
        try:
            extra = json.loads(args.extra)
        except Exception:
            # extra 只是辅助判断信息，解析失败不能影响主事件更新。
            extra = {}

    signal = event_to_signal(agent, args.event, extra)

    if not signal:
        raise ValueError(f"No signal mapping for agent={agent}, event={args.event}")

    state = update_state(agent, session_id, signal)

    agg = aggregate_signal(state)
    lamp = lamp_state(agg)

    print(lamp)


def handle_signal(args):
    """
    处理 signal 子命令，直接写入一个内部信号。

    参数：
    args：argparse 解析出的命令行参数，包含 agent、signal、session。
    返回值：无。执行成功时向 stdout 输出灯状态。
    """
    agent = normalize_agent(args.agent)
    session_id = args.session or default_session_id(agent)

    state = update_state(agent, session_id, args.signal)

    agg = aggregate_signal(state)
    lamp = lamp_state(agg)

    print(lamp)


def handle_status(args):
    """
    处理 status 子命令，输出当前状态。

    参数：
    args：argparse 解析出的命令行参数，本函数不读取具体字段。
    返回值：无。结果会输出到 stdout。
    """
    state = load_state()
    print_status(state)


def handle_clear(args):
    """
    处理 clear 子命令，清空所有会话并恢复空闲状态。

    参数：
    args：argparse 解析出的命令行参数，本函数不读取具体字段。
    返回值：无。执行成功时向 stdout 输出 IDLE。
    """
    state = {
        "global": {
            "off": False,
            "updated_at": now_ms(),
        },
        "sessions": {},
    }

    save_state(state)
    print("IDLE")


def handle_off(args):
    """
    处理 off 子命令，让信号灯全灭。

    与 clear 类似都会清空所有会话，区别在于 off 同时把全局开关置为关闭，
    聚合后输出 OFF（全灭）；clear 则恢复为 IDLE。

    参数：
    args：argparse 解析出的命令行参数，本函数不读取具体字段。
    返回值：无。执行成功时向 stdout 输出 OFF。
    """
    state = {
        "global": {
            "off": True,
            "updated_at": now_ms(),
        },
        "sessions": {},
    }

    save_state(state)
    print("OFF")


def handle_presence(args):
    """
    处理 presence 子命令，设置当前是否有人。

    presence 只影响“没人时是否发企业微信通知”，不改变信号灯本身的显示，
    避免灯态与 agent 真实状态不一致。

    参数：
    args：argparse 解析出的命令行参数，需要 state 字段（present / absent）。
    返回值：无。执行成功时向 stdout 输出大写的 presence 状态。
    """
    set_presence_state(args.state)
    print(args.state.upper())


def main():
    """
    命令行入口，注册并分发 signal_light 的子命令。

    参数：无。
    返回值：无。具体行为由子命令处理函数决定。
    """
    parser = argparse.ArgumentParser()

    sub = parser.add_subparsers(dest="command", required=True)

    # event：把外部 hook 事件（如 PreToolUse）翻译成内部信号再写入状态，供 agent_hook 调用。
    p_event = sub.add_parser("event")
    p_event.add_argument("--agent", required=True)      # 智能体名称：codex / claude
    p_event.add_argument("--event", required=True)      # hook 事件名称，如 UserPromptSubmit
    p_event.add_argument("--session", required=False)   # 会话 ID，缺省时按当前工作目录生成
    p_event.add_argument("--extra", required=False)     # 附加 JSON，主要用于判断 Claude Stop 的停止原因
    p_event.set_defaults(func=handle_event)

    # signal：跳过事件映射，直接写入一个内部信号，主要用于手动调试（如手动置 blocked）。
    p_signal = sub.add_parser("signal")
    p_signal.add_argument("--agent", required=True)     # 智能体名称：codex / claude
    p_signal.add_argument("--signal", required=True)    # 内部信号名称，需在 VALID_SIGNALS 内
    p_signal.add_argument("--session", required=False)  # 会话 ID，缺省时按当前工作目录生成
    p_signal.set_defaults(func=handle_signal)

    # status：打印当前完整状态与聚合后的灯态，便于查看和调试。
    p_status = sub.add_parser("status")
    p_status.set_defaults(func=handle_status)

    # clear：清空所有会话、恢复空闲状态。
    p_clear = sub.add_parser("clear")
    p_clear.set_defaults(func=handle_clear)

    # off：清空所有会话并全局关闭，让信号灯全灭。
    p_off = sub.add_parser("off")
    p_off.set_defaults(func=handle_off)

    # presence：设置当前是否有人（present / absent），只影响是否发企业微信通知，不改变灯态。
    p_presence = sub.add_parser("presence")
    p_presence.add_argument("--state", required=True, choices=["present", "absent"])
    p_presence.set_defaults(func=handle_presence)

    # 解析命令行并分发到对应子命令的处理函数。
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
