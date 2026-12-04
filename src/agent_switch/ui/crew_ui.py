from __future__ import annotations

import ctypes
import json
import logging
import sys
import threading
from typing import Any, Callable, Optional

from ..models import Session

logger = logging.getLogger(__name__)


def _get_screen_size() -> tuple:
    if sys.platform == "win32":
        try:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()
            u32 = ctypes.windll.user32
            return int(u32.GetSystemMetrics(0)), int(u32.GetSystemMetrics(1))
        except Exception:
            pass
    return 1920, 1080


def is_webview_available() -> bool:
    try:
        import webview  # type: ignore  # noqa: F401

        return True
    except ImportError:
        return False


class _CrewJSApi:
    def __init__(self, host: "CrewWebViewUI") -> None:
        self._host = host

    def toggle_hud(self) -> None:
        self._host.post_toggle()

    def show_hud(self) -> None:
        self._host.post_show(focus_input=True)

    def hide_hud(self) -> None:
        self._host.post_hide()

    def quit_app(self) -> None:
        self._host.post_stop()


class CrewWebViewUI:
    """Dual-window Edge WebView2 UI:
    1. Slim bottom-edge AI Crew Dock (always-on-top animated SVG characters + toast pill)
    2. Ctrl+Shift+Space full Crew Studio HUD (command bar + character grid + dress-up & nickname drawer)
    """

    def __init__(
        self,
        *,
        bridge_host: str = "127.0.0.1",
        bridge_port: int = 18765,
        on_quit: Callable[[], None],
        show_dock: bool = True,
        start_visible: bool = True,
    ) -> None:
        self.bridge_host = bridge_host
        self.bridge_port = bridge_port
        self.on_quit = on_quit
        self.show_dock = show_dock
        self.start_visible = start_visible

        self._dock_win = None
        self._hud_win = None
        self._hud_visible = start_visible
        self._ready = False
        self._lock = threading.Lock()
        self._api = _CrewJSApi(self)

    def _eval_js_safe(self, win: Any, script: str) -> None:
        if not self._ready or win is None:
            return
        try:
            win.evaluate_js(script)
        except Exception:
            pass

    # ---- Thread-safe external API (matches MissionControlUI) ----

    def post_refresh(self) -> None:
        js = "window.__refreshAgentSwitch && window.__refreshAgentSwitch();"
        self._eval_js_safe(self._dock_win, js)
        if self._hud_visible:
            self._eval_js_safe(self._hud_win, js)

    def post_toggle(self) -> None:
        with self._lock:
            want_show = not self._hud_visible
        if want_show:
            self.post_show(focus_input=True)
        else:
            self.post_hide()

    def post_show(self, focus_input: bool = True) -> None:
        if self._hud_win is None:
            return
        with self._lock:
            self._hud_visible = True
        try:
            self._hud_win.show()
        except Exception:
            pass
        self._eval_js_safe(
            self._hud_win,
            "window.__refreshAgentSwitch && window.__refreshAgentSwitch();",
        )
        if focus_input:
            self._eval_js_safe(
                self._hud_win,
                "window.__focusInput && window.__focusInput();",
            )

    def post_hide(self) -> None:
        if self._hud_win is None:
            return
        with self._lock:
            self._hud_visible = False
        try:
            self._hud_win.hide()
        except Exception:
            pass

    def post_ws_clients(self, _count: int) -> None:
        self.post_refresh()

    def post_pill(
        self,
        text: str,
        *,
        accent: str = "#38BDF8",
        auto_hide_ms: Optional[int] = None,
        click_session: Optional[Session] = None,
    ) -> None:
        tone = ""
        low_acc = (accent or "").lower()
        if "10b981" in low_acc or "22c55e" in low_acc:
            tone = "green"
        elif "f59e0b" in low_acc:
            tone = "amber"
        elif "ef4444" in low_acc:
            tone = "red"
        sid = click_session.id if (click_session and click_session.id is not None) else None
        js = (
            "window.__onAgentSwitchToast && window.__onAgentSwitchToast("
            f"{json.dumps(text, ensure_ascii=False)}, "
            f"{json.dumps(tone)}, "
            f"{json.dumps(auto_hide_ms)}, "
            f"{json.dumps(sid)});"
        )
        self._eval_js_safe(self._dock_win, js)
        if self._hud_visible:
            self._eval_js_safe(
                self._hud_win,
                f"window.__setFeedback && window.__setFeedback({json.dumps(text, ensure_ascii=False)});",
            )

    def post_hide_pill(self) -> None:
        self._eval_js_safe(
            self._dock_win,
            "window.__onAgentSwitchHideToast && window.__onAgentSwitchHideToast();",
        )

    def post_feedback(self, text: str, _color: str = "#38BDF8") -> None:
        self._eval_js_safe(
            self._hud_win,
            f"window.__setFeedback && window.__setFeedback({json.dumps(text, ensure_ascii=False)});",
        )

    def post_stop(self) -> None:
        self._ready = False
        try:
            self.on_quit()
        except Exception:
            pass
        for win in (self._hud_win, self._dock_win):
            if win is not None:
                try:
                    win.destroy()
                except Exception:
                    pass

    # ---- Main GUI loop (must run on main thread) ----

    def run_mainloop(self) -> None:
        import webview  # type: ignore

        screen_w, screen_h = _get_screen_size()
        base = f"http://{self.bridge_host}:{self.bridge_port}"

        # 1. Transparent floating KuroCat-style Pet Bar resting at bottom-right above taskbar
        dock_w, dock_h = 460, 150
        dock_x = max(20, screen_w - dock_w - 24)
        dock_y = max(40, screen_h - dock_h - 44)

        self._dock_win = webview.create_window(
            "AgentSwitch Crew Dock",
            url=f"{base}/ui/dock",
            js_api=self._api,
            width=dock_w,
            height=dock_h,
            x=dock_x,
            y=dock_y,
            resizable=False,
            frameless=True,
            transparent=True,
            shadow=False,
            focus=False,
            easy_drag=False,
            on_top=True,
            hidden=not self.show_dock,
        )

        # 2. Ultra-light transparent Spotlight & Dress-Up pill (Ctrl+Shift+Space)
        hud_w, hud_h = 560, 470
        hud_x = max(20, (screen_w - hud_w) // 2)
        hud_y = max(56, int(screen_h * 0.14))

        self._hud_win = webview.create_window(
            "AgentSwitch Crew Studio",
            url=f"{base}/ui/hud",
            js_api=self._api,
            width=hud_w,
            height=hud_h,
            x=hud_x,
            y=hud_y,
            resizable=False,
            frameless=True,
            transparent=True,
            shadow=False,
            focus=True,
            easy_drag=False,
            on_top=True,
            hidden=not self.start_visible,
        )

        def _on_started() -> None:
            self._ready = True
            logger.info("AgentSwitch Crew WebView2 UI ready (dock=%s, hud=%s)", self.show_dock, self.start_visible)

        try:
            webview.start(_on_started, gui="edgechromium" if sys.platform == "win32" else None)
        finally:
            self._ready = False
            self.on_quit()
