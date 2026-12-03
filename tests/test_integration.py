from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib import request as urllib_request

from agent_switch.app import AgentSwitchApp
from agent_switch.config import AppConfig, ServerConfig, StoreConfig, UIConfig, WindowsConfig
from agent_switch.models import STATUS_DONE, STATUS_RUNNING


class TestIntegration(unittest.TestCase):
    def test_app_headless_lifecycle_and_peek_and_desktop_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                server=ServerConfig(host="127.0.0.1", port=0),
                store=StoreConfig(db_path=str(Path(tmp) / "int.db")),
                windows=WindowsConfig(enabled=False),
                ui=UIConfig(enabled=False),
            )
            app = AgentSwitchApp(cfg, headless=True)
            app.start_background_services()
            try:
                port = app.bridge.bound_port
                # Seed web + desktop sessions
                app.store.upsert_session(
                    url="https://chat.deepseek.com/a/chat/s/777",
                    title="DeepSeek Math Proof",
                    last_prompt="证明素数无穷多",
                    status=STATUS_RUNNING,
                )
                app.store.upsert_session(
                    url="https://chatgpt.com/c/888",
                    title="Landing Page Copy",
                    last_prompt="Write hero headline",
                    status=STATUS_DONE,
                )
                app.store.upsert_session(
                    url="win://cursor/agent_switch",
                    kind="desktop",
                    provider="cursor",
                    title="server.py - agent_switch - Cursor",
                    hwnd=424242,
                    process_name="Cursor.exe",
                )

                # Peek command
                peek_res = app.run_query_command("看看状态")
                self.assertTrue(peek_res.ok)
                self.assertEqual(peek_res.action, "peek")
                self.assertIn("RUNNING (1)", peek_res.message)
                self.assertIn("DONE (1)", peek_res.message)

                # Switch to desktop Cursor window (mock Win32 focus_hwnd)
                with patch.object(app.windows, "focus_hwnd", return_value=True) as mock_focus:
                    sw = app.run_query_command("zurück zu Cursor")
                    self.assertTrue(sw.ok)
                    self.assertEqual(sw.action, "focused_window")
                    mock_focus.assert_called_once_with(424242)

                # Health check over HTTP
                with urllib_request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(health["status"], "ok")
                    self.assertEqual(health["sessions"]["total"], 3)
            finally:
                app.stop()


if __name__ == "__main__":
    unittest.main()
