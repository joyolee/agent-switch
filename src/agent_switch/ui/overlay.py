from __future__ import annotations

import ctypes
import logging
import queue
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..models import (
    STATUS_CLOSED,
    STATUS_DONE,
    STATUS_IDLE,
    STATUS_RUNNING,
    Session,
)

logger = logging.getLogger(__name__)

# Color palette (modern dark Mission Control theme)
BG_ROOT = "#0B1120"
BG_CARD = "#131C31"
BG_CARD_HOVER = "#1D2A44"
BG_INPUT = "#182238"
BORDER_SUBTLE = "#263554"
TEXT_PRIMARY = "#F1F5F9"
TEXT_SECONDARY = "#94A3B8"
TEXT_MUTED = "#64748B"
ACCENT_CYAN = "#38BDF8"
ACCENT_GREEN = "#10B981"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#EF4444"
ACCENT_PURPLE = "#A78BFA"

STATUS_STYLES: Dict[str, Tuple[str, str, str]] = {
    STATUS_RUNNING: ("● RUN", ACCENT_AMBER, "#2A1F0B"),
    STATUS_DONE: ("✓ DONE", ACCENT_GREEN, "#0B2920"),
    STATUS_IDLE: ("○ IDLE", TEXT_SECONDARY, "#1B253B"),
    STATUS_CLOSED: ("↺ CLOSED", TEXT_MUTED, "#151C2B"),
}

PROVIDER_COLORS: Dict[str, str] = {
    "chatgpt": "#10A37F",
    "claude": "#D97757",
    "gemini": "#60A5FA",
    "deepseek": "#818CF8",
    "perplexity": "#2DD4BF",
    "kimi": "#C084FC",
    "doubao": "#38BDF8",
    "yuanbao": "#34D399",
    "cursor": "#E2E8F0",
    "vscode": "#3B82F6",
    "terminal": "#FBBF24",
    "powershell": "#60A5FA",
    "chrome": "#38BDF8",
    "edge": "#0EA5E9",
    "antigravity": "#A78BFA",
}


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _format_relative_time(ts: float) -> str:
    if not ts:
        return ""
    diff = max(0, int(time.time() - ts))
    if diff < 5:
        return "now"
    if diff < 60:
        return f"{diff}s"
    if diff < 3600:
        return f"{diff // 60}m"
    if diff < 86400:
        return f"{diff // 3600}h"
    return f"{diff // 86400}d"


class MissionControlUI:
    """Borderless topmost Tkinter Mission Control overlay + top floating status Pill."""

    def __init__(
        self,
        *,
        on_query_submit: Callable[[str], None],
        on_select_session: Callable[[Session], None],
        on_peek_click: Callable[[], None],
        on_mic_toggle: Callable[[], None],
        get_sessions: Callable[[str], List[Session]],
        on_quit: Callable[[], None],
        get_aliases: Optional[Callable[[], Dict[str, List[str]]]] = None,
        on_save_aliases: Optional[Callable[[Dict[str, List[str]]], Dict[str, Any]]] = None,
        opacity: float = 0.96,
        toast_duration_ms: int = 5500,
        start_visible: bool = True,
        asr_label: str = "Text Mode",
        bridge_port: int = 18765,
    ) -> None:
        self.on_query_submit = on_query_submit
        self.on_select_session = on_select_session
        self.on_peek_click = on_peek_click
        self.on_mic_toggle = on_mic_toggle
        self.get_sessions = get_sessions
        self.get_aliases = get_aliases
        self.on_save_aliases = on_save_aliases
        self.on_quit = on_quit

        self.opacity = max(0.7, min(1.0, opacity))
        self.toast_duration_ms = max(1500, int(toast_duration_ms))
        self.start_visible = start_visible
        self.asr_label = asr_label
        self.bridge_port = bridge_port

        self._events: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._root = None
        self._alias_dialog = None
        self._pill = None
        self._pill_label = None
        self._pill_frame = None
        self._pill_hide_after_id = None
        self._pill_click_session: Optional[Session] = None

        self._visible = False
        self._ws_clients = 0
        self._displayed_sessions: List[Session] = []
        self._row_frames: List[Any] = []
        self._drag_origin = (0, 0)

        self._entry_var = None
        self._entry_widget = None
        self._bridge_badge = None
        self._asr_badge = None
        self._counts_label = None
        self._feedback_label = None
        self._list_container = None
        self._mic_btn = None

    # ---- Thread-safe external API ----

    def post_refresh(self) -> None:
        self._events.put(("refresh", None))

    def post_toggle(self) -> None:
        self._events.put(("toggle", None))

    def post_show(self, focus_input: bool = True) -> None:
        self._events.put(("show", focus_input))

    def post_hide(self) -> None:
        self._events.put(("hide", None))

    def post_ws_clients(self, count: int) -> None:
        self._events.put(("ws_clients", count))

    def post_pill(
        self,
        text: str,
        *,
        accent: str = ACCENT_CYAN,
        auto_hide_ms: Optional[int] = None,
        click_session: Optional[Session] = None,
    ) -> None:
        self._events.put(
            (
                "pill",
                {
                    "text": text,
                    "accent": accent,
                    "auto_hide_ms": auto_hide_ms,
                    "click_session": click_session,
                },
            )
        )

    def post_hide_pill(self) -> None:
        self._events.put(("hide_pill", None))

    def post_feedback(self, text: str, color: str = ACCENT_CYAN) -> None:
        self._events.put(("feedback", (text, color)))

    def post_stop(self) -> None:
        self._events.put(("stop", None))

    # ---- Main Tkinter lifecycle (must run on main thread) ----

    def run_mainloop(self) -> None:
        _enable_windows_dpi_awareness()
        import tkinter as tk

        self._tk = tk
        root = tk.Tk()
        self._root = root
        root.title("AgentSwitch Mission Control")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", self.opacity)
        except Exception:
            pass
        root.configure(bg=BORDER_SUBTLE)

        width = 860
        height = 590
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        pos_x = max(20, (screen_w - width) // 2)
        pos_y = max(56, int(screen_h * 0.10))
        root.geometry(f"{width}x{height}+{pos_x}+{pos_y}")

        self._build_main_window(root)
        self._build_pill_window(root, screen_w)

        if self.start_visible:
            self._show_overlay(focus_input=True)
        else:
            root.withdraw()
            self._visible = False
            self._show_pill(
                f"AgentSwitch ready · Hold Alt+Space (Voice) · Ctrl+Shift+Space (Overlay)",
                accent=ACCENT_CYAN,
                auto_hide_ms=4500,
            )

        self._refresh_sessions()
        root.after(40, self._drain_events)
        root.after(2000, self._periodic_refresh)

        try:
            root.mainloop()
        finally:
            self._root = None

    def _build_main_window(self, root) -> None:
        tk = self._tk

        outer = tk.Frame(root, bg=BG_ROOT, padx=14, pady=12)
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        # ---- Header bar (draggable) ----
        header = tk.Frame(outer, bg=BG_ROOT)
        header.pack(fill="x", pady=(0, 10))
        header.bind("<ButtonPress-1>", self._on_drag_start)
        header.bind("<B1-Motion>", self._on_drag_motion)

        title_lbl = tk.Label(
            header,
            text="⚡ AgentSwitch",
            bg=BG_ROOT,
            fg=TEXT_PRIMARY,
            font=("Segoe UI Semibold", 13),
        )
        title_lbl.pack(side="left")
        title_lbl.bind("<ButtonPress-1>", self._on_drag_start)
        title_lbl.bind("<B1-Motion>", self._on_drag_motion)

        self._bridge_badge = tk.Label(
            header,
            text=f"● Bridge :{self.bridge_port} (0 ext)",
            bg="#1E293B",
            fg=ACCENT_AMBER,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        )
        self._bridge_badge.pack(side="left", padx=(10, 6))

        self._asr_badge = tk.Label(
            header,
            text=self.asr_label,
            bg="#1E293B",
            fg=ACCENT_CYAN,
            font=("Segoe UI", 8),
            padx=8,
            pady=3,
        )
        self._asr_badge.pack(side="left", padx=(0, 6))

        quit_btn = tk.Button(
            header,
            text="Quit",
            command=self._handle_quit,
            bg="#1E293B",
            fg=TEXT_MUTED,
            activebackground=ACCENT_RED,
            activeforeground=TEXT_PRIMARY,
            bd=0,
            padx=8,
            pady=2,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        quit_btn.pack(side="right", padx=(6, 0))

        hide_btn = tk.Button(
            header,
            text="Hide",
            command=self._hide_overlay,
            bg="#1E293B",
            fg=TEXT_SECONDARY,
            activebackground=BG_CARD_HOVER,
            activeforeground=TEXT_PRIMARY,
            bd=0,
            padx=8,
            pady=2,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        hide_btn.pack(side="right", padx=(6, 0))

        peek_btn = tk.Button(
            header,
            text="👀 Peek",
            command=self.on_peek_click,
            bg="#1E293B",
            fg=ACCENT_CYAN,
            activebackground=BG_CARD_HOVER,
            activeforeground=TEXT_PRIMARY,
            bd=0,
            padx=8,
            pady=2,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        )
        peek_btn.pack(side="right", padx=(6, 0))

        alias_btn = tk.Button(
            header,
            text="🏷 昵称",
            command=lambda: self._open_alias_editor(),
            bg="#1E293B",
            fg=ACCENT_PURPLE,
            activebackground=BG_CARD_HOVER,
            activeforeground=TEXT_PRIMARY,
            bd=0,
            padx=8,
            pady=2,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
        )
        alias_btn.pack(side="right")

        # ---- Search / Voice command input bar ----
        input_wrap = tk.Frame(outer, bg=BORDER_SUBTLE, padx=1, pady=1)
        input_wrap.pack(fill="x", pady=(0, 8))
        input_inner = tk.Frame(input_wrap, bg=BG_INPUT, padx=10, pady=8)
        input_inner.pack(fill="both", expand=True)

        self._mic_btn = tk.Button(
            input_inner,
            text="🎙",
            command=self.on_mic_toggle,
            bg=BG_INPUT,
            fg=ACCENT_CYAN,
            activebackground=BG_CARD_HOVER,
            activeforeground=ACCENT_AMBER,
            bd=0,
            font=("Segoe UI Emoji", 12),
            cursor="hand2",
        )
        self._mic_btn.pack(side="left", padx=(0, 6))

        self._entry_var = tk.StringVar()
        self._entry_var.trace_add("write", lambda *_: self._refresh_sessions())
        entry = tk.Entry(
            input_inner,
            textvariable=self._entry_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=ACCENT_CYAN,
            bd=0,
            font=("Segoe UI", 12),
        )
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", self._on_enter)
        entry.bind("<Escape>", lambda _e: self._hide_overlay())
        self._entry_widget = entry

        go_btn = tk.Button(
            input_inner,
            text="Switch ↵",
            command=lambda: self._on_enter(None),
            bg=ACCENT_CYAN,
            fg="#082F49",
            activebackground="#7DD3FC",
            bd=0,
            padx=10,
            pady=4,
            font=("Segoe UI Semibold", 9),
            cursor="hand2",
        )
        go_btn.pack(side="right", padx=(8, 0))

        # ---- Status & feedback strip ----
        strip = tk.Frame(outer, bg=BG_ROOT)
        strip.pack(fill="x", pady=(0, 6))

        self._counts_label = tk.Label(
            strip,
            text="0 sessions tracked",
            bg=BG_ROOT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 9),
        )
        self._counts_label.pack(side="left")

        self._feedback_label = tk.Label(
            strip,
            text="Type ZH/EN/DE command or hold Alt+Space",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Segoe UI", 9),
        )
        self._feedback_label.pack(side="right")

        # ---- Session cards list ----
        self._list_container = tk.Frame(outer, bg=BG_ROOT)
        self._list_container.pack(fill="both", expand=True)

        # ---- Footer shortcuts hint ----
        footer = tk.Label(
            outer,
            text="Alt+Space: Switch   ·   Alt+D: App Voice   ·   Ctrl+Shift+Space: Toggle   ·   1-9: Jump   ·   🏷 昵称 / Right-Click: Rename",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Segoe UI", 8),
        )
        footer.pack(fill="x", pady=(8, 0))

        # Key bindings on root window
        root.bind("<Escape>", lambda _e: self._hide_overlay())
        for idx in range(1, 10):
            root.bind(f"<Alt-Key-{idx}>", lambda _e, i=idx: self._jump_index(i - 1))
            root.bind(f"<Control-Key-{idx}>", lambda _e, i=idx: self._jump_index(i - 1))
            root.bind(f"<Key-{idx}>", lambda e, i=idx: self._maybe_quick_digit(e, i - 1))

    def _build_pill_window(self, root, screen_w: int) -> None:
        tk = self._tk
        pill = tk.Toplevel(root)
        pill.overrideredirect(True)
        pill.attributes("-topmost", True)
        try:
            pill.attributes("-alpha", 0.94)
        except Exception:
            pass
        pill.configure(bg=ACCENT_CYAN)

        frame = tk.Frame(pill, bg=BG_ROOT, padx=14, pady=7)
        frame.pack(padx=1, pady=1)

        lbl = tk.Label(
            frame,
            text="",
            bg=BG_ROOT,
            fg=TEXT_PRIMARY,
            font=("Segoe UI Semibold", 10),
            cursor="hand2",
        )
        lbl.pack()
        lbl.bind("<Button-1>", self._on_pill_click)
        frame.bind("<Button-1>", self._on_pill_click)

        pill.withdraw()
        self._pill = pill
        self._pill_frame = frame
        self._pill_label = lbl
        self._screen_w = screen_w

    def _on_drag_start(self, event) -> None:
        self._drag_origin = (event.x_root - self._root.winfo_x(), event.y_root - self._root.winfo_y())

    def _on_drag_motion(self, event) -> None:
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self._root.geometry(f"+{x}+{y}")

    def _maybe_quick_digit(self, _event, zero_idx: int) -> None:
        # Only intercept plain 1-9 when query entry is empty so users can type numbers in queries
        if self._entry_var and not self._entry_var.get().strip():
            self._jump_index(zero_idx)
            return "break"  # type: ignore

    def _jump_index(self, zero_idx: int) -> None:
        if 0 <= zero_idx < len(self._displayed_sessions):
            session = self._displayed_sessions[zero_idx]
            self.on_select_session(session)

    def _on_enter(self, _event) -> None:
        query = self._entry_var.get().strip() if self._entry_var else ""
        if not query:
            if self._displayed_sessions:
                self.on_select_session(self._displayed_sessions[0])
            return
        self._entry_var.set("")
        self.on_query_submit(query)

    def _on_pill_click(self, _event) -> None:
        if self._pill_click_session is not None:
            target = self._pill_click_session
            self._pill_click_session = None
            self._hide_pill()
            self.on_select_session(target)
        else:
            self._show_overlay(focus_input=True)

    def _handle_quit(self) -> None:
        self.on_quit()
        if self._root:
            try:
                self._root.quit()
                self._root.destroy()
            except Exception:
                pass

    def _show_overlay(self, focus_input: bool = True) -> None:
        if not self._root:
            return
        self._root.deiconify()
        self._root.lift()
        self._root.attributes("-topmost", True)
        self._visible = True
        self._refresh_sessions()
        if focus_input and self._entry_widget is not None:
            try:
                self._root.focus_force()
                self._entry_widget.focus_set()
                self._entry_widget.selection_range(0, "end")
            except Exception:
                pass

    def _hide_overlay(self) -> None:
        if not self._root:
            return
        self._root.withdraw()
        self._visible = False

    def _show_pill(
        self,
        text: str,
        *,
        accent: str = ACCENT_CYAN,
        auto_hide_ms: Optional[int] = None,
        click_session: Optional[Session] = None,
    ) -> None:
        if not self._pill or not self._pill_label:
            return
        if self._pill_hide_after_id is not None:
            try:
                self._root.after_cancel(self._pill_hide_after_id)
            except Exception:
                pass
            self._pill_hide_after_id = None

        self._pill_click_session = click_session
        self._pill.configure(bg=accent)
        self._pill_label.configure(text=text, fg=TEXT_PRIMARY)
        self._pill.update_idletasks()
        pw = self._pill.winfo_reqwidth()
        px = max(12, (self._screen_w - pw) // 2)
        self._pill.geometry(f"+{px}+14")
        self._pill.deiconify()
        self._pill.lift()

        if auto_hide_ms is not None and auto_hide_ms > 0:
            self._pill_hide_after_id = self._root.after(auto_hide_ms, self._hide_pill)

    def _hide_pill(self) -> None:
        if self._pill:
            self._pill.withdraw()
        self._pill_click_session = None
        self._pill_hide_after_id = None

    def _refresh_sessions(self) -> None:
        if not self._root or not self._list_container:
            return
        query = self._entry_var.get().strip() if self._entry_var else ""
        try:
            sessions = self.get_sessions(query)
        except Exception:
            logger.exception("Failed fetching sessions for UI")
            return

        self._displayed_sessions = sessions[:9]
        running_n = sum(1 for s in sessions if s.status == STATUS_RUNNING)
        done_n = sum(1 for s in sessions if s.status == STATUS_DONE)
        closed_n = sum(1 for s in sessions if s.status == STATUS_CLOSED)
        open_n = len(sessions) - closed_n
        self._counts_label.configure(
            text=f"{running_n} running · {done_n} done · {open_n} open · {closed_n} closed"
        )

        # Rebuild up to 9 compact cards
        for child in self._list_container.winfo_children():
            child.destroy()

        tk = self._tk
        if not self._displayed_sessions:
            empty = tk.Label(
                self._list_container,
                text=(
                    "No tracked AI tabs or IDE windows yet.\n\n"
                    "1. Open ChatGPT / Claude / Gemini / DeepSeek with the AgentSwitch browser extension\n"
                    "2. Or focus Cursor / VS Code / Windows Terminal / PowerShell\n"
                    "3. Test via REST: POST http://127.0.0.1:"
                    f"{self.bridge_port}/switch"
                ),
                bg=BG_CARD,
                fg=TEXT_SECONDARY,
                font=("Segoe UI", 10),
                justify="left",
                padx=20,
                pady=26,
            )
            empty.pack(fill="both", expand=True, pady=6)
            return

        for idx, s in enumerate(self._displayed_sessions):
            row = tk.Frame(self._list_container, bg=BG_CARD, padx=10, pady=6, cursor="hand2")
            row.pack(fill="x", pady=3)

            idx_lbl = tk.Label(
                row,
                text=f"{idx + 1}",
                bg="#1E293B",
                fg=ACCENT_CYAN,
                font=("Consolas", 9, "bold"),
                width=2,
                pady=2,
            )
            idx_lbl.pack(side="left", padx=(0, 8))

            st_text, st_fg, st_bg = STATUS_STYLES.get(
                s.status, ("○ IDLE", TEXT_SECONDARY, "#1B253B")
            )
            st_lbl = tk.Label(
                row,
                text=st_text,
                bg=st_bg,
                fg=st_fg,
                font=("Segoe UI", 8, "bold"),
                width=9,
                pady=2,
            )
            st_lbl.pack(side="left", padx=(0, 8))

            prov_color = PROVIDER_COLORS.get(s.provider, ACCENT_PURPLE)
            prov_lbl = tk.Label(
                row,
                text=s.provider.upper(),
                bg=BG_CARD,
                fg=prov_color,
                font=("Segoe UI", 8, "bold"),
                width=10,
                anchor="w",
            )
            prov_lbl.pack(side="left", padx=(0, 6))

            text_col = tk.Frame(row, bg=BG_CARD)
            text_col.pack(side="left", fill="x", expand=True)

            title_str = s.display_title.replace("\n", " ")[:68]
            t_lbl = tk.Label(
                text_col,
                text=title_str,
                bg=BG_CARD,
                fg=TEXT_PRIMARY if s.status != STATUS_CLOSED else TEXT_SECONDARY,
                font=("Segoe UI Semibold", 9),
                anchor="w",
            )
            t_lbl.pack(fill="x")

            snippet_src = s.last_prompt or s.last_response_preview or s.url
            snippet = snippet_src.replace("\n", " ")[:78]
            sub_lbl = tk.Label(
                text_col,
                text=snippet,
                bg=BG_CARD,
                fg=TEXT_MUTED,
                font=("Segoe UI", 8),
                anchor="w",
            )
            sub_lbl.pack(fill="x")

            age_lbl = tk.Label(
                row,
                text=_format_relative_time(s.last_active_at),
                bg=BG_CARD,
                fg=TEXT_MUTED,
                font=("Segoe UI", 8),
                width=5,
                anchor="e",
            )
            age_lbl.pack(side="right", padx=(6, 0))

            # Bind click + right-click (rename nickname) + hover on row and children
            def _bind_row(widget, sess=s, container=row, col=text_col):
                widget.bind("<Button-1>", lambda _e, target=sess: self.on_select_session(target))
                widget.bind(
                    "<Button-3>",
                    lambda _e, prov=sess.provider: self._open_alias_editor(focus_provider=prov),
                )
                widget.bind("<Enter>", lambda _e, r=container, c=col: self._set_row_bg(r, c, BG_CARD_HOVER))
                widget.bind("<Leave>", lambda _e, r=container, c=col: self._set_row_bg(r, c, BG_CARD))

            for w in (row, idx_lbl, st_lbl, prov_lbl, text_col, t_lbl, sub_lbl, age_lbl):
                _bind_row(w)

    @staticmethod
    def _set_row_bg(row, text_col, bg: str) -> None:
        try:
            row.configure(bg=bg)
            text_col.configure(bg=bg)
            for child in text_col.winfo_children():
                child.configure(bg=bg)
            for child in row.winfo_children():
                if child is not text_col and child.cget("bg") in (BG_CARD, BG_CARD_HOVER):
                    child.configure(bg=bg)
        except Exception:
            pass

    def _open_alias_editor(self, focus_provider: Optional[str] = None) -> None:
        """Open dark topmost modal to edit custom nicknames & hotword biasing live."""
        if not self._root or self.get_aliases is None or self.on_save_aliases is None:
            return
        if self._alias_dialog is not None:
            try:
                self._alias_dialog.destroy()
            except Exception:
                pass
            self._alias_dialog = None

        tk = self._tk
        current = dict(self.get_aliases() or {})

        # Order providers: focus_provider first, then currently open sessions, then configured, then defaults
        ordered_providers: List[str] = []

        def _add_prov(p: str) -> None:
            k = (p or "").strip().lower()
            if k and k not in ordered_providers:
                ordered_providers.append(k)

        if focus_provider:
            _add_prov(focus_provider)
        for s in self._displayed_sessions:
            _add_prov(s.provider)
        for p in current.keys():
            _add_prov(p)
        for p in ("chatgpt", "claude", "cursor", "antigravity", "chrome", "gemini", "deepseek", "kimi", "doubao", "yuanbao", "powershell"):
            _add_prov(p)
        ordered_providers = ordered_providers[:12]

        dlg = tk.Toplevel(self._root)
        self._alias_dialog = dlg
        dlg.title("AgentSwitch — 自定义昵称 & Hotword Biasing")
        dlg.attributes("-topmost", True)
        dlg.configure(bg=BG_ROOT)
        dlg.resizable(False, False)

        w, h = 540, min(600, 195 + len(ordered_providers) * 34)
        sx = max(40, (self._root.winfo_screenwidth() - w) // 2)
        sy = max(60, (self._root.winfo_screenheight() - h) // 2)
        dlg.geometry(f"{w}x{h}+{sx}+{sy}")

        wrap = tk.Frame(dlg, bg=BG_ROOT, padx=16, pady=14)
        wrap.pack(fill="both", expand=True)

        tk.Label(
            wrap,
            text="🏷 自定义昵称 & ASR Hotword Biasing",
            bg=BG_ROOT,
            fg=ACCENT_CYAN,
            font=("Segoe UI Semibold", 11),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            wrap,
            text="多个昵称用逗号分隔（如：阿柴, 小记）。保存后自动写入 config.toml 并实时更新热词偏置。",
            bg=BG_ROOT,
            fg=TEXT_SECONDARY,
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        entries: Dict[str, Any] = {}
        focus_widget = None

        rows_frame = tk.Frame(wrap, bg=BG_ROOT)
        rows_frame.pack(fill="both", expand=True)

        for prov in ordered_providers:
            r = tk.Frame(rows_frame, bg=BG_ROOT)
            r.pack(fill="x", pady=3)
            tk.Label(
                r,
                text=prov.upper(),
                bg=BG_ROOT,
                fg=PROVIDER_COLORS.get(prov, ACCENT_PURPLE),
                font=("Segoe UI", 9, "bold"),
                width=13,
                anchor="w",
            ).pack(side="left")

            var = tk.StringVar(value=", ".join(current.get(prov, [])))
            ent = tk.Entry(
                r,
                textvariable=var,
                bg=BG_INPUT,
                fg=TEXT_PRIMARY,
                insertbackground=ACCENT_CYAN,
                relief="flat",
                font=("Segoe UI", 10),
            )
            ent.pack(side="left", fill="x", expand=True, ipady=4, padx=(6, 0))
            entries[prov] = var
            if focus_provider and prov == focus_provider.lower():
                focus_widget = ent

        # Custom new provider row
        add_row = tk.Frame(wrap, bg=BG_ROOT)
        add_row.pack(fill="x", pady=(10, 8))
        new_prov_var = tk.StringVar()
        new_alias_var = tk.StringVar()
        tk.Entry(
            add_row,
            textvariable=new_prov_var,
            bg=BG_INPUT,
            fg=TEXT_SECONDARY,
            insertbackground=ACCENT_CYAN,
            relief="flat",
            font=("Segoe UI", 9),
            width=14,
        ).pack(side="left", ipady=4)
        tk.Entry(
            add_row,
            textvariable=new_alias_var,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            insertbackground=ACCENT_CYAN,
            relief="flat",
            font=("Segoe UI", 9),
        ).pack(side="left", fill="x", expand=True, ipady=4, padx=(6, 0))
        new_prov_var.set("")
        tk.Label(
            wrap,
            text="↑ 可在最底行新增应用名（左，如 obsidian）及昵称（右，如 笔记, 小本）",
            bg=BG_ROOT,
            fg=TEXT_MUTED,
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        def _do_save(_event=None) -> None:
            merged = dict(current)
            for prov, var in entries.items():
                raw_val = var.get().strip()
                items = [x.strip() for x in raw_val.replace("，", ",").split(",") if x.strip()]
                if items:
                    merged[prov] = items
                else:
                    merged.pop(prov, None)
            extra_p = new_prov_var.get().strip().lower()
            extra_a = [
                x.strip()
                for x in new_alias_var.get().strip().replace("，", ",").split(",")
                if x.strip()
            ]
            if extra_p and extra_a:
                merged[extra_p] = extra_a

            self.on_save_aliases(merged)
            try:
                dlg.destroy()
            except Exception:
                pass
            self._alias_dialog = None

        btns = tk.Frame(wrap, bg=BG_ROOT)
        btns.pack(fill="x")
        tk.Button(
            btns,
            text="Cancel",
            command=lambda: dlg.destroy(),
            bg="#1E293B",
            fg=TEXT_SECONDARY,
            bd=0,
            padx=12,
            pady=5,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right", padx=(8, 0))
        tk.Button(
            btns,
            text="Save & Update Hotwords",
            command=_do_save,
            bg=ACCENT_GREEN,
            fg="#052E16",
            activebackground="#34D399",
            bd=0,
            padx=14,
            pady=5,
            font=("Segoe UI Semibold", 9),
            cursor="hand2",
        ).pack(side="right")

        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.bind("<Return>", _do_save)
        if focus_widget is not None:
            focus_widget.focus_set()
            focus_widget.icursor("end")

    def _periodic_refresh(self) -> None:
        if self._root:
            if self._visible:
                self._refresh_sessions()
            self._root.after(2000, self._periodic_refresh)

    def _drain_events(self) -> None:
        if not self._root:
            return
        processed = 0
        while processed < 30:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            processed += 1

            if kind == "refresh":
                if self._visible:
                    self._refresh_sessions()
            elif kind == "toggle":
                if self._visible:
                    self._hide_overlay()
                else:
                    self._show_overlay(focus_input=True)
            elif kind == "show":
                self._show_overlay(focus_input=bool(payload))
            elif kind == "hide":
                self._hide_overlay()
            elif kind == "ws_clients":
                self._ws_clients = int(payload)
                if self._bridge_badge:
                    color = ACCENT_GREEN if self._ws_clients > 0 else ACCENT_AMBER
                    self._bridge_badge.configure(
                        text=f"● Bridge :{self.bridge_port} ({self._ws_clients} ext)",
                        fg=color,
                    )
            elif kind == "pill":
                self._show_pill(
                    payload["text"],
                    accent=payload.get("accent", ACCENT_CYAN),
                    auto_hide_ms=payload.get("auto_hide_ms"),
                    click_session=payload.get("click_session"),
                )
            elif kind == "hide_pill":
                self._hide_pill()
            elif kind == "feedback":
                txt, col = payload
                if self._feedback_label:
                    self._feedback_label.configure(text=txt[:72], fg=col)
            elif kind == "stop":
                self._root.quit()
                return

        self._root.after(40, self._drain_events)
