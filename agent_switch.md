# ⚡ `agent_switch.py` — Windows 单文件直接运行版

**不需要 zip、不需要 Base64 解压、不需要装第三方库就能直接跑起来！**

### 2 步运行
1. 点击下面代码块右上角的 **Copy**，在电脑上新建一个 `agent_switch.py` 粘贴保存；
2. 双击或在终端运行：
   ```powershell
   python agent_switch.py
   ```
   * 启动后会立刻弹出 **Mission Control 悬浮窗**，并在同目录下**自动生成 `extension/` 文件夹**（在 Chrome/Edge 扩展页点击“加载已解压的扩展程序”选中它即可追踪所有 AI 对话标签页）；
   * 想开启全局快捷键（`Alt+Space` 语音切换 / `Ctrl+Shift+Space` 呼出浮窗）和本地离线语音识别（Parakeet TDT 0.6B v3），只需再跑一行：
     ```powershell
     pip install pynput sounddevice numpy onnx-asr[cpu,hub]
     ```

---

```python
#!/usr/bin/env python3
"""AgentSwitch — Single-File Windows v0.1 Edition.

Run directly on Windows 10/11:
    python agent_switch.py

What it does out of the box (zero pip installs required for core):
  1. Auto-creates ./extension/ (Chrome/Edge MV3 bridge) on first run.
  2. Tracks Web AI tabs (ChatGPT/Claude/Gemini/DeepSeek/Perplexity/Kimi/Doubao/Yuanbao)
     and Windows desktop workspaces (Cursor/VS Code/Windows Terminal/PowerShell/Obsidian).
  3. Sub-5ms local ZH/EN/DE semantic + recency router (SWITCH & PEEK modes).
  4. Frameless always-on-top Tkinter Mission Control HUD (press 1-9 or type to jump).

Optional voice & global hotkeys on Windows:
    pip install pynput sounddevice numpy onnx-asr[cpu,hub]
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import hashlib
import io
import json
import math
from pathlib import Path
import queue
import re
import sqlite3
import struct
import sys
import tempfile
import threading
import time
from urllib.parse import urlparse
import wave
import webbrowser

HOST = "127.0.0.1"
PORT = 18765
WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

TRACKED_PROCS = {
    "cursor": "cursor",
    "code": "vscode",
    "windsurf": "windsurf",
    "windowsterminal": "terminal",
    "wt": "terminal",
    "powershell": "terminal",
    "pwsh": "terminal",
    "cmd": "terminal",
    "obsidian": "obsidian",
    "claude": "claude",
    "chatgpt": "chatgpt",
}

PROVIDER_ALIASES = {
    "chatgpt": ("chatgpt", "chat gpt", "gpt", "openai"),
    "claude": ("claude", "anthropic", "克劳德"),
    "gemini": ("gemini", "aistudio", "ai studio", "双子座"),
    "deepseek": ("deepseek", "深度求索"),
    "perplexity": ("perplexity", "pplx"),
    "grok": ("grok",),
    "kimi": ("kimi",),
    "doubao": ("doubao", "豆包"),
    "yuanbao": ("yuanbao", "元宝"),
    "cursor": ("cursor",),
    "vscode": ("vscode", "vs code", "编辑器"),
    "terminal": ("terminal", "powershell", "cmd", "终端", "命令行"),
    "obsidian": ("obsidian", "笔记"),
}

PEEK_WORDS = ("跑完没", "跑完了", "完没完", "完成没", "完成了吗", "进度", "状态", "哪个任务", "status", "progress", "fertig")
SWITCH_WORDS = ("切回", "切到", "切换", "打开", "跳到", "去", "回到", "switch", "open", "go to", "back to", "zurück")
RECENT_WORDS = ("刚才", "刚刚", "上一个", "最近", "just now", "last", "recent", "gerade")


# ---------- 1. Auto-extract Chrome/Edge MV3 Extension ----------

EXT_MANIFEST = {
    "manifest_version": 3,
    "name": "AgentSwitch Bridge",
    "version": "0.1.0",
    "permissions": ["tabs", "alarms"],
    "host_permissions": [
        "http://127.0.0.1:18765/*",
        "https://chatgpt.com/*", "https://chat.openai.com/*", "https://claude.ai/*",
        "https://gemini.google.com/*", "https://aistudio.google.com/*",
        "https://www.perplexity.ai/*", "https://chat.deepseek.com/*",
        "https://grok.com/*", "https://kimi.moonshot.cn/*", "https://www.kimi.com/*",
        "https://www.doubao.com/*", "https://yuanbao.tencent.com/*",
    ],
    "background": {"service_worker": "background.js"},
    "content_scripts": [{
        "matches": [
            "https://chatgpt.com/*", "https://chat.openai.com/*", "https://claude.ai/*",
            "https://gemini.google.com/*", "https://aistudio.google.com/*",
            "https://www.perplexity.ai/*", "https://chat.deepseek.com/*",
            "https://grok.com/*", "https://kimi.moonshot.cn/*", "https://www.kimi.com/*",
            "https://www.doubao.com/*", "https://yuanbao.tencent.com/*",
        ],
        "js": ["content.js"],
        "run_at": "document_idle",
    }],
}

EXT_BG_JS = r"""const WS_URL = "ws://127.0.0.1:18765/ws";
const DOMAINS = [
  ["chatgpt.com","chatgpt"],["chat.openai.com","chatgpt"],["claude.ai","claude"],
  ["gemini.google.com","gemini"],["aistudio.google.com","gemini"],["perplexity.ai","perplexity"],
  ["chat.deepseek.com","deepseek"],["grok.com","grok"],["kimi.moonshot.cn","kimi"],
  ["kimi.com","kimi"],["doubao.com","doubao"],["yuanbao.tencent.com","yuanbao"]
];
let ws = null;
const browserName = () => (navigator.userAgent||"").toLowerCase().includes("edg/") ? "msedge" : "chrome";
const providerOf = (u) => { try { const h = new URL(u).hostname.toLowerCase(); for (const [d,p] of DOMAINS) if (h===d||h.endsWith("."+d)) return p; } catch {} return null; };
const send = (o) => ws && ws.readyState === 1 && ws.send(JSON.stringify(o));

function connect() {
  if (ws && ws.readyState <= 1) return;
  try { ws = new WebSocket(WS_URL); } catch { return; }
  ws.onopen = () => { send({type:"hello", browser: browserName()}); pushSnapshot(); };
  ws.onmessage = async (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "request_snapshot") await pushSnapshot();
    if (m.type === "focus_tab") await focusTab(m);
  };
  ws.onclose = () => { ws = null; setTimeout(connect, 3000); };
}

async function pushSnapshot() {
  const tabs = (await chrome.tabs.query({})).map(t => ({
    provider: providerOf(t.url), tab_id: t.id, window_id: t.windowId,
    url: t.url, title: t.title || "", is_active: Boolean(t.active)
  })).filter(t => t.provider);
  send({type: "tabs_snapshot", tabs});
}

async function focusTab({tab_id, url}) {
  if (typeof tab_id === "number") {
    try {
      const t = await chrome.tabs.get(tab_id);
      await chrome.windows.update(t.windowId, {focused: true});
      await chrome.tabs.update(t.id, {active: true});
      return;
    } catch {}
  }
  if (url) {
    const norm = url.replace(/\/+$/, "");
    const found = (await chrome.tabs.query({})).find(t => (t.url||"").replace(/\/+$/, "") === norm);
    if (found) {
      await chrome.windows.update(found.windowId, {focused: true});
      await chrome.tabs.update(found.id, {active: true});
    } else {
      const c = await chrome.tabs.create({url, active: true});
      if (c.windowId) await chrome.windows.update(c.windowId, {focused: true});
    }
  }
}

chrome.tabs.onActivated.addListener(async ({tabId}) => {
  connect();
  try { const t = await chrome.tabs.get(tabId); const p = providerOf(t.url); if (p) send({type:"tab_update",provider:p,tab_id:t.id,window_id:t.windowId,url:t.url,title:t.title||p,is_active:true}); } catch {}
});
chrome.tabs.onUpdated.addListener((id, ch, t) => {
  if (!ch.title && !ch.url && ch.status !== "complete") return;
  const p = providerOf(t.url); if (p) { connect(); send({type:"tab_update",provider:p,tab_id:t.id,window_id:t.windowId,url:t.url,title:t.title||p,is_active:Boolean(t.active)}); }
});
chrome.tabs.onRemoved.addListener(id => send({type:"tab_closed", tab_id: id}));
chrome.runtime.onMessage.addListener((m, sender) => {
  if (m?.type !== "dom_update" || !sender.tab) return;
  const t = sender.tab, p = providerOf(t.url); if (!p) return;
  connect(); send({...m, provider:p, tab_id:t.id, window_id:t.windowId, url:t.url, title:t.title||p, is_active:Boolean(t.active)});
});
chrome.alarms.create("keepalive", {periodInMinutes: 0.4});
chrome.alarms.onAlarm.addListener(a => { if (a.name === "keepalive") connect(); });
connect();
"""

EXT_CONTENT_JS = r"""(() => {
  let wasRunning = false, lastSig = "";
  const pick = (sels) => { for (const s of sels) { const ns = document.querySelectorAll(s); for (let i=ns.length-1;i>=0;i--) { const t=(ns[i].innerText||"").replace(/\s+/g," ").trim(); if (t) return t.slice(0,220); } } return ""; };
  const isRunning = () => ['button[data-testid="stop-button"]','button[aria-label*="Stop" i]','button[aria-label*="停止" i]','[data-is-streaming="true"]'].some(s => { const e=document.querySelector(s); return e && e.offsetParent !== null; });
  const push = () => {
    const prompt = pick(['[data-message-author-role="user"]','[data-testid="user-message"]','.font-user-message','user-query']);
    const reply = pick(['[data-message-author-role="assistant"]','[data-testid="assistant-message"]','.font-claude-message','model-response','.ds-markdown']);
    const run = isRunning();
    let status = "idle";
    if (run) { status = "running"; wasRunning = true; } else if (wasRunning) { status = "done"; wasRunning = false; }
    const sig = `${location.href}|${document.title}|${status}|${prompt.slice(0,60)}|${reply.slice(0,40)}`;
    if (sig === lastSig) return;
    lastSig = sig;
    try { chrome.runtime.sendMessage({type:"dom_update", title:document.title, last_prompt:prompt, last_response_preview:reply, status}); } catch {}
  };
  new MutationObserver(() => setTimeout(push, 500)).observe(document.documentElement, {childList:true, subtree:true});
  setInterval(push, 3000); setTimeout(push, 1200);
})();
"""


def ensure_extension_dir(base_dir: Path) -> Path:
    ext = base_dir / "extension"
    ext.mkdir(parents=True, exist_ok=True)
    if not (ext / "manifest.json").exists():
        (ext / "manifest.json").write_text(json.dumps(EXT_MANIFEST, indent=2), encoding="utf-8")
        (ext / "background.js").write_text(EXT_BG_JS, encoding="utf-8")
        (ext / "content.js").write_text(EXT_CONTENT_JS, encoding="utf-8")
    return ext


# ---------- 2. SQLite Focus Timeline ----------

@dataclass
class Session:
    session_id: str
    kind: str       # "web_ai" | "desktop_app"
    provider: str
    title: str
    url: str = ""
    tab_id: int | None = None
    hwnd: int | None = None
    process_name: str = ""
    last_prompt: str = ""
    last_reply: str = ""
    status: str = "idle"  # running | done | idle | closed
    is_active: bool = False
    last_active_at: float = field(default_factory=time.time)


class TimelineDB:
    def __init__(self, path: Path) -> None:
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY, kind TEXT, provider TEXT, title TEXT,
                    url TEXT, tab_id INTEGER, hwnd INTEGER, process_name TEXT,
                    last_prompt TEXT, last_reply TEXT, status TEXT, is_active INTEGER,
                    last_active_at REAL)"""
            )
            self._conn.commit()

    @staticmethod
    def web_id(url: str, tab_id: int | None) -> str:
        p = urlparse(url)
        path = p.path.rstrip("/")
        if path and path not in ("", "/", "/new", "/app", "/chat"):
            return "web:" + hashlib.sha1(f"{p.netloc.lower()}{path}".encode()).hexdigest()[:16]
        return f"webtab:{tab_id}" if tab_id is not None else "web:" + hashlib.sha1(url.encode()).hexdigest()[:16]

    def upsert_web(self, d: dict, browser: str = "chrome") -> tuple[Session, str | None]:
        ts = time.time()
        url, tab_id = str(d.get("url", "")), d.get("tab_id")
        sid = self.web_id(url, tab_id)
        with self._lock:
            if tab_id is not None and not sid.startswith("webtab:"):
                self._conn.execute("DELETE FROM sessions WHERE session_id=?", (f"webtab:{tab_id}",))
            row = self._conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
            prev_status = row["status"] if row else None
            is_active = bool(d.get("is_active", False))
            if is_active:
                self._conn.execute("UPDATE sessions SET is_active=0")
            status = d.get("status") or (prev_status if prev_status and prev_status != "closed" else "idle")
            prompt = (d.get("last_prompt") or "").strip() or (row["last_prompt"] if row else "")
            reply = (d.get("last_response_preview") or "").strip() or (row["last_reply"] if row else "")
            title = (d.get("title") or "").strip() or (row["title"] if row else d.get("provider", "AI"))
            bump = is_active or (status in ("running", "done")) or (row is None) or (prompt != (row["last_prompt"] if row else ""))
            last_ts = ts if bump else row["last_active_at"]
            self._conn.execute(
                """INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, "web_ai", d["provider"].lower(), title, url, tab_id, None, browser,
                 prompt, reply, status, int(is_active), last_ts),
            )
            self._conn.commit()
            return self.get(sid), prev_status  # type: ignore[return-value]

    def upsert_desktop(self, provider: str, title: str, proc: str, hwnd: int) -> Session:
        sid = f"desk:{proc}:{hwnd}"
        ts = time.time()
        with self._lock:
            self._conn.execute("UPDATE sessions SET is_active=0")
            self._conn.execute(
                """INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sid, "desktop_app", provider, title, "", None, hwnd, proc, "", "", "idle", 1, ts),
            )
            self._conn.commit()
            return self.get(sid)  # type: ignore[return-value]

    def mark_tab_closed(self, tab_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE sessions SET status='closed', is_active=0, tab_id=NULL WHERE tab_id=?", (tab_id,))
            self._conn.commit()

    def get(self, sid: str) -> Session | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
            return Session(r["session_id"], r["kind"], r["provider"], r["title"], r["url"], r["tab_id"],
                           r["hwnd"], r["process_name"], r["last_prompt"], r["last_reply"],
                           r["status"], bool(r["is_active"]), r["last_active_at"]) if r else None

    def recent(self, limit: int = 20) -> list[Session]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM sessions ORDER BY last_active_at DESC LIMIT ?", (limit,)).fetchall()
            return [Session(r["session_id"], r["kind"], r["provider"], r["title"], r["url"], r["tab_id"],
                            r["hwnd"], r["process_name"], r["last_prompt"], r["last_reply"],
                            r["status"], bool(r["is_active"]), r["last_active_at"]) for r in rows]


# ---------- 3. Sub-5ms Multilingual Router ----------

def _tokens(text: str) -> set[str]:
    t = text.lower()
    out = set(re.findall(r"[a-z0-9äöüß_+-]{2,}", t))
    for chunk in re.findall(r"[\u4e00-\u9fff]+", t):
        out.update(chunk[i:i+2] for i in range(max(1, len(chunk) - 1)))
    return out - {"那个", "刚才", "刚刚", "任务", "对话", "切回", "打开", "一下", "完成", "跑完"}


def route_query(query: str, sessions: list[Session]) -> tuple[str, Session | None, list[Session]]:
    q = query.lower().strip()
    if not sessions:
        return ("no_match", None, [])
    peek = any(w in q for w in PEEK_WORDS)
    switch = any(w in q for w in SWITCH_WORDS)
    recent = any(w in q for w in RECENT_WORDS)
    provs = [p for p, al in PROVIDER_ALIASES.items() if any(a in q for a in al)]
    q_toks = _tokens(q)
    now = time.time()
    scored = []
    for s in sessions:
        sc = 0.0
        if provs:
            sc += 0.55 if s.provider in provs else -0.25
        ov = q_toks & _tokens(f"{s.title} {s.last_prompt} {s.last_reply}")
        if q_toks and ov:
            sc += min(0.45, 0.18 + 0.32 * len(ov) / len(q_toks))
        age = max(0.0, now - s.last_active_at)
        sc += (0.30 if recent else 0.15) * math.exp(-age / (600.0 if recent else 1800.0))
        if ("跑完" in q or "完成" in q or "done" in q) and s.status == "done":
            sc += 0.25
        if s.status == "closed":
            sc -= 0.06
        scored.append((sc, s))
    scored.sort(key=lambda x: (x[0], x[1].last_active_at), reverse=True)
    ranked = [s for _, s in scored[:9]]
    best_sc, best = scored[0]
    if peek and not switch:
        return ("peek", best, ranked)
    if best_sc >= 0.42:
        return ("switch", best, ranked)
    return ("peek", best, ranked)


# ---------- 4. Windows Win32 Focus Controller (zero deps) ----------

class Win32Controller:
    def __init__(self) -> None:
        self.ok = sys.platform == "win32"
        if self.ok:
            self.u32 = ctypes.windll.user32
            self.k32 = ctypes.windll.kernel32
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass

    def _title(self, hwnd: int) -> str:
        n = self.u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        b = ctypes.create_unicode_buffer(n + 1)
        self.u32.GetWindowTextW(hwnd, b, n + 1)
        return b.value.strip()

    def _proc(self, hwnd: int) -> str:
        pid = wintypes.DWORD(0)
        self.u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = self.k32.OpenProcess(0x1000, False, pid.value)
        if not h:
            return ""
        try:
            b = ctypes.create_unicode_buffer(512)
            sz = wintypes.DWORD(len(b))
            if self.k32.QueryFullProcessImageNameW(h, 0, b, ctypes.byref(sz)):
                return Path(b.value).stem.lower()
            return ""
        finally:
            self.k32.CloseHandle(h)

    def foreground(self) -> tuple[int, str, str] | None:
        if not self.ok:
            return None
        hwnd = self.u32.GetForegroundWindow()
        if not hwnd:
            return None
        return (int(hwnd), self._proc(hwnd), self._title(hwnd))

    def focus(self, hwnd: int) -> bool:
        if not self.ok or not hwnd or not self.u32.IsWindow(hwnd):
            return False
        if self.u32.IsIconic(hwnd):
            self.u32.ShowWindow(hwnd, 9)
        fg = self.u32.GetForegroundWindow()
        ct, ft, tt = self.k32.GetCurrentThreadId(), self.u32.GetWindowThreadProcessId(fg, None), self.u32.GetWindowThreadProcessId(hwnd, None)
        if ft and ft != ct:
            self.u32.AttachThreadInput(ct, ft, True)
        if tt and tt != ct:
            self.u32.AttachThreadInput(ct, tt, True)
        try:
            self.u32.BringWindowToTop(hwnd)
            return bool(self.u32.SetForegroundWindow(hwnd))
        finally:
            if tt and tt != ct:
                self.u32.AttachThreadInput(ct, tt, False)
            if ft and ft != ct:
                self.u32.AttachThreadInput(ct, ft, False)

    def focus_browser(self, hint: str = "") -> None:
        if not self.ok:
            return
        targets = []
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(h, _):
            if self.u32.IsWindowVisible(h) and self._title(h):
                p = self._proc(h)
                if p in ("chrome", "msedge", "brave", "arc", "firefox"):
                    targets.append((0 if p == hint else 1, int(h)))
            return True
        self.u32.EnumWindows(CB(_cb), 0)
        if targets:
            targets.sort()
            self.focus(targets[0][1])


# ---------- 5. Pure-Stdlib WebSocket Bridge + App ----------

class AgentSwitchApp:
    def __init__(self, base_dir: Path) -> None:
        self.ext_dir = ensure_extension_dir(base_dir)
        self.db = TimelineDB(base_dir / "timeline.db")
        self.win = Win32Controller()
        self.clients: set[asyncio.StreamWriter] = set()
        self.ui_q: queue.Queue[tuple[str, object]] = queue.Queue()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._asr = None
        self._rec_frames: list[bytes] = []
        self._rec_stream = None

    async def ws_send(self, writer: asyncio.StreamWriter, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(n)
        elif n < 65536:
            hdr.extend([126] + list(struct.pack("!H", n)))
        else:
            hdr.extend([127] + list(struct.pack("!Q", n)))
        writer.write(bytes(hdr) + data)
        await writer.drain()

    async def broadcast(self, obj: dict) -> int:
        sent = 0
        for w in list(self.clients):
            try:
                await self.ws_send(w, obj)
                sent += 1
            except Exception:
                self.clients.discard(w)
        return sent

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = (await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5.0)).decode("utf-8", "replace")
        except Exception:
            writer.close(); return
        lines = head.split("\r\n")
        headers = {k.strip().lower(): v.strip() for l in lines[1:] if ":" in l for k, v in [l.split(":", 1)]}
        if "sec-websocket-key" not in headers:
            body = json.dumps({"ok": True, "sessions": [s.__dict__ for s in self.db.recent(15)]}, ensure_ascii=False).encode()
            writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nAccess-Control-Allow-Origin: *\r\n\r\n".encode() + body)
            await writer.drain(); writer.close(); return

        acc = base64.b64encode(hashlib.sha1((headers["sec-websocket-key"] + WS_MAGIC).encode()).digest()).decode()
        writer.write(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode())
        await writer.drain()
        self.clients.add(writer)
        browser = "chrome"
        await self.ws_send(writer, {"type": "request_snapshot"})
        try:
            while True:
                b1, b2 = await reader.readexactly(2)
                op, masked, ln = b1 & 0x0F, bool(b2 & 0x80), b2 & 0x7F
                if ln == 126: ln = struct.unpack("!H", await reader.readexactly(2))[0]
                elif ln == 127: ln = struct.unpack("!Q", await reader.readexactly(8))[0]
                mask = await reader.readexactly(4) if masked else b""
                payload = await reader.readexactly(ln) if ln else b""
                if masked: payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
                if op == 8: break
                if op != 1: continue
                msg = json.loads(payload.decode("utf-8", "replace"))
                t = msg.get("type")
                if t == "hello":
                    browser = msg.get("browser", "chrome")
                elif t == "tabs_snapshot":
                    for item in msg.get("tabs", []):
                        self.db.upsert_web(item, browser)
                elif t in ("tab_update", "dom_update"):
                    rec, prev = self.db.upsert_web(msg, browser)
                    if prev == "running" and rec.status == "done" and not rec.is_active:
                        self.ui_q.put(("pill", (f"✓ {rec.provider.upper()} finished: {rec.title[:36]}", "#22c55e", 3.0)))
                elif t == "tab_closed" and isinstance(msg.get("tab_id"), int):
                    self.db.mark_tab_closed(msg["tab_id"])
        except Exception:
            pass
        finally:
            self.clients.discard(writer)
            writer.close()

    async def switch_to(self, sid: str) -> None:
        s = self.db.get(sid)
        if not s:
            return
        if s.kind == "desktop_app" and s.hwnd:
            await asyncio.to_thread(self.win.focus, s.hwnd)
        else:
            n = await self.broadcast({"type": "focus_tab", "tab_id": s.tab_id, "url": s.url})
            await asyncio.to_thread(self.win.focus_browser, s.process_name)
            if n == 0 and s.url:
                webbrowser.open(s.url, new=2)
        self.ui_q.put(("pill", (f"→ {s.provider.upper()}: {s.title[:40]}", "#22c55e", 1.8)))

    async def handle_query(self, query: str) -> None:
        action, target, ranked = route_query(query, self.db.recent(25))
        if action == "switch" and target:
            await self.switch_to(target.session_id)
        else:
            self.ui_q.put(("hud", (ranked, f"Query: {query} · Enter/1-9 to jump")))

    async def desktop_loop(self) -> None:
        last = None
        while True:
            fg = await asyncio.to_thread(self.win.foreground)
            if fg and fg[1] in TRACKED_PROCS and fg != last:
                last = fg
                self.db.upsert_desktop(TRACKED_PROCS[fg[1]], fg[2], fg[1], fg[0])
            await asyncio.sleep(1.5)

    def _start_hotkeys(self) -> None:
        try:
            from pynput import keyboard
        except ImportError:
            return
        pressed: set[str] = set()
        recording = False
        hud_latched = False

        def norm(k) -> str:
            if k in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr): return "alt"
            if k in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r): return "ctrl"
            if k in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r): return "shift"
            return "space" if k == keyboard.Key.space else str(getattr(k, "name", getattr(k, "char", k))).lower()

        def on_press(k):
            nonlocal recording, hud_latched
            pressed.add(norm(k))
            if {"ctrl", "shift", "space"}.issubset(pressed) and not hud_latched:
                hud_latched = True
                self.ui_q.put(("toggle_hud", None))
            elif {"alt", "space"}.issubset(pressed) and not recording:
                recording = self._mic_start()
                if recording:
                    self.ui_q.put(("pill", ("🎙 Listening... (release Alt+Space)", "#38bdf8", None)))
                else:
                    self.ui_q.put(("hud", (self.db.recent(9), "Voice libs not installed — type command & Enter")))

        def on_release(k):
            nonlocal recording, hud_latched
            pressed.discard(norm(k))
            if not {"ctrl", "shift", "space"}.issubset(pressed):
                hud_latched = False
            if recording and not {"alt", "space"}.issubset(pressed):
                recording = False
                wav = self._mic_stop()
                if wav and self.loop:
                    self.ui_q.put(("pill", ("⚡ Routing...", "#a855f7", None)))
                    asyncio.run_coroutine_threadsafe(self._run_asr(wav), self.loop)
                else:
                    self.ui_q.put(("hide_pill", None))

        listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        listener.daemon = True
        listener.start()

    def _mic_start(self) -> bool:
        try:
            import sounddevice as sd
        except ImportError:
            return False
        self._rec_frames = []
        self._rec_stream = sd.RawInputStream(samplerate=16000, channels=1, dtype="int16",
                                             callback=lambda d, *_: self._rec_frames.append(bytes(d)))
        self._rec_stream.start()
        return True

    def _mic_stop(self) -> Path | None:
        if self._rec_stream:
            self._rec_stream.stop(); self._rec_stream.close(); self._rec_stream = None
        pcm = b"".join(self._rec_frames); self._rec_frames = []
        if len(pcm) < 4800:
            return None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(pcm)
        f = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        f.write(buf.getvalue()); f.close()
        return Path(f.name)

    async def _run_asr(self, wav: Path) -> None:
        try:
            def _transcribe() -> str:
                if self._asr is None:
                    try:
                        import onnx_asr
                        self._asr = ("onnx", onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3"))
                    except ImportError:
                        from faster_whisper import WhisperModel
                        self._asr = ("fw", WhisperModel("small", device="auto", compute_type="int8"))
                kind, model = self._asr
                if kind == "onnx":
                    out = model.recognize(str(wav))
                    return out if isinstance(out, str) else " ".join(out)
                segs, _ = model.transcribe(str(wav), beam_size=1, vad_filter=True)
                return "".join(s.text for s in segs).strip()
            text = await asyncio.to_thread(_transcribe)
            if text:
                await self.handle_query(text)
            else:
                self.ui_q.put(("hide_pill", None))
        except Exception as exc:
            self.ui_q.put(("pill", (f"ASR Error: {exc}", "#ef4444", 3.0)))
        finally:
            wav.unlink(missing_ok=True)

    def run(self) -> None:
        import tkinter as tk
        stop_evt = threading.Event()

        def bg():
            loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop); self.loop = loop
            async def main_async():
                srv = await asyncio.start_server(self.handle_client, HOST, PORT)
                task = asyncio.create_task(self.desktop_loop())
                self._start_hotkeys()
                self.ui_q.put(("hud", (self.db.recent(9), f"Ready! Load Chrome/Edge extension from: {self.ext_dir}")))
                while not stop_evt.is_set():
                    await asyncio.sleep(0.2)
                task.cancel(); srv.close(); await srv.wait_closed()
            loop.run_until_complete(main_async())

        threading.Thread(target=bg, daemon=True).start()

        root = tk.Tk(); root.withdraw()
        pill = tk.Toplevel(root); pill.overrideredirect(True); pill.attributes("-topmost", True); pill.configure(bg="#0f172a"); pill.withdraw()
        pill_lbl = tk.Label(pill, fg="#38bdf8", bg="#0f172a", font=("Segoe UI", 10, "bold"), padx=16, pady=8); pill_lbl.pack()

        hud = tk.Toplevel(root); hud.overrideredirect(True); hud.attributes("-topmost", True); hud.configure(bg="#0b1120", highlightbackground="#334155", highlightthickness=1); hud.withdraw()
        box = tk.Frame(hud, bg="#0b1120", padx=16, pady=14); box.pack(fill="both", expand=True)
        tk.Label(box, text="⚡ AgentSwitch · Mission Control  (Esc to hide)", fg="#38bdf8", bg="#0b1120", font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x", pady=(0, 8))
        entry = tk.Entry(box, bg="#1e293b", fg="#f8fafc", insertbackground="#38bdf8", relief="flat", font=("Segoe UI", 11)); entry.pack(fill="x", ipady=8, pady=(0, 6))
        sub_lbl = tk.Label(box, text="", fg="#94a3b8", bg="#0b1120", font=("Segoe UI", 9), anchor="w"); sub_lbl.pack(fill="x", pady=(0, 8))
        list_f = tk.Frame(box, bg="#0b1120"); list_f.pack(fill="both", expand=True)
        visible: list[Session] = []

        def render_hud(sessions: list[Session], subtitle: str):
            visible[:] = sessions[:9]
            sub_lbl.configure(text=subtitle)
            for c in list_f.winfo_children(): c.destroy()
            if not visible:
                tk.Label(list_f, text="No AI sessions yet. Load ./extension in Chrome/Edge or focus VS Code/Terminal.", fg="#64748b", bg="#0b1120", pady=14).pack(fill="x")
            for i, s in enumerate(visible, 1):
                color = {"running": "#f59e0b", "done": "#22c55e", "closed": "#64748b"}.get(s.status, "#94a3b8")
                row = tk.Frame(list_f, bg="#111827", padx=10, pady=7, cursor="hand2"); row.pack(fill="x", pady=2)
                tk.Label(row, text=f"[{i}] {s.provider.upper()} · {s.title[:48]}", fg="#f8fafc", bg="#111827", font=("Segoe UI", 10, "bold"), anchor="w").pack(side="left", fill="x", expand=True)
                tk.Label(row, text=s.status.upper(), fg=color, bg="#111827", font=("Segoe UI", 8, "bold")).pack(side="right")
                fn = lambda _e, sid=s.session_id: (hud.withdraw(), self.loop and asyncio.run_coroutine_threadsafe(self.switch_to(sid), self.loop))
                row.bind("<Button-1>", fn)
                for ch in row.winfo_children(): ch.bind("<Button-1>", fn)
            entry.delete(0, "end")
            w, h = 660, min(520, 145 + max(1, len(visible)) * 42)
            hud.geometry(f"{w}x{h}+{(hud.winfo_screenwidth()-w)//2}+{max(60, hud.winfo_screenheight()//5)}")
            hud.deiconify(); hud.lift(); hud.focus_force(); entry.focus_set()

        entry.bind("<Return>", lambda _e: (q := entry.get().strip(), hud.withdraw(), self.loop and (asyncio.run_coroutine_threadsafe(self.handle_query(q), self.loop) if q else (visible and asyncio.run_coroutine_threadsafe(self.switch_to(visible[0].session_id), self.loop)))))
        hud.bind("<Escape>", lambda _e: hud.withdraw())
        hud.bind("<Key>", lambda e: (not entry.get().strip() and e.char.isdigit() and 0 < int(e.char) <= len(visible)) and (hud.withdraw(), self.loop and asyncio.run_coroutine_threadsafe(self.switch_to(visible[int(e.char)-1].session_id), self.loop)))

        def poll():
            try:
                while True:
                    cmd, p = self.ui_q.get_nowait()
                    if cmd == "pill":
                        txt, col, sec = p  # type: ignore[misc]
                        pill_lbl.configure(text=txt, fg=col); pill.update_idletasks()
                        pill.geometry(f"+{max(20,(pill.winfo_screenwidth()-pill.winfo_reqwidth())//2)}+28"); pill.deiconify(); pill.lift()
                        if sec: root.after(int(sec * 1000), pill.withdraw)
                    elif cmd == "hide_pill": pill.withdraw()
                    elif cmd == "hud": render_hud(*p)  # type: ignore[misc]
                    elif cmd == "toggle_hud": hud.withdraw() if hud.state() == "normal" else render_hud(self.db.recent(9), "Mission Control · Press 1-9 or type command")
            except queue.Empty:
                pass
            root.after(40, poll)

        root.after(40, poll)
        try: root.mainloop()
        finally: stop_evt.set()


if __name__ == "__main__":
    AgentSwitchApp(Path(__file__).resolve().parent).run()
```
