from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
from pathlib import Path
import struct
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit
import uuid

from .. import __version__
from ..models import (
    INTENT_MINIMIZE,
    INTENT_PEEK,
    STATUS_CLOSED,
    STATUS_DONE,
    STATUS_IDLE,
    STATUS_RUNNING,
    RouteDecision,
    Session,
    SwitchResult,
)
from ..router import HybridRouter
from ..store import SessionStore, detect_provider_from_url

logger = logging.getLogger(__name__)

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


def compute_websocket_accept(key: str) -> str:
    digest = hashlib.sha1((key.strip() + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_ws_frame(payload: bytes, opcode: int = OP_TEXT, fin: bool = True) -> bytes:
    """Encode an unmasked server-to-client RFC 6455 WebSocket frame."""
    first = (0x80 if fin else 0x00) | (opcode & 0x0F)
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", first, length)
    elif length < 65536:
        header = struct.pack("!BBH", first, 126, length)
    else:
        header = struct.pack("!BBQ", first, 127, length)
    return header + payload


async def read_ws_frame(
    reader: asyncio.StreamReader,
    max_payload: int = 4 * 1024 * 1024,
) -> Optional[Tuple[bool, int, bytes]]:
    """Read a single RFC 6455 WebSocket frame from an asyncio StreamReader."""
    try:
        head = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionResetError, OSError):
        return None

    b1, b2 = head[0], head[1]
    fin = bool(b1 & 0x80)
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F

    try:
        if length == 126:
            length = struct.unpack("!H", await reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await reader.readexactly(8))[0]

        if length > max_payload:
            raise ValueError(f"WebSocket payload too large: {length}")

        mask_key = await reader.readexactly(4) if masked else b""
        payload = await reader.readexactly(length) if length else b""
    except (asyncio.IncompleteReadError, ConnectionResetError, OSError):
        return None

    if masked and payload:
        payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

    return fin, opcode, payload


class _WSClient:
    def __init__(self, client_id: str, writer: asyncio.StreamWriter) -> None:
        self.client_id = client_id
        self.writer = writer
        self.connected_at = time.time()
        self.last_seen = self.connected_at
        self.meta: Dict[str, Any] = {}
        self._write_lock = asyncio.Lock()

    async def send_json(self, data: Dict[str, Any]) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        frame = encode_ws_frame(raw, opcode=OP_TEXT)
        async with self._write_lock:
            self.writer.write(frame)
            await self.writer.drain()

    async def send_pong(self, payload: bytes = b"") -> None:
        frame = encode_ws_frame(payload, opcode=OP_PONG)
        async with self._write_lock:
            self.writer.write(frame)
            await self.writer.drain()

    async def close(self) -> None:
        try:
            async with self._write_lock:
                self.writer.write(encode_ws_frame(b"", opcode=OP_CLOSE))
                await self.writer.drain()
        except OSError:
            pass
        try:
            self.writer.close()
        except OSError:
            pass


class BridgeServer:
    """Pure-stdlib asyncio RFC 6455 WebSocket (/ws) + JSON REST server."""

    def __init__(
        self,
        store: SessionStore,
        router: HybridRouter,
        *,
        host: str = "127.0.0.1",
        port: int = 18765,
        on_session_change: Optional[Callable[[Session, Optional[str]], None]] = None,
        on_switch_request: Optional[Callable[[Session], Awaitable[SwitchResult]]] = None,
        on_minimize_request: Optional[Callable[[Optional[Session], str], Awaitable[SwitchResult]]] = None,
        on_launch_provider_request: Optional[Callable[[str], Awaitable[SwitchResult]]] = None,
        on_tab_index_request: Optional[Callable[[int], Awaitable[SwitchResult]]] = None,
        on_native_voice_request: Optional[Callable[[], Awaitable[Dict[str, Any]]]] = None,
        on_voice_inspect_request: Optional[Callable[[], Dict[str, Any]]] = None,
        on_aliases_update: Optional[Callable[[Dict[str, List[str]]], Dict[str, Any]]] = None,
        on_crew_state_request: Optional[Callable[[str], Dict[str, Any]]] = None,
        on_crew_config_update: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        on_ws_clients_change: Optional[Callable[[int], None]] = None,
        on_shutdown_request: Optional[Callable[[], None]] = None,
    ) -> None:
        self.store = store
        self.router = router
        self.host = host
        self.port = port
        self.on_session_change = on_session_change
        self.on_switch_request = on_switch_request
        self.on_minimize_request = on_minimize_request
        self.on_launch_provider_request = on_launch_provider_request
        self.on_tab_index_request = on_tab_index_request
        self.on_native_voice_request = on_native_voice_request
        self.on_voice_inspect_request = on_voice_inspect_request
        self.on_aliases_update = on_aliases_update
        self.on_crew_state_request = on_crew_state_request
        self.on_crew_config_update = on_crew_config_update
        self.on_ws_clients_change = on_ws_clients_change
        self.on_shutdown_request = on_shutdown_request
        self._web_ui_dir = Path(__file__).resolve().parent.parent / "ui" / "web"

        self._server: Optional[asyncio.AbstractServer] = None
        self._clients: Dict[str, _WSClient] = {}
        self._pending_cmds: Dict[str, asyncio.Future] = {}
        self._started_at = time.time()

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    @property
    def ws_client_count(self) -> int:
        return len(self._clients)

    async def start(self) -> None:
        self._started_at = time.time()
        self._server = await asyncio.start_server(
            self._handle_connection,
            host=self.host,
            port=self.port,
        )
        logger.info("AgentSwitch bridge listening on http://%s:%d", self.host, self.bound_port)

    async def stop(self) -> None:
        for fut in list(self._pending_cmds.values()):
            if not fut.done():
                fut.cancel()
        self._pending_cmds.clear()

        for client in list(self._clients.values()):
            await client.close()
        self._clients.clear()
        self._notify_ws_clients()

        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _notify_session(self, session: Session, prev_status: Optional[str]) -> None:
        if self.on_session_change:
            try:
                self.on_session_change(session, prev_status)
            except Exception:
                logger.exception("on_session_change callback failed")

    def _notify_ws_clients(self) -> None:
        if self.on_ws_clients_change:
            try:
                self.on_ws_clients_change(len(self._clients))
            except Exception:
                logger.exception("on_ws_clients_change callback failed")

    async def send_extension_command(
        self,
        command: str,
        payload: Dict[str, Any],
        timeout: float = 2.5,
    ) -> Optional[Dict[str, Any]]:
        """Send an RPC command to connected browser extension(s) and await result."""
        if not self._clients:
            return None

        cmd_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending_cmds[cmd_id] = fut

        message = {"type": "command", "cmd_id": cmd_id, "command": command, **payload}
        # Prefer most recently active client first
        clients = sorted(self._clients.values(), key=lambda c: c.last_seen, reverse=True)
        sent = False
        for client in clients:
            try:
                await client.send_json(message)
                sent = True
                break
            except OSError:
                continue

        if not sent:
            self._pending_cmds.pop(cmd_id, None)
            return None

        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None
        finally:
            self._pending_cmds.pop(cmd_id, None)

    async def broadcast_json(self, message: Dict[str, Any]) -> None:
        for client in list(self._clients.values()):
            try:
                await client.send_json(message)
            except OSError:
                pass

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
            writer.close()
            return

        try:
            header_text = raw_head.decode("iso-8859-1")
            lines = header_text.split("\r\n")
            request_line = lines[0]
            parts = request_line.split(" ")
            if len(parts) < 3:
                await self._write_http_json(writer, 400, {"error": "Malformed HTTP request"})
                return
            method, raw_target, _ = parts[0].upper(), parts[1], parts[2]
            headers: Dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            parsed_target = urlsplit(raw_target)
            path = parsed_target.path or "/"
            query_params = parse_qs(parsed_target.query)

            # RFC 6455 WebSocket upgrade on /ws
            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                ws_key = headers.get("sec-websocket-key")
                if not ws_key:
                    await self._write_http_json(writer, 400, {"error": "Missing Sec-WebSocket-Key"})
                    return
                await self._handle_websocket(reader, writer, ws_key)
                return

            # Read HTTP request body if present
            content_length = int(headers.get("content-length", "0") or "0")
            body_bytes = b""
            if content_length > 0:
                if content_length > 2 * 1024 * 1024:
                    await self._write_http_json(writer, 413, {"error": "Payload too large"})
                    return
                body_bytes = await asyncio.wait_for(
                    reader.readexactly(content_length), timeout=10.0
                )

            await self._handle_http(method, path, query_params, body_bytes, writer)
        except Exception as exc:
            logger.exception("Error handling connection: %s", exc)
            try:
                await self._write_http_json(writer, 500, {"error": str(exc)})
            except OSError:
                pass
        finally:
            if not writer.is_closing():
                try:
                    writer.close()
                except OSError:
                    pass

    async def _write_http_json(
        self,
        writer: asyncio.StreamWriter,
        status_code: int,
        payload: Dict[str, Any],
    ) -> None:
        reasons = {
            200: "OK",
            204: "No Content",
            400: "Bad Request",
            404: "Not Found",
            405: "Method Not Allowed",
            413: "Payload Too Large",
            500: "Internal Server Error",
        }
        reason = reasons.get(status_code, "OK")
        body = b"" if status_code == 204 else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = [
            f"HTTP/1.1 {status_code} {reason}",
            "Content-Type: application/json; charset=utf-8",
            f"Content-Length: {len(body)}",
            "Access-Control-Allow-Origin: *",
            "Access-Control-Allow-Methods: GET, POST, OPTIONS",
            "Access-Control-Allow-Headers: Content-Type, Authorization",
            "Connection: close",
            "",
            "",
        ]
        writer.write("\r\n".join(headers).encode("ascii") + body)
        await writer.drain()

    async def _write_http_bytes(
        self,
        writer: asyncio.StreamWriter,
        status_code: int,
        body: bytes,
        content_type: str,
    ) -> None:
        reason = "OK" if status_code == 200 else "Not Found"
        headers = [
            f"HTTP/1.1 {status_code} {reason}",
            f"Content-Type: {content_type}",
            f"Content-Length: {len(body)}",
            "Cache-Control: no-store",
            "Access-Control-Allow-Origin: *",
            "Connection: close",
            "",
            "",
        ]
        writer.write("\r\n".join(headers).encode("ascii") + body)
        await writer.drain()

    async def _handle_http(
        self,
        method: str,
        path: str,
        query_params: Dict[str, List[str]],
        body_bytes: bytes,
        writer: asyncio.StreamWriter,
    ) -> None:
        if method == "OPTIONS":
            await self._write_http_json(writer, 204, {})
            return

        if path in ("/ui/dock", "/ui/hud", "/ui/crew.js") and method == "GET":
            file_map = {
                "/ui/dock": ("dock.html", "text/html; charset=utf-8"),
                "/ui/hud": ("hud.html", "text/html; charset=utf-8"),
                "/ui/crew.js": ("crew.js", "application/javascript; charset=utf-8"),
            }
            fname, ctype = file_map[path]
            fpath = self._web_ui_dir / fname
            if fpath.is_file():
                await self._write_http_bytes(writer, 200, fpath.read_bytes(), ctype)
            else:
                await self._write_http_json(writer, 404, {"error": f"UI asset missing: {fname}"})
            return

        if path == "/crew/state" and method == "GET":
            q = query_params.get("q", [""])[0].strip()
            if self.on_crew_state_request is not None:
                payload = self.on_crew_state_request(q)
            else:
                sessions = self.store.list_sessions(limit=50, include_closed=True)
                payload = {
                    "sessions": [s.to_dict() for s in sessions],
                    "stats": self.store.stats(),
                    "aliases": dict(self.router.heuristic.custom_aliases),
                    "personas": {},
                    "crew_style": "work",
                    "ws_clients": len(self._clients),
                    "asr_label": "",
                }
            await self._write_http_json(writer, 200, payload)
            return

        if path == "/crew/config" and method == "POST":
            data = self._parse_json_body(body_bytes)
            if data is None:
                await self._write_http_json(writer, 400, {"error": "Invalid JSON body"})
                return
            if self.on_crew_config_update is not None:
                info = self.on_crew_config_update(data)
            else:
                info = {"ok": True}
            await self._write_http_json(writer, 200, {"ok": True, **info})
            return

        if path == "/health" and method == "GET":
            stats = self.store.stats()
            await self._write_http_json(
                writer,
                200,
                {
                    "status": "ok",
                    "version": __version__,
                    "ws_clients": len(self._clients),
                    "uptime_s": round(time.time() - self._started_at, 2),
                    "sessions": stats,
                },
            )
            return

        if path == "/sessions" and method == "GET":
            limit = int(query_params.get("limit", ["50"])[0])
            include_closed = query_params.get("include_closed", ["true"])[0].lower() != "false"
            provider = query_params.get("provider", [None])[0]
            status = query_params.get("status", [None])[0]
            sessions = self.store.list_sessions(
                limit=max(1, min(500, limit)),
                include_closed=include_closed,
                provider=provider,
                status=status,
            )
            await self._write_http_json(
                writer,
                200,
                {
                    "sessions": [s.to_dict() for s in sessions],
                    "stats": self.store.stats(),
                    "ws_clients": len(self._clients),
                },
            )
            return

        if path == "/route" and method == "POST":
            data = self._parse_json_body(body_bytes)
            if data is None:
                await self._write_http_json(writer, 400, {"error": "Invalid JSON body"})
                return
            query = str(data.get("query", "")).strip()
            sessions = self.store.list_sessions(limit=200, include_closed=True)
            decision = self.router.route(query, sessions)
            await self._write_http_json(writer, 200, {"decision": decision.to_dict()})
            return

        if path == "/switch" and method == "POST":
            data = self._parse_json_body(body_bytes)
            if data is None:
                await self._write_http_json(writer, 400, {"error": "Invalid JSON body"})
                return
            result = await self.execute_switch_payload(data)
            await self._write_http_json(writer, 200, result.to_dict())
            return

        if path == "/aliases" and method == "GET":
            await self._write_http_json(
                writer,
                200,
                {"aliases": dict(self.router.heuristic.custom_aliases)},
            )
            return

        if path == "/aliases" and method == "POST":
            data = self._parse_json_body(body_bytes)
            if data is None or not isinstance(data.get("aliases"), dict):
                await self._write_http_json(writer, 400, {"error": "Expected JSON object with 'aliases' map"})
                return
            normalized: Dict[str, List[str]] = {}
            for k, v in data["aliases"].items():
                key = str(k).strip().lower()
                if not key:
                    continue
                if isinstance(v, str):
                    items = [x.strip() for x in v.split(",") if x.strip()]
                elif isinstance(v, list):
                    items = [str(x).strip() for x in v if str(x).strip()]
                else:
                    continue
                if items:
                    normalized[key] = items
            if self.on_aliases_update is not None:
                info = self.on_aliases_update(normalized)
            else:
                self.router.set_custom_aliases(normalized)
                info = {"aliases": normalized}
            await self._write_http_json(writer, 200, {"ok": True, **info})
            return

        if path == "/voice/trigger" and method == "POST":
            if self.on_native_voice_request is not None:
                res = await self.on_native_voice_request()
            else:
                res = await self.trigger_web_voice_via_extension()
            await self._write_http_json(writer, 200, res)
            return

        if path == "/voice/inspect" and method == "GET":
            if self.on_voice_inspect_request is not None:
                info = self.on_voice_inspect_request()
            else:
                info = {"window": None, "buttons": []}
            await self._write_http_json(writer, 200, info)
            return

        if path == "/shutdown" and method == "POST":
            await self._write_http_json(writer, 200, {"ok": True, "message": "Shutting down"})
            if self.on_shutdown_request is not None:
                asyncio.get_running_loop().call_later(0.05, self.on_shutdown_request)
            return

        await self._write_http_json(writer, 404, {"error": f"Not found: {method} {path}"})

    def _parse_json_body(self, body_bytes: bytes) -> Optional[Dict[str, Any]]:
        if not body_bytes:
            return {}
        try:
            val = json.loads(body_bytes.decode("utf-8"))
            return val if isinstance(val, dict) else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    async def execute_switch_payload(self, data: Dict[str, Any]) -> SwitchResult:
        t0 = time.perf_counter()
        target: Optional[Session] = None
        decision: Optional[RouteDecision] = None

        if "session_id" in data and data["session_id"] is not None:
            target = self.store.get_by_id(int(data["session_id"]))
        elif "canonical_url" in data and data["canonical_url"]:
            target = self.store.get_by_canonical_url(str(data["canonical_url"]))
        elif "url" in data and data["url"]:
            target = self.store.get_by_canonical_url(str(data["url"]))
        else:
            query = str(data.get("query", "")).strip()
            sessions = self.store.list_sessions(limit=200, include_closed=True)
            decision = self.router.route(query, sessions)
            if decision.tab_index is not None:
                if self.on_tab_index_request is not None:
                    res = await self.on_tab_index_request(decision.tab_index)
                else:
                    res = await self.switch_tab_index_via_extension(decision.tab_index)
                res.decision = decision
                res.latency_ms = (time.perf_counter() - t0) * 1000.0
                return res
            if decision.intent == INTENT_PEEK:
                return SwitchResult(
                    ok=True,
                    action="peek",
                    message=decision.peek_summary or "Peek complete",
                    decision=decision,
                    session=decision.target,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            if decision.intent == INTENT_MINIMIZE:
                if self.on_minimize_request is not None:
                    res = await self.on_minimize_request(
                        decision.target, decision.requested_provider
                    )
                else:
                    res = SwitchResult(
                        ok=False,
                        action="error",
                        message="Window minimize controller not available.",
                    )
                res.decision = decision
                res.latency_ms = (time.perf_counter() - t0) * 1000.0
                return res
            target = decision.target

        if target is None:
            if (
                decision is not None
                and decision.requested_provider
                and self.on_launch_provider_request is not None
            ):
                res = await self.on_launch_provider_request(decision.requested_provider)
                res.decision = decision
                res.latency_ms = (time.perf_counter() - t0) * 1000.0
                return res
            return SwitchResult(
                ok=False,
                action="not_found",
                message="No matching AI or desktop session found.",
                decision=decision,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if self.on_switch_request is not None:
            result = await self.on_switch_request(target)
            result.decision = decision
            result.latency_ms = (time.perf_counter() - t0) * 1000.0
            return result

        # Default bridge-only switch behavior (browser extension command)
        result = await self.switch_web_session_via_extension(target)
        result.decision = decision
        result.latency_ms = (time.perf_counter() - t0) * 1000.0
        return result

    async def switch_web_session_via_extension(self, session: Session) -> SwitchResult:
        if session.tab_id is not None and session.status != STATUS_CLOSED:
            resp = await self.send_extension_command(
                "focus_tab",
                {
                    "tab_id": session.tab_id,
                    "window_id": session.window_id,
                    "url": session.url,
                    "canonical_url": session.canonical_url,
                },
            )
            if resp and resp.get("ok"):
                action = str(resp.get("action", "focused_tab"))
                self.store.upsert_session(
                    url=session.url,
                    tab_id=resp.get("tab_id", session.tab_id),
                    window_id=resp.get("window_id", session.window_id),
                    touch_active=True,
                    event_type="switch",
                )
                return SwitchResult(
                    ok=True,
                    action=action,
                    message=f"Switched to {session.provider}: {session.display_title}",
                    session=session,
                )

        # Closed tab or focus failed -> ask extension to reopen or locate by canonical URL
        resp = await self.send_extension_command(
            "open_url",
            {
                "url": session.url,
                "canonical_url": session.canonical_url,
            },
        )
        if resp and resp.get("ok"):
            new_tab_id = resp.get("tab_id")
            new_win_id = resp.get("window_id")
            updated, _ = self.store.upsert_session(
                url=session.url,
                tab_id=new_tab_id,
                window_id=new_win_id,
                status=STATUS_IDLE,
                touch_active=True,
                event_type="reopen",
            )
            action = str(resp.get("action", "reopened_tab"))
            return SwitchResult(
                ok=True,
                action=action,
                message=f"Reopened {session.provider}: {session.display_title}",
                session=updated,
            )

        return SwitchResult(
            ok=False,
            action="error",
            message="No browser extension connected to switch/reopen tab.",
            session=session,
        )

    async def switch_tab_index_via_extension(self, tab_index: int) -> SwitchResult:
        """Focus the Nth tab (1-based, or -1 for last tab) in the active browser window."""
        resp = await self.send_extension_command(
            "focus_tab_index",
            {"tab_index": int(tab_index)},
        )
        if resp and resp.get("ok"):
            title = str(resp.get("title") or f"Tab #{tab_index}")
            label = "last tab" if tab_index == -1 else f"tab #{tab_index}"
            return SwitchResult(
                ok=True,
                action="focused_tab_index",
                message=f"Switched browser to {label}: {title[:42]}",
            )
        err = (resp or {}).get("error") or "Load the Chrome/Edge extension to switch tabs by index."
        return SwitchResult(
            ok=False,
            action="error",
            message=str(err),
        )

    async def trigger_web_voice_via_extension(self) -> Dict[str, Any]:
        """Ask the connected browser extension to click the active AI tab's native mic button."""
        resp = await self.send_extension_command("trigger_native_voice", {}, timeout=2.0)
        if resp and resp.get("ok"):
            provider = str(resp.get("provider") or "browser")
            label = str(resp.get("label") or "mic")
            return {
                "ok": True,
                "method": "extension_dom",
                "provider": provider,
                "matched_label": label,
                "message": f"Started {provider} web voice ({label})",
            }
        return {
            "ok": False,
            "method": "not_found",
            "provider": str((resp or {}).get("provider") or "browser"),
            "matched_label": "",
            "message": str(
                (resp or {}).get("error")
                or "No browser extension connected or no mic button on active tab."
            ),
        }

    async def _handle_websocket(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        ws_key: str,
    ) -> None:
        accept = compute_websocket_accept(ws_key)
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n"
            "\r\n"
        )
        writer.write(handshake.encode("ascii"))
        await writer.drain()

        client_id = uuid.uuid4().hex[:10]
        client = _WSClient(client_id, writer)
        self._clients[client_id] = client
        self._notify_ws_clients()
        logger.info("WebSocket client connected: %s (total=%d)", client_id, len(self._clients))

        try:
            await client.send_json({"type": "welcome", "version": __version__, "client_id": client_id})
            frag_opcode: Optional[int] = None
            frag_chunks: List[bytes] = []

            while True:
                frame = await read_ws_frame(reader)
                if frame is None:
                    break
                fin, opcode, payload = frame
                client.last_seen = time.time()

                if opcode == OP_CLOSE:
                    break
                if opcode == OP_PING:
                    await client.send_pong(payload)
                    continue
                if opcode == OP_PONG:
                    continue

                if opcode in (OP_TEXT, OP_BINARY):
                    if fin:
                        await self._dispatch_ws_payload(client, opcode, payload)
                    else:
                        frag_opcode = opcode
                        frag_chunks = [payload]
                elif opcode == OP_CONT and frag_opcode is not None:
                    frag_chunks.append(payload)
                    if fin:
                        full = b"".join(frag_chunks)
                        op = frag_opcode
                        frag_opcode = None
                        frag_chunks = []
                        await self._dispatch_ws_payload(client, op, full)
        finally:
            self._clients.pop(client_id, None)
            self._notify_ws_clients()
            await client.close()
            logger.info("WebSocket client disconnected: %s (total=%d)", client_id, len(self._clients))

    async def _dispatch_ws_payload(
        self, client: _WSClient, opcode: int, payload: bytes
    ) -> None:
        if opcode != OP_TEXT:
            return
        try:
            msg = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(msg, dict):
            return

        msg_type = str(msg.get("type", "")).lower()

        if msg_type == "ping":
            await client.send_json({"type": "pong", "ts": time.time()})
            return

        if msg_type == "hello":
            client.meta = msg.get("meta") or {}
            await client.send_json({"type": "hello_ack", "server_version": __version__})
            return

        if msg_type == "cmd_result":
            cmd_id = str(msg.get("cmd_id", ""))
            fut = self._pending_cmds.get(cmd_id)
            if fut and not fut.done():
                fut.set_result(msg)
            return

        if msg_type in ("sync_tabs", "tabs_snapshot"):
            tabs = msg.get("tabs") or []
            open_tab_ids: List[int] = []
            for tab in tabs:
                url = str(tab.get("url", "")).strip()
                if not url:
                    continue
                tab_id = tab.get("tab_id")
                if tab_id is not None:
                    open_tab_ids.append(int(tab_id))
                session, prev = self.store.upsert_session(
                    url=url,
                    provider=tab.get("provider") or detect_provider_from_url(url),
                    title=tab.get("title"),
                    kind="web",
                    tab_id=int(tab_id) if tab_id is not None else None,
                    window_id=int(tab["window_id"]) if tab.get("window_id") is not None else None,
                    status=tab.get("status"),
                    touch_active=bool(tab.get("active", tab.get("is_active", False))),
                    event_type="sync",
                )
                self._notify_session(session, prev)
            closed = self.store.reconcile_open_tabs(open_tab_ids)
            for s in closed:
                self._notify_session(s, None)
            return

        if msg_type in ("tab_update", "tab_activated"):
            url = str(msg.get("url", "")).strip()
            if not url:
                return
            tab_id = msg.get("tab_id")
            window_id = msg.get("window_id")
            session, prev = self.store.upsert_session(
                url=url,
                provider=msg.get("provider") or detect_provider_from_url(url),
                title=msg.get("title"),
                kind="web",
                tab_id=int(tab_id) if tab_id is not None else None,
                window_id=int(window_id) if window_id is not None else None,
                status=msg.get("status"),
                touch_active=(
                    msg_type == "tab_activated"
                    or bool(msg.get("active", msg.get("is_active", False)))
                ),
                event_type=msg_type,
            )
            self._notify_session(session, prev)
            return

        if msg_type in ("tab_removed", "tab_closed"):
            tab_id = msg.get("tab_id")
            if tab_id is not None:
                closed_s = self.store.mark_tab_closed(int(tab_id))
                if closed_s is not None:
                    self._notify_session(closed_s, None)
            return

        if msg_type in ("content_update", "dom_update"):
            url = str(msg.get("url", "")).strip()
            if not url:
                return
            is_generating = msg.get("is_generating")
            explicit_status = msg.get("status")
            existing = self.store.get_by_canonical_url(url)
            if explicit_status in (STATUS_RUNNING, STATUS_DONE, STATUS_IDLE, STATUS_CLOSED):
                next_status = explicit_status
            elif is_generating is True:
                next_status = STATUS_RUNNING
            elif is_generating is False:
                # Only transition to DONE if it was RUNNING or has an assistant response preview
                if existing and existing.status == STATUS_RUNNING:
                    next_status = STATUS_DONE
                elif msg.get("last_response_preview"):
                    next_status = existing.status if (existing and existing.status == STATUS_DONE) else STATUS_IDLE
                else:
                    next_status = None
            else:
                next_status = None

            session, prev = self.store.upsert_session(
                url=url,
                provider=msg.get("provider") or detect_provider_from_url(url),
                title=msg.get("title"),
                kind="web",
                tab_id=int(msg["tab_id"]) if msg.get("tab_id") is not None else None,
                window_id=int(msg["window_id"]) if msg.get("window_id") is not None else None,
                last_prompt=msg.get("last_prompt"),
                last_response_preview=msg.get("last_response_preview"),
                status=next_status,
                touch_active=bool(msg.get("active", False) or is_generating),
                event_type="content_update",
            )
            self._notify_session(session, prev)
            return
