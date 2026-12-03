from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional, Sequence
from urllib import request as urllib_request
from urllib.error import URLError

from ..config import LLMConfig, RouterConfig
from ..models import INTENT_PEEK, INTENT_SWITCH, RouteDecision, Session
from .heuristic import HeuristicRouter

logger = logging.getLogger(__name__)


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    text = (text or "").strip()
    if not text:
        return None
    # Strip markdown code fences if present
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3:
            text = "\n".join(lines[1:-1]).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None


class LLMFallbackRouter:
    """Optional zero-dependency HTTP fallback router (OpenAI-compatible or Ollama)."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def _build_prompt(self, query: str, sessions: Sequence[Session]) -> str:
        items = []
        for idx, s in enumerate(sessions[:20]):
            items.append(
                {
                    "index": idx,
                    "id": s.id,
                    "provider": s.provider,
                    "status": s.status,
                    "title": s.title[:100],
                    "last_prompt": s.last_prompt[:140],
                    "preview": s.last_response_preview[:140],
                }
            )
        return (
            "You are AgentSwitch, a router mapping a user's short multilingual (ZH/EN/DE) command "
            "to one of the tracked AI/IDE sessions.\n"
            "Return ONLY valid JSON with keys: "
            '{"intent": "SWITCH" or "PEEK", "session_index": int or null, "confidence": float 0..1, "summary": str}.\n'
            f"User query: {query}\n"
            f"Sessions: {json.dumps(items, ensure_ascii=False)}"
        )

    def _post_json(self, url: str, payload: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib_request.Request(url, data=body, headers=headers, method="POST")
        with urllib_request.urlopen(req, timeout=self.config.timeout_sec) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def route(self, query: str, sessions: Sequence[Session]) -> Optional[RouteDecision]:
        if not self.config.enabled or not sessions:
            return None

        t0 = time.perf_counter()
        prompt = self._build_prompt(query, sessions)
        base = self.config.base_url.rstrip("/")
        provider = (self.config.provider or "openai").lower()

        try:
            if provider == "ollama":
                url = f"{base}/api/chat"
                payload = {
                    "model": self.config.model,
                    "stream": False,
                    "format": "json",
                    "messages": [{"role": "user", "content": prompt}],
                }
                headers = {"Content-Type": "application/json"}
                data = self._post_json(url, payload, headers)
                content = data.get("message", {}).get("content", "")
            else:
                url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
                payload = {
                    "model": self.config.model,
                    "temperature": 0.0,
                    "messages": [
                        {"role": "system", "content": "Respond only with JSON."},
                        {"role": "user", "content": prompt},
                    ],
                }
                headers = {"Content-Type": "application/json"}
                if self.config.api_key:
                    headers["Authorization"] = f"Bearer {self.config.api_key}"
                data = self._post_json(url, payload, headers)
                choices = data.get("choices") or []
                content = choices[0]["message"]["content"] if choices else ""
        except (URLError, TimeoutError, OSError, KeyError, ValueError) as exc:
            logger.warning("LLM fallback router failed: %s", exc)
            return None

        parsed = _extract_json_object(content)
        if not parsed:
            return None

        intent = str(parsed.get("intent", INTENT_SWITCH)).upper()
        if intent not in (INTENT_SWITCH, INTENT_PEEK):
            intent = INTENT_SWITCH

        idx = parsed.get("session_index")
        target: Optional[Session] = None
        if isinstance(idx, int) and 0 <= idx < len(sessions):
            target = sessions[idx]

        conf = float(parsed.get("confidence", 0.75))
        conf = max(0.0, min(1.0, conf))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return RouteDecision(
            query=query,
            intent=intent,
            target=target,
            confidence=conf,
            latency_ms=elapsed_ms,
            source="llm",
            peek_summary=str(parsed.get("summary", "")) if intent == INTENT_PEEK else "",
            peek_sessions=[target] if (intent == INTENT_PEEK and target) else [],
        )


class HybridRouter:
    """Runs sub-5ms HeuristicRouter first; optionally calls LLMFallbackRouter on low confidence."""

    def __init__(
        self,
        router_config: Optional[RouterConfig] = None,
        llm_config: Optional[LLMConfig] = None,
        custom_aliases: Optional[Dict[str, Sequence[str]]] = None,
    ) -> None:
        rc = router_config or RouterConfig()
        lc = llm_config or LLMConfig()
        self.threshold = rc.llm_fallback_threshold
        self.heuristic = HeuristicRouter(
            recency_half_life_sec=rc.recency_half_life_sec,
            custom_aliases=custom_aliases,
        )
        self.llm = LLMFallbackRouter(lc) if lc.enabled else None

    def set_custom_aliases(self, aliases: Dict[str, Sequence[str]]) -> None:
        self.heuristic.set_custom_aliases(aliases)

    def route(
        self,
        query: str,
        sessions: Sequence[Session],
        *,
        now: Optional[float] = None,
    ) -> RouteDecision:
        decision = self.heuristic.route(query, sessions, now=now)
        if (
            self.llm is not None
            and decision.intent == INTENT_SWITCH
            and decision.confidence < self.threshold
            and sessions
        ):
            llm_decision = self.llm.route(query, [c.session for c in decision.candidates] or sessions)
            if llm_decision is not None and llm_decision.target is not None:
                llm_decision.candidates = decision.candidates
                return llm_decision
        return decision
