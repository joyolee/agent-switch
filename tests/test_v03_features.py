from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agent_switch.app import AgentSwitchApp
from agent_switch.asr.engines import FasterWhisperEngine
from agent_switch.config import (
    AppConfig,
    ServerConfig,
    StoreConfig,
    UIConfig,
    WindowsConfig,
    load_config,
    save_aliases_to_config,
)
from agent_switch.models import INTENT_MINIMIZE, INTENT_SWITCH, STATUS_CLOSED, STATUS_IDLE
from agent_switch.platform.windows import SW_MINIMIZE, WindowInfo, WindowsController
from agent_switch.router import detect_intent


class TestV03Features(unittest.TestCase):
    def test_minimize_intent_multilingual(self) -> None:
        self.assertEqual(detect_intent("阿劳，你可以走了"), INTENT_MINIMIZE)
        self.assertEqual(detect_intent("把 Claude 最小化"), INTENT_MINIMIZE)
        self.assertEqual(detect_intent("Cursor 收起来"), INTENT_MINIMIZE)
        self.assertEqual(detect_intent("minimize Chrome"), INTENT_MINIMIZE)
        self.assertEqual(detect_intent("Claude weg damit"), INTENT_MINIMIZE)
        self.assertEqual(detect_intent("打开阿劳"), INTENT_SWITCH)

    def test_save_aliases_preserves_other_sections_and_comments(self) -> None:
        original = (
            "# Header comment\n"
            "[server]\n"
            'host = "127.0.0.1"\n'
            "port = 18765\n\n"
            "[aliases]\n"
            'chatgpt = ["旧名字"]\n\n'
            "[apps]\n"
            'cursor = "C:\\\\Tools\\\\Cursor.exe"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(original, encoding="utf-8")

            save_aliases_to_config(
                {"chatgpt": ["阿柴", "小记"], "claude": ["小红", "阿劳"]},
                str(cfg_path),
            )
            content = cfg_path.read_text(encoding="utf-8")
            self.assertIn("# Header comment", content)
            self.assertIn("port = 18765", content)
            self.assertIn("[apps]", content)
            self.assertNotIn("旧名字", content)

            reloaded = load_config(str(cfg_path))
            self.assertEqual(reloaded.aliases["chatgpt"], ["阿柴", "小记"])
            self.assertEqual(reloaded.aliases["claude"], ["小红", "阿劳"])
            self.assertEqual(reloaded.apps["cursor"], r"C:\Tools\Cursor.exe")

    def test_minimize_hwnd_win32_call(self) -> None:
        ctrl = WindowsController.__new__(WindowsController)
        ctrl.available = True
        u32 = MagicMock()
        u32.IsWindow.return_value = 1
        ctrl._user32 = u32

        self.assertTrue(ctrl.minimize_hwnd(5555))
        u32.ShowWindow.assert_called_once_with(5555, SW_MINIMIZE)

    def test_app_minimize_tray_wake_and_alias_persistence_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text("[server]\nport = 0\n", encoding="utf-8")
            cfg = AppConfig(
                server=ServerConfig(host="127.0.0.1", port=0),
                store=StoreConfig(db_path=str(Path(tmp) / "v03.db")),
                windows=WindowsConfig(enabled=False),
                ui=UIConfig(enabled=False),
                aliases={
                    "chatgpt": ["阿柴", "小记"],
                    "claude": ["阿劳"],
                    "cursor": ["Arthur"],
                    "antigravity": ["AT"],
                },
                config_path=str(cfg_path),
            )
            app = AgentSwitchApp(cfg, headless=True)
            app.start_background_services()
            try:
                # Seed open Claude desktop window + closed/tray ChatGPT desktop session
                app.store.upsert_session(
                    url="win://claude/hwnd-2222",
                    kind="desktop",
                    provider="claude",
                    title="Claude",
                    hwnd=2222,
                    process_name="claude.exe",
                    status=STATUS_IDLE,
                )
                app.store.upsert_session(
                    url="win://chatgpt/hwnd-1111",
                    kind="desktop",
                    provider="chatgpt",
                    title="ChatGPT",
                    hwnd=None,
                    process_name="ChatGPT.exe",
                    status=STATUS_CLOSED,
                )

                # 1. "阿劳，你可以走了" -> MUST minimize Claude, NOT focus it!
                with patch.object(app.windows, "minimize_hwnd", return_value=True) as mock_min, patch.object(
                    app.windows, "focus_hwnd", return_value=True
                ) as mock_focus:
                    res = app.run_query_command("阿劳，你可以走了")
                    self.assertTrue(res.ok)
                    self.assertEqual(res.action, "minimized_window")
                    mock_min.assert_called_once_with(2222)
                    mock_focus.assert_not_called()

                # 2. "你可以走了" without provider -> minimizes active foreground window
                fg_win = WindowInfo(
                    hwnd=7777, pid=99, process_name="Cursor.exe", title="Cursor", provider="cursor", is_foreground=True
                )
                with patch.object(app.windows, "get_foreground_window_info", return_value=fg_win), patch.object(
                    app.windows, "minimize_hwnd", return_value=True
                ) as mock_min2:
                    res2 = app.run_query_command("你可以走了")
                    self.assertTrue(res2.ok)
                    self.assertEqual(res2.action, "minimized_window")
                    mock_min2.assert_called_once_with(7777)

                # 3. "打开阿柴" when ChatGPT is minimized to tray/closed -> launches/wakes ChatGPT instead of focusing Claude!
                with patch.object(
                    app.windows, "launch_or_wake_provider", return_value=(True, "launched_app")
                ) as mock_launch, patch.object(app.windows, "focus_hwnd", return_value=True) as mock_focus2:
                    res3 = app.run_query_command("打开阿柴")
                    self.assertTrue(res3.ok)
                    self.assertEqual(res3.action, "launched_app")
                    mock_launch.assert_called_once_with("chatgpt", {})
                    mock_focus2.assert_not_called()

                # 4. Live UI alias update persists to config.toml and updates router + ASR hotwords
                info = app.update_aliases({"claude": ["小红", "阿劳"]}, persist=True)
                self.assertIn("小红", info["hotwords"])
                self.assertEqual(app.router.heuristic.custom_aliases["claude"], ["小红", "阿劳"])
                reloaded = load_config(str(cfg_path))
                self.assertEqual(reloaded.aliases["claude"], ["小红", "阿劳"])
                if isinstance(app.asr, FasterWhisperEngine):
                    self.assertIn("小红", app.asr.hotwords)
            finally:
                app.stop()

    @unittest.skipUnless(sys.platform == "win32", "Windows-only StartApps smoke test")
    def test_windows_start_apps_discovery_smoke(self) -> None:
        ctrl = WindowsController()
        cache = ctrl.load_start_apps_cache()
        self.assertIsInstance(cache, dict)
        # On a real Windows machine with Start Menu apps, should return a non-empty dict
        self.assertGreater(len(cache), 0)


if __name__ == "__main__":
    unittest.main()
