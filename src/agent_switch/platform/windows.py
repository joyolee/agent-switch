from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Set, Tuple

from ..models import STATUS_IDLE, Session
from ..store import SessionStore

logger = logging.getLogger(__name__)

# Desktop IDE / terminal executables tracked as desktop sessions
DESKTOP_PROCESS_MAP: Dict[str, str] = {
    "cursor.exe": "cursor",
    "code.exe": "vscode",
    "code - insiders.exe": "vscode",
    "windsurf.exe": "windsurf",
    "windowsterminal.exe": "terminal",
    "wt.exe": "terminal",
    "powershell.exe": "powershell",
    "pwsh.exe": "powershell",
    "cmd.exe": "terminal",
    "wezterm-gui.exe": "terminal",
    "warp.exe": "terminal",
    "alacritty.exe": "terminal",
    "mintty.exe": "terminal",
    "obsidian.exe": "obsidian",
    "claude.exe": "claude",
    "chatgpt.exe": "chatgpt",
    "pycharm64.exe": "pycharm",
    "idea64.exe": "intellij",
    "antigravity.exe": "antigravity",
    "chrome.exe": "chrome",
    "msedge.exe": "edge",
    "brave.exe": "brave",
    "firefox.exe": "firefox",
    "arc.exe": "arc",
}

BROWSER_PROCESSES: Set[str] = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "firefox.exe",
    "arc.exe",
    "vivaldi.exe",
    "opera.exe",
}

IGNORED_WINDOW_TITLES: Set[str] = {
    "popuphost",
    "desktopwindowxamlsource",
    "default ime",
    "msctfime ui",
    "program manager",
}

SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

# Preferred Windows Start Menu / Store app display names for auto-launch & tray-wake
PROVIDER_START_APP_NAMES: Dict[str, Tuple[str, ...]] = {
    "chatgpt": ("chatgpt", "chatgpt classic"),
    "claude": ("claude",),
    "cursor": ("cursor",),
    "vscode": ("visual studio code",),
    "antigravity": ("antigravity",),
    "chrome": ("google chrome",),
    "edge": ("microsoft edge",),
    "brave": ("brave",),
    "firefox": ("firefox", "mozilla firefox"),
    "terminal": ("terminal", "windows terminal"),
    "powershell": ("powershell 7", "windows powershell"),
    "obsidian": ("obsidian",),
    "windsurf": ("windsurf",),
}

# Default web URLs when user asks to open a web-first AI provider with no open/closed tab yet
PROVIDER_HOME_URLS: Dict[str, str] = {
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "deepseek": "https://chat.deepseek.com",
    "perplexity": "https://www.perplexity.ai",
    "kimi": "https://www.kimi.com",
    "doubao": "https://www.doubao.com",
    "yuanbao": "https://yuanbao.tencent.com",
    "grok": "https://grok.com",
}
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ASFW_ANY = 0xFFFFFFFF
VK_MENU = 0x12  # ALT key
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002


@dataclass
class WindowInfo:
    hwnd: int
    pid: int
    process_name: str
    title: str
    provider: str
    is_foreground: bool = False


def classify_desktop_process(process_name: str) -> Optional[str]:
    """Return canonical provider name for a tracked desktop IDE/terminal process."""
    if not process_name:
        return None
    base = os.path.basename(process_name).lower()
    return DESKTOP_PROCESS_MAP.get(base)


def is_browser_process(process_name: str) -> bool:
    if not process_name:
        return False
    return os.path.basename(process_name).lower() in BROWSER_PROCESSES


def make_desktop_canonical_url(provider: str, title: str, hwnd: int) -> str:
    """Create a stable canonical URI for a desktop window.

    Uses provider + cleaned workspace/project segment when recognizable,
    otherwise falls back to provider + hwnd so multiple terminal windows remain distinct.
    """
    cleaned = re.sub(r"\s+", " ", (title or "").strip())
    # VS Code / Cursor titles look like "file.py - project_name - Cursor"
    if provider in ("cursor", "vscode") and " - " in cleaned:
        parts = [p.strip() for p in cleaned.split(" - ") if p.strip()]
        if len(parts) >= 2:
            # Workspace name is typically the second-to-last segment
            workspace = parts[-2] if parts[-1].lower() in ("cursor", "visual studio code", "code") else parts[-1]
            slug = re.sub(r"[^a-zA-Z0-9_\u4e00-\u9fff-]+", "_", workspace.lower()).strip("_")
            if slug:
                return f"win://{provider}/{slug}"
    return f"win://{provider}/hwnd-{hwnd}"


class WindowsController:
    """Pure-stdlib ctypes Win32 window enumerator and foreground focus controller."""

    def __init__(self) -> None:
        self.available = sys.platform == "win32"
        self._user32 = None
        self._kernel32 = None
        self._start_apps_lock = threading.Lock()
        self._start_apps_cache: Optional[Dict[str, str]] = None
        if self.available:
            self._init_win32()

    def _init_win32(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        # Configure explicit 64-bit safe argtypes / restypes
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL

        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL

        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL

        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND

        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int

        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL

        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL

        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        user32.SetActiveWindow.argtypes = [wintypes.HWND]
        user32.SetActiveWindow.restype = wintypes.HWND

        user32.AttachThreadInput.argtypes = [
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.BOOL,
        ]
        user32.AttachThreadInput.restype = wintypes.BOOL

        user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
        user32.AllowSetForegroundWindow.restype = wintypes.BOOL

        user32.keybd_event.argtypes = [
            wintypes.BYTE,
            wintypes.BYTE,
            wintypes.DWORD,
            ctypes.c_size_t,
        ]
        user32.keybd_event.restype = None

        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE

        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        self._user32 = user32
        self._kernel32 = kernel32

    def get_window_title(self, hwnd: int) -> str:
        if not self.available or not hwnd:
            return ""
        length = self._user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()

    def get_window_pid(self, hwnd: int) -> Tuple[int, int]:
        """Return `(thread_id, process_id)` for `hwnd`."""
        if not self.available or not hwnd:
            return 0, 0
        from ctypes import wintypes

        pid = wintypes.DWORD(0)
        tid = self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(tid), int(pid.value)

    def get_process_name(self, pid: int) -> str:
        if not self.available or pid <= 0:
            return ""
        from ctypes import wintypes

        handle = self._kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf_len = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if self._kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                return os.path.basename(buf.value)
            return ""
        finally:
            self._kernel32.CloseHandle(handle)

    def get_foreground_window_info(self) -> Optional[WindowInfo]:
        if not self.available:
            return None
        hwnd = int(self._user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        title = self.get_window_title(hwnd)
        _, pid = self.get_window_pid(hwnd)
        proc = self.get_process_name(pid)
        provider = classify_desktop_process(proc) or ("browser" if is_browser_process(proc) else "desktop")
        return WindowInfo(
            hwnd=hwnd,
            pid=pid,
            process_name=proc,
            title=title,
            provider=provider,
            is_foreground=True,
        )

    def enumerate_windows(self, *, tracked_only: bool = True) -> List[WindowInfo]:
        if not self.available:
            return []
        from ctypes import wintypes

        fg_hwnd = int(self._user32.GetForegroundWindow() or 0)
        results: List[WindowInfo] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _callback(hwnd: int, _lparam: int) -> bool:
            if not self._user32.IsWindowVisible(hwnd):
                return True
            title = self.get_window_title(hwnd)
            if not title or title.lower() in IGNORED_WINDOW_TITLES:
                return True
            _, pid = self.get_window_pid(hwnd)
            proc = self.get_process_name(pid)
            if not proc:
                return True
            provider = classify_desktop_process(proc)
            if tracked_only and provider is None:
                return True
            results.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    pid=pid,
                    process_name=proc,
                    title=title,
                    provider=provider or ("browser" if is_browser_process(proc) else "desktop"),
                    is_foreground=(int(hwnd) == fg_hwnd),
                )
            )
            return True

        cb = WNDENUMPROC(_callback)
        self._user32.EnumWindows(cb, 0)
        return results

    def find_browser_hwnd(self, title_hint: str = "") -> Optional[int]:
        """Locate a visible browser top-level window (optionally matching title hint)."""
        if not self.available:
            return None
        hint = (title_hint or "").strip().lower()
        browsers = [
            w for w in self.enumerate_windows(tracked_only=False) if is_browser_process(w.process_name)
        ]
        if not browsers:
            return None
        if hint:
            for w in browsers:
                if hint in w.title.lower():
                    return w.hwnd
        return browsers[0].hwnd

    def is_window_alive(self, hwnd: int) -> bool:
        if not self.available or not hwnd:
            return False
        return bool(self._user32.IsWindow(hwnd))

    def minimize_hwnd(self, hwnd: int) -> bool:
        """Minimize a Windows top-level window cleanly."""
        if not self.available or not hwnd:
            return False
        if not self._user32.IsWindow(hwnd):
            return False
        self._user32.ShowWindow(hwnd, SW_MINIMIZE)
        return True

    def find_provider_hwnd(
        self, provider: str, *, include_hidden: bool = False
    ) -> Optional[int]:
        """Locate a top-level HWND belonging to `provider` (optionally including tray-hidden ones)."""
        if not self.available or not provider:
            return None
        prov = provider.strip().lower()
        if not include_hidden:
            for w in self.enumerate_windows(tracked_only=True):
                if w.provider == prov:
                    return w.hwnd
            return None

        from ctypes import wintypes

        found: List[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            title = self.get_window_title(hwnd)
            if not title or title.lower() in IGNORED_WINDOW_TITLES:
                return True
            _, pid = self.get_window_pid(hwnd)
            proc = self.get_process_name(pid)
            if classify_desktop_process(proc) == prov:
                found.append(int(hwnd))
            return True

        self._user32.EnumWindows(WNDENUMPROC(_cb), 0)
        return found[0] if found else None

    def load_start_apps_cache(self, *, force: bool = False) -> Dict[str, str]:
        """Cache Windows Start Menu / Store AppIDs via PowerShell Get-StartApps."""
        if not self.available:
            return {}
        with self._start_apps_lock:
            if self._start_apps_cache is not None and not force:
                return dict(self._start_apps_cache)
        mapping: Dict[str, str] = {}
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                    "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=creationflags,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout)
                if isinstance(raw, dict):
                    raw = [raw]
                for item in raw:
                    name = str(item.get("Name") or "").strip().lower()
                    app_id = str(item.get("AppID") or "").strip()
                    if name and app_id and name not in mapping:
                        mapping[name] = app_id
        except Exception as exc:
            logger.debug("Get-StartApps cache skipped: %s", exc)

        with self._start_apps_lock:
            self._start_apps_cache = mapping
        return dict(mapping)

    def _resolve_start_app_id(self, provider: str) -> Optional[str]:
        cache = self.load_start_apps_cache()
        if not cache:
            return None
        prov = provider.strip().lower()
        preferred = PROVIDER_START_APP_NAMES.get(prov, (prov,))
        # 1. Exact display-name match in priority order
        for target_name in preferred:
            if target_name in cache:
                return cache[target_name]
        # 2. Substring match fallback
        for target_name in preferred:
            for name, app_id in cache.items():
                if target_name in name:
                    return app_id
        return None

    def launch_target(self, target: str) -> bool:
        """Launch a Windows executable, shortcut, or shell:AppsFolder URI."""
        if not self.available or not target:
            return False
        cmd = target.strip()
        try:
            if cmd.lower().startswith("shell:"):
                subprocess.Popen(["explorer.exe", cmd])
                return True
            if os.path.exists(cmd):
                os.startfile(cmd)  # type: ignore[attr-defined]
                return True
            subprocess.Popen(cmd, shell=True)
            return True
        except Exception as exc:
            logger.warning("Failed to launch %r: %s", cmd, exc)
            return False

    def launch_or_wake_provider(
        self,
        provider: str,
        custom_apps: Optional[Dict[str, str]] = None,
    ) -> Tuple[bool, str]:
        """Bring a minimized/tray-hidden desktop app back or launch it cold.

        Returns `(ok, action)` where action is `"focused_window"`, `"woke_tray_window"`,
        or `"launched_app"`.
        """
        if not self.available or not provider:
            return False, "unavailable"
        prov = provider.strip().lower()

        # 1. Already visible or minimized on taskbar -> restore & focus immediately
        live_hwnd = self.find_provider_hwnd(prov, include_hidden=False)
        if live_hwnd and self.focus_hwnd(live_hwnd):
            return True, "focused_window"

        # 2. Explicit user-configured launch path/command in [apps]
        if custom_apps and prov in custom_apps:
            if self.launch_target(custom_apps[prov]):
                return True, "launched_app"

        # 3. Windows Start Menu / Store AppID (also wakes ChatGPT/Claude from system tray!)
        app_id = self._resolve_start_app_id(prov)
        if app_id:
            if self.launch_target(f"shell:AppsFolder\\{app_id}"):
                return True, "launched_app"

        # 4. Hidden top-level window fallback
        hidden_hwnd = self.find_provider_hwnd(prov, include_hidden=True)
        if hidden_hwnd and self.focus_hwnd(hidden_hwnd):
            return True, "woke_tray_window"

        return False, "not_found"

    def focus_hwnd(self, hwnd: int) -> bool:
        """Reliably bring a window to foreground on Windows 10/11.

        Uses AttachThreadInput + ShowWindow(SW_RESTORE) + SetForegroundWindow,
        with an ALT keystroke unlock fallback when Windows blocks background focus steals.
        """
        if not self.available or not hwnd:
            return False
        if not self._user32.IsWindow(hwnd):
            return False

        user32 = self._user32
        kernel32 = self._kernel32

        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        if fg_hwnd == hwnd and not user32.IsIconic(hwnd):
            return True

        cur_tid = int(kernel32.GetCurrentThreadId())
        fg_tid, _ = self.get_window_pid(fg_hwnd) if fg_hwnd else (0, 0)
        target_tid, _ = self.get_window_pid(hwnd)

        attached_fg = False
        attached_target = False
        try:
            user32.AllowSetForegroundWindow(ASFW_ANY)
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            else:
                user32.ShowWindow(hwnd, SW_SHOW)

            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd))
            user32.SetActiveWindow(hwnd)

            if not ok and int(user32.GetForegroundWindow() or 0) != hwnd:
                # Standard Windows foreground-lock bypass: send harmless ALT press/release
                user32.keybd_event(VK_MENU, 0, KEYEVENTF_EXTENDEDKEY, 0)
                user32.keybd_event(VK_MENU, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
                user32.BringWindowToTop(hwnd)
                ok = bool(user32.SetForegroundWindow(hwnd))

            return ok or int(user32.GetForegroundWindow() or 0) == hwnd
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)


class WindowsWindowWatcher:
    """Background daemon polling active & open desktop IDE/terminal windows."""

    def __init__(
        self,
        store: SessionStore,
        controller: Optional[WindowsController] = None,
        *,
        poll_interval_sec: float = 0.75,
        on_session_change: Optional[Callable[[Session, Optional[str]], None]] = None,
    ) -> None:
        self.store = store
        self.controller = controller or WindowsController()
        self.poll_interval_sec = max(0.2, float(poll_interval_sec))
        self.on_session_change = on_session_change
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_fg_hwnd: Optional[int] = None

    def start(self) -> None:
        if not self.controller.available:
            logger.info("WindowsWindowWatcher skipped (not running on Windows).")
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="AgentSwitch-WinWatcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def poll_once(self) -> List[WindowInfo]:
        windows = self.controller.enumerate_windows(tracked_only=True)
        open_hwnds = []
        for w in windows:
            open_hwnds.append(w.hwnd)
            is_new_fg = w.is_foreground and (w.hwnd != self._last_fg_hwnd)
            if w.is_foreground:
                self._last_fg_hwnd = w.hwnd
            canonical = make_desktop_canonical_url(w.provider, w.title, w.hwnd)
            session, prev = self.store.upsert_session(
                url=canonical,
                provider=w.provider,
                title=w.title,
                kind="desktop",
                hwnd=w.hwnd,
                process_name=w.process_name,
                status=STATUS_IDLE,
                touch_active=is_new_fg,
                event_type="win_focus" if is_new_fg else None,
            )
            if is_new_fg and self.on_session_change:
                self.on_session_change(session, prev)

        closed = self.store.reconcile_open_hwnds(open_hwnds)
        if self.on_session_change:
            for s in closed:
                self.on_session_change(s, None)
        return windows

    def _run_loop(self) -> None:
        # Initial scan
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception:
                logger.exception("Error polling Windows desktop windows")
            self._stop_event.wait(self.poll_interval_sec)
