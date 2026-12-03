from __future__ import annotations

from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import (
    STATUS_CLOSED,
    STATUS_DONE,
    STATUS_IDLE,
    STATUS_RUNNING,
    VALID_STATUSES,
    Session,
)

# Tracking / transient query parameters stripped during URL canonicalization
_STRIP_QUERY_KEYS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "hl",
    "src",
    "from",
    "spm",
    "share",
}

_PROVIDER_HOST_RULES: Tuple[Tuple[str, str], ...] = (
    ("chatgpt.com", "chatgpt"),
    ("chat.openai.com", "chatgpt"),
    ("claude.ai", "claude"),
    ("gemini.google.com", "gemini"),
    ("aistudio.google.com", "gemini"),
    ("deepseek.com", "deepseek"),
    ("perplexity.ai", "perplexity"),
    ("grok.com", "grok"),
    ("kimi.moonshot.cn", "kimi"),
    ("kimi.com", "kimi"),
    ("doubao.com", "doubao"),
    ("yuanbao.tencent.com", "yuanbao"),
)


def detect_provider_from_url(url: str) -> str:
    """Identify AI provider or desktop app from a URL or synthetic win:// URI."""
    if not url:
        return "unknown"
    low = url.strip().lower()
    if low.startswith("win://"):
        parts = low[6:].split("/", 1)
        return parts[0] if parts and parts[0] else "desktop"
    parsed = urlsplit(low)
    host = parsed.hostname or ""
    for suffix, provider in _PROVIDER_HOST_RULES:
        if host == suffix or host.endswith("." + suffix):
            return provider
    return "web"


def normalize_url(url: str) -> str:
    """Normalize a web conversation URL or desktop URI into a stable index key."""
    raw = (url or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("win://"):
        return re.sub(r"\s+", " ", raw.lower()).rstrip("/")

    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    host = (parts.hostname or "").lower()
    # Unify chat.openai.com -> chatgpt.com and kimi.moonshot.cn -> kimi.com
    if host == "chat.openai.com":
        host = "chatgpt.com"
    elif host.startswith("www."):
        host = host[4:]

    port = parts.port
    if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        netloc = host
    elif port:
        netloc = f"{host}:{port}"
    else:
        netloc = host

    # Collapse duplicate slashes and drop trailing slash (except root)
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")

    # Strip tracking query params; sort remaining params for deterministic keys
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _STRIP_QUERY_KEYS and not k.lower().startswith("utm_")
    ]
    kept_params.sort(key=lambda kv: (kv[0], kv[1]))
    query = urlencode(kept_params)

    # Always drop fragment (#...)
    return urlunsplit((scheme, netloc, path, query, ""))


def _row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        canonical_url=row["canonical_url"],
        url=row["url"],
        kind=row["kind"],
        provider=row["provider"],
        title=row["title"],
        tab_id=row["tab_id"],
        window_id=row["window_id"],
        hwnd=row["hwnd"],
        process_name=row["process_name"],
        last_prompt=row["last_prompt"],
        last_response_preview=row["last_response_preview"],
        status=row["status"],
        last_active_at=row["last_active_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        visit_count=row["visit_count"],
    )


class SessionStore:
    """SQLite WAL focus timeline indexed by canonical conversation URL."""

    def __init__(self, db_path: str = "data/agent_switch.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            db_path,
            check_same_thread=False,
            isolation_level=None,  # explicit transactions / autocommit
        )
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA busy_timeout=5000;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    canonical_url TEXT UNIQUE NOT NULL,
                    url TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'web',
                    provider TEXT NOT NULL DEFAULT 'web',
                    title TEXT NOT NULL DEFAULT '',
                    tab_id INTEGER,
                    window_id INTEGER,
                    hwnd INTEGER,
                    process_name TEXT NOT NULL DEFAULT '',
                    last_prompt TEXT NOT NULL DEFAULT '',
                    last_response_preview TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'idle',
                    last_active_at REAL NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    visit_count INTEGER NOT NULL DEFAULT 1
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_last_active
                    ON sessions(last_active_at DESC);
                CREATE INDEX IF NOT EXISTS idx_sessions_provider
                    ON sessions(provider);
                CREATE INDEX IF NOT EXISTS idx_sessions_status
                    ON sessions(status);
                CREATE INDEX IF NOT EXISTS idx_sessions_tab_id
                    ON sessions(tab_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_hwnd
                    ON sessions(hwnd);

                CREATE TABLE IF NOT EXISTS focus_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    prev_status TEXT,
                    new_status TEXT,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_focus_events_time
                    ON focus_events(created_at DESC);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def upsert_session(
        self,
        *,
        url: str,
        provider: Optional[str] = None,
        title: Optional[str] = None,
        kind: str = "web",
        tab_id: Optional[int] = None,
        window_id: Optional[int] = None,
        hwnd: Optional[int] = None,
        process_name: Optional[str] = None,
        last_prompt: Optional[str] = None,
        last_response_preview: Optional[str] = None,
        status: Optional[str] = None,
        touch_active: bool = True,
        active_at: Optional[float] = None,
        event_type: Optional[str] = None,
    ) -> Tuple[Session, Optional[str]]:
        """Insert or update a session keyed by canonical URL.

        Returns `(session, prev_status)` so callers can detect transitions like
        `running -> done`.
        """
        canonical = normalize_url(url)
        if not canonical:
            raise ValueError("url must not be empty")

        now = time.time()
        ts_active = active_at if active_at is not None else now
        resolved_provider = (provider or detect_provider_from_url(url)).lower()

        if status is not None and status not in VALID_STATUSES:
            status = STATUS_IDLE

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM sessions WHERE canonical_url = ?",
                (canonical,),
            ).fetchone()

            if existing is None:
                final_status = status or STATUS_IDLE
                cur = self._conn.execute(
                    """
                    INSERT INTO sessions (
                        canonical_url, url, kind, provider, title,
                        tab_id, window_id, hwnd, process_name,
                        last_prompt, last_response_preview, status,
                        last_active_at, created_at, updated_at, visit_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        canonical,
                        url,
                        kind,
                        resolved_provider,
                        (title or "").strip()[:300],
                        tab_id,
                        window_id,
                        hwnd,
                        (process_name or "").strip(),
                        (last_prompt or "").strip()[:1000],
                        (last_response_preview or "").strip()[:1000],
                        final_status,
                        ts_active,
                        now,
                        now,
                    ),
                )
                session_id = cur.lastrowid
                if event_type or touch_active:
                    self._conn.execute(
                        """
                        INSERT INTO focus_events (session_id, event_type, prev_status, new_status, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (session_id, event_type or "created", None, final_status, now),
                    )
                row = self._conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
                return _row_to_session(row), None

            prev_status = existing["status"]
            new_title = (
                title.strip()[:300]
                if title is not None and title.strip()
                else existing["title"]
            )
            new_prompt = (
                last_prompt.strip()[:1000]
                if last_prompt is not None and last_prompt.strip()
                else existing["last_prompt"]
            )
            new_preview = (
                last_response_preview.strip()[:1000]
                if last_response_preview is not None and last_response_preview.strip()
                else existing["last_response_preview"]
            )
            new_tab_id = tab_id if tab_id is not None else existing["tab_id"]
            new_window_id = window_id if window_id is not None else existing["window_id"]
            new_hwnd = hwnd if hwnd is not None else existing["hwnd"]
            new_proc = (
                process_name.strip()
                if process_name is not None and process_name.strip()
                else existing["process_name"]
            )
            new_provider = (
                resolved_provider
                if provider or existing["provider"] in ("", "web", "unknown")
                else existing["provider"]
            )

            # Determine new status carefully:
            # If an already-closed tab is seen again with a tab_id or hwnd and no explicit status, reopen to idle
            if status is not None:
                new_status = status
            elif prev_status == STATUS_CLOSED and (tab_id is not None or hwnd is not None):
                new_status = STATUS_IDLE
            else:
                new_status = prev_status

            new_last_active = (
                max(existing["last_active_at"], ts_active)
                if touch_active
                else existing["last_active_at"]
            )
            visit_inc = 1 if touch_active else 0

            # If a tab_id moved to this URL, clear stale tab_id on other rows
            if tab_id is not None:
                self._conn.execute(
                    "UPDATE sessions SET tab_id = NULL WHERE tab_id = ? AND canonical_url != ?",
                    (tab_id, canonical),
                )

            self._conn.execute(
                """
                UPDATE sessions
                SET url = ?,
                    kind = ?,
                    provider = ?,
                    title = ?,
                    tab_id = ?,
                    window_id = ?,
                    hwnd = ?,
                    process_name = ?,
                    last_prompt = ?,
                    last_response_preview = ?,
                    status = ?,
                    last_active_at = ?,
                    updated_at = ?,
                    visit_count = visit_count + ?
                WHERE id = ?
                """,
                (
                    url,
                    kind or existing["kind"],
                    new_provider,
                    new_title,
                    new_tab_id,
                    new_window_id,
                    new_hwnd,
                    new_proc,
                    new_prompt,
                    new_preview,
                    new_status,
                    new_last_active,
                    now,
                    visit_inc,
                    existing["id"],
                ),
            )

            if event_type or prev_status != new_status or touch_active:
                self._conn.execute(
                    """
                    INSERT INTO focus_events (session_id, event_type, prev_status, new_status, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        existing["id"],
                        event_type
                        or ("status_change" if prev_status != new_status else "focus"),
                        prev_status,
                        new_status,
                        now,
                    ),
                )

            row = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (existing["id"],)
            ).fetchone()
            return _row_to_session(row), prev_status

    def mark_tab_closed(self, tab_id: int) -> Optional[Session]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE tab_id = ?", (tab_id,)
            ).fetchone()
            if row is None:
                return None
            prev_status = row["status"]
            self._conn.execute(
                """
                UPDATE sessions
                SET status = ?, tab_id = NULL, window_id = NULL, updated_at = ?
                WHERE id = ?
                """,
                (STATUS_CLOSED, now, row["id"]),
            )
            self._conn.execute(
                """
                INSERT INTO focus_events (session_id, event_type, prev_status, new_status, created_at)
                VALUES (?, 'closed', ?, ?, ?)
                """,
                (row["id"], prev_status, STATUS_CLOSED, now),
            )
            updated = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (row["id"],)
            ).fetchone()
            return _row_to_session(updated)

    def mark_hwnd_closed(self, hwnd: int) -> Optional[Session]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE hwnd = ?", (hwnd,)
            ).fetchone()
            if row is None:
                return None
            prev_status = row["status"]
            self._conn.execute(
                """
                UPDATE sessions
                SET status = ?, hwnd = NULL, updated_at = ?
                WHERE id = ?
                """,
                (STATUS_CLOSED, now, row["id"]),
            )
            self._conn.execute(
                """
                INSERT INTO focus_events (session_id, event_type, prev_status, new_status, created_at)
                VALUES (?, 'closed', ?, ?, ?)
                """,
                (row["id"], prev_status, STATUS_CLOSED, now),
            )
            updated = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (row["id"],)
            ).fetchone()
            return _row_to_session(updated)

    def reconcile_open_tabs(self, open_tab_ids: Iterable[int]) -> List[Session]:
        """Mark any web sessions whose tab_id is no longer open as closed."""
        open_set = set(open_tab_ids)
        closed_sessions: List[Session] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT tab_id FROM sessions WHERE kind = 'web' AND tab_id IS NOT NULL"
            ).fetchall()
            for r in rows:
                tid = r["tab_id"]
                if tid not in open_set:
                    s = self.mark_tab_closed(tid)
                    if s is not None:
                        closed_sessions.append(s)
        return closed_sessions

    def reconcile_open_hwnds(self, open_hwnds: Iterable[int]) -> List[Session]:
        """Mark any desktop sessions whose hwnd is no longer alive as closed."""
        open_set = set(open_hwnds)
        closed_sessions: List[Session] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT hwnd FROM sessions WHERE kind = 'desktop' AND hwnd IS NOT NULL"
            ).fetchall()
            for r in rows:
                hwnd = r["hwnd"]
                if hwnd not in open_set:
                    s = self.mark_hwnd_closed(hwnd)
                    if s is not None:
                        closed_sessions.append(s)
        return closed_sessions

    def get_by_id(self, session_id: int) -> Optional[Session]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            return _row_to_session(row) if row else None

    def get_by_canonical_url(self, url: str) -> Optional[Session]:
        canonical = normalize_url(url)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE canonical_url = ?", (canonical,)
            ).fetchone()
            return _row_to_session(row) if row else None

    def get_by_tab_id(self, tab_id: int) -> Optional[Session]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE tab_id = ?", (tab_id,)
            ).fetchone()
            return _row_to_session(row) if row else None

    def get_by_hwnd(self, hwnd: int) -> Optional[Session]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE hwnd = ?", (hwnd,)
            ).fetchone()
            return _row_to_session(row) if row else None

    def list_sessions(
        self,
        *,
        limit: int = 100,
        include_closed: bool = True,
        provider: Optional[str] = None,
        status: Optional[str] = None,
        kind: Optional[str] = None,
    ) -> List[Session]:
        clauses: List[str] = []
        params: List[Any] = []
        if not include_closed:
            clauses.append("status != ?")
            params.append(STATUS_CLOSED)
        if provider:
            clauses.append("provider = ?")
            params.append(provider.lower())
        if status:
            clauses.append("status = ?")
            params.append(status.lower())
        if kind:
            clauses.append("kind = ?")
            params.append(kind.lower())

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM sessions {where} ORDER BY last_active_at DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [_row_to_session(r) for r in rows]

    def get_focus_timeline(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT e.id, e.session_id, e.event_type, e.prev_status, e.new_status, e.created_at,
                       s.provider, s.title, s.canonical_url
                FROM focus_events e
                JOIN sessions s ON s.id = e.session_id
                ORDER BY e.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def stats(self) -> Dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM sessions GROUP BY status"
            ).fetchall()
            counts = {
                STATUS_RUNNING: 0,
                STATUS_DONE: 0,
                STATUS_IDLE: 0,
                STATUS_CLOSED: 0,
            }
            total = 0
            for r in rows:
                counts[r["status"]] = r["cnt"]
                total += r["cnt"]
            counts["total"] = total
            return counts
