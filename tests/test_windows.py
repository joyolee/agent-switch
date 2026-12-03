from __future__ import annotations

import sys
import unittest
from unittest.mock import MagicMock

from agent_switch.platform.windows import (
    SW_RESTORE,
    WindowsController,
    classify_desktop_process,
    make_desktop_canonical_url,
)


class TestWindowsController(unittest.TestCase):
    def test_process_classification(self) -> None:
        self.assertEqual(classify_desktop_process("Cursor.exe"), "cursor")
        self.assertEqual(classify_desktop_process(r"C:\Program Files\VSCode\Code.exe"), "vscode")
        self.assertEqual(classify_desktop_process("WindowsTerminal.exe"), "terminal")
        self.assertEqual(classify_desktop_process("powershell.exe"), "powershell")
        self.assertEqual(classify_desktop_process("pwsh.exe"), "powershell")
        self.assertEqual(classify_desktop_process("Obsidian.exe"), "obsidian")
        self.assertEqual(classify_desktop_process("chrome.exe"), "chrome")
        self.assertEqual(classify_desktop_process("msedge.exe"), "edge")
        self.assertIsNone(classify_desktop_process("notepad.exe"))

    def test_desktop_canonical_url(self) -> None:
        u1 = make_desktop_canonical_url("cursor", "app.py - agent_switch - Cursor", 1234)
        self.assertEqual(u1, "win://cursor/agent_switch")
        u2 = make_desktop_canonical_url("terminal", "PowerShell 7", 5678)
        self.assertEqual(u2, "win://terminal/hwnd-5678")

    def test_focus_hwnd_sequence_mocked(self) -> None:
        ctrl = WindowsController.__new__(WindowsController)
        ctrl.available = True
        u32 = MagicMock()
        k32 = MagicMock()

        u32.IsWindow.return_value = 1
        u32.GetForegroundWindow.side_effect = [100, 200]
        u32.IsIconic.return_value = 1
        u32.AttachThreadInput.return_value = 1
        u32.SetForegroundWindow.return_value = 1
        k32.GetCurrentThreadId.return_value = 10

        ctrl._user32 = u32
        ctrl._kernel32 = k32
        ctrl.get_window_pid = MagicMock(side_effect=[(20, 1000), (30, 2000)])

        ok = ctrl.focus_hwnd(200)
        self.assertTrue(ok)
        u32.ShowWindow.assert_called_once_with(200, SW_RESTORE)
        u32.SetForegroundWindow.assert_called_once_with(200)
        # Verify AttachThreadInput attached and cleanly detached
        self.assertEqual(u32.AttachThreadInput.call_count, 4)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only smoke test")
    def test_real_win32_enumeration_smoke(self) -> None:
        ctrl = WindowsController()
        self.assertTrue(ctrl.available)
        # Should run cleanly without raising ctypes errors
        windows = ctrl.enumerate_windows(tracked_only=False)
        self.assertIsInstance(windows, list)


if __name__ == "__main__":
    unittest.main()
