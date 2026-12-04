from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional, Set

logger = logging.getLogger(__name__)

try:
    from pynput import keyboard as pynput_keyboard  # type: ignore
except ImportError:
    pynput_keyboard = None  # type: ignore


def _normalize_key(key) -> str:
    if pynput_keyboard is None:
        return ""
    Key = pynput_keyboard.Key
    if key in (Key.alt, Key.alt_l, Key.alt_r, Key.alt_gr):
        return "alt"
    if key in (Key.ctrl, Key.ctrl_l, Key.ctrl_r):
        return "ctrl"
    if key in (Key.shift, Key.shift_l, Key.shift_r):
        return "shift"
    if key == Key.space:
        return "space"
    if key == Key.esc:
        return "esc"
    vk = getattr(key, "vk", None)
    if vk == 0x20:
        return "space"
    if vk in (0x12, 0xA4, 0xA5):
        return "alt"
    if vk in (0x11, 0xA2, 0xA3):
        return "ctrl"
    if vk in (0x10, 0xA0, 0xA1):
        return "shift"
    if vk is not None and 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    char = getattr(key, "char", None)
    if char:
        if char == " ":
            return "space"
        return str(char).lower()
    name = getattr(key, "name", None)
    return str(name).lower() if name else ""


class GlobalHotkeyManager:
    """Global Windows hotkey listener via pynput.

    - Hold `Alt+Space`: push-to-talk AgentSwitch voice router (press starts, release stops)
    - Press `Alt+D`: trigger the currently active Agent's own native voice input
    - Press `Ctrl+Shift+Space`: toggle Mission Control overlay
    """

    def __init__(
        self,
        *,
        on_ptt_start: Callable[[], None],
        on_ptt_stop: Callable[[], None],
        on_toggle_overlay: Callable[[], None],
        on_native_voice: Optional[Callable[[], None]] = None,
    ) -> None:
        self.on_ptt_start = on_ptt_start
        self.on_ptt_stop = on_ptt_stop
        self.on_toggle_overlay = on_toggle_overlay
        self.on_native_voice = on_native_voice

        self.available = pynput_keyboard is not None
        self.reason = "" if self.available else "pynput not installed (pip install pynput)"

        self._listener = None
        self._lock = threading.Lock()
        self._pressed: Set[str] = set()
        self._ptt_active = False
        self._last_toggle_ts = 0.0
        self._last_native_voice_ts = 0.0

    def start(self) -> bool:
        if not self.available:
            logger.info("GlobalHotkeyManager disabled: %s", self.reason)
            return False
        if self._listener is not None:
            return True
        try:
            self._listener = pynput_keyboard.Listener(
                on_press=self._on_press,
                on_release=self._on_release,
            )
            self._listener.daemon = True
            self._listener.start()
            logger.info(
                "Global hotkeys active: Hold Alt+Space (Switch), Alt+D (App Native Voice), Ctrl+Shift+Space (Toggle)"
            )
            return True
        except Exception as exc:
            logger.warning("Failed to start pynput hotkey listener: %s", exc)
            self.available = False
            self.reason = str(exc)
            return False

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    def _on_press(self, key) -> None:
        name = _normalize_key(key)
        if not name:
            return
        trigger_ptt_start = False
        trigger_toggle = False
        trigger_native_voice = False
        now = time.time()

        with self._lock:
            self._pressed.add(name)
            has_ctrl = "ctrl" in self._pressed
            has_shift = "shift" in self._pressed
            has_alt = "alt" in self._pressed
            has_space = "space" in self._pressed
            has_d = "d" in self._pressed

            if has_ctrl and has_shift and has_space:
                if now - self._last_toggle_ts > 0.35:
                    self._last_toggle_ts = now
                    trigger_toggle = True
            elif has_alt and has_space and not has_ctrl and not has_shift:
                if not self._ptt_active:
                    self._ptt_active = True
                    trigger_ptt_start = True
            elif has_alt and has_d and not has_ctrl and not has_shift and not self._ptt_active:
                if self.on_native_voice is not None and (now - self._last_native_voice_ts > 0.45):
                    self._last_native_voice_ts = now
                    trigger_native_voice = True

        if trigger_toggle:
            threading.Thread(target=self._safe_call, args=(self.on_toggle_overlay,), daemon=True).start()
        elif trigger_ptt_start:
            threading.Thread(target=self._safe_call, args=(self.on_ptt_start,), daemon=True).start()
        elif trigger_native_voice and self.on_native_voice is not None:
            threading.Thread(target=self._safe_call, args=(self.on_native_voice,), daemon=True).start()

    def _on_release(self, key) -> None:
        name = _normalize_key(key)
        if not name:
            return
        trigger_ptt_stop = False

        with self._lock:
            self._pressed.discard(name)
            if self._ptt_active and name in ("alt", "space"):
                self._ptt_active = False
                trigger_ptt_stop = True

        if trigger_ptt_stop:
            threading.Thread(target=self._safe_call, args=(self.on_ptt_stop,), daemon=True).start()

    @staticmethod
    def _safe_call(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            logger.exception("Global hotkey callback error")
