from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import logging
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# Built-in keyword priorities per provider (higher score = preferred dictation button)
_DEFAULT_HIGH_KEYWORDS: Tuple[str, ...] = (
    "dictate",
    "dictation",
    "start dictation",
    "stop dictation",
    "voice input",
    "speech to text",
    "听写",
    "语音输入",
    "开始语音",
    "spracheingabe",
    "diktieren",
)

_DEFAULT_MED_KEYWORDS: Tuple[str, ...] = (
    "microphone",
    "mic",
    "麦克风",
    "话筒",
    "mikrofon",
    "record voice",
    "录音",
    "语音",
    "按住说话",
    "说话",
)

_DEFAULT_LOW_KEYWORDS: Tuple[str, ...] = (
    "voice",
    "speech",
    "audio input",
)

_EXCLUDE_KEYWORDS: Tuple[str, ...] = (
    "read aloud",
    "朗读",
    "voice settings",
    "语音设置",
    "audio settings",
    "sound settings",
    "volume",
    "音量",
    "mute",
    "静音",
    "unmute",
    "speaker",
    "扬声器",
    "voice mode",
    "voice call",
    "语音通话",
    "实时语音",
)

PROVIDER_VOICE_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "chatgpt": ("dictate", "dictate button", "start dictation", "听写", "语音输入", "microphone", "语音"),
    "claude": ("dictate", "voice input", "microphone", "语音输入", "听写", "麦克风", "语音"),
    "cursor": ("start dictation", "use voice", "dictate", "voice chat", "voice", "microphone", "语音", "听写"),
    "vscode": ("start dictation", "use voice", "dictate", "voice chat", "voice", "microphone", "语音", "听写"),
    "antigravity": ("start dictation", "use voice", "dictate", "voice", "microphone", "语音", "听写", "麦克风"),
}

_CLICKABLE_CONTROL_TYPES = {
    "ButtonControl",
    "ToggleButtonControl",
    "CheckBoxControl",
    "MenuItemControl",
    "HyperlinkControl",
    "CustomControl",
    "SplitButtonControl",
    "Button",
}

_VK_MAP: Dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "lwin": 0x5B,
    "meta": 0x5B,
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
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
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    _VK_MAP[_d] = ord(_d)

KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


@dataclass
class VoiceTriggerResult:
    ok: bool
    method: str  # "extension_dom" | "uia_invoke" | "uia_click" | "hotkey" | "relative_click" | "win_h" | "not_found" | "error"
    message: str
    provider: str = ""
    matched_label: str = ""
    latency_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "method": self.method,
            "message": self.message,
            "provider": self.provider,
            "matched_label": self.matched_label,
            "latency_ms": round(self.latency_ms, 2),
        }


def score_voice_button_label(
    label: str,
    automation_id: str = "",
    *,
    help_text: str = "",
    aria_props: str = "",
    custom_keywords: Optional[Sequence[str]] = None,
    provider: str = "",
) -> float:
    """Score how likely a UI control is the app's native voice dictation button."""
    combined = f"{label or ''} {automation_id or ''} {help_text or ''} {aria_props or ''}".strip().lower()
    if not combined:
        return 0.0

    # Reject non-dictation audio controls (read aloud, settings, mute, voice calls)
    for bad in _EXCLUDE_KEYWORDS:
        if bad in combined:
            return -10.0

    score = 0.0
    if custom_keywords:
        for idx, kw in enumerate(custom_keywords):
            k = kw.strip().lower()
            if k and k in combined:
                # Earlier custom keywords have higher preference
                score = max(score, 15.0 - min(4.0, idx * 0.5))

    for kw in PROVIDER_VOICE_KEYWORDS.get(provider.lower(), ()):
        if kw in combined:
            score = max(score, 11.0)

    for kw in _DEFAULT_HIGH_KEYWORDS:
        if kw in combined:
            score = max(score, 10.0)
    for kw in _DEFAULT_MED_KEYWORDS:
        if kw in combined:
            score = max(score, 7.0)
    for kw in _DEFAULT_LOW_KEYWORDS:
        if kw in combined:
            score = max(score, 4.0)

    # Prefer concise button labels over long paragraphs containing the word "voice"
    if score > 0 and len(label or "") > 45:
        score *= 0.4
    return score


def parse_trigger_rule(rule: str) -> Tuple[str, str]:
    """Parse a [voice_triggers] rule string into `(mode, value)`."""
    raw = (rule or "").strip()
    if not raw:
        return "", ""
    if ":" in raw:
        mode, value = raw.split(":", 1)
        return mode.strip().lower(), value.strip()
    return "uia", raw


def _wait_alt_release(max_wait_sec: float = 0.25) -> None:
    """Wait briefly until the user lifts Alt after pressing Alt+D so clicks/hotkeys are clean."""
    if sys.platform != "win32":
        return
    try:
        u32 = ctypes.windll.user32
        deadline = time.perf_counter() + max_wait_sec
        while time.perf_counter() < deadline:
            # High-order bit indicates key is currently down
            if (u32.GetAsyncKeyState(0x12) & 0x8000) == 0:
                break
            time.sleep(0.015)
    except Exception:
        pass


def send_windows_hotkey(combo: str) -> bool:
    """Send a Windows keyboard shortcut like 'win+h' or 'ctrl+alt+v' via user32.keybd_event."""
    if sys.platform != "win32":
        return False
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    vks = [_VK_MAP.get(p) for p in parts]
    if not vks or any(v is None for v in vks):
        logger.warning("Invalid hotkey combo: %r", combo)
        return False

    _wait_alt_release()
    u32 = ctypes.windll.user32
    vk_list = [int(v) for v in vks if v is not None]
    try:
        for vk in vk_list:
            u32.keybd_event(vk, 0, 0, 0)
            time.sleep(0.012)
        for vk in reversed(vk_list):
            u32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
            time.sleep(0.012)
        return True
    except Exception as exc:
        logger.warning("send_windows_hotkey(%r) failed: %s", combo, exc)
        return False


def click_screen_point(x: int, y: int, *, restore_cursor: bool = True) -> bool:
    """Click a screen coordinate on Windows, optionally restoring cursor position."""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    _wait_alt_release()
    u32 = ctypes.windll.user32
    old_pt = wintypes.POINT()
    had_old = bool(u32.GetCursorPos(ctypes.byref(old_pt)))
    try:
        u32.SetCursorPos(int(x), int(y))
        time.sleep(0.015)
        u32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.015)
        u32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        if restore_cursor and had_old:
            time.sleep(0.02)
            u32.SetCursorPos(old_pt.x, old_pt.y)
        return True
    except Exception as exc:
        logger.warning("click_screen_point(%d, %d) failed: %s", x, y, exc)
        return False


def click_relative_window(hwnd: int, x_pct: float, y_pct: float) -> bool:
    """Click a fractional (0..1, 0..1) coordinate inside a Windows HWND bounding rect."""
    if sys.platform != "win32" or not hwnd:
        return False
    from ctypes import wintypes

    rect = wintypes.RECT()
    u32 = ctypes.windll.user32
    if not u32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return False
    x = int(rect.left + width * max(0.01, min(0.99, x_pct)))
    y = int(rect.top + height * max(0.01, min(0.99, y_pct)))
    return click_screen_point(x, y, restore_cursor=True)


class NativeVoiceTrigger:
    """Triggers the active desktop Agent's own built-in voice input via UIA or hotkey."""

    def __init__(
        self,
        *,
        uia_max_depth: int = 16,
        uia_timeout_sec: float = 2.0,
        fallback_win_h: bool = False,
    ) -> None:
        self.available = sys.platform == "win32"
        self.uia_max_depth = max(4, int(uia_max_depth))
        self.uia_timeout_sec = max(0.5, float(uia_timeout_sec))
        self.fallback_win_h = bool(fallback_win_h)
        try:
            import uiautomation  # type: ignore  # noqa: F401

            self.has_uia_pkg = True
        except ImportError:
            self.has_uia_pkg = False

    def inspect_window_buttons(self, hwnd: int, *, limit: int = 40) -> List[Dict[str, Any]]:
        """List visible clickable buttons in `hwnd` for diagnosing custom [voice_triggers]."""
        if not self.available or not hwnd:
            return []
        if self.has_uia_pkg:
            return self._inspect_with_uia_pkg(hwnd, limit=limit)
        return self._inspect_with_powershell_uia(hwnd, limit=limit)

    def trigger_desktop(
        self,
        hwnd: int,
        provider: str,
        *,
        custom_rule: str = "",
    ) -> VoiceTriggerResult:
        t0 = time.perf_counter()
        if not self.available or not hwnd:
            return VoiceTriggerResult(
                ok=False,
                method="error",
                message="Desktop native voice trigger requires an active Windows window.",
                provider=provider,
            )

        mode, value = parse_trigger_rule(custom_rule)

        # 1. Explicit hotkey rule (e.g. "hotkey:ctrl+alt+v" or "hotkey:win+h")
        if mode == "hotkey" and value:
            ok = send_windows_hotkey(value)
            return VoiceTriggerResult(
                ok=ok,
                method="hotkey",
                message=f"Sent {value} to {provider}" if ok else f"Failed sending {value}",
                provider=provider,
                matched_label=value,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 2. Explicit relative window click rule (e.g. "click:0.92,0.88")
        if mode == "click" and "," in value:
            try:
                xs, ys = value.split(",", 1)
                ok = click_relative_window(hwnd, float(xs.strip()), float(ys.strip()))
                return VoiceTriggerResult(
                    ok=ok,
                    method="relative_click",
                    message=f"Clicked voice button in {provider}" if ok else f"Relative click failed for {provider}",
                    provider=provider,
                    matched_label=value,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            except ValueError:
                pass

        # 3. Windows UI Automation button discovery & direct InvokePattern trigger
        custom_keywords = (
            [k.strip() for k in value.replace("，", ",").split(",") if k.strip()]
            if mode == "uia" and value
            else None
        )
        res = self._trigger_via_uia(hwnd, provider, custom_keywords=custom_keywords)
        res.latency_ms = (time.perf_counter() - t0) * 1000.0
        if res.ok:
            return res

        # 4. Optional Windows native Win+H fallback (only when explicitly enabled in config)
        if self.fallback_win_h:
            ok = send_windows_hotkey("win+h")
            return VoiceTriggerResult(
                ok=ok,
                method="win_h",
                message=f"Triggered Windows Win+H dictation in {provider}" if ok else "Win+H fallback failed",
                provider=provider,
                matched_label="win+h",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        return res

    def _trigger_via_uia(
        self,
        hwnd: int,
        provider: str,
        *,
        custom_keywords: Optional[Sequence[str]] = None,
    ) -> VoiceTriggerResult:
        if self.has_uia_pkg:
            return self._trigger_with_uia_pkg(hwnd, provider, custom_keywords=custom_keywords)
        return self._trigger_with_powershell_uia(hwnd, provider, custom_keywords=custom_keywords)

    def _collect_uia_buttons_fast(self, auto_mod: Any, hwnd: int) -> List[Any]:
        """Use native C++ IUIAutomationElement.FindAll(TreeScope_Descendants) to find ALL buttons
        across arbitrarily deep Electron/Chromium/WinUI windows (Cursor, Antigravity, ChatGPT, Claude)
        in tens of milliseconds without hitting Python BFS node caps.
        """
        root = auto_mod.ControlFromHandle(hwnd)
        if not root or not getattr(root, "Element", None):
            return []

        uia = auto_mod.uiautomation._AutomationClient.instance().IUIAutomation
        prop_ct = auto_mod.PropertyId.ControlTypeProperty
        cond = uia.CreatePropertyCondition(prop_ct, auto_mod.ControlType.ButtonControl)
        for extra_ct in (
            auto_mod.ControlType.CheckBoxControl,
            auto_mod.ControlType.MenuItemControl,
            auto_mod.ControlType.SplitButtonControl,
        ):
            cond = uia.CreateOrCondition(cond, uia.CreatePropertyCondition(prop_ct, extra_ct))

        # TreeScope_Descendants = 4
        arr = root.Element.FindAll(4, cond)
        if not arr:
            return []
        count = int(arr.Length)
        return [arr.GetElement(i) for i in range(count)]

    def _trigger_with_uia_pkg(
        self,
        hwnd: int,
        provider: str,
        *,
        custom_keywords: Optional[Sequence[str]] = None,
    ) -> VoiceTriggerResult:
        import uiautomation as auto  # type: ignore

        best_score = 0.0
        best_el = None
        best_label = ""
        best_rect = None

        try:
            with auto.UIAutomationInitializerInThread():
                elements = self._collect_uia_buttons_fast(auto, hwnd)
                if not elements:
                    return VoiceTriggerResult(
                        ok=False,
                        method="not_found",
                        message=f"Could not find UI buttons for {provider}",
                        provider=provider,
                    )

                for el in elements:
                    try:
                        if not el.CurrentIsEnabled or el.CurrentIsOffscreen:
                            continue
                        name = (el.CurrentName or "").strip()
                        aid = (el.CurrentAutomationId or "").strip()
                        htext = (el.CurrentHelpText or "").strip()
                        aria = (el.CurrentAriaProperties or "").strip()
                    except Exception:
                        continue

                    sc = score_voice_button_label(
                        name,
                        aid,
                        help_text=htext,
                        aria_props=aria,
                        custom_keywords=custom_keywords,
                        provider=provider,
                    )
                    if sc <= best_score:
                        continue

                    try:
                        rect = el.CurrentBoundingRectangle
                        width = rect.right - rect.left
                        height = rect.bottom - rect.top
                        if width <= 0 or height <= 0:
                            continue
                    except Exception:
                        continue

                    best_score = sc
                    best_el = el
                    best_label = name or htext or aid or "voice"
                    best_rect = rect
                    if best_score >= 14.0:
                        break

                if best_el is None:
                    sample_names: List[str] = []
                    for el in elements:
                        try:
                            if el.CurrentIsOffscreen:
                                continue
                            nm = (el.CurrentName or el.CurrentHelpText or el.CurrentAutomationId or "").strip()
                            if nm and nm not in sample_names:
                                sample_names.append(nm[:32])
                            if len(sample_names) >= 12:
                                break
                        except Exception:
                            pass
                    logger.info(
                        "No voice button matched in %s (%d buttons). Sample visible buttons: %s",
                        provider,
                        len(elements),
                        sample_names,
                    )
                    return VoiceTriggerResult(
                        ok=False,
                        method="not_found",
                        message=(
                            f"No native voice button detected in {provider} ({len(elements)} buttons scanned). "
                            "Check console log or GET /voice/inspect."
                        ),
                        provider=provider,
                    )

                # 1. Prefer native UIA InvokePattern (zero mouse movement, ignores Alt modifier)
                try:
                    ctrl = auto.Control.CreateControlFromElement(best_el)
                    inv = ctrl.GetInvokePattern()
                    if inv is not None:
                        inv.Invoke()
                        return VoiceTriggerResult(
                            ok=True,
                            method="uia_invoke",
                            message=f"Started {provider} voice ({best_label})",
                            provider=provider,
                            matched_label=best_label,
                        )
                except Exception:
                    pass

                # 2. TogglePattern fallback
                try:
                    ctrl = auto.Control.CreateControlFromElement(best_el)
                    tog = ctrl.GetTogglePattern()
                    if tog is not None:
                        tog.Toggle()
                        return VoiceTriggerResult(
                            ok=True,
                            method="uia_invoke",
                            message=f"Toggled {provider} voice ({best_label})",
                            provider=provider,
                            matched_label=best_label,
                        )
                except Exception:
                    pass

                # 3. Bounding-box click fallback (restores cursor)
                if best_rect is not None:
                    cx = int((best_rect.left + best_rect.right) / 2)
                    cy = int((best_rect.top + best_rect.bottom) / 2)
                    if click_screen_point(cx, cy, restore_cursor=True):
                        return VoiceTriggerResult(
                            ok=True,
                            method="uia_click",
                            message=f"Clicked {provider} voice ({best_label})",
                            provider=provider,
                            matched_label=best_label,
                        )

                return VoiceTriggerResult(
                    ok=False,
                    method="error",
                    message=f"Found '{best_label}' in {provider} but could not invoke it.",
                    provider=provider,
                    matched_label=best_label,
                )
        except Exception as exc:
            logger.warning("UIA voice trigger error for %s: %s", provider, exc)
            return VoiceTriggerResult(
                ok=False,
                method="error",
                message=f"UIA error for {provider}: {exc}",
                provider=provider,
            )

    def _inspect_with_uia_pkg(self, hwnd: int, *, limit: int = 60) -> List[Dict[str, Any]]:
        import uiautomation as auto  # type: ignore

        found: List[Dict[str, Any]] = []
        try:
            with auto.UIAutomationInitializerInThread():
                elements = self._collect_uia_buttons_fast(auto, hwnd)
                for el in elements:
                    try:
                        if el.CurrentIsOffscreen:
                            continue
                        name = (el.CurrentName or "").strip()
                        aid = (el.CurrentAutomationId or "").strip()
                        htext = (el.CurrentHelpText or "").strip()
                        aria = (el.CurrentAriaProperties or "").strip()
                        rect = el.CurrentBoundingRectangle
                        if (name or aid or htext) and (rect.right - rect.left) > 0 and (rect.bottom - rect.top) > 0:
                            found.append(
                                {
                                    "name": name,
                                    "automation_id": aid,
                                    "help_text": htext,
                                    "score": round(
                                        score_voice_button_label(name, aid, help_text=htext, aria_props=aria),
                                        2,
                                    ),
                                    "rect": [rect.left, rect.top, rect.right, rect.bottom],
                                }
                            )
                    except Exception:
                        pass
        except Exception as exc:
            logger.debug("UIA inspect failed: %s", exc)
        found.sort(key=lambda x: x["score"], reverse=True)
        return found[:limit]

    def _inspect_with_powershell_uia(self, hwnd: int, *, limit: int = 40) -> List[Dict[str, Any]]:
        """Pure-stdlib fallback using .NET System.Windows.Automation in PowerShell."""
        ps = (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName UIAutomationClient; "
            f"$el = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{int(hwnd)}); "
            "if (-not $el) { '[]'; exit 0 }; "
            "$cond = New-Object System.Windows.Automation.PropertyCondition("
            "[System.Windows.Automation.AutomationElement]::ControlTypeProperty, "
            "[System.Windows.Automation.ControlType]::Button); "
            "$btns = $el.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond); "
            "$out = @(); "
            "foreach ($b in $btns) { "
            "  $n = $b.Current.Name; $id = $b.Current.AutomationId; "
            "  if ($n -or $id) { "
            "    $r = $b.Current.BoundingRectangle; "
            "    $out += @{ name=$n; automation_id=$id; control_type='Button'; "
            "      rect=@([int]$r.Left,[int]$r.Top,[int]$r.Right,[int]$r.Bottom) } "
            "  } "
            f"  if ($out.Count -ge {int(limit)}) {{ break }} "
            "}; $out | ConvertTo-Json -Compress"
        )
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(4.0, self.uia_timeout_sec + 2.0),
                creationflags=creationflags,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if isinstance(data, dict):
                    data = [data]
                for item in data:
                    item["score"] = round(
                        score_voice_button_label(item.get("name", ""), item.get("automation_id", "")),
                        2,
                    )
                data.sort(key=lambda x: x["score"], reverse=True)
                return data
        except Exception as exc:
            logger.debug("PowerShell UIA inspect failed: %s", exc)
        return []

    def _trigger_with_powershell_uia(
        self,
        hwnd: int,
        provider: str,
        *,
        custom_keywords: Optional[Sequence[str]] = None,
    ) -> VoiceTriggerResult:
        buttons = self._inspect_with_powershell_uia(hwnd, limit=80)
        best = None
        best_sc = 0.0
        for b in buttons:
            sc = score_voice_button_label(
                b.get("name", ""),
                b.get("automation_id", ""),
                custom_keywords=custom_keywords,
                provider=provider,
            )
            if sc > best_sc:
                best_sc = sc
                best = b
        if not best:
            return VoiceTriggerResult(
                ok=False,
                method="not_found",
                message=f"No native voice button detected in {provider}.",
                provider=provider,
            )
        rect = best.get("rect") or []
        if len(rect) == 4 and rect[2] > rect[0] and rect[3] > rect[1]:
            cx = int((rect[0] + rect[2]) / 2)
            cy = int((rect[1] + rect[3]) / 2)
            label = best.get("name") or best.get("automation_id") or "voice"
            if click_screen_point(cx, cy, restore_cursor=True):
                return VoiceTriggerResult(
                    ok=True,
                    method="uia_click",
                    message=f"Clicked {provider} voice ({label})",
                    provider=provider,
                    matched_label=label,
                )
        return VoiceTriggerResult(
            ok=False,
            method="error",
            message=f"Detected voice button in {provider} but bounding rect was empty.",
            provider=provider,
        )
