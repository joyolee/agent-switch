from __future__ import annotations

from .voice_trigger import (
    NativeVoiceTrigger,
    VoiceTriggerResult,
    parse_trigger_rule,
    score_voice_button_label,
)
from .windows import (
    WindowInfo,
    WindowsController,
    WindowsWindowWatcher,
    classify_desktop_process,
    is_browser_process,
    make_desktop_canonical_url,
)

__all__ = [
    "NativeVoiceTrigger",
    "VoiceTriggerResult",
    "WindowInfo",
    "WindowsController",
    "WindowsWindowWatcher",
    "classify_desktop_process",
    "is_browser_process",
    "make_desktop_canonical_url",
    "parse_trigger_rule",
    "score_voice_button_label",
]
