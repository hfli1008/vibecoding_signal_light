# Vibe Coding Signal Light

把 Codex / Claude Code 的工作状态实时映射到一盏物理信号灯（ESP32）上——抬头看一眼灯，就知道 AI 是在干活、需要你审批，还是出错卡住了。

## 工作原理

整套流程分三层，由三个脚本接力完成：

```
  hook 事件             内部信号              灯态             物理灯
 ───────────          ────────────         ────────────      ────────
 agent_hook.py   ──▶  signal_light.py  ──▶  light_daemon.py  ──▶  ESP32
  接收 / 翻译          状态机 / 聚合         串口下发
```

- **hook 事件**：Codex / Claude Code 触发的原始生命周期事件（`UserPromptSubmit`、`PreToolUse`、`PermissionRequest` 等）。
- **内部信号**：`signal_light.py` 维护的跨会话状态（`thinking`、`working`、`permission`、`blocked` 等）。
- **灯态输出**：聚合所有会话后发送给 ESP32 的最终字符串（`IDLE`、`WORKING`、`ATTENTION`、`BLOCKED`）。

几个典型链路：

| hook 事件 | 内部信号 | 灯态 | 灯光 |
| --- | --- | --- | --- |
| `PreToolUse` | `working` | `WORKING` | 绿黄红轮转 |
| `Notification` | `attention` | `ATTENTION` | 黄灯闪烁 |
| `PermissionRequest` | `permission` | `BLOCKED` | 红灯快闪 |

> 灯光的颜色与闪烁方式由 ESP32 固件决定，本项目只负责把状态翻译成字符串下发；完整物理表现见下文「灯光表现」。

## 目录结构

| 文件 / 目录 | 职责 |
| --- | --- |
| `agent_hook.py` | hook 入口。所有 hook 配置都指向它：接收事件、翻译、更新状态，并按天轮转写日志。**不依赖第三方库。** |
| `signal_light.py` | 核心状态机，同时也是命令行工具：事件→内部信号映射、按会话存状态、聚合出最终灯态。**不依赖第三方库。** |
| `light_daemon.py` | 串口守护进程：轮询状态文件，灯态变化时通过串口发给 ESP32；自动发现串口、断线自动重连。**依赖 `pyserial`。** |
| `web_admin.py` | 网页管理台：浏览器里实时查看灯态与各会话，一键 `off` / `clear`。标准库 `http.server`，**不依赖第三方库。** |
| `notifier.py` | 通知模块：没人时把告警事件推送到 `ntfy` 或企业微信；含通知决策与中文文案。**不依赖第三方库。** |
| `arduino/sketch_jun16a.ino` | 最初的 ESP32 红黄绿信号灯草图，只负责串口收灯态命令。 |
| `arduino/sketch_jun16a_hcsr501.ino` | 新版 ESP32 草图：保留灯态显示，同时接 HC-SR501 并通过串口自动上报 `presence`。 |
| `claudecode/` | Claude Code 的 hook 配置示例。 |
| `codex/` | Codex 的 hook 配置示例。 |
| `logs/` | hook 日志目录（按天轮转，已被 `.gitignore` 忽略）。 |

## 快速开始

1. 安装串口依赖（仅守护进程需要）：

   ```powershell
   pip install pyserial
   ```

2. 接入 hook：把 `claudecode/` 或 `codex/` 下的 hooks 配置合并进对应工具的 settings，让其生命周期事件回调到 `agent_hook.py`。

3. 启动串口守护进程，开始向 ESP32 同步灯态：

   ```powershell
   python D:\Workspace\vibecoding-signal-light\light_daemon.py
   ```

## 需要启动哪些

这套系统真正需要“常驻运行”的只有 `light_daemon.py`；`agent_hook.py` 不需要手工启动，它会在 Codex / Claude Code 的 hook 事件触发时被自动调用。

### 最小运行

只想让 ESP32 信号灯跟随 AI 状态变化，启动这些就够了：

1. 你的 AI 工具本体：Codex 或 Claude Code
2. `light_daemon.py`

启动命令：

```powershell
python D:\Workspace\vibecoding-signal-light\light_daemon.py
```

### 推荐运行

想同时看到网页状态面板，再额外启动：

1. `light_daemon.py`
2. `web_admin.py`

启动命令：

```powershell
python D:\Workspace\vibecoding-signal-light\light_daemon.py
python D:\Workspace\vibecoding-signal-light\web_admin.py
```

然后浏览器打开 <http://127.0.0.1:8787> 。

### 接 HC-SR501 时

接入 `arduino/sketch_jun16a_hcsr501.ino` 后，运行顺序建议如下：

1. 给 ESP32 烧录 `arduino/sketch_jun16a_hcsr501.ino`
2. 连接 ESP32 到电脑 USB 串口
3. 启动 `light_daemon.py`
4. 启动 Codex / Claude Code
5. 需要网页面板时，再启动 `web_admin.py`

此时：

- `light_daemon.py` 负责两件事：给 ESP32 下发灯态，以及接收 `PRESENCE PRESENT` / `PRESENCE ABSENT`
- `agent_hook.py` 仍然由 hook 自动触发，不需要单独开进程
- `web_admin.py` 只是查看和手动控制页面，不启动也不影响灯和通知

### 通知时

无论你选 `ntfy` 还是企业微信，都不需要额外进程，仍然只依赖 `light_daemon.py`。只要：

1. `config.json` 里把 `notify_provider` 配好，并补齐对应通道的配置
2. `light_daemon.py` 保持运行
3. `presence` 是 `absent`，并且出现 `ATTENTION` 或 `BLOCKED`

就会自动发送通知。

## 页面管理

除了命令行，也可以启动一个网页管理台，实时查看灯态、各活跃会话，并一键关灯 / 清空：

```powershell
python D:\Workspace\vibecoding-signal-light\web_admin.py
```

启动后用浏览器打开 <http://127.0.0.1:8787> 。页面特点：

- 一盏复刻 ESP32 行为的信号灯（`WORKING` 三色轮转、`ATTENTION` 黄闪、`BLOCKED` 红快闪），与桌面硬件灯同步律动；
- 活跃会话列表（agent / session / signal / 更新时间），每 1.5 秒自动刷新；
- `关灯 OFF` 与 `清空 CLEAR` 两个按钮，分别等价于命令行的 `off` 和 `clear`。

管理台只绑定本机回环（`127.0.0.1`），通过 `state.json` 与守护进程解耦——页面改状态，`light_daemon.py` 照常同步到 ESP32，两者无需互相依赖。

## 通知（没人在电脑前时）

当你不在电脑前、而 AI 进入需要你处理的状态（等待权限 / 失败 / 需要注意）时，把消息推送到手机。当前支持两种通道：

- `ntfy`：默认方式，适合你现在的自建服务 + 手机 App
- `wecom`：企业微信群机器人

**信号灯的行为完全不变**——通知只是「额外」动作，灯始终按 AI 真实状态显示，避免你回到座位时看不到积压的告警。

通知由常驻的 `light_daemon.py` 统一发出（带去重），保持守护进程运行即可。

### 配置通知通道

复制模板 `config.example.json` 为 `config.json`，然后选择一种 provider：

- `notify_provider = "ntfy"`：默认值，使用自建 ntfy 服务
- `notify_provider = "wecom"`：使用企业微信群机器人

#### ntfy 示例

```json
{
  "notify_provider": "ntfy",
  "ntfy_url": "https://ntfy.example.com",
  "ntfy_topic": "替换成随机且保密的 topic",
  "ntfy_username": "你的用户名",
  "ntfy_password": "你的密码"
}
```

`ntfy` 这边会自动带上标题、优先级和 emoji tags：

- `permission`：高优先级
- `blocked`：紧急优先级
- `attention`：默认优先级
- `done`：低优先级

正文使用多行纯文本，手机系统通知兼容性最好。

#### 企业微信示例

```json
{
  "notify_provider": "wecom",
  "wecom_webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx"
}
```

未配置当前 provider 时只在日志里 dry-run，不会真正发送。改完重启 `light_daemon.py` 生效。

### 有人 / 没人

是否发通知由 `presence` 决定。现在支持两种来源：

- 手动执行 `signal_light.py presence --state ...`
- 烧录 `arduino/sketch_jun16a_hcsr501.ino` 后，由 ESP32 通过 HC-SR501 自动串口上报

手动方式依然保留：

```powershell
python D:\Workspace\vibecoding-signal-light\signal_light.py presence --state absent
python D:\Workspace\vibecoding-signal-light\signal_light.py presence --state present
```

### 通知规则

| 情况 | 信号灯 | 通知 |
| --- | --- | --- |
| 有人 · 任意状态 | 正常显示 | 不发 |
| 没人 · `WORKING` / `IDLE` | 正常显示 | 不发 |
| 没人 · `ATTENTION`（需注意） | 正常黄闪 | 发送 |
| 没人 · `BLOCKED`（权限 / 失败 / 阻塞） | 正常红闪 | 发送 |

同一会话进入某个告警态只通知一次；状态恢复后再次进入会重新通知。通知内容带具体上下文，例如：

```text
❌ Claude Code 工具执行失败

项目：D:\proj\demo
工具：Bash
命令：npm test
Session：abc123

你当前不在电脑前，请回来处理。
```

### HC-SR501 自动上报

`arduino/sketch_jun16a_hcsr501.ino` 在原三色灯逻辑基础上，增加了 HC-SR501 人体感应输入：

- PIR 引脚：`GPIO 33`
- 红黄绿灯引脚保持不变：红 `GPIO 27`、黄 `GPIO 26`、绿 `GPIO 25`
- 串口波特率：`115200`
- 无运动超时：`20` 秒后从 `present` 切到 `absent`

ESP32 与电脑侧共用一根 USB 串口，双向文本协议如下：

| 方向 | 报文 | 说明 |
| --- | --- | --- |
| 电脑 → ESP32 | `IDLE` / `WORKING` / `ATTENTION` / `BLOCKED` / `OFF` | 控制物理灯状态 |
| ESP32 → 电脑 | `PRESENCE PRESENT` | 检测到有人，更新为 `present` |
| ESP32 → 电脑 | `PRESENCE ABSENT` | 持续无人超过超时阈值，更新为 `absent` |
| ESP32 → 电脑 | `OK <STATUS>` | ESP32 对灯态命令的确认回包；电脑侧会忽略这类 ACK |

电脑侧的 `light_daemon.py` 会自动读取 `PRESENCE PRESENT` / `PRESENCE ABSENT` 并写入 `signal_light.py` 的全局 `presence`，因此接上新版固件后，不需要再手工切换有人 / 没人状态。

## 配置（config.json）

所有运行参数集中在 `config.json`（复制 `config.example.json` 得到，已被 `.gitignore` 忽略）。文件不存在或某项缺省时回退内置默认值，改完重启对应进程生效。

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `notify_provider` | `"ntfy"` | 通知通道，可选 `ntfy` 或 `wecom` |
| `wecom_webhook` | `""` | 企业微信群机器人地址；当 `notify_provider=wecom` 时生效 |
| `ntfy_url` | `""` | ntfy 服务地址，不带 topic 路径 |
| `ntfy_topic` | `""` | ntfy topic 名称；应使用随机值并避免公开 |
| `ntfy_username` | `""` | ntfy Basic Auth 用户名 |
| `ntfy_password` | `""` | ntfy Basic Auth 密码 |
| `serial_port` | `"auto"` | ESP32 串口；`auto` 自动发现，或填具体端口如 `COM3` |
| `baud_rate` | `115200` | 串口波特率，需与固件一致 |
| `poll_interval_seconds` | `0.5` | 守护进程轮询状态、刷新灯态与通知的间隔（秒） |
| `reconnect_seconds` | `2` | 串口异常 / 未发现设备时的重试间隔（秒） |
| `web_host` | `"127.0.0.1"` | 网页管理台监听地址 |
| `web_port` | `8787` | 网页管理台端口 |
| `log_retention_days` | `7` | hook 日志按天轮转的保留天数 |

`serial_port` 为 `auto` 时按 CP210 / CH340 等芯片关键字自动发现；匹配不到已知芯片但系统里只有一个串口时，直接使用那个串口。

## 灯态含义

| 灯态 | 对应内部信号 | 含义 | 常见场景 |
| --- | --- | --- | --- |
| `OFF` | `off` | 全局关闭信号灯。 | 手动执行 `off` 命令。 |
| `IDLE` | `idle` | 当前没有需要提示的工作或告警。 | 新会话刚开始、一次普通 turn 正常结束、所有会话结束。 |
| `WORKING` | `thinking`、`working`、`tool_done` | 智能体正在处理请求、调用工具，或刚完成一次工具调用但本轮还没结束。 | 提交提示词后、工具调用前后。 |
| `ATTENTION` | `attention`、`done` | 需要用户注意，但不是阻塞错误。 | Claude `Notification`，或手动写入 `done` / `session_done`。 |
| `BLOCKED` | `permission`、`blocked` | 需要用户批准、权限被拒绝、工具失败，或任务进入阻塞状态。 | Codex / Claude 请求权限、Claude 工具失败、Claude StopFailure。 |

## 灯光表现（ESP32 端）

ESP32 固件用红（GPIO 27）、黄（GPIO 26）、绿（GPIO 25）三盏灯表示状态，上电默认绿灯常亮：

| 灯光效果 | 状态 | 含义 |
| --- | --- | --- |
| **绿灯常亮** | `IDLE` / `SUCCESS` | 空闲，或者任务已正常结束 |
| **红黄绿循环亮** | `WORKING` | Codex / Claude Code 正在工作、思考、执行工具 |
| **黄灯闪烁** | `ATTENTION` | 需要你看一眼，但不是严重阻塞 |
| **红灯闪烁** | `BLOCKED` | 需要你处理，例如等待权限、命令确认、任务卡住 |
| **红灯常亮** | `FAILED` | 失败、异常、严重错误 |
| **全灭** | `OFF` | 手动关闭状态灯 |

闪烁 / 循环节奏：`WORKING` 每 600ms 切换一盏（实际点亮顺序 绿 → 黄 → 红 循环）；`ATTENTION` 每 500ms 翻转一次；`BLOCKED` 每 300ms 翻转一次，比 `ATTENTION` 更急促。

> `SUCCESS`（绿灯常亮）和 `FAILED`（红灯常亮）由 ESP32 固件支持，但 `signal_light.py` 目前不会主动下发这两个状态，可通过串口手动发送来测试。

## 内部信号优先级

多个会话同时存在时，会先聚合所有会话的内部信号，再决定最终灯态。优先级从高到低：

| 优先级 | 内部信号 | 最终灯态 |
| --- | --- | --- |
| 1 | `blocked` | `BLOCKED` |
| 2 | `permission` | `BLOCKED` |
| 3 | `attention` | `ATTENTION` |
| 4 | `done` | `ATTENTION` |
| 5 | `thinking`、`working`、`tool_done` | `WORKING` |
| 6 | 无活动信号或只有 `idle` | `IDLE` |

只要任意会话处于 `blocked` 或 `permission`，最终灯态就是 `BLOCKED`。这能避免某个会话正在工作时覆盖掉另一个会话的权限等待或失败告警。

## Codex 事件映射

| Codex hook 事件 | 内部信号 | 最终灯态 |
| --- | --- | --- |
| `SessionStart` | `session_start` | `IDLE` |
| `UserPromptSubmit` | `thinking` | `WORKING` |
| `PreToolUse` | `working` | `WORKING` |
| `PostToolUse` | `tool_done` | `WORKING` |
| `PermissionRequest` | `permission` | `BLOCKED` |
| `Stop` | `turn_end` | 通常回到 `IDLE`；如果此前是 `permission` / `blocked` / `attention`，会保留告警灯态。 |

Codex 当前 hook 配置没有 `SessionEnd`。因此 Codex 普通结束主要依赖 `Stop` 把工作态恢复为空闲态。

## Claude Code 事件映射

| Claude hook 事件 | 内部信号 | 最终灯态 |
| --- | --- | --- |
| `SessionStart` | `session_start` | `IDLE` |
| `UserPromptSubmit` | `thinking` | `WORKING` |
| `PreToolUse` | `working` | `WORKING` |
| `PostToolUse` | `tool_done` | `WORKING` |
| `PostToolUseFailure` | `blocked` | `BLOCKED` |
| `PreCompact` | `working` | `WORKING` |
| `SubagentStart` | `working` | `WORKING` |
| `SubagentStop` | `tool_done` | `WORKING` |
| `Notification` | `attention` | `ATTENTION` |
| `PermissionRequest` | `permission` | `BLOCKED` |
| `PermissionDenied` | `blocked` | `BLOCKED` |
| `Stop` | `turn_end` | 通常回到 `IDLE`；如果此前是 `permission` / `blocked` / `attention`，会保留告警灯态。 |
| `StopFailure` | `blocked` | `BLOCKED` |
| `SessionEnd` | `session_end` | 移除该会话；没有其他活动会话时为 `IDLE`。 |

Claude 的 `Stop` 如果携带 `stop_reason=max_tokens`、`error`、`failed` 或 `failure`，会被识别为 `blocked`。

## 常用命令

查看当前聚合状态：

```powershell
python D:\Workspace\vibecoding-signal-light\signal_light.py status
```

手动清空状态：

```powershell
python D:\Workspace\vibecoding-signal-light\signal_light.py clear
```

手动写入一个阻塞信号：

```powershell
python D:\Workspace\vibecoding-signal-light\signal_light.py signal --agent codex --signal blocked --session manual
```

关闭（熄灭）信号灯，并清空所有会话：

```powershell
python D:\Workspace\vibecoding-signal-light\signal_light.py off
```

> 关闭后只要再收到任意 hook 事件就会自动恢复；也可以执行上面的 `clear` 立即回到 `IDLE`。

启动串口守护进程：

```powershell
python D:\Workspace\vibecoding-signal-light\light_daemon.py
```

## 状态文件与日志

状态默认保存在当前用户目录下：

```text
%USERPROFILE%\.vibe_signal_light\state.json
```

测试或临时运行时可以用环境变量改到其他目录：

```powershell
$env:VIBE_SIGNAL_LIGHT_STATE_DIR = "E:\tmp\vibe-signal-light-state"
```

hook 日志默认写入 logs 子目录，并按天轮转（保留最近 7 天，更早的自动删除）：

```text
D:\Workspace\vibecoding-signal-light\logs\hook.log
```

也可以通过环境变量重定向：

```powershell
$env:VIBE_SIGNAL_LIGHT_LOG_FILE = "E:\tmp\vibe-signal-light-hook.log"
```
