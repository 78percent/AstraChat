"""Regression tests for web search parsing/synthesis and on-demand WeChat contact scanning."""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import Mock, patch

from plugins.astrbot_plugin_roleplay_gateway.lookup_answer import compose
from plugins.astrbot_plugin_roleplay_gateway.lookup_intent import LookupPlan
from plugins.astrbot_plugin_roleplay_gateway.online_lookup import (
    ChatSearchResponse,
    LookupSettings,
    OnlineLookupService,
)
from plugins.astrbot_plugin_roleplay_gateway.online_tools import MAX_SEARCH_BODY_BYTES, _PreparedSearch
from scripts.console.contacts import ContactsController


class LookupSynthesisTests(unittest.TestCase):
    def test_compose_handles_fenced_json_string_evidence_and_strips_markdown(self):
        raw = (
            "```json\n"
            '{"answer": "### 今日快讯\\n- **气温** 22℃，微风[1]，详情见 [天气网](https://example.com/w)！", '
            '"evidence": ["1"], "coverage": "complete"}\n'
            "```"
        )
        result = compose(raw, 2)
        self.assertIsNotNone(result)
        answer, mode = result
        self.assertEqual(mode, "synthesized")
        self.assertNotIn("```", answer)
        self.assertNotIn("**", answer)
        self.assertNotIn("###", answer)
        self.assertNotIn("[1]", answer)
        self.assertNotIn("https://", answer)
        self.assertIn("气温", answer)
        self.assertIn("天气网", answer)

    def test_compose_truncates_overlong_answer_instead_of_discarding(self):
        long_text = "这是一条非常详细的事实说明。" * 80
        raw = json.dumps({"answer": long_text, "evidence": [1], "coverage": "complete"}, ensure_ascii=False)
        result = compose(raw, 1)
        self.assertIsNotNone(result)
        answer, mode = result
        self.assertEqual(mode, "synthesized")
        self.assertLessEqual(len(answer), 600)

    def test_compose_defaults_missing_coverage_and_rejects_dialogue_speech_format(self):
        raw = json.dumps({"answer": "已经帮你查到了，今天多云。", "evidence": [1]}, ensure_ascii=False)
        result = compose(raw, 1)
        self.assertEqual(result, ("已经帮你查到了，今天多云。", "synthesized"))
        # Ordinary dialogue {"speech": [...]} must still be rejected so retry triggers.
        self.assertIsNone(compose('{"speech": ["普通对话"]}', 1))
        # Out-of-range explicit evidence IDs must still be rejected.
        self.assertIsNone(compose('{"answer": "结论", "evidence": [99], "coverage": "complete"}', 1))


class SearchResponseParsingTests(unittest.TestCase):
    def test_max_search_body_bytes_allows_rich_responses(self):
        self.assertGreaterEqual(MAX_SEARCH_BODY_BYTES, 2 * 1024 * 1024)

    def test_http_search_accepts_bocha_and_brave_response_shapes(self):
        async def run():
            for payload in (
                {"data": {"webPages": {"value": [{"name": "A", "url": "https://example.com/a", "snippet": "Bocha snippet"}]}}},
                {"web": {"results": [{"title": "B", "url": "https://example.com/b", "description": "Brave desc"}]}},
                {"items": [{"title": "C", "url": "https://example.com/c", "summary": "Items summary"}]},
            ):
                async def fake_search(_query, body=payload):
                    return body

                svc = OnlineLookupService(LookupSettings(enabled=True), search=fake_search)
                res = await svc.lookup(LookupPlan("search", query="测试"), namespace="ns", timeout_seconds=5)
                self.assertEqual(res.status, "ok")
                self.assertEqual(len(res.sources), 1)
                await svc.close()

        asyncio.run(run())

    def test_kouri_chat_search_accepts_missing_role_and_responses_api(self):
        class FakeContent:
            def __init__(self, data: bytes):
                self._data = data

            async def iter_chunked(self, _size):
                yield self._data

        class FakeResponse:
            def __init__(self, payload: dict):
                self.status = 200
                self.headers = {}
                self.content = FakeContent(json.dumps(payload).encode("utf-8"))

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class FakeSession:
            def __init__(self, payload: dict):
                self._payload = payload

            def post(self, *args, **kwargs):
                return FakeResponse(self._payload)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        async def run():
            from types import SimpleNamespace

            searcher = _PreparedSearch(model="gpt-search", key="sk-test", revision="r1", timeout_seconds=10)
            for payload in (
                {"choices": [{"message": {"content": "直接返回正文，没有 role 字段"}}]},
                {"output_text": "Responses API 格式的正文"},
            ):
                fake_aiohttp = SimpleNamespace(
                    ClientSession=lambda **kwargs: FakeSession(payload),
                    ClientTimeout=lambda **kwargs: kwargs,
                )
                with patch.dict("sys.modules", {"aiohttp": fake_aiohttp}):
                    reply = await searcher("今日新闻")
                    self.assertIsInstance(reply, ChatSearchResponse)
                    self.assertTrue(reply.content)

        asyncio.run(run())


class ContactDetectionApiTests(unittest.TestCase):
    def test_managed_detect_calls_memory_scan_and_observes_contacts(self):
        native = Mock()
        native._account.return_value = {"id": "a" * 32, "self_id": "wxid_robot"}
        native.get.return_value = {
            "conversations": [
                {"id": "c1", "peer_id": "wxid_friend", "kind": "private", "remark": "", "source_name": "张三", "registered": False, "enabled": False},
                {"id": "c2", "peer_id": "12345@chatroom", "kind": "group", "remark": "", "source_name": "测试群", "registered": False, "enabled": False},
            ],
            "application": "saved",
        }
        controller = ContactsController(native, Mock(), Mock())
        scanned = {
            "contacts": [
                {"kind": "private", "peer_id": "wxid_friend", "name": "张三"},
                {"kind": "group", "peer_id": "12345@chatroom", "name": "测试群"},
            ],
            "reason": None,
        }
        with patch("scripts.console.contacts.scan_wechat_contacts", return_value=scanned) as scan:
            result = controller.get(f"accountId={'a' * 32}&detect=1")
        scan.assert_called_once_with(expected_self="wxid_robot")
        self.assertEqual(native.registry.observe.call_count, 2)
        self.assertEqual(result["detection"], {"scanned": True, "found": 2, "reason": None})
        self.assertEqual(len(result["discovered"]), 2)
