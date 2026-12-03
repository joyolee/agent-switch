from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from urllib import request as urllib_request

from agent_switch.asr.engines import FasterWhisperEngine, create_asr_engine
from agent_switch.bridge.server import BridgeServer, OP_TEXT, read_ws_frame
from agent_switch.config import ASRConfig, load_config
from agent_switch.models import INTENT_SWITCH, STATUS_IDLE, Session
from agent_switch.router import (
    HeuristicRouter,
    HybridRouter,
    alias_matches_query,
    build_hotword_list,
    extract_tab_index,
)
from agent_switch.store import SessionStore
from tests.test_bridge import _encode_client_masked_frame


class TestAliasesHotwordsAndTabs(unittest.TestCase):
    def setUp(self) -> None:
        self.aliases = {
            "chatgpt": ["阿柴", "小记"],
            "claude": ["阿劳", "小劳"],
            "cursor": ["Arthur", "阿瑟"],
            "antigravity": ["AT"],
        }
        now = time.time()
        self.sessions = [
            Session(
                id=1,
                canonical_url="win://chatgpt/hwnd-1",
                url="win://chatgpt/hwnd-1",
                kind="desktop",
                provider="chatgpt",
                title="ChatGPT",
                hwnd=1,
                status=STATUS_IDLE,
                last_active_at=now - 50,
            ),
            Session(
                id=2,
                canonical_url="win://claude/hwnd-2",
                url="win://claude/hwnd-2",
                kind="desktop",
                provider="claude",
                title="Claude",
                hwnd=2,
                status=STATUS_IDLE,
                last_active_at=now - 40,
            ),
            Session(
                id=3,
                canonical_url="win://cursor/hwnd-3",
                url="win://cursor/hwnd-3",
                kind="desktop",
                provider="cursor",
                title="Grok Build",
                hwnd=3,
                status=STATUS_IDLE,
                last_active_at=now - 30,
            ),
            Session(
                id=4,
                canonical_url="win://antigravity/hwnd-4",
                url="win://antigravity/hwnd-4",
                kind="desktop",
                provider="antigravity",
                title="AgentSwitch MVP",
                hwnd=4,
                status=STATUS_IDLE,
                last_active_at=now - 20,
            ),
        ]
        self.router = HeuristicRouter(custom_aliases=self.aliases)

    def test_custom_aliases_exact_and_phonetic_routing(self) -> None:
        # Exact custom nicknames
        self.assertEqual(self.router.route("打开阿柴", self.sessions).target.provider, "chatgpt")
        self.assertEqual(self.router.route("切到小记", self.sessions).target.provider, "chatgpt")
        self.assertEqual(self.router.route("打开阿劳", self.sessions).target.provider, "claude")
        self.assertEqual(self.router.route("打开 Arthur", self.sessions).target.provider, "cursor")
        self.assertEqual(self.router.route("打开 AT", self.sessions).target.provider, "antigravity")

        # Chinese homophone / near-homophone ASR errors
        self.assertEqual(self.router.route("打开阿才", self.sessions).target.provider, "chatgpt")
        self.assertEqual(self.router.route("切回小机", self.sessions).target.provider, "chatgpt")
        self.assertEqual(self.router.route("打开阿老", self.sessions).target.provider, "claude")
        self.assertEqual(self.router.route("切到阿捞", self.sessions).target.provider, "claude")
        self.assertEqual(self.router.route("打开阿色", self.sessions).target.provider, "cursor")

        # English fuzzy / acronym phonetic ASR errors
        self.assertEqual(self.router.route("open Arther", self.sessions).target.provider, "cursor")
        self.assertEqual(self.router.route("打开 A T", self.sessions).target.provider, "antigravity")
        self.assertEqual(self.router.route("打开80", self.sessions).target.provider, "antigravity")

        # Guard against English preposition false-positive for "AT"
        ok, _, _ = alias_matches_query("look at the code", "AT", is_custom=True)
        self.assertFalse(ok)

    def test_toml_aliases_loading_and_hotword_biasing(self) -> None:
        raw = """
        [asr]
        engine = "faster-whisper"
        hotword_biasing = true
        extra_hotwords = ["Elster", "FastAPI"]

        [aliases]
        chatgpt = ["阿柴", "小记"]
        claude = ["阿劳"]
        antigravity = ["AT"]
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "config.toml"
            p.write_text(raw, encoding="utf-8")
            cfg = load_config(str(p))

        self.assertEqual(cfg.aliases["chatgpt"], ["阿柴", "小记"])
        self.assertEqual(cfg.aliases["claude"], ["阿劳"])
        self.assertEqual(cfg.aliases["antigravity"], ["AT"])

        hw = build_hotword_list(cfg.aliases, cfg.asr.extra_hotwords)
        # Custom aliases must come first in priority order
        self.assertEqual(hw[:4], ["阿柴", "小记", "阿劳", "AT"])
        self.assertIn("Elster", hw)

        eng = create_asr_engine(cfg.asr, custom_aliases=cfg.aliases)
        if isinstance(eng, FasterWhisperEngine):
            self.assertIn("阿柴", eng.hotwords)
            self.assertIn("阿劳", eng.hotwords)
            self.assertIn("AT", eng.hotwords)
            self.assertIn("常用昵称", eng.initial_prompt)

    def test_extract_tab_index_multilingual(self) -> None:
        self.assertEqual(extract_tab_index("Chrome 第3个标签页"), 3)
        self.assertEqual(extract_tab_index("切到第二个标签"), 2)
        self.assertEqual(extract_tab_index("浏览器最后一个标签页"), -1)
        self.assertEqual(extract_tab_index("open Chrome tab 4"), 4)
        self.assertEqual(extract_tab_index("switch to third tab"), 3)
        self.assertEqual(extract_tab_index("drittes tab öffnen"), 3)
        self.assertEqual(extract_tab_index("letztes tab"), -1)
        self.assertIsNone(extract_tab_index("打开 Chrome"))

    def test_bridge_live_aliases_and_nth_tab_rpc(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                store = SessionStore(str(Path(tmp) / "b.db"))
                router = HybridRouter(custom_aliases=self.aliases)
                server = BridgeServer(store, router, host="127.0.0.1", port=0)
                await server.start()
                port = server.bound_port
                try:
                    # 1. Live GET / POST /aliases
                    loop = asyncio.get_running_loop()

                    def _get(path: str):
                        with urllib_request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
                            return json.loads(r.read().decode("utf-8"))

                    def _post(path: str, body: dict):
                        req = urllib_request.Request(
                            f"http://127.0.0.1:{port}{path}",
                            data=json.dumps(body).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib_request.urlopen(req, timeout=3) as r:
                            return json.loads(r.read().decode("utf-8"))

                    cur = await loop.run_in_executor(None, _get, "/aliases")
                    self.assertIn("阿柴", cur["aliases"]["chatgpt"])

                    updated = await loop.run_in_executor(
                        None, _post, "/aliases", {"aliases": {"claude": ["小红", "阿劳"]}}
                    )
                    self.assertTrue(updated["ok"])
                    self.assertEqual(router.heuristic.custom_aliases["claude"], ["小红", "阿劳"])

                    # 2. Connect mock WS extension and test focus_tab_index RPC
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
                        self.assertEqual(cmd["command"], "focus_tab_index")
                        self.assertEqual(cmd["tab_index"], 3)
                        ack = {
                            "type": "cmd_result",
                            "cmd_id": cmd["cmd_id"],
                            "ok": True,
                            "action": "focused_tab_index",
                            "tab_id": 303,
                            "title": "GitHub PR #42",
                        }
                        writer.write(_encode_client_masked_frame(json.dumps(ack).encode("utf-8")))
                        await writer.drain()

                    task = asyncio.create_task(_responder())
                    res = await loop.run_in_executor(
                        None, _post, "/switch", {"query": "切到 Chrome 第3个标签页"}
                    )
                    await task
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["action"], "focused_tab_index")
                    self.assertIn("tab #3", res["message"])
                    writer.close()
                finally:
                    await server.stop()
                    store.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
