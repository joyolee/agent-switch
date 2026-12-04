from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib import request as urllib_request

from agent_switch.app import AgentSwitchApp
from agent_switch.bridge.server import BridgeServer, read_ws_frame
from agent_switch.config import (
    AppConfig,
    ServerConfig,
    StoreConfig,
    UIConfig,
    WindowsConfig,
    load_config,
)
from agent_switch.platform.voice_trigger import (
    NativeVoiceTrigger,
    VoiceTriggerResult,
    parse_trigger_rule,
    score_voice_button_label,
)
from agent_switch.platform.windows import WindowInfo
from agent_switch.router import HybridRouter
from agent_switch.store import SessionStore
from agent_switch.ui.hotkeys import GlobalHotkeyManager, parse_hotkey_spec
from tests.test_bridge import _encode_client_masked_frame


class TestNativeVoiceTrigger(unittest.TestCase):
    def test_score_voice_button_label_priorities_and_exclusions(self) -> None:
        # Dictation / speech-to-text buttons must outscore generic voice buttons
        s_dictate = score_voice_button_label("Dictate", provider="chatgpt")
        s_zh = score_voice_button_label("语音输入", provider="claude")
        s_mic = score_voice_button_label("Microphone")
        s_generic = score_voice_button_label("Voice")
        self.assertGreater(s_dictate, s_generic)
        self.assertGreater(s_zh, s_generic)
        self.assertGreater(s_mic, s_generic)

        # Must reject Read Aloud, Settings, Mute, Voice Call mode
        self.assertLess(score_voice_button_label("Read aloud"), 0)
        self.assertLess(score_voice_button_label("朗读回复"), 0)
        self.assertLess(score_voice_button_label("Voice settings"), 0)
        self.assertLess(score_voice_button_label("Mute microphone"), 0)
        self.assertLess(score_voice_button_label("Start voice mode"), 0)
        self.assertLess(score_voice_button_label("实时语音通话"), 0)

        # Custom keywords get highest boost
        s_custom = score_voice_button_label("Talk to Claude", custom_keywords=["talk to claude"])
        self.assertGreaterEqual(s_custom, 14.0)

        # HelpText / AriaProperties matching (for icon-only Electron buttons in Cursor/Antigravity)
        s_help = score_voice_button_label("", "", help_text="Start Dictation", provider="cursor")
        self.assertGreaterEqual(s_help, 10.0)
        s_aria = score_voice_button_label("", "", aria_props="label=语音输入", provider="antigravity")
        self.assertGreaterEqual(s_aria, 10.0)

    def test_hotkey_spec_parsing_and_win32_silent_suppression(self) -> None:
        self.assertEqual(parse_hotkey_spec("alt+space"), ({"alt"}, "space"))
        self.assertEqual(parse_hotkey_spec("ctrl+shift+space"), ({"ctrl", "shift"}, "space"))
        self.assertEqual(parse_hotkey_spec("alt+d"), ({"alt"}, "d"))
        self.assertEqual(parse_hotkey_spec("right_ctrl"), (set(), "right_ctrl"))

        import threading

        class _FakeSuppress(Exception):
            pass

        events = []
        ev_start = threading.Event()
        ev_stop = threading.Event()
        ev_voice = threading.Event()

        class _FakeListener:
            def __init__(self) -> None:
                self.suppressed = 0

            def suppress_event(self) -> None:
                self.suppressed += 1
                raise _FakeSuppress()

        mgr = GlobalHotkeyManager(
            on_ptt_start=lambda: (events.append("ptt_start"), ev_start.set()),
            on_ptt_stop=lambda: (events.append("ptt_stop"), ev_stop.set()),
            on_toggle_overlay=lambda: events.append("toggle"),
            on_native_voice=lambda: (events.append("voice"), ev_voice.set()),
            ptt_spec="alt+space",
            toggle_spec="ctrl+shift+space",
            native_voice_spec="alt+d",
        )
        fake_listener = _FakeListener()
        mgr._listener = fake_listener

        class _Data:
            def __init__(self, vk: int) -> None:
                self.vkCode = vk

        # 1. Press Left Alt (0xA4) -> NOT suppressed
        self.assertTrue(mgr._win32_event_filter(0x0104, _Data(0xA4)))
        self.assertEqual(fake_listener.suppressed, 0)

        # 2. Press Space (0x20) while Alt held -> MUST suppress (raising!) AND fire ptt_start!
        with self.assertRaises(_FakeSuppress):
            mgr._win32_event_filter(0x0104, _Data(0x20))
        self.assertTrue(ev_start.wait(timeout=1.0))

        # 3. Repeated Space while holding -> suppressed without re-firing ptt_start
        with self.assertRaises(_FakeSuppress):
            mgr._win32_event_filter(0x0104, _Data(0x20))
        self.assertEqual(events.count("ptt_start"), 1)

        # 4. Release Space -> MUST suppress keyup AND fire ptt_stop!
        with self.assertRaises(_FakeSuppress):
            mgr._win32_event_filter(0x0105, _Data(0x20))
        self.assertTrue(ev_stop.wait(timeout=1.0))

        # 5. Press D (0x44) while Alt held -> MUST suppress AND fire native_voice!
        with self.assertRaises(_FakeSuppress):
            mgr._win32_event_filter(0x0104, _Data(0x44))
        self.assertTrue(ev_voice.wait(timeout=1.0))
        self.assertEqual(fake_listener.suppressed, 4)

    def test_parse_trigger_rule_and_config_loading(self) -> None:
        self.assertEqual(parse_trigger_rule("hotkey:ctrl+alt+v"), ("hotkey", "ctrl+alt+v"))
        self.assertEqual(parse_trigger_rule("uia:Dictate,语音"), ("uia", "Dictate,语音"))
        self.assertEqual(parse_trigger_rule("click:0.92,0.88"), ("click", "0.92,0.88"))
        self.assertEqual(parse_trigger_rule("Dictate"), ("uia", "Dictate"))

        raw = """
        [hotkeys]
        native_voice = "alt+d"

        [voice]
        enabled = true
        fallback_win_h = true
        uia_max_depth = 12

        [voice_triggers]
        cursor = "hotkey:ctrl+alt+v"
        chatgpt = "uia:Dictate,听写"
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            p.write_text(raw, encoding="utf-8")
            cfg = load_config(str(p))

        self.assertEqual(cfg.hotkeys.native_voice, "alt+d")
        self.assertTrue(cfg.voice.fallback_win_h)
        self.assertEqual(cfg.voice.uia_max_depth, 12)
        self.assertEqual(cfg.voice_triggers["cursor"], "hotkey:ctrl+alt+v")
        self.assertEqual(cfg.voice_triggers["chatgpt"], "uia:Dictate,听写")

    def test_trigger_desktop_modes_and_win_h_fallback(self) -> None:
        trig = NativeVoiceTrigger(fallback_win_h=True)
        trig.available = True

        with patch("agent_switch.platform.voice_trigger.send_windows_hotkey", return_value=True) as mock_hk:
            r1 = trig.trigger_desktop(1234, "cursor", custom_rule="hotkey:ctrl+alt+v")
            self.assertTrue(r1.ok)
            self.assertEqual(r1.method, "hotkey")
            mock_hk.assert_called_once_with("ctrl+alt+v")

        with patch("agent_switch.platform.voice_trigger.click_relative_window", return_value=True) as mock_click:
            r2 = trig.trigger_desktop(1234, "claude", custom_rule="click:0.9,0.85")
            self.assertTrue(r2.ok)
            self.assertEqual(r2.method, "relative_click")
            mock_click.assert_called_once_with(1234, 0.9, 0.85)

        # When UIA misses and fallback_win_h=True -> sends win+h
        miss = VoiceTriggerResult(ok=False, method="not_found", message="miss", provider="cursor")
        with patch.object(trig, "_trigger_via_uia", return_value=miss), patch(
            "agent_switch.platform.voice_trigger.send_windows_hotkey", return_value=True
        ) as mock_winh:
            r3 = trig.trigger_desktop(1234, "cursor")
            self.assertTrue(r3.ok)
            self.assertEqual(r3.method, "win_h")
            mock_winh.assert_called_once_with("win+h")

    def test_bridge_post_voice_trigger_extension_rpc(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                store = SessionStore(str(Path(tmp) / "vt.db"))
                server = BridgeServer(store, HybridRouter(), host="127.0.0.1", port=0)
                await server.start()
                port = server.bound_port
                try:
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
                    writer.write(
                        (
                            "GET /ws HTTP/1.1\r\n"
                            f"Host: 127.0.0.1:{port}\r\n"
                            "Upgrade: websocket\r\n"
                            "Connection: Upgrade\r\n"
                            f"Sec-WebSocket-Key: {ws_key}\r\n"
                            "Sec-WebSocket-Version: 13\r\n\r\n"
                        ).encode("ascii")
                    )
                    await writer.drain()
                    await reader.readuntil(b"\r\n\r\n")
                    await read_ws_frame(reader)  # welcome

                    async def _responder():
                        _, _, raw = await read_ws_frame(reader)
                        cmd = json.loads(raw.decode("utf-8"))
                        self.assertEqual(cmd["command"], "trigger_native_voice")
                        ack = {
                            "type": "cmd_result",
                            "cmd_id": cmd["cmd_id"],
                            "ok": True,
                            "action": "extension_dom",
                            "provider": "chatgpt",
                            "label": "Dictate",
                        }
                        writer.write(_encode_client_masked_frame(json.dumps(ack).encode("utf-8")))
                        await writer.drain()

                    def _post_trigger():
                        req = urllib_request.Request(
                            f"http://127.0.0.1:{port}/voice/trigger",
                            data=b"{}",
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib_request.urlopen(req, timeout=3) as r:
                            return json.loads(r.read().decode("utf-8"))

                    loop = asyncio.get_running_loop()
                    task = asyncio.create_task(_responder())
                    res = await loop.run_in_executor(None, _post_trigger)
                    await task

                    self.assertTrue(res["ok"])
                    self.assertEqual(res["method"], "extension_dom")
                    self.assertEqual(res["provider"], "chatgpt")
                    self.assertEqual(res["matched_label"], "Dictate")
                    writer.close()
                finally:
                    await server.stop()
                    store.close()

        asyncio.run(_run())

    def test_app_routes_alt_d_to_desktop_uia(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                server=ServerConfig(host="127.0.0.1", port=0),
                store=StoreConfig(db_path=str(Path(tmp) / "app_vt.db")),
                windows=WindowsConfig(enabled=False),
                ui=UIConfig(enabled=False),
                voice_triggers={"chatgpt": "uia:Dictate,听写"},
            )
            app = AgentSwitchApp(cfg, headless=True)
            app.start_background_services()
            try:
                fg = WindowInfo(
                    hwnd=8888,
                    pid=42,
                    process_name="ChatGPT.exe",
                    title="ChatGPT",
                    provider="chatgpt",
                    is_foreground=True,
                )
                expected = VoiceTriggerResult(
                    ok=True,
                    method="uia_invoke",
                    message="Started chatgpt voice (Dictate)",
                    provider="chatgpt",
                    matched_label="Dictate",
                )
                with patch.object(app.windows, "get_foreground_window_info", return_value=fg), patch.object(
                    app.voice_trigger, "trigger_desktop", return_value=expected
                ) as mock_trig:
                    fut = asyncio.run_coroutine_threadsafe(
                        app._execute_native_voice_trigger(), app._loop
                    )
                    res = fut.result(timeout=3.0)
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["method"], "uia_invoke")
                    mock_trig.assert_called_once_with(8888, "chatgpt", custom_rule="uia:Dictate,听写")
            finally:
                app.stop()


if __name__ == "__main__":
    unittest.main()
