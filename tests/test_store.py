from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from agent_switch.models import STATUS_CLOSED, STATUS_DONE, STATUS_IDLE, STATUS_RUNNING
from agent_switch.store import SessionStore, detect_provider_from_url, normalize_url


class TestStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "test_agent_switch.db")
        self.store = SessionStore(self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_wal_mode_enabled(self) -> None:
        self.assertEqual(self.store.journal_mode(), "wal")

    def test_url_normalization_and_provider_detection(self) -> None:
        u1 = "https://chat.openai.com/c/abc-123/?utm_source=test#section"
        u2 = "https://chatgpt.com/c/abc-123"
        self.assertEqual(normalize_url(u1), normalize_url(u2))
        self.assertEqual(detect_provider_from_url(u1), "chatgpt")
        self.assertEqual(detect_provider_from_url("https://claude.ai/chat/111"), "claude")
        self.assertEqual(detect_provider_from_url("https://gemini.google.com/app/222"), "gemini")
        self.assertEqual(detect_provider_from_url("https://chat.deepseek.com/a/chat/s/333"), "deepseek")
        self.assertEqual(detect_provider_from_url("https://www.perplexity.ai/search/foo"), "perplexity")
        self.assertEqual(detect_provider_from_url("https://kimi.moonshot.cn/chat/444"), "kimi")
        self.assertEqual(detect_provider_from_url("https://www.doubao.com/chat/555"), "doubao")
        self.assertEqual(detect_provider_from_url("https://yuanbao.tencent.com/chat/666"), "yuanbao")
        self.assertEqual(detect_provider_from_url("win://cursor/agent_switch"), "cursor")

    def test_upsert_merges_by_canonical_url_and_detects_running_to_done(self) -> None:
        s1, prev1 = self.store.upsert_session(
            url="https://claude.ai/chat/999?utm_medium=email",
            title="Refactor Auth Module",
            tab_id=42,
            last_prompt="Refactor OAuth2 token refresh",
            status=STATUS_RUNNING,
        )
        self.assertIsNone(prev1)
        self.assertEqual(s1.status, STATUS_RUNNING)
        self.assertEqual(s1.provider, "claude")

        # Update via canonical URL without repeating last_prompt -> preserves last_prompt
        s2, prev2 = self.store.upsert_session(
            url="https://claude.ai/chat/999#bottom",
            tab_id=42,
            last_response_preview="Here is the refactored OAuth2 manager...",
            status=STATUS_DONE,
        )
        self.assertEqual(s2.id, s1.id)
        self.assertEqual(prev2, STATUS_RUNNING)
        self.assertEqual(s2.status, STATUS_DONE)
        self.assertEqual(s2.last_prompt, "Refactor OAuth2 token refresh")
        self.assertIn("OAuth2 manager", s2.last_response_preview)

    def test_mark_tab_closed_retains_url_and_reopens_cleanly(self) -> None:
        s, _ = self.store.upsert_session(
            url="https://kimi.moonshot.cn/chat/tax-2026",
            title="德国报税攻略 2026",
            tab_id=77,
            last_prompt="ELSTER 退税清单",
            status=STATUS_DONE,
        )
        closed = self.store.mark_tab_closed(77)
        self.assertIsNotNone(closed)
        self.assertEqual(closed.status, STATUS_CLOSED)
        self.assertIsNone(closed.tab_id)
        self.assertEqual(closed.url, "https://kimi.moonshot.cn/chat/tax-2026")
        self.assertEqual(closed.last_prompt, "ELSTER 退税清单")

        # Reopen same URL with a new tab_id
        reopened, prev = self.store.upsert_session(
            url="https://kimi.moonshot.cn/chat/tax-2026",
            tab_id=108,
        )
        self.assertEqual(reopened.id, s.id)
        self.assertEqual(prev, STATUS_CLOSED)
        self.assertEqual(reopened.status, STATUS_IDLE)
        self.assertEqual(reopened.tab_id, 108)

    def test_focus_timeline_and_reconcile(self) -> None:
        t0 = time.time() - 100
        self.store.upsert_session(url="https://chatgpt.com/c/1", tab_id=1, active_at=t0)
        self.store.upsert_session(url="https://claude.ai/chat/2", tab_id=2, active_at=t0 + 50)
        closed = self.store.reconcile_open_tabs([2])
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].provider, "chatgpt")

        ordered = self.store.list_sessions(include_closed=True)
        self.assertEqual(ordered[0].provider, "claude")
        timeline = self.store.get_focus_timeline(limit=10)
        self.assertGreaterEqual(len(timeline), 3)


if __name__ == "__main__":
    unittest.main()
