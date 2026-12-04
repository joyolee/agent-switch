from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_IDLE = "idle"
STATUS_CLOSED = "closed"

VALID_STATUSES = {STATUS_RUNNING, STATUS_DONE, STATUS_IDLE, STATUS_CLOSED}

INTENT_SWITCH = "SWITCH"
INTENT_PEEK = "PEEK"
INTENT_MINIMIZE = "MINIMIZE"


@dataclass
class Session:
    canonical_url: str
    url: str
    provider: str
    title: str = ""
    kind: str = "web"  # "web" | "desktop"
    id: Optional[int] = None
    tab_id: Optional[int] = None
    window_id: Optional[int] = None
    hwnd: Optional[int] = None
    process_name: str = ""
    last_prompt: str = ""
    last_response_preview: str = ""
    status: str = STATUS_IDLE
    last_active_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0
    visit_count: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def display_title(self) -> str:
        if self.title and self.title.strip():
            return self.title.strip()
        if self.last_prompt and self.last_prompt.strip():
            return self.last_prompt.strip()[:80]
        return self.url


@dataclass
class ScoredCandidate:
    session: Session
    score: float
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session": self.session.to_dict(),
            "score": round(self.score, 4),
            "reasons": list(self.reasons),
        }


@dataclass
class RouteDecision:
    query: str
    intent: str  # "SWITCH" | "PEEK"
    target: Optional[Session] = None
    confidence: float = 0.0
    latency_ms: float = 0.0
    source: str = "heuristic"  # "heuristic" | "llm" | "direct"
    candidates: List[ScoredCandidate] = field(default_factory=list)
    peek_summary: str = ""
    peek_sessions: List[Session] = field(default_factory=list)
    tab_index: Optional[int] = None  # 1-based browser tab index, or -1 for last tab
    matched_alias: str = ""
    requested_provider: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "intent": self.intent,
            "target": self.target.to_dict() if self.target else None,
            "confidence": round(self.confidence, 4),
            "latency_ms": round(self.latency_ms, 3),
            "source": self.source,
            "candidates": [c.to_dict() for c in self.candidates[:5]],
            "peek_summary": self.peek_summary,
            "peek_sessions": [s.to_dict() for s in self.peek_sessions[:10]],
            "tab_index": self.tab_index,
            "matched_alias": self.matched_alias,
            "requested_provider": self.requested_provider,
        }


@dataclass
class SwitchResult:
    ok: bool
    action: str  # "focused_tab" | "reopened_tab" | "focused_window" | "opened_browser" | "peek" | "not_found" | "error"
    message: str
    decision: Optional[RouteDecision] = None
    session: Optional[Session] = None
    latency_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "message": self.message,
            "latency_ms": round(self.latency_ms, 3),
            "session": self.session.to_dict() if self.session else None,
            "decision": self.decision.to_dict() if self.decision else None,
        }
