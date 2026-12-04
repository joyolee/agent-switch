from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from typing import Callable, Optional, Set, Tuple

logger = logging.getLogger(__name__)

try:
    from pynput import keyboard as pynput_keyboard  # type: ignore
except ImportError:
    pynput_keyboard = None  # type: ignore

# Win32 keyboard hook messages & virtual key codes
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_PRESS_MSGS = {_WM_KEYDOWN, _WM_SYSKEYDOWN}
_RELEASE_MSGS = {_WM_KEYUP, _WM_SYSKEYUP}

_VK_ALT = {0x12, 0xA4, 0xA5}
_VK_CTRL = {0x11, 0xA2, 0xA3}
_VK_SHIFT = {0x10, 0xA0, 0xA1}
_VK_MENU_MASK = 0xE8  # Unassigned VK used to suppress Alt-release menu bar focus on Windows
_KEYEVENTF_KEYUP = 0x0002

_NAME_TO_VK = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "esc": 0x1B,
    "grave": 0xC0,
    "`": 0xC0,
    "~": 0xC0,
    "caps_lock": 0x14,
    "capslock": 0x14,
    "right_ctrl": 0xA3,
    "rctrl": 0xA3,
    "right_alt": 0xA5,
    "ralt": 0xA5,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    _NAME_TO_VK[_c] = ord(_c.upper())
for _d in "0123456789":
    _NAME_TO_VK[_d] = ord(_d)


def parse_hotkey_spec(spec: str) -> Tuple[Set[str], str]:
    """Parse a hotkey string like 'alt+space', 'ctrl+shift+space', or 'right_ctrl'.

    Returns `(modifiers, trigger_key)` where modifiers is a subset of `{'alt', 'ctrl', 'shift'}`.
    """
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    mods: Set[str] = set()
    trigger = ""
    for p in parts:
        if p in ("alt", "lalt"):
            mods.add("alt")
        elif p in ("ctrl", "control", "lctrl"):
            mods.add("ctrl")
        elif p in ("shift", "lshift", "rshift"):
            mods.add("shift")
        else:
            trigger = p
    # If single key like "right_ctrl" or "f8", trigger is that key and mods is empty
    return mods, trigger


def _mask_windows_alt_menu() -> None:
    """Prevent Windows / Electron apps from focusing the top menu bar when Alt is released."""
    if sys.platform != "win32":
        return
    try:
        u32 = ctypes.windll.user32
        u32.keybd_event(_VK_MENU_MASK, 0, 0, 0)
        u32.keybd_event(_VK_MENU_MASK, 0, _KEYEVENTF_KEYUP, 0)
    except Exception:
        pass


def _vk_to_name(vk: int) -> str:
    if vk in _VK_ALT:
        return "right_alt" if vk == 0xA5 else "alt"
    if vk in _VK_CTRL:
        return "right_ctrl" if vk == 0xA3 else "ctrl"
    if vk in _VK_SHIFT:
        return "shift"
    if vk == 0x20:
        return "space"
    if vk == 0x1B:
        return "esc"
    if vk == 0xC0:
        return "grave"
    if vk == 0x14:
        return "caps_lock"
    if 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x7B:
        return f"f{vk - 0x6F}"
    return ""


def _normalize_key(key) -> str:
    if pynput_keyboard is None:
        return ""
    Key = pynput_keyboard.Key
    if key == Key.alt_r or key == Key.alt_gr:
        return "right_alt"
    if key in (Key.alt, Key.alt_l):
        return "alt"
    if key == Key.ctrl_r:
        return "right_ctrl"
    if key in (Key.ctrl, Key.ctrl_l):
        return "ctrl"
    if key in (Key.shift, Key.shift_l, Key.shift_r):
        return "shift"
    if key == Key.space:
        return "space"
    if key == Key.esc:
        return "esc"
    if key == Key.caps_lock:
        return "caps_lock"
    vk = getattr(key, "vk", None)
    if vk is not None:
        mapped = _vk_to_name(int(vk))
        if mapped:
            return mapped
    char = getattr(key, "char", None)
    if char:
        if char == " ":
            return "space"
        return str(char).lower()
    name = getattr(key, "name", None)
    return str(name).lower() if name else ""


def _effective_mods(pressed: Set[str]) -> Set[str]:
    mods: Set[str] = set()
    if "alt" in pressed or "right_alt" in pressed:
        mods.add("alt")
    if "ctrl" in pressed or "right_ctrl" in pressed:
        mods.add("ctrl")
    if "shift" in pressed:
        mods.add("shift")
    return mods


class GlobalHotkeyManager:
    """Global Windows hotkey listener via pynput with silent Win32 key-suppression.

    Suppresses matched hotkey events at the Win32 WH_KEYBOARD_LL hook level so:
    - Holding `Alt+Space` NEVER opens the Windows System Menu or plays headphone error chimes.
    - Pressing `Alt+D` NEVER hijacks Chrome's address bar or Electron's menu bar.
    - All three hotkeys are customizable via `config.toml` (`[hotkeys]`).
    """

    def __init__(
        self,
        *,
        on_ptt_start: Callable[[], None],
        on_ptt_stop: Callable[[], None],
        on_toggle_overlay: Callable[[], None],
        on_native_voice: Optional[Callable[[], None]] = None,
        ptt_spec: str = "alt+space",
        toggle_spec: str = "ctrl+shift+space",
        native_voice_spec: str = "alt+d",
    ) -> None:
        self.on_ptt_start = on_ptt_start
        self.on_ptt_stop = on_ptt_stop
        self.on_toggle_overlay = on_toggle_overlay
        self.on_native_voice = on_native_voice

        self.ptt_spec = ptt_spec
        self.toggle_spec = toggle_spec
        self.native_voice_spec = native_voice_spec

        self._ptt_mods, self._ptt_key = parse_hotkey_spec(ptt_spec)
        self._toggle_mods, self._toggle_key = parse_hotkey_spec(toggle_spec)
        self._voice_mods, self._voice_key = parse_hotkey_spec(native_voice_spec)

        self.available = pynput_keyboard is not None
        self.reason = "" if self.available else "pynput not installed (pip install pynput)"

        self._listener = None
        self._lock = threading.Lock()
        self._pressed: Set[str] = set()
        self._hook_pressed: Set[str] = set()
        self._ptt_active = False
        self._alt_used_for_hotkey = False
        self._suppressed_vks: Set[int] = set()
        self._last_toggle_ts = 0.0
        self._last_native_voice_ts = 0.0

    def _matches_spec(
        self,
        key_name: str,
        pressed_set: Set[str],
        spec_mods: Set[str],
        spec_key: str,
    ) -> bool:
        if not spec_key:
            return False
        if not spec_mods:
            # Single-key trigger (e.g. "right_ctrl" or "f8")
            return key_name == spec_key
        if key_name != spec_key:
            return False
        return _effective_mods(pressed_set) == spec_mods

    def _win32_event_filter(self, msg: int, data) -> bool:
        """Low-level Win32 hook filter: dispatches matched hotkeys and swallows them from Windows.

        NOTE: `Listener.suppress_event()` works by raising `SystemHook.SuppressException`, which
        skips pynput's `on_press`/`on_release` callbacks for that key. Therefore we dispatch our
        action cleanly in a background thread RIGHT BEFORE calling `suppress_event()`.
        """
        vk = int(getattr(data, "vkCode", 0))
        if vk == _VK_MENU_MASK:
            return True

        name = _vk_to_name(vk)
        if not name:
            return True

        now = time.time()

        if msg in _PRESS_MSGS:
            trigger_toggle = False
            trigger_ptt_start = False
            trigger_native_voice = False
            should_suppress = False

            with self._lock:
                self._hook_pressed.add(name)
                if self._matches_spec(name, self._hook_pressed, self._toggle_mods, self._toggle_key):
                    should_suppress = True
                    if now - self._last_toggle_ts > 0.35:
                        self._last_toggle_ts = now
                        trigger_toggle = True
                elif self._matches_spec(name, self._hook_pressed, self._ptt_mods, self._ptt_key):
                    should_suppress = True
                    if not self._ptt_active:
                        self._ptt_active = True
                        trigger_ptt_start = True
                elif self._ptt_active and name == self._ptt_key:
                    # Swallow OS key-repeat while holding PTT key
                    should_suppress = True
                elif (
                    self.on_native_voice is not None
                    and not self._ptt_active
                    and self._matches_spec(name, self._hook_pressed, self._voice_mods, self._voice_key)
                ):
                    should_suppress = True
                    if now - self._last_native_voice_ts > 0.45:
                        self._last_native_voice_ts = now
                        trigger_native_voice = True

                if should_suppress:
                    self._suppressed_vks.add(vk)
                    if "alt" in _effective_mods(self._hook_pressed):
                        self._alt_used_for_hotkey = True

            if trigger_toggle:
                threading.Thread(target=self._safe_call, args=(self.on_toggle_overlay,), daemon=True).start()
            elif trigger_ptt_start:
                threading.Thread(target=self._safe_call, args=(self.on_ptt_start,), daemon=True).start()
            elif trigger_native_voice and self.on_native_voice is not None:
                threading.Thread(target=self._safe_call, args=(self.on_native_voice,), daemon=True).start()

            if should_suppress and self._listener is not None:
                self._listener.suppress_event()
            return True

        if msg in _RELEASE_MSGS:
            trigger_ptt_stop = False
            should_suppress = False
            mask_alt = False

            with self._lock:
                self._hook_pressed.discard(name)
                if self._ptt_active:
                    released_trigger = name == self._ptt_key
                    missing_mod = not self._ptt_mods.issubset(_effective_mods(self._hook_pressed))
                    if released_trigger or missing_mod:
                        self._ptt_active = False
                        trigger_ptt_stop = True

                if vk in self._suppressed_vks:
                    self._suppressed_vks.discard(vk)
                    should_suppress = True

                if vk in _VK_ALT and self._alt_used_for_hotkey:
                    self._alt_used_for_hotkey = False
                    mask_alt = True

            if trigger_ptt_stop:
                threading.Thread(target=self._safe_call, args=(self.on_ptt_stop,), daemon=True).start()
            if mask_alt:
                threading.Thread(target=_mask_windows_alt_menu, daemon=True).start()
            if should_suppress and self._listener is not None:
                self._listener.suppress_event()
            return True

        return True

    def start(self) -> bool:
        if not self.available:
            logger.info("GlobalHotkeyManager disabled: %s", self.reason)
            return False
        if self._listener is not None:
            return True
        try:
            if sys.platform == "win32":
                # On Windows, _win32_event_filter handles both dispatch AND silent suppression
                self._listener = pynput_keyboard.Listener(
                    on_press=lambda _k: None,
                    on_release=lambda _k: None,
                    win32_event_filter=self._win32_event_filter,
                )
            else:
                self._listener = pynput_keyboard.Listener(
                    on_press=self._on_press,
                    on_release=self._on_release,
                )
            self._listener.daemon = True
            self._listener.start()
            logger.info(
                "Global hotkeys active (silent suppression): Hold %s (Switch), %s (App Voice), %s (Toggle)",
                self.ptt_spec,
                self.native_voice_spec,
                self.toggle_spec,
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

            if self._matches_spec(name, self._pressed, self._toggle_mods, self._toggle_key):
                if now - self._last_toggle_ts > 0.35:
                    self._last_toggle_ts = now
                    trigger_toggle = True
            elif self._matches_spec(name, self._pressed, self._ptt_mods, self._ptt_key):
                if not self._ptt_active:
                    self._ptt_active = True
                    trigger_ptt_start = True
            elif (
                self.on_native_voice is not None
                and not self._ptt_active
                and self._matches_spec(name, self._pressed, self._voice_mods, self._voice_key)
            ):
                if now - self._last_native_voice_ts > 0.45:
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
            if self._ptt_active:
                released_trigger = name == self._ptt_key
                missing_mod = not self._ptt_mods.issubset(_effective_mods(self._pressed))
                if released_trigger or missing_mod:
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
