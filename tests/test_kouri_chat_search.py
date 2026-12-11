"""Kouri contract regression: synthetic credentials, no HTTP or real model requests."""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from plugins.astrbot_plugin_roleplay_gateway import online_tools as tools
from plugins.astrbot_plugin_roleplay_gateway import model_profiles


class Context:
    def __init__(self, value): self.value = value
    async def __aenter__(self): return self.value
    async def __aexit__(self, *args): return False


class KouriContracts(unittest.IsolatedAsyncioTestCase):
    def adapter(self, model="glm-5.1"):
        return tools.KouriChatSearch(Path("unused-fixture"), lambda: model, timeout_seconds=5)

    async def test_missing_model_never_reads_credentials(self):
        with patch.object(model_profiles, "read_credentials", side_effect=AssertionError("must stay lazy")):
            adapter = self.adapter("")
            with self.assertRaisesRegex(tools.SearchUnavailable, "search_model_required"):
                await adapter("public query")

    async def test_missing_key_is_static_and_lazy(self):
        with patch.object(model_profiles, "read_credentials", return_value={"key":"", "revision":"fixture"}):
            with self.assertRaisesRegex(tools.SearchUnavailable, "search_key_required"):
                self.adapter().prepare()

    async def test_model_revision_scope_and_secret_repr(self):
        with patch.object(model_profiles, "read_credentials", return_value={"key":"synthetic-secret", "revision":"r2"}):
            prepared = self.adapter().prepare()
        self.assertEqual(prepared.cache_scope, ("glm-5.1", "r2"))
        self.assertNotIn("synthetic-secret", repr(prepared))

    async def fake_request(self, status=200):
        calls=[]
        body={"choices":[{"message":{"role":"assistant", "content":"public answer", "annotations":[]}}]}
        async def chunks(size): yield json.dumps(body).encode()
        response=SimpleNamespace(status=status, headers={}, content=SimpleNamespace(iter_chunked=chunks))
        class Session:
            def post(self, url, **kwargs):
                calls.append((url, kwargs)); return Context(response)
        options=[]
        def session(**kwargs):
            options.append(kwargs); return Context(Session())
        fake=SimpleNamespace(ClientSession=session, ClientTimeout=lambda **kwargs: kwargs)
        with patch.dict("sys.modules", {"aiohttp":fake}), patch.object(model_profiles, "read_credentials", return_value={"key":"synthetic-secret", "revision":"r2"}):
            result=await self.adapter()("public query")
        return result,calls,options

    async def test_fixed_chat_request_sends_retrieval_instructions_and_only_current_query(self):
        result,calls,options=await self.fake_request()
        self.assertEqual(len(calls),1)
        url,kwargs=calls[0]
        self.assertEqual(url,"https://api.kourichat.com/v1/chat/completions")
        payload = kwargs["json"]
        self.assertEqual(set(payload), {"model", "stream", "messages"})
        self.assertEqual(payload["model"], "glm-5.1")
        self.assertIs(payload["stream"], False)
        instructions, user_message = payload["messages"]
        self.assertEqual(instructions["role"], "system")
        self.assertIn("联网检索", instructions["content"])
        self.assertNotIn("public query", instructions["content"])
        self.assertEqual(user_message, {"role": "user", "content": "public query"})
        self.assertFalse(kwargs["allow_redirects"])
        self.assertFalse(options[0]["trust_env"])
        self.assertEqual(result.annotations,())

    async def test_auth_and_rate_limit_fail_with_static_codes(self):
        for status,reason in ((401,"search_authentication_failed"),(403,"search_authentication_failed"),(429,"search_rate_limited")):
            with self.subTest(status=status), self.assertRaisesRegex(tools.SearchUnavailable,reason):
                await self.fake_request(status)
