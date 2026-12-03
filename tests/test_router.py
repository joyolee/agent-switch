from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from agent_switch.config import LLMConfig, RouterConfig
from agent_switch.models import (
    INTENT_PEEK,
    INTENT_SWITCH,
    STATUS_CLOSED,
    STATUS_DONE,
    STATUS_IDLE,
    STATUS_RUNNING,
    Session,
)
from agent_switch.router import HeuristicRouter, HybridRouter, detect_intent


class TestRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.now = time.time()
        self.sessions = [
            Session(
                id=1,
                canonical_url="https://claude.ai/chat/auth",
                url="https://claude.ai/chat/auth",
                provider="claude",
                title="OAuth2 Token Refactor",
                last_prompt="Fix refresh token race condition in FastAPI",
                last_response_preview="Use an asyncio lock around token refresh.",
                status=STATUS_RUNNING,
                last_active_at=self.now - 30,
            ),
            Session(
                id=2,
                canonical_url="https://chat.deepseek.com/a/chat/s/sql",
                url="https://chat.deepseek.com/a/chat/s/sql",
                provider="deepseek",
                title="PostgreSQL Query Optimization",
                last_prompt="帮我优化这个 SQL 慢查询索引",
                last_response_preview="建议在 (user_id, created_at) 上建立复合索引",
                status=STATUS_DONE,
                last_active_at=self.now - 120,
            ),
            Session(
                id=3,
                canonical_url="https://kimi.moonshot.cn/chat/steuer",
                url="https://kimi.moonshot.cn/chat/steuer",
                provider="kimi",
                title="Steuererklärung 2026 德国报税",
                last_prompt="Werbungskosten Homeoffice Pauschale 计算",
                last_response_preview="每天 6 欧元，最高 1260 欧元",
                status=STATUS_CLOSED,
                last_active_at=self.now - 900,
            ),
            Session(
                id=4,
                canonical_url="win://cursor/agent_switch",
                url="win://cursor/agent_switch",
                kind="desktop",
                provider="cursor",
                title="app.py - agent_switch - Cursor",
                hwnd=98765,
                process_name="Cursor.exe",
                status=STATUS_IDLE,
                last_active_at=self.now - 15,
            ),
            Session(
                id=5,
                canonical_url="https://www.doubao.com/chat/travel",
                url="https://www.doubao.com/chat/travel",
                provider="doubao",
                title="慕尼黑周末徒步路线",
                last_prompt="推荐一个阿尔卑斯山一日徒步",
                last_response_preview="Eibsee 到 Zugspitze 观景线非常合适",
                status=STATUS_DONE,
                last_active_at=self.now - 600,
            ),
        ]
        self.router = HeuristicRouter()

    def test_intent_detection_multilingual(self) -> None:
        self.assertEqual(detect_intent("看看状态"), INTENT_PEEK)
        self.assertEqual(detect_intent("DeepSeek 跑完了吗？"), INTENT_PEEK)
        self.assertEqual(detect_intent("wie weit ist claude, fertig?"), INTENT_PEEK)
        self.assertEqual(detect_intent("check status"), INTENT_PEEK)
        self.assertEqual(detect_intent("切回刚才那个 Claude"), INTENT_SWITCH)
        self.assertEqual(detect_intent("back to deepseek sql"), INTENT_SWITCH)
        self.assertEqual(detect_intent("zurück zu Cursor"), INTENT_SWITCH)

    def test_multilingual_semantic_routing(self) -> None:
        # Mixed ZH + EN
        d1 = self.router.route("切到 deepseek 慢查询 SQL", self.sessions, now=self.now)
        self.assertEqual(d1.intent, INTENT_SWITCH)
        self.assertEqual(d1.target.id, 2)
        self.assertLess(d1.latency_ms, 5.0)

        # German umlaut folding + closed tab reopen
        d2 = self.router.route("reopen Steuererklaerung Homeoffice", self.sessions, now=self.now)
        self.assertEqual(d2.intent, INTENT_SWITCH)
        self.assertEqual(d2.target.id, 3)

        # Chinese CJK bigram match without naming provider
        d3 = self.router.route("阿尔卑斯山徒步", self.sessions, now=self.now)
        self.assertEqual(d3.target.id, 5)

        # German switch to desktop IDE
        d4 = self.router.route("zurück zu Cursor", self.sessions, now=self.now)
        self.assertEqual(d4.target.id, 4)

    def test_peek_intent_summary(self) -> None:
        d_done = self.router.route("看看哪些AI跑完了", self.sessions, now=self.now)
        self.assertEqual(d_done.intent, INTENT_PEEK)
        self.assertIn("RUNNING (1)", d_done.peek_summary)
        self.assertIn("DONE (2)", d_done.peek_summary)
        self.assertEqual(len(d_done.peek_sessions), 2)
        self.assertTrue(all(s.status == STATUS_DONE for s in d_done.peek_sessions))

        d_all = self.router.route("看看状态", self.sessions, now=self.now)
        self.assertEqual(d_all.intent, INTENT_PEEK)
        self.assertGreaterEqual(len(d_all.peek_sessions), 3)

    def test_sub_5ms_benchmark_120_sessions(self) -> None:
        many = list(self.sessions)
        for i in range(120):
            many.append(
                Session(
                    id=100 + i,
                    canonical_url=f"https://chatgpt.com/c/conv-{i}",
                    url=f"https://chatgpt.com/c/conv-{i}",
                    provider="chatgpt",
                    title=f"Synthetic conversation topic {i}",
                    last_prompt=f"Explain algorithm number {i} in Python",
                    status=STATUS_IDLE,
                    last_active_at=self.now - (i * 45),
                )
            )
        d = self.router.route("切到 deepseek 慢查询", many, now=self.now)
        self.assertEqual(d.target.id, 2)
        self.assertLess(d.latency_ms, 5.0)

    def test_hybrid_router_llm_fallback_on_low_confidence(self) -> None:
        hybrid = HybridRouter(
            RouterConfig(llm_fallback_threshold=0.5),
            LLMConfig(enabled=True, provider="openai", base_url="http://127.0.0.1:11434", model="qwen"),
        )
        fake_response = {
            "choices": [
                {
                    "message": {
                        "content": '{"intent":"SWITCH","session_index":2,"confidence":0.91,"summary":""}'
                    }
                }
            ]
        }
        with patch.object(hybrid.llm, "_post_json", return_value=fake_response) as mocked:
            decision = hybrid.route("totally unrelated gibberish xyzzy", self.sessions, now=self.now)
            self.assertTrue(mocked.called)
            self.assertEqual(decision.source, "llm")
            self.assertIsNotNone(decision.target)
            self.assertAlmostEqual(decision.confidence, 0.91, places=2)


if __name__ == "__main__":
    unittest.main()
