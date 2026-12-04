# ⚡ AgentSwitch v0.1 MVP

面向多 AI / 多 Agent 并发时代的 **Windows 10/11 语音语义切换与状态中控台（Mission Control）**。

当你在浏览器同时开着 ChatGPT / Claude / Gemini / DeepSeek / Perplexity / Kimi / 豆包 / 元宝 / Grok，桌面同时开着 Cursor / VS Code / Windows Terminal / PowerShell / Obsidian 时：
- 一句极短的中/英/德混说语音或文字指令，**<0.5s 精准切回目标历史对话标签页**（即使标签页已经关闭，也会按规范化对话 URL 自动重开）；
- 不切屏 **Peek（瞄一眼）** 所有后台 AI 是 `RUNNING` 还是 `DONE`；
- 后台 AI 从 `running` 变为 `done` 时，屏幕顶部自动弹出轻量绿色提示胶囊（Pill），点击即可直达。

---

## 核心特性与架构

核心运行 **零外部依赖**（纯 Python 标准库即可启动 SQLite WAL、RFC 6455 WebSocket + REST Bridge、多语种 `<5ms` 路由器、Win32 ctypes 窗口控制与 Tkinter 悬浮窗），按需安装全局热键与本地语音识别依赖。

```text
agent_switch/
├── src/agent_switch/
│   ├── store.py              # SQLite WAL 焦点时间线（规范化对话 URL 索引 + 状态变迁检测）
│   ├── bridge/server.py      # 纯标准库 asyncio RFC 6455 WebSocket (/ws) + JSON REST (:18765)
│   ├── router/
│   │   ├── heuristic.py      # <5ms 中/英/德混合语义 + 指数时间衰减路由器（SWITCH / PEEK）
│   │   └── llm_fallback.py   # 可选 OpenAI 兼容 / Ollama 兜底路由
│   ├── platform/windows.py   # 纯标准库 ctypes Win32 控制器（轮询前台 IDE/终端 + 焦点抢占绕过）
│   ├── asr/
│   │   ├── audio.py          # 16kHz PCM 麦克风采集 (sounddevice)
│   │   └── engines.py        # 可插拔 ASR：onnx-asr (Parakeet TDT 0.6B v3) / faster-whisper / OpenAI / 文字降级
│   ├── ui/
│   │   ├── crew_ui.py        # 双形态 Edge WebView2 宿主（底部常驻 AI 小伙伴工位条 + 完整 Studio 换装面板）
│   │   ├── web/              # 免构建 SVG 卡通角色库（6 种动物 × 👔 员工西装风 / 👕 朋友T恤风 + 微动画）
│   │   ├── overlay.py        # 零依赖 Tkinter 备选浮窗（未装 pywebview 或加 --tk 时自动降级）
│   │   └── hotkeys.py        # pynput 全局快捷键（Alt+Space 语音调度，Alt+D 开启 App 原生语音，Ctrl+Shift+Space 开关面板）
│   └── app.py                # 主应用编排
├── extension/                # 免编译 Chrome/Edge Manifest V3 扩展（alarms 保活 + DOM 状态监听 + Popup）
├── scripts/
│   ├── install_windows.ps1   # Windows 一键环境安装脚本
│   └── start_windows.bat     # 一键启动脚本
├── config.example.toml       # 完整配置示例
└── tests/                    # 单元测试与端到端集成测试
```

---

## 快速开始（Windows 10/11）

### 1. 安装依赖

在 PowerShell 中进入项目目录运行：

```powershell
# 标准模式：核心 + 全局热键(pynput) + 麦克风采集(sounddevice)
.\scripts\install_windows.ps1 -Mode standard

# 如需离线本地语音识别（任选其一）：
.\scripts\install_windows.ps1 -Mode onnx      # 默认 onnx-asr (nemo-parakeet-tdt-0.6b-v3)
.\scripts\install_windows.ps1 -Mode whisper   # faster-whisper (中/英/德混合语音表现极佳)
```

> 即使不装任何 ASR 库，也会自动优雅降级为**文字命令模式**：按 `Alt+Space` 或 `Ctrl+Shift+Space` 呼出浮窗，直接输入中/英/德短语回车即可 `<5ms` 路由切换。

### 2. 加载浏览器扩展（免编译）

1. 打开 Chrome `chrome://extensions` 或 Edge `edge://extensions`；
2. 打开右上角 **开发者模式（Developer mode）**；
3. 点击 **加载已解压的扩展程序（Load unpacked）**，选择本项目的 `extension/` 目录；
4. 扩展会自动通过 `ws://127.0.0.1:18765/ws` 连接本地 Bridge，并由 `chrome.alarms` 保活与自动重连。

### 3. 启动 AgentSwitch

双击或运行：

```bat
scripts\start_windows.bat
```

支持命令行参数：
- `--headless`：仅运行后台 Bridge + Win32 监听（不弹 UI）
- `--hidden`：启动时隐藏主浮窗，按 `Ctrl+Shift+Space` 随时呼出
- `--config path\to\config.toml`：指定配置文件

---

## 快捷键与指令示例

| 快捷键 / 操作 | 功能 |
|---|---|
| 按住 `Alt + Space` | 语音调度（松开即转写并切换/唤醒/最小化；无 ASR 时自动聚焦文字输入框） |
| 按一下 `Alt + D` | **一键开启当前前台 Agent 自带的原生语音输入**（网页 AI 自动点击页面麦克风按钮，桌面 App 通过 Windows UIA / 原生快捷键触发，说完直接回车或点发送） |
| `Ctrl + Shift + Space` | 显示 / 隐藏 Mission Control 浮窗 |
| `1` – `9`（输入框为空）或 `Alt+1..9` | 一键直达对应序号会话 |
| `🏷 昵称` 按钮 / 右键任意会话 | 可视化编辑自定义昵称，保存后自动写回 `config.toml` 并实时刷新 Whisper Hotwords |
| `Esc` | 隐藏浮窗 |

**中 / 英 / 德混说指令示例：**
- **切换 / 托盘唤醒 / 冷启动（SWITCH）**：`"切回刚才那个 Claude"` · `"重开 Kimi 报税"` · `"打开阿柴"`（即使 ChatGPT 收进系统托盘或未启动，也会通过 Windows StartApps / `[apps]` 自动唤醒或启动）· `"zurück zu Cursor"` · `"打开 Chrome"`
- **退下 / 最小化（MINIMIZE）**：`"阿劳，你可以走了"` · `"把 Chrome 最小化"` · `"Cursor 收起来"` · `"minimize Claude"` · `"Claude weg"`（不指定对象时默认最小化当前前台窗口）
- **自定义昵称（Hotword Biasing + 语音谐音容错）**：在浮窗点 `🏷 昵称`（或编辑 `config.toml` 的 `[aliases]`）即可自由命名，如 `"打开阿柴"`（ChatGPT）、`"切到阿劳"`（Claude）、`"打开 Arthur"`（Cursor）、`"看一下 AT"`（Antigravity）——自动注入 Whisper `hotwords` 偏置，且支持中文同音/英文近似发音容错。
- **浏览器按序号切标签页**：`"切到 Chrome 第3个标签页"` · `"浏览器最后一个标签页"` · `"third tab"`（需加载 Chrome/Edge 扩展）
- **瞄一眼（PEEK）**：`"看看状态"` · `"DeepSeek 跑完了吗"` · `"看一下 AT 怎么样了"` · `"status"` · `"wie weit ist Claude, fertig?"`

---

## 本地 HTTP REST & WebSocket API (`127.0.0.1:18765`)

- `GET /health`：服务健康状态、已连接浏览器扩展数量与会话统计
- `GET /sessions?limit=50&include_closed=true`：按最近活跃排序返回会话列表
- `GET /aliases` / `POST /aliases`：查看或热更新自定义昵称（同步刷新路由与 ASR Hotwords）
- `POST /route`：`{"query": "切到 Claude 重构"}` → 返回意图（`SWITCH` / `PEEK`）、置信度、候选打分与路由耗时（`<5ms`）
- `POST /switch`：`{"query": "..."}` 或 `{"session_id": 1}` → 直接聚焦标签页 / 重开已关闭对话 URL / 按序号切浏览器标签页 / 聚焦或最小化桌面窗口
- `POST /voice/trigger`：触发当前前台 Agent 自带的原生语音输入（与 `Alt+D` 等价）
- `GET /voice/inspect`：列出当前前台桌面窗口的可点击 UIA 按钮名称与评分（用于给特殊应用微调 `[voice_triggers]`）
- `POST /shutdown`：优雅退出当前实例（新实例启动时自动调用以实现单实例无缝接管）
- `WS /ws`：RFC 6455 WebSocket 通道，供 Chrome/Edge 扩展实时同步标签页与 DOM 流式状态

---

## 运行自动化测试

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```
