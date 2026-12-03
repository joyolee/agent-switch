from __future__ import annotations

from .windows import (
    WindowInfo,
    WindowsController,
    WindowsWindowWatcher,
    classify_desktop_process,
    make_desktop_canonical_url,
)

__all__ = [
    "WindowInfo",
    "WindowsController",
    "WindowsWindowWatcher",
    "classify_desktop_process",
    "make_desktop_canonical_url",
]
