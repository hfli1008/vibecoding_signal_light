import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import signal_light
import config


_CFG = config.load()
# 管理页监听地址，默认只绑定本机回环，避免把控制接口暴露到局域网。
HOST = _CFG["web_host"]
PORT = _CFG["web_port"]


def set_global_off(off):
    """
    写入全局开关状态并清空所有会话（等价于命令行的 off / clear）。

    参数：
    off：True 表示全灭（off），False 表示恢复空闲（clear）。
    返回值：写入后的完整状态字典。
    """
    state = {
        "global": {
            "off": off,
            "updated_at": signal_light.now_ms(),
        },
        "sessions": {},
    }
    signal_light.save_state(state)
    return state


def current_status():
    """
    读取并聚合当前状态，供 /api/status 返回。

    参数：无。
    返回值：包含聚合信号、灯态和各会话明细的字典。
    """
    state = signal_light.load_state()
    aggregate = signal_light.aggregate_signal(state)
    lamp = signal_light.lamp_state(aggregate)

    return {
        "aggregate": aggregate,
        "lamp": lamp,
        "sessions": list(state.get("sessions", {}).values()),
    }


# 管理页面：工业控制台风格的单页，前端原生 JS 轮询 /api/status 刷新。
PAGE = r"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Vibe Signal Light // Control</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  :root {
    --bg: #0a0c10;
    --panel: #11151c;
    --panel-2: #161b24;
    --line: #232b38;
    --text: #e6edf3;
    --muted: #6b7686;
    --green: #2ee06a;
    --yellow: #ffcf3a;
    --red: #ff4d4d;
    --accent: var(--green);
    --glow: rgba(46, 224, 106, 0.45);
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
    background: var(--bg);
    color: var(--text);
    min-height: 100vh;
    /* 工程图纸般的细网格 + 顶部跟随灯态的径向辉光，营造控制台氛围。 */
    background-image:
      radial-gradient(900px 420px at 50% -120px, var(--glow), transparent 70%),
      linear-gradient(var(--line) 1px, transparent 1px),
      linear-gradient(90deg, var(--line) 1px, transparent 1px);
    background-size: 100% 100%, 44px 44px, 44px 44px;
    background-position: 0 0, 0 0, 0 0;
    transition: --glow .6s ease;
    padding: 32px 24px 48px;
  }

  .wrap { max-width: 1040px; margin: 0 auto; }

  header {
    display: flex; align-items: baseline; justify-content: space-between;
    gap: 16px; flex-wrap: wrap;
    border-bottom: 1px solid var(--line);
    padding-bottom: 18px; margin-bottom: 34px;
    animation: rise .6s ease both;
  }
  .brand { display: flex; flex-direction: column; gap: 4px; }
  .brand h1 {
    font-size: 22px; font-weight: 700; letter-spacing: .34em;
    text-transform: uppercase;
  }
  .brand .sub {
    font-size: 11px; letter-spacing: .42em; text-transform: uppercase;
    color: var(--muted);
  }
  .live {
    display: flex; align-items: center; gap: 9px;
    font-size: 11px; letter-spacing: .22em; text-transform: uppercase;
    color: var(--muted);
  }
  .live .dot {
    width: 9px; height: 9px; border-radius: 50%;
    background: var(--green);
    box-shadow: 0 0 10px var(--green);
    animation: pulse 1.6s ease-in-out infinite;
  }

  .grid {
    display: grid; grid-template-columns: 360px 1fr; gap: 22px;
    align-items: start;
  }
  @media (max-width: 820px) { .grid { grid-template-columns: 1fr; } }

  .panel {
    background: linear-gradient(180deg, var(--panel), var(--panel-2));
    border: 1px solid var(--line);
    border-radius: 14px;
    animation: rise .6s ease both;
  }
  .panel.l { animation-delay: .08s; }
  .panel.r { animation-delay: .16s; }

  /* ===== 左侧：信号灯主体 ===== */
  .stage { padding: 30px 26px 26px; display: flex; flex-direction: column; align-items: center; }
  .housing {
    background: #05070a;
    border: 1px solid #20262f;
    border-radius: 999px;
    padding: 22px 18px;
    display: flex; flex-direction: column; gap: 20px;
    box-shadow: inset 0 0 0 1px rgba(255,255,255,.02), inset 0 14px 40px rgba(0,0,0,.7);
  }
  .bulb {
    width: 92px; height: 92px; border-radius: 50%;
    background: #11151b;
    box-shadow: inset 0 0 0 2px rgba(255,255,255,.03), inset 0 6px 16px rgba(0,0,0,.8);
    position: relative;
    transition: background .12s ease, box-shadow .12s ease, transform .12s ease;
  }
  .bulb::after {
    content: ""; position: absolute; inset: 16px 18px auto 18px; height: 22px;
    border-radius: 50%; background: rgba(255,255,255,.10); filter: blur(2px);
    opacity: 0; transition: opacity .12s ease;
  }
  .bulb.on::after { opacity: .5; }
  .bulb.red.on   { background: radial-gradient(circle at 38% 32%, #ff8a8a, var(--red) 62%); box-shadow: 0 0 34px 6px rgba(255,77,77,.6), inset 0 0 14px rgba(0,0,0,.35); transform: scale(1.02); }
  .bulb.yellow.on{ background: radial-gradient(circle at 38% 32%, #ffe48a, var(--yellow) 62%); box-shadow: 0 0 34px 6px rgba(255,207,58,.55), inset 0 0 14px rgba(0,0,0,.35); transform: scale(1.02); }
  .bulb.green.on { background: radial-gradient(circle at 38% 32%, #9af7be, var(--green) 62%); box-shadow: 0 0 34px 6px rgba(46,224,106,.55), inset 0 0 14px rgba(0,0,0,.35); transform: scale(1.02); }

  .readout { margin-top: 26px; text-align: center; }
  .lamp-name {
    font-size: 34px; font-weight: 700; letter-spacing: .12em; line-height: 1;
    color: var(--accent); transition: color .3s ease;
  }
  .lamp-desc { margin-top: 10px; font-size: 12.5px; color: var(--muted); letter-spacing: .04em; min-height: 18px; }

  .controls { margin-top: 26px; display: flex; gap: 12px; width: 100%; }
  .btn {
    flex: 1; cursor: pointer; font-family: inherit;
    background: transparent; color: var(--text);
    border: 1px solid var(--line); border-radius: 9px;
    padding: 12px 10px; font-size: 12px; letter-spacing: .2em; text-transform: uppercase;
    transition: border-color .18s ease, color .18s ease, box-shadow .18s ease, background .18s ease;
  }
  .btn:hover { border-color: var(--muted); }
  .btn.off:hover   { border-color: var(--red); color: #ffd4d4; box-shadow: 0 0 18px rgba(255,77,77,.25); }
  .btn.clear:hover { border-color: var(--green); color: #c7f7da; box-shadow: 0 0 18px rgba(46,224,106,.22); }
  .btn:active { transform: translateY(1px); }

  /* ===== 右侧：会话表 ===== */
  .r-head {
    display: flex; align-items: center; justify-content: space-between;
    padding: 18px 20px; border-bottom: 1px solid var(--line);
  }
  .r-head .title { font-size: 12px; letter-spacing: .26em; text-transform: uppercase; color: var(--muted); }
  .r-head .count { font-size: 12px; color: var(--accent); transition: color .3s ease; }

  table { width: 100%; border-collapse: collapse; }
  thead th {
    text-align: left; font-size: 10.5px; letter-spacing: .18em; text-transform: uppercase;
    color: var(--muted); font-weight: 500; padding: 12px 20px; border-bottom: 1px solid var(--line);
  }
  tbody td { padding: 13px 20px; font-size: 13px; border-bottom: 1px solid rgba(35,43,56,.5); }
  tbody tr:last-child td { border-bottom: none; }
  tbody tr { transition: background .15s ease; }
  tbody tr:hover { background: rgba(255,255,255,.018); }
  .agent { font-weight: 600; }
  .sid { color: var(--muted); }
  .pill {
    display: inline-block; padding: 3px 10px; border-radius: 999px;
    font-size: 11px; letter-spacing: .05em;
    border: 1px solid currentColor;
  }
  .pill.working, .pill.thinking, .pill.tool_done { color: var(--green); }
  .pill.permission, .pill.blocked { color: var(--red); }
  .pill.attention, .pill.done { color: var(--yellow); }
  .pill.idle { color: var(--muted); }
  .empty { text-align: center; color: var(--muted); padding: 46px 20px; font-size: 12.5px; letter-spacing: .12em; text-transform: uppercase; }

  @keyframes rise { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }
  @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: .35; } }
</style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="brand">
        <h1>Vibe Signal Light</h1>
        <span class="sub">Agent Status Control</span>
      </div>
      <div class="live">
        <span class="dot"></span>
        <span id="live-text">连接中…</span>
      </div>
    </header>

    <div class="grid">
      <!-- 左：信号灯 + 控制 -->
      <section class="panel l">
        <div class="stage">
          <div class="housing">
            <div class="bulb red" id="bulb-red"></div>
            <div class="bulb yellow" id="bulb-yellow"></div>
            <div class="bulb green" id="bulb-green"></div>
          </div>
          <div class="readout">
            <div class="lamp-name" id="lamp-name">—</div>
            <div class="lamp-desc" id="lamp-desc"></div>
          </div>
          <div class="controls">
            <button class="btn off" id="btn-off">关灯 OFF</button>
            <button class="btn clear" id="btn-clear">清空 CLEAR</button>
          </div>
        </div>
      </section>

      <!-- 右：活跃会话 -->
      <section class="panel r">
        <div class="r-head">
          <span class="title">活跃会话</span>
          <span class="count" id="sess-count">0 sessions</span>
        </div>
        <table>
          <thead>
            <tr><th>Agent</th><th>Session</th><th>Signal</th><th>更新时间</th></tr>
          </thead>
          <tbody id="sess-body"></tbody>
        </table>
        <div class="empty" id="empty" hidden>No active sessions</div>
      </section>
    </div>
  </div>

<script>
  // ==================== 灯态视觉配置 ====================
  // 每个灯态对应的强调色、文字说明，与 ESP32 固件的物理表现保持一致。
  const LAMP_META = {
    OFF:       { accent: '#6b7686', glow: 'rgba(107,118,134,.25)', desc: '信号灯已关闭' },
    IDLE:      { accent: '#2ee06a', glow: 'rgba(46,224,106,.40)',  desc: '空闲 · 没有待处理的工作或告警' },
    WORKING:   { accent: '#2ee06a', glow: 'rgba(46,224,106,.42)',  desc: 'AI 正在工作 · 思考 / 调用工具（三色轮转）' },
    ATTENTION: { accent: '#ffcf3a', glow: 'rgba(255,207,58,.42)',  desc: '需要你看一眼，但不是阻塞' },
    BLOCKED:   { accent: '#ff4d4d', glow: 'rgba(255,77,77,.45)',   desc: '已卡住 · 等待批准 / 命令确认 / 任务阻塞' },
    SUCCESS:   { accent: '#2ee06a', glow: 'rgba(46,224,106,.40)',  desc: '任务已正常结束' },
    FAILED:    { accent: '#ff4d4d', glow: 'rgba(255,77,77,.45)',   desc: '失败 / 异常 / 严重错误' },
  };

  let mode = 'IDLE';

  const bulbs = {
    red: document.getElementById('bulb-red'),
    yellow: document.getElementById('bulb-yellow'),
    green: document.getElementById('bulb-green'),
  };

  /**
   * 根据当前灯态与时间，复刻 ESP32 固件的点灯行为。
   * IDLE/SUCCESS 绿常亮；FAILED 红常亮；WORKING 绿→黄→红 每 600ms 轮转；
   * ATTENTION 黄灯 500ms 闪；BLOCKED 红灯 300ms 快闪；OFF 全灭。
   */
  function renderBulbs() {
    const t = performance.now();
    let r = false, y = false, g = false;

    switch (mode) {
      case 'IDLE': case 'SUCCESS': g = true; break;
      case 'FAILED': r = true; break;
      case 'WORKING': {
        const idx = Math.floor(t / 600) % 3;  // 0=绿 1=黄 2=红，与固件 cycleLight 顺序一致
        g = idx === 0; y = idx === 1; r = idx === 2;
        break;
      }
      case 'ATTENTION': y = Math.floor(t / 500) % 2 === 0; break;
      case 'BLOCKED':   r = Math.floor(t / 300) % 2 === 0; break;
      default: break;  // OFF：全灭
    }

    bulbs.red.classList.toggle('on', r);
    bulbs.yellow.classList.toggle('on', y);
    bulbs.green.classList.toggle('on', g);
    requestAnimationFrame(renderBulbs);
  }

  /**
   * 应用灯态：更新强调色、页面辉光、状态文字。
   * @param {string} lamp - 灯态字符串（IDLE/WORKING/...）
   */
  function applyLamp(lamp) {
    mode = lamp;
    const meta = LAMP_META[lamp] || LAMP_META.IDLE;
    document.documentElement.style.setProperty('--accent', meta.accent);
    document.documentElement.style.setProperty('--glow', meta.glow);
    document.getElementById('lamp-name').textContent = lamp;
    document.getElementById('lamp-desc').textContent = meta.desc;
  }

  /**
   * 把毫秒时间戳格式化为本地时分秒。
   * @param {number} ms - Unix 毫秒时间戳
   * @returns {string} HH:MM:SS
   */
  function fmtTime(ms) {
    if (!ms) return '—';
    const d = new Date(ms);
    return d.toLocaleTimeString('zh-CN', { hour12: false });
  }

  /**
   * 渲染活跃会话表；无会话时显示占位提示。
   * @param {Array} sessions - 会话明细数组
   */
  function renderSessions(sessions) {
    const body = document.getElementById('sess-body');
    const empty = document.getElementById('empty');
    document.getElementById('sess-count').textContent =
      sessions.length + (sessions.length === 1 ? ' session' : ' sessions');

    body.innerHTML = '';
    empty.hidden = sessions.length > 0;

    // 按更新时间倒序，最近活动的会话排在最上面。
    sessions.sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0));

    for (const s of sessions) {
      const sig = (s.signal || 'idle');
      const tr = document.createElement('tr');
      tr.innerHTML =
        '<td class="agent">' + esc(s.agent) + '</td>' +
        '<td class="sid">' + esc(shortId(s.session_id)) + '</td>' +
        '<td><span class="pill ' + esc(sig) + '">' + esc(sig) + '</span></td>' +
        '<td class="sid">' + fmtTime(s.updated_at) + '</td>';
      body.appendChild(tr);
    }
  }

  /** 截断过长的 session id，只保留前 10 位便于阅读。 */
  function shortId(id) {
    id = id || '';
    return id.length > 12 ? id.slice(0, 10) + '…' : id;
  }

  /** 转义 HTML 特殊字符，防止会话字段破坏页面结构。 */
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, c => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
    ));
  }

  /** 拉取一次最新状态并刷新页面。 */
  async function refresh() {
    try {
      const res = await fetch('/api/status', { cache: 'no-store' });
      const data = await res.json();
      applyLamp(data.lamp);
      renderSessions(data.sessions || []);
      document.getElementById('live-text').textContent = '刷新于 ' + fmtTime(Date.now());
    } catch (e) {
      document.getElementById('live-text').textContent = '连接断开 · 重试中';
    }
  }

  /** 发送控制指令（off / clear），完成后立即刷新。 */
  async function sendAction(path) {
    try {
      await fetch(path, { method: 'POST' });
    } catch (e) { /* 忽略，下一次轮询会反映真实状态 */ }
    refresh();
  }

  document.getElementById('btn-off').addEventListener('click', () => sendAction('/api/off'));
  document.getElementById('btn-clear').addEventListener('click', () => sendAction('/api/clear'));

  // 启动：开灯渲染循环 + 立即刷新 + 每 1.5 秒轮询。
  requestAnimationFrame(renderBulbs);
  refresh();
  setInterval(refresh, 1500);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    """信号灯管理页的 HTTP 处理器：提供页面、状态查询和 off / clear 控制。"""

    def _send(self, code, content_type, body):
        """
        统一发送响应。

        参数：
        code：HTTP 状态码。
        content_type：响应 Content-Type。
        body：已编码的 bytes 响应体。
        返回值：无。
        """
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code=200):
        """以 JSON 形式发送一个对象。"""
        self._send(code, "application/json; charset=utf-8",
                   json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def do_GET(self):
        """处理页面与状态查询请求。"""
        if self.path == "/" or self.path.startswith("/?"):
            self._send(200, "text/html; charset=utf-8", PAGE.encode("utf-8"))
        elif self.path.startswith("/api/status"):
            self._send_json(current_status())
        else:
            self._send_json({"error": "not found"}, code=404)

    def do_POST(self):
        """处理 off / clear 控制指令。"""
        if self.path.startswith("/api/off"):
            set_global_off(True)
            self._send_json(current_status())
        elif self.path.startswith("/api/clear"):
            set_global_off(False)
            self._send_json(current_status())
        else:
            self._send_json({"error": "not found"}, code=404)

    def log_message(self, fmt, *args):
        """精简访问日志，只在出错时打印，避免轮询刷屏。"""
        return


def main():
    """启动管理页 HTTP 服务，持续运行直到进程被外部终止。"""
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Vibe Signal Light 管理页: http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
