from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib import request as urllib_request

from agent_switch.app import AgentSwitchApp
from agent_switch.config import (
    AppConfig,
    ServerConfig,
    StoreConfig,
    UIConfig,
    WindowsConfig,
    load_config,
    save_personas_to_config,
)
from agent_switch.ui import is_webview_available


class TestCrewUIAndPersonas(unittest.TestCase):
    def test_save_and_reload_personas_preserves_other_sections(self) -> None:
        raw = (
            "[server]\n"
            "port = 18765\n\n"
            "[aliases]\n"
            'chatgpt = ["阿柴"]\n\n'
            "[personas]\n"
            'chatgpt = "shiba:work"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            p.write_text(raw, encoding="utf-8")

            save_personas_to_config(
                {"chatgpt": "shiba:buddy", "claude": "cat:work", "cursor": "fox:work"},
                str(p),
            )
            reloaded = load_config(str(p))
            self.assertEqual(reloaded.aliases["chatgpt"], ["阿柴"])
            self.assertEqual(reloaded.personas["chatgpt"], "shiba:buddy")
            self.assertEqual(reloaded.personas["claude"], "cat:work")
            self.assertEqual(reloaded.personas["cursor"], "fox:work")

    def test_bridge_serves_crew_ui_assets_and_live_config_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text("[server]\nport = 0\n", encoding="utf-8")
            cfg = AppConfig(
                server=ServerConfig(host="127.0.0.1", port=0),
                store=StoreConfig(db_path=str(Path(tmp) / "crew.db")),
                windows=WindowsConfig(enabled=False),
                ui=UIConfig(enabled=False, crew_style="work"),
                aliases={"chatgpt": ["阿柴"], "claude": ["阿劳"]},
                personas={"chatgpt": "shiba:work", "claude": "cat:work"},
                config_path=str(cfg_path),
            )
            app = AgentSwitchApp(cfg, headless=True)
            app.start_background_services()
            try:
                port = app.bridge.bound_port

                # 1. Static Crew UI HTML & SVG character JS served cleanly
                for path, marker in (
                    ("/ui/dock", "AgentSwitch Crew Dock"),
                    ("/ui/hud", "AgentSwitch Crew Studio"),
                    ("/ui/crew.js", "AgentCrew"),
                ):
                    with urllib_request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
                        self.assertEqual(r.status, 200)
                        body = r.read().decode("utf-8")
                        self.assertIn(marker, body)

                # 2. GET /crew/state
                with urllib_request.urlopen(f"http://127.0.0.1:{port}/crew/state", timeout=3) as r:
                    st = json.loads(r.read().decode("utf-8"))
                self.assertEqual(st["crew_style"], "work")
                self.assertEqual(st["personas"]["chatgpt"], "shiba:work")
                self.assertEqual(st["aliases"]["chatgpt"], ["阿柴"])

                # 3. POST /crew/config -> global switch to buddy t-shirt + rename + species change
                req = urllib_request.Request(
                    f"http://127.0.0.1:{port}/crew/config",
                    data=json.dumps(
                        {
                            "crew_style": "buddy",
                            "apply_style_to_all": True,
                            "aliases": {"chatgpt": ["阿柴", "小记"], "claude": ["小红", "阿劳"]},
                            "personas": {"chatgpt": "shiba:buddy", "claude": "cat:buddy", "cursor": "fox:work"},
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib_request.urlopen(req, timeout=3) as r:
                    updated = json.loads(r.read().decode("utf-8"))

                self.assertTrue(updated["ok"])
                self.assertEqual(updated["crew_style"], "buddy")
                self.assertIn("小红", updated["hotwords"])
                self.assertEqual(app.router.heuristic.custom_aliases["claude"], ["小红", "阿劳"])

                # Verify persisted to config.toml
                reloaded = load_config(str(cfg_path))
                self.assertEqual(reloaded.aliases["claude"], ["小红", "阿劳"])
                self.assertEqual(reloaded.personas["chatgpt"], "shiba:buddy")
                self.assertEqual(reloaded.personas["cursor"], "fox:work")
            finally:
                app.stop()

    def test_webview_available_flag_is_bool(self) -> None:
        self.assertIsInstance(is_webview_available(), bool)


if __name__ == "__main__":
    unittest.main()
