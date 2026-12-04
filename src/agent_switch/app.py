from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import threading
import time
from typing import Any, List, Optional
import webbrowser

from . import __version__
from .asr import AudioRecorder, create_asr_engine
from .bridge import BridgeServer
from .config import (
    AppConfig,
    load_config,
    save_aliases_to_config,
    save_personas_to_config,
)
from .models import (
    INTENT_PEEK,
    STATUS_DONE,
    STATUS_RUNNING,
    Session,
    SwitchResult,
)
from .platform import (
    NativeVoiceTrigger,
    WindowsController,
    WindowsWindowWatcher,
    is_browser_process,
)
from .platform.windows import PROVIDER_HOME_URLS
from .router import HybridRouter, build_hotword_list
from .store import SessionStore
from .ui import CrewWebViewUI, GlobalHotkeyManager, MissionControlUI, is_webview_available
from .ui.overlay import ACCENT_AMBER, ACCENT_CYAN, ACCENT_GREEN, ACCENT_RED

logger = logging.getLogger(__name__)


class AgentSwitchApp:
    """Main coordinator wiring SQLite store, bridge server, Win32 watcher, router, ASR, hotkeys, and UI."""

    def __init__(self, config: AppConfig, *, headless: bool = False) -> None:
        self.config = config
        self.headless = headless or (not config.ui.enabled)

        self.store = SessionStore(config.store.db_path)
        self.router = HybridRouter(
            config.router,
            config.llm,
            custom_aliases=config.aliases,
        )
        self.windows = WindowsController()
        self.voice_trigger = NativeVoiceTrigger(
            uia_max_depth=config.voice.uia_max_depth,
            uia_timeout_sec=config.voice.uia_timeout_sec,
            fallback_win_h=config.voice.fallback_win_h,
        )
        self.watcher = WindowsWindowWatcher(
            self.store,
            self.windows,
            poll_interval_sec=config.windows.poll_interval_sec,
            on_session_change=self._on_session_change,
        )
        self.bridge = BridgeServer(
            self.store,
            self.router,
            host=config.server.host,
            port=config.server.port,
            on_session_change=self._on_session_change,
            on_switch_request=self._execute_switch_session,
            on_minimize_request=self._execute_minimize_request,
            on_launch_provider_request=self._execute_launch_provider,
            on_tab_index_request=self._execute_switch_tab_index,
            on_native_voice_request=self._execute_native_voice_trigger,
            on_voice_inspect_request=self._inspect_foreground_voice_buttons,
            on_aliases_update=lambda a: self.update_aliases(a, persist=True),
            on_crew_state_request=self._get_crew_state,
            on_crew_config_update=self.update_crew_config,
            on_ws_clients_change=self._on_ws_clients_change,
            on_shutdown_request=self._on_remote_shutdown,
        )

        self.recorder = AudioRecorder(
            sample_rate=config.asr.sample_rate,
            max_record_sec=config.asr.max_record_sec,
            device_index=config.asr.device_index,
        )
        self.asr = create_asr_engine(config.asr, custom_aliases=config.aliases)
        self.voice_ready = self.recorder.available and self.asr.available

        self.ui: Optional[Any] = None
        self.hotkeys: Optional[GlobalHotkeyManager] = None

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_thread: Optional[threading.Thread] = None
        self._loop_ready = threading.Event()
        self._loop_error: Optional[Exception] = None
        self._stop_event = threading.Event()

    def _asr_badge_label(self) -> str:
        if self.voice_ready:
            return f"🎙 Voice: {self.asr.name}"
        if not self.asr.available:
            return "⌨ Text Mode (no ASR)"
        return "⌨ Text Mode (no mic)"

    # ---- Background bridge event loop ----

    def _request_previous_instance_shutdown(self) -> bool:
        """If another AgentSwitch instance owns our localhost port, ask it to exit cleanly."""
        if self.config.server.port == 0:
            return False
        from urllib import request as urllib_request

        url = f"http://{self.config.server.host}:{self.config.server.port}/shutdown"
        try:
            req = urllib_request.Request(url, data=b"{}", method="POST")
            with urllib_request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    logger.info("Requested previous AgentSwitch instance on :%d to exit...", self.config.server.port)
                    time.sleep(0.45)
                    return True
        except Exception:
            return False
        return False

    def _on_remote_shutdown(self) -> None:
        logger.info("Received /shutdown request from a newer AgentSwitch instance; exiting.")
        if self.ui is not None:
            self.ui.post_stop()
        threading.Thread(target=self.stop, daemon=True).start()

    def start_background_services(self) -> None:
        for attempt in range(2):
            self._loop_ready.clear()
            self._loop_error = None
            self._loop_thread = threading.Thread(
                target=self._run_asyncio_loop,
                name="AgentSwitch-BridgeLoop",
                daemon=True,
            )
            self._loop_thread.start()
            if not self._loop_ready.wait(timeout=5.0):
                raise RuntimeError("Bridge server event loop failed to start in time")
            if self._loop_error is None:
                break
            if attempt == 0 and isinstance(self._loop_error, OSError):
                if self._request_previous_instance_shutdown():
                    continue
            raise RuntimeError(
                f"Bridge server failed to bind {self.config.server.host}:{self.config.server.port}: "
                f"{self._loop_error}"
            ) from self._loop_error

        if self.config.windows.enabled:
            self.watcher.start()
            # Pre-cache Windows StartApps in background for instant tray-wake / cold app launch
            if self.windows.available:
                threading.Thread(
                    target=self.windows.load_start_apps_cache,
                    name="AgentSwitch-StartAppsCache",
                    daemon=True,
                ).start()

        if self.config.hotkeys.enabled and not self.headless:
            self.hotkeys = GlobalHotkeyManager(
                on_ptt_start=self._on_ptt_start,
                on_ptt_stop=self._on_ptt_stop,
                on_toggle_overlay=self._on_toggle_overlay,
                on_native_voice=self._on_native_voice_hotkey if self.config.voice.enabled else None,
                ptt_spec=self.config.hotkeys.ptt,
                toggle_spec=self.config.hotkeys.toggle_overlay,
                native_voice_spec=self.config.hotkeys.native_voice,
            )
            self.hotkeys.start()

        # Warm up local ASR model in background so first Alt+Space has zero cold-start lag
        if self.voice_ready and hasattr(self.asr, "_ensure_loaded"):
            threading.Thread(
                target=self._warmup_asr, name="AgentSwitch-ASRWarmup", daemon=True
            ).start()

    def _warmup_asr(self) -> None:
        try:
            self.asr._ensure_loaded()  # type: ignore[attr-defined]
            logger.info("Local ASR model preloaded and ready: %s", self.asr.name)
        except Exception as exc:
            logger.warning("ASR background warmup failed: %s", exc)

    def stop(self) -> None:
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        if self.hotkeys:
            self.hotkeys.stop()
        self.watcher.stop()
        if self._loop and self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self.bridge.stop(), self._loop)
            try:
                fut.result(timeout=3.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._loop_thread and self._loop_thread.is_alive():
            self._loop_thread.join(timeout=3.0)
        self.store.close()

    def _run_asyncio_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self.bridge.start())
            self._loop_ready.set()
            loop.run_forever()
        except Exception as exc:
            self._loop_error = exc
            logger.exception("Bridge asyncio loop crashed")
            self._loop_ready.set()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            try:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()

    # ---- Session & Switch logic ----

    def _on_session_change(self, session: Session, prev_status: Optional[str]) -> None:
        if self.ui is not None:
            self.ui.post_refresh()
            # Background AI finished: running -> done toast Pill
            if prev_status == STATUS_RUNNING and session.status == STATUS_DONE:
                title = session.display_title[:42]
                self.ui.post_pill(
                    f"✅ {session.provider.upper()} DONE: {title}  (click to switch)",
                    accent=ACCENT_GREEN,
                    auto_hide_ms=self.config.ui.toast_duration_ms,
                    click_session=session,
                )

    def _on_ws_clients_change(self, count: int) -> None:
        if self.ui is not None:
            self.ui.post_ws_clients(count)

    def _get_crew_state(self, query: str = "") -> dict:
        sessions = self._get_sessions_for_ui(query)
        return {
            "sessions": [s.to_dict() for s in sessions[:30]],
            "stats": self.store.stats(),
            "aliases": dict(self.config.aliases),
            "personas": dict(self.config.personas),
            "crew_style": self.config.ui.crew_style,
            "ws_clients": self.bridge.ws_client_count,
            "asr_label": self._asr_badge_label(),
        }

    def update_crew_config(self, payload: dict) -> dict:
        """Atomically update nicknames, character species/outfit personas, and global vibe."""
        result: dict = {}

        if isinstance(payload.get("aliases"), dict):
            alias_info = self.update_aliases(payload["aliases"], persist=True)
            result["aliases"] = alias_info["aliases"]
            result["hotwords"] = alias_info["hotwords"]

        if isinstance(payload.get("crew_style"), str):
            style = payload["crew_style"].strip().lower()
            if style in ("work", "buddy"):
                self.config.ui.crew_style = style
                if payload.get("apply_style_to_all"):
                    updated_personas = {}
                    for prov, spec in self.config.personas.items():
                        sp = spec.split(":", 1)[0] if ":" in spec else spec
                        updated_personas[prov] = f"{sp}:{style}"
                    self.config.personas = updated_personas
                    try:
                        save_personas_to_config(self.config.personas, self.config.config_path)
                    except Exception as exc:
                        logger.warning("Failed persisting personas: %s", exc)

        if isinstance(payload.get("personas"), dict):
            cleaned_p = {
                str(k).strip().lower(): str(v).strip().lower()
                for k, v in payload["personas"].items()
                if str(k).strip() and str(v).strip()
            }
            self.config.personas = cleaned_p
            try:
                save_personas_to_config(cleaned_p, self.config.config_path)
            except Exception as exc:
                logger.warning("Failed persisting personas: %s", exc)

        if self.ui is not None:
            self.ui.post_refresh()

        result["crew_style"] = self.config.ui.crew_style
        result["personas"] = dict(self.config.personas)
        return result

    def update_aliases(self, aliases: dict, *, persist: bool = False) -> dict:
        """Update custom nicknames live across router, ASR hotword biasing, and optional config.toml."""
        cleaned = {}
        for k, vals in (aliases or {}).items():
            key = str(k).strip().lower()
            if not key:
                continue
            if isinstance(vals, str):
                items = [v.strip() for v in vals.replace("，", ",").split(",") if v.strip()]
            else:
                items = [str(v).strip() for v in vals if str(v).strip()]
            if items:
                cleaned[key] = items

        self.config.aliases = cleaned
        self.router.set_custom_aliases(cleaned)
        hotwords = build_hotword_list(cleaned, self.config.asr.extra_hotwords)
        if self.config.asr.hotword_biasing:
            custom_flat = []
            for vals in cleaned.values():
                custom_flat.extend(vals)
            self.asr.set_hotwords(hotwords, custom_aliases=custom_flat)

        saved_path = ""
        if persist:
            try:
                saved = save_aliases_to_config(cleaned, self.config.config_path)
                saved_path = str(saved)
            except Exception as exc:
                logger.warning("Failed persisting aliases to config.toml: %s", exc)

        logger.info(
            "Updated custom aliases (%d providers, %d hotwords, persisted=%s)",
            len(cleaned),
            len(hotwords),
            bool(saved_path),
        )
        return {"aliases": cleaned, "hotwords": hotwords, "config_path": saved_path}

    async def _execute_minimize_request(
        self, session: Optional[Session], requested_provider: str
    ) -> SwitchResult:
        # 1. Explicit matched session
        if session is not None:
            if session.kind == "desktop" and session.hwnd:
                if self.windows.minimize_hwnd(session.hwnd):
                    return SwitchResult(
                        ok=True,
                        action="minimized_window",
                        message=f"Minimized {session.provider}: {session.display_title}",
                        session=session,
                    )
            elif session.kind == "web":
                browser_hwnd = self.windows.find_browser_hwnd(session.title[:25])
                if browser_hwnd and self.windows.minimize_hwnd(browser_hwnd):
                    return SwitchResult(
                        ok=True,
                        action="minimized_window",
                        message=f"Minimized browser for {session.provider}",
                        session=session,
                    )

        # 2. Provider named directly (even if not matched in store)
        if requested_provider:
            hwnd = self.windows.find_provider_hwnd(requested_provider, include_hidden=False)
            if hwnd and self.windows.minimize_hwnd(hwnd):
                return SwitchResult(
                    ok=True,
                    action="minimized_window",
                    message=f"Minimized {requested_provider}",
                )
            return SwitchResult(
                ok=False,
                action="not_found",
                message=f"{requested_provider} has no open window to minimize.",
            )

        # 3. No provider named -> minimize current foreground window
        fg = self.windows.get_foreground_window_info()
        if fg and fg.hwnd and self.windows.minimize_hwnd(fg.hwnd):
            return SwitchResult(
                ok=True,
                action="minimized_window",
                message=f"Minimized {fg.provider}: {fg.title[:36]}",
            )
        return SwitchResult(
            ok=False,
            action="not_found",
            message="No active window to minimize.",
        )

    async def _execute_launch_provider(self, provider: str) -> SwitchResult:
        prov = (provider or "").strip().lower()
        if not prov:
            return SwitchResult(ok=False, action="not_found", message="No provider specified.")

        ok, action = self.windows.launch_or_wake_provider(prov, self.config.apps)
        if ok:
            verb = "Woke" if action == "woke_tray_window" else ("Focused" if action == "focused_window" else "Launched")
            return SwitchResult(
                ok=True,
                action=action,
                message=f"{verb} {prov}",
            )

        # Web-first AI provider fallback (e.g. gemini / deepseek / kimi / doubao / yuanbao)
        home_url = PROVIDER_HOME_URLS.get(prov)
        if home_url:
            if self.bridge.ws_client_count > 0:
                resp = await self.bridge.send_extension_command(
                    "open_url", {"url": home_url, "canonical_url": home_url}
                )
                if resp and resp.get("ok"):
                    browser_hwnd = self.windows.find_browser_hwnd()
                    if browser_hwnd:
                        self.windows.focus_hwnd(browser_hwnd)
                    return SwitchResult(
                        ok=True,
                        action="opened_provider_web",
                        message=f"Opened {prov} in browser",
                    )
            try:
                webbrowser.open(home_url, new=2)
                return SwitchResult(
                    ok=True,
                    action="opened_provider_web",
                    message=f"Opened {prov} ({home_url})",
                )
            except Exception as exc:
                return SwitchResult(ok=False, action="error", message=f"Failed opening {prov}: {exc}")

        return SwitchResult(
            ok=False,
            action="not_found",
            message=f"Could not find or launch {prov}. Configure [apps] in config.toml.",
        )

    async def _execute_switch_tab_index(self, tab_index: int) -> SwitchResult:
        res = await self.bridge.switch_tab_index_via_extension(tab_index)
        if res.ok:
            browser_hwnd = self.windows.find_browser_hwnd()
            if browser_hwnd:
                self.windows.focus_hwnd(browser_hwnd)
        return res

    async def _execute_switch_session(self, session: Session) -> SwitchResult:
        # 1. Desktop IDE / Terminal / App window via Win32 ctypes (with tray-wake/launch fallback)
        if session.kind == "desktop":
            if session.hwnd and self.windows.focus_hwnd(session.hwnd):
                self.store.upsert_session(
                    url=session.url,
                    hwnd=session.hwnd,
                    touch_active=True,
                    event_type="switch",
                )
                return SwitchResult(
                    ok=True,
                    action="focused_window",
                    message=f"Focused {session.provider}: {session.display_title}",
                    session=session,
                )
            # Stale HWND or minimized to system tray -> wake or launch automatically!
            ok, action = self.windows.launch_or_wake_provider(session.provider, self.config.apps)
            if ok:
                return SwitchResult(
                    ok=True,
                    action=action,
                    message=f"Woke/Launched {session.provider}",
                    session=session,
                )
            return SwitchResult(
                ok=False,
                action="error",
                message=f"Window no longer alive for {session.provider}: {session.display_title}",
                session=session,
            )

        # 2. Web AI tab via browser extension WebSocket RPC
        if self.bridge.ws_client_count > 0:
            res = await self.bridge.switch_web_session_via_extension(session)
            if res.ok:
                # Reinforce browser OS window foreground focus on Windows
                browser_hwnd = self.windows.find_browser_hwnd(session.title[:25])
                if browser_hwnd:
                    self.windows.focus_hwnd(browser_hwnd)
                return res

        # 3. Graceful fallback if browser extension is not connected: open URL via system browser
        if session.url.startswith(("http://", "https://")):
            try:
                webbrowser.open(session.url, new=2)
                self.store.upsert_session(
                    url=session.url,
                    touch_active=True,
                    event_type="fallback_open",
                )
                return SwitchResult(
                    ok=True,
                    action="opened_browser",
                    message=f"Opened {session.provider} in browser (extension offline)",
                    session=session,
                )
            except Exception as exc:
                return SwitchResult(
                    ok=False,
                    action="error",
                    message=f"Failed to open URL: {exc}",
                    session=session,
                )

        return SwitchResult(
            ok=False,
            action="error",
            message="Unable to switch to session.",
            session=session,
        )

    def run_query_command(self, query: str) -> SwitchResult:
        """Route and execute a text or transcribed voice command."""
        if not self._loop or not self._loop.is_running():
            res = SwitchResult(ok=False, action="error", message="Bridge not running")
            self._handle_switch_result_ui(res)
            return res

        fut = asyncio.run_coroutine_threadsafe(
            self.bridge.execute_switch_payload({"query": query}),
            self._loop,
        )
        result = fut.result(timeout=5.0)
        self._handle_switch_result_ui(result)
        return result

    def select_session_direct(self, session: Session) -> SwitchResult:
        if not self._loop or not self._loop.is_running():
            res = SwitchResult(ok=False, action="error", message="Bridge not running")
            self._handle_switch_result_ui(res)
            return res
        payload = (
            {"session_id": session.id}
            if session.id is not None
            else {"canonical_url": session.canonical_url}
        )
        fut = asyncio.run_coroutine_threadsafe(
            self.bridge.execute_switch_payload(payload),
            self._loop,
        )
        result = fut.result(timeout=5.0)
        self._handle_switch_result_ui(result)
        return result

    def _handle_switch_result_ui(self, result: SwitchResult) -> None:
        if self.ui is None:
            return
        if result.action == "peek":
            summary = result.message or "No sessions"
            self.ui.post_feedback(f"👀 {summary}", ACCENT_CYAN)
            self.ui.post_pill(
                f"👀 {summary}",
                accent=ACCENT_CYAN,
                auto_hide_ms=self.config.ui.toast_duration_ms,
                click_session=result.session,
            )
            return

        if result.ok:
            self.ui.post_hide()
            self.ui.post_pill(
                f"⚡ {result.message} ({result.latency_ms:.0f}ms)",
                accent=ACCENT_GREEN,
                auto_hide_ms=2600,
            )
        else:
            self.ui.post_feedback(result.message, ACCENT_RED)
            self.ui.post_pill(
                f"⚠ {result.message}",
                accent=ACCENT_RED,
                auto_hide_ms=3500,
            )

    # ---- Voice PTT & Hotkey callbacks ----

    def _inspect_foreground_voice_buttons(self) -> dict:
        fg = self.windows.get_foreground_window_info()
        if not fg or not fg.hwnd:
            return {"window": None, "buttons": []}
        buttons = self.voice_trigger.inspect_window_buttons(fg.hwnd, limit=40)
        return {
            "window": {
                "hwnd": fg.hwnd,
                "provider": fg.provider,
                "process_name": fg.process_name,
                "title": fg.title,
            },
            "buttons": buttons,
        }

    async def _execute_native_voice_trigger(self) -> dict:
        """Trigger the currently focused Agent's own built-in voice input (web DOM or desktop UIA/hotkey)."""
        fg = self.windows.get_foreground_window_info()
        if fg is None or not fg.hwnd:
            return {
                "ok": False,
                "method": "not_found",
                "provider": "",
                "message": "No active foreground window detected.",
            }

        provider = fg.provider or "desktop"
        custom_rule = self.config.voice_triggers.get(provider, "")

        # 1. If active window is Chrome/Edge and extension is connected, click DOM mic button first
        if is_browser_process(fg.process_name) and not custom_rule and self.bridge.ws_client_count > 0:
            web_res = await self.bridge.trigger_web_voice_via_extension()
            if web_res.get("ok"):
                return web_res

        # 2. Desktop native voice trigger (UIA InvokePattern / custom hotkey / click)
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: self.voice_trigger.trigger_desktop(
                fg.hwnd, provider, custom_rule=custom_rule
            ),
        )
        return res.to_dict()

    def _on_native_voice_hotkey(self) -> None:
        """Triggered by pressing Alt+D: activate the focused Agent's native voice input."""
        if not self._loop or not self._loop.is_running():
            return
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self._execute_native_voice_trigger(), self._loop
            )
            res = fut.result(timeout=4.0)
        except Exception as exc:
            logger.warning("Native voice trigger failed: %s", exc)
            if self.ui:
                self.ui.post_pill(f"⚠ Native voice error: {exc}", accent=ACCENT_RED, auto_hide_ms=3000)
            return

        if self.ui:
            if res.get("ok"):
                self.ui.post_pill(
                    f"🎙 {res.get('message', 'App voice active')}",
                    accent=ACCENT_GREEN,
                    auto_hide_ms=2600,
                )
            else:
                self.ui.post_pill(
                    f"⚠ {res.get('message', 'No native mic button found')}",
                    accent=ACCENT_AMBER,
                    auto_hide_ms=4200,
                )

    def _on_toggle_overlay(self) -> None:
        if self.ui:
            self.ui.post_toggle()

    def _on_ptt_start(self) -> None:
        if not self.voice_ready:
            # Graceful degradation to text command mode!
            if self.ui:
                self.ui.post_show(focus_input=True)
                self.ui.post_feedback(
                    "Voice ASR unavailable — type command directly & press Enter",
                    ACCENT_AMBER,
                )
            return

        if self.recorder.start():
            if self.ui:
                self.ui.post_pill(
                    "🎙 Listening... (release Alt+Space to switch)",
                    accent=ACCENT_AMBER,
                    auto_hide_ms=None,
                )

    def _on_ptt_stop(self) -> None:
        if not self.recorder.is_recording:
            return
        pcm = self.recorder.stop()
        if not pcm:
            if self.ui:
                self.ui.post_hide_pill()
            return

        if self.ui:
            self.ui.post_pill("⚡ Transcribing...", accent=ACCENT_CYAN, auto_hide_ms=None)

        asr_res = self.asr.transcribe(pcm, sample_rate=self.config.asr.sample_rate)
        if asr_res.error or not asr_res.text:
            msg = asr_res.error or "Didn't catch that — try again or type command."
            if self.ui:
                self.ui.post_pill(f"🎙 {msg}", accent=ACCENT_RED, auto_hide_ms=3200)
            return

        logger.info(
            "ASR (%s, %.0fms): %s", asr_res.engine, asr_res.latency_ms, asr_res.text
        )
        if self.ui:
            self.ui.post_pill(
                f'⚡ Routing: "{asr_res.text}"', accent=ACCENT_CYAN, auto_hide_ms=None
            )
        self.run_query_command(asr_res.text)

    def _on_mic_button_toggle(self) -> None:
        if not self.voice_ready:
            if self.ui:
                self.ui.post_feedback(
                    f"Voice degraded to text mode ({self.asr.reason or self.recorder.unavailable_reason})",
                    ACCENT_AMBER,
                )
            return
        if self.recorder.is_recording:
            threading.Thread(target=self._on_ptt_stop, daemon=True).start()
        else:
            threading.Thread(target=self._on_ptt_start, daemon=True).start()

    def _get_sessions_for_ui(self, query: str) -> List[Session]:
        sessions = self.store.list_sessions(limit=100, include_closed=True)
        if not query:
            # Show running first, then done, then most recently active
            priority = {STATUS_RUNNING: 0, STATUS_DONE: 1}
            return sorted(
                sessions,
                key=lambda s: (priority.get(s.status, 2), -s.last_active_at),
            )
        decision = self.router.heuristic.route(query, sessions)
        return [c.session for c in decision.candidates]

    # ---- Entrypoint runner ----

    def run(self) -> None:
        self.start_background_services()
        logger.info(
            "AgentSwitch v%s started | Bridge: http://%s:%d | Voice: %s | Mode: %s",
            __version__,
            self.config.server.host,
            self.bridge.bound_port,
            self._asr_badge_label(),
            "headless" if self.headless else "Mission Control UI",
        )

        if self.headless:
            def _handle_sig(_sig, _frame):
                self._stop_event.set()

            signal.signal(signal.SIGINT, _handle_sig)
            signal.signal(signal.SIGTERM, _handle_sig)
            try:
                while not self._stop_event.is_set():
                    time.sleep(0.3)
            finally:
                self.stop()
            return

        backend = (self.config.ui.backend or "auto").lower()
        use_webview = backend == "webview" or (backend == "auto" and is_webview_available())

        if use_webview:
            try:
                self.ui = CrewWebViewUI(
                    bridge_host=self.config.server.host,
                    bridge_port=self.bridge.bound_port,
                    on_quit=self.stop,
                    show_dock=self.config.ui.show_dock,
                    start_visible=self.config.ui.start_visible,
                )
                self.ui.run_mainloop()
                return
            except Exception as exc:
                logger.warning("CrewWebViewUI failed (%s); falling back to Tkinter UI.", exc)

        self.ui = MissionControlUI(
            on_query_submit=lambda q: threading.Thread(
                target=self.run_query_command, args=(q,), daemon=True
            ).start(),
            on_select_session=lambda s: threading.Thread(
                target=self.select_session_direct, args=(s,), daemon=True
            ).start(),
            on_peek_click=lambda: threading.Thread(
                target=self.run_query_command, args=("status peek",), daemon=True
            ).start(),
            on_mic_toggle=self._on_mic_button_toggle,
            get_sessions=self._get_sessions_for_ui,
            get_aliases=lambda: dict(self.config.aliases),
            on_save_aliases=self._on_ui_save_aliases,
            on_quit=self.stop,
            opacity=self.config.ui.opacity,
            toast_duration_ms=self.config.ui.toast_duration_ms,
            start_visible=self.config.ui.start_visible,
            asr_label=self._asr_badge_label(),
            bridge_port=self.bridge.bound_port,
        )
        try:
            self.ui.run_mainloop()
        finally:
            self.stop()

    def _on_ui_save_aliases(self, aliases: dict) -> dict:
        info = self.update_aliases(aliases, persist=True)
        hw_count = len(info.get("hotwords") or [])
        if self.ui:
            self.ui.post_feedback(
                f"Saved aliases to config.toml · {hw_count} hotwords active",
                ACCENT_GREEN,
            )
            self.ui.post_pill(
                f"✅ 昵称已保存并更新 Hotword Biasing ({hw_count} 热词生效)",
                accent=ACCENT_GREEN,
                auto_hide_ms=3500,
            )
        return info


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agentswitch",
        description="AgentSwitch v0.1 — Voice semantic switcher & Mission Control for multi-AI workflows",
    )
    parser.add_argument("--config", default=None, help="Path to config.toml")
    parser.add_argument("--host", default=None, help="Override bridge host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Override bridge port (default 18765)")
    parser.add_argument("--headless", action="store_true", help="Run without UI")
    parser.add_argument("--tk", action="store_true", help="Use classic Tkinter UI instead of WebView2 Crew UI")
    parser.add_argument("--hidden", action="store_true", help="Start with Studio overlay hidden (Dock stays visible)")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug logging")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    cfg = load_config(args.config)
    if args.host:
        cfg.server.host = args.host
    if args.port is not None:
        cfg.server.port = args.port
    if args.hidden:
        cfg.ui.start_visible = False
    if args.tk:
        cfg.ui.backend = "tkinter"

    app = AgentSwitchApp(cfg, headless=args.headless)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
