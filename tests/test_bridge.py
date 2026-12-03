from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from urllib import request as urllib_request

from agent_switch.bridge.server import (
    BridgeServer,
    OP_PING,
    OP_PONG,
    OP_TEXT,
    compute_websocket_accept,
    read_ws_frame,
)
from agent_switch.models import STATUS_CLOSED, STATUS_DONE, STATUS_RUNNING
from agent_switch.router import HybridRouter
from agent_switch.store import SessionStore


def _encode_client_masked_frame(payload: bytes, opcode: int = OP_TEXT) -> bytes:
    """RFC 6455 client-to-server masked frame encoder for tests."""
    mask_key = os.urandom(4)
    first = 0x80 | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", first, 0x80 | length)
    elif length < 65536:
        header = struct.pack("!BBH", first, 0x80 | 126, length)
    else:
        header = struct.pack("!BBQ", first, 0x80 | 127, length)
    masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
    return header + mask_key + masked


class TestBridgeServer(unittest.TestCase):
    def test_rfc6455_accept_vector(self) -> None:
        # Official RFC 6455 Section 1.3 test vector
        self.assertEqual(
            compute_websocket_accept("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=",
        )

    def test_websocket_and_rest_end_to_end(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                store = SessionStore(str(Path(tmp) / "bridge.db"))
                router = HybridRouter()
                transitions = []
                server = BridgeServer(
                    store,
                    router,
                    host="127.0.0.1",
                    port=0,
                    on_session_change=lambda s, prev: transitions.append((s.provider, prev, s.status)),
                )
                await server.start()
                port = server.bound_port

                try:
                    # 1. Connect raw RFC 6455 WebSocket client
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
                    req = (
                        "GET /ws HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{port}\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {ws_key}\r\n"
                        "Sec-WebSocket-Version: 13\r\n"
                        "\r\n"
                    )
                    writer.write(req.encode("ascii"))
                    await writer.drain()

                    raw_resp = await reader.readuntil(b"\r\n\r\n")
                    resp_text = raw_resp.decode("ascii")
                    self.assertIn("101 Switching Protocols", resp_text)
                    self.assertIn(compute_websocket_accept(ws_key), resp_text)

                    # Read welcome frame
                    fin, op, data = await read_ws_frame(reader)
                    self.assertTrue(fin)
                    self.assertEqual(op, OP_TEXT)
                    welcome = json.loads(data.decode("utf-8"))
                    self.assertEqual(welcome["type"], "welcome")

                    # Test RFC 6455 control PING -> PONG
                    writer.write(_encode_client_masked_frame(b"hi", opcode=OP_PING))
                    await writer.drain()
                    _, op_pong, pong_data = await read_ws_frame(reader)
                    self.assertEqual(op_pong, OP_PONG)
                    self.assertEqual(pong_data, b"hi")

                    # Send sync_tabs + content_update (running -> done)
                    sync_msg = {
                        "type": "sync_tabs",
                        "tabs": [
                            {
                                "provider": "claude",
                                "tab_id": 10,
                                "window_id": 1,
                                "url": "https://claude.ai/chat/rust-async",
                                "title": "Rust Tokio Async Debug",
                                "active": True,
                            }
                        ],
                    }
                    writer.write(_encode_client_masked_frame(json.dumps(sync_msg).encode("utf-8")))
                    writer.write(
                        _encode_client_masked_frame(
                            json.dumps(
                                {
                                    "type": "content_update",
                                    "tab_id": 10,
                                    "url": "https://claude.ai/chat/rust-async",
                                    "last_prompt": "Why does tokio::select cancel my future?",
                                    "is_generating": True,
                                }
                            ).encode("utf-8")
                        )
                    )
                    writer.write(
                        _encode_client_masked_frame(
                            json.dumps(
                                {
                                    "type": "content_update",
                                    "tab_id": 10,
                                    "url": "https://claude.ai/chat/rust-async",
                                    "last_response_preview": "Because non-cancel-safe futures drop partial state.",
                                    "is_generating": False,
                                }
                            ).encode("utf-8")
                        )
                    )
                    await writer.drain()
                    await asyncio.sleep(0.1)

                    # Verify running -> done transition fired
                    self.assertIn(("claude", STATUS_RUNNING, STATUS_DONE), transitions)

                    # 2. Verify REST /health, /sessions, /route
                    def _http_get(path: str):
                        with urllib_request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
                            return json.loads(r.read().decode("utf-8"))

                    def _http_post(path: str, body: dict):
                        req_obj = urllib_request.Request(
                            f"http://127.0.0.1:{port}{path}",
                            data=json.dumps(body).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib_request.urlopen(req_obj, timeout=3) as r:
                            return json.loads(r.read().decode("utf-8"))

                    loop = asyncio.get_running_loop()
                    health = await loop.run_in_executor(None, _http_get, "/health")
                    self.assertEqual(health["status"], "ok")
                    self.assertEqual(health["ws_clients"], 1)

                    sessions_res = await loop.run_in_executor(None, _http_get, "/sessions")
                    self.assertEqual(len(sessions_res["sessions"]), 1)
                    self.assertEqual(sessions_res["sessions"][0]["status"], STATUS_DONE)

                    route_res = await loop.run_in_executor(
                        None, _http_post, "/route", {"query": "切到 Claude tokio"}
                    )
                    self.assertEqual(route_res["decision"]["intent"], "SWITCH")
                    self.assertEqual(route_res["decision"]["target"]["provider"], "claude")

                    # 3. Close the tab, then POST /switch -> verify extension receives `open_url` RPC
                    writer.write(
                        _encode_client_masked_frame(
                            json.dumps({"type": "tab_removed", "tab_id": 10}).encode("utf-8")
                        )
                    )
                    await writer.drain()
                    await asyncio.sleep(0.05)
                    self.assertEqual(store.list_sessions()[0].status, STATUS_CLOSED)

                    # Respond to bridge RPC from our mock extension client concurrently
                    async def _mock_extension_responder():
                        _, _, cmd_bytes = await read_ws_frame(reader)
                        cmd = json.loads(cmd_bytes.decode("utf-8"))
                        self.assertEqual(cmd["type"], "command")
                        self.assertEqual(cmd["command"], "open_url")
                        self.assertEqual(cmd["url"], "https://claude.ai/chat/rust-async")
                        ack = {
                            "type": "cmd_result",
                            "cmd_id": cmd["cmd_id"],
                            "ok": True,
                            "action": "reopened_tab",
                            "tab_id": 99,
                            "window_id": 1,
                        }
                        writer.write(_encode_client_masked_frame(json.dumps(ack).encode("utf-8")))
                        await writer.drain()

                    responder_task = asyncio.create_task(_mock_extension_responder())
                    switch_res = await loop.run_in_executor(
                        None, _http_post, "/switch", {"query": "重开刚才那个 Claude tokio"}
                    )
                    await responder_task

                    self.assertTrue(switch_res["ok"])
                    self.assertEqual(switch_res["action"], "reopened_tab")
                    self.assertEqual(store.get_by_tab_id(99).provider, "claude")

                    writer.close()
                finally:
                    await server.stop()
                    store.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
