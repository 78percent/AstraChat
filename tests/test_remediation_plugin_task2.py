"""Regression tests for Task 2: plugin performance, observability, and version decoupling."""
from __future__ import annotations

import asyncio
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from plugins.astrbot_plugin_roleplay_gateway.console.admin import ConsoleAdmin
from plugins.astrbot_plugin_roleplay_gateway.member_memory import MemberMemoryStore
from plugins.astrbot_plugin_roleplay_gateway.memory_store import MemoryInput, MemoryReply, MemoryStore, Namespace
from plugins.astrbot_plugin_roleplay_gateway.online_lookup import LookupSettings, OnlineLookupService
from plugins.astrbot_plugin_roleplay_gateway import provider_gate as pg
from plugins.astrbot_plugin_roleplay_gateway.research_output import fit_bubble
from plugins.astrbot_plugin_roleplay_gateway.vision import ImageAttachment, ImageSource, VisionAdapter, VisionSettings


class Task2MemberAndMemoryPerfTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.memory = MemoryStore(self.base / "memory.sqlite3")
        await self.memory.open()
        self.members = MemberMemoryStore(self.memory)
        await self.members.open()
        self.ns = Namespace("wechat-native-sakura", "group", "123@chatroom", "demo")

    async def asyncTearDown(self):
        await self.members.close()
        await self.memory.close()
        self.temp.cleanup()

    async def test_member_memory_uses_wal_and_readonly_calls_do_not_write(self):
        with closing(sqlite3.connect(self.members.path)) as db:
            mode = db.execute("PRAGMA journal_mode").fetchone()[0].lower()
            self.assertEqual(mode, "wal")
        # Calling list_entries / recall / settings on a brand-new namespace must not insert a row.
        self.assertEqual(await self.members.list_entries(self.ns), ())
        self.assertEqual(await self.members.recall(self.ns, (), 500), "")
        settings = await self.members.settings(self.ns)
        self.assertFalse(settings.enabled)
        with closing(sqlite3.connect(self.members.path)) as db:
            count = db.execute("SELECT COUNT(*) FROM member_state").fetchone()[0]
        self.assertEqual(count, 0)

    async def test_memory_store_snapshot_existing_namespace_avoids_write_transaction(self):
        await self.memory.commit_turn(
            self.ns, expected_epoch=0, batch_id="b1", persona_revision="r1",
            inputs=(MemoryInput("1", "u1", "u1", "hi"),),
            replies=(MemoryReply(1, None, "hello", "API_ACCEPTED", "ref-1"),),
            complete=True,
        )
        with patch("plugins.astrbot_plugin_roleplay_gateway.memory_store._transaction",
                   side_effect=AssertionError("read-only snapshot must not open BEGIN IMMEDIATE")):
            snap = await self.memory.snapshot(self.ns, limit=5)
        self.assertEqual(len(snap.turns), 1)
        self.assertEqual(snap.turns[0].replies[0].text, "hello")


class Task2VersionAndAlgoTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_gate_accepts_compatible_patch_versions_and_rejects_major_mismatch(self):
        from tests.test_provider_gate import Backend, FakeClient, FakeProvider

        backend = Backend()
        provider = FakeProvider(backend)
        provider.request_headers = {"User-Agent": "astrbot/4.29.2"}
        provider.custom_headers = {}
        provider.client._custom_headers = {"User-Agent": "astrbot/4.29.2"}

        with patch.object(pg, "_runtime_contract", return_value=("4.29.2", "3.33.1", FakeProvider, FakeClient)):
            adapter = pg.FailFastOpenAI(provider)
            self.assertTrue(adapter.reusable)

        for bad_versions in [("5.0.0", "3.33.0"), ("4.29.1", "4.0.0"), ("4.28.0", "3.33.0"), ("4.29.1", "3.32.9")]:
            with self.subTest(versions=bad_versions):
                with patch.object(pg, "_runtime_contract", return_value=(*bad_versions, FakeProvider, FakeClient)):
                    with self.assertRaisesRegex(pg.AdapterUnavailable, "unsupported_runtime_version"):
                        pg.FailFastOpenAI(provider)

    def test_fit_bubble_binary_search_respects_char_and_utf8_byte_limits(self):
        text = "第一句话很长。" + "这是一段用于测试二分截断的中文内容，" * 40
        footer = "\n资料来源：\n1. https://example.com"
        out = fit_bubble(text, remaining=200, byte_limit=300, footer=footer)
        self.assertTrue(out.endswith(footer))
        self.assertLessEqual(len(out), 200)
        self.assertLessEqual(len(out.encode("utf-8")), 300)
        self.assertTrue(len(out) > len(footer))

    def test_prune_backups_keeps_latest_limit(self):
        from plugins.astrbot_plugin_roleplay_gateway.storage import prune_backups
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx in range(25):
                f = root / f"b-{idx:02d}.json"
                f.write_text("{}", encoding="utf-8")
            prune_backups(root, keep=20)
            remaining = list(root.glob("*.json"))
            self.assertEqual(len(remaining), 20)

    async def test_vision_adapter_offloads_image_validation_to_thread(self):
        buf = BytesIO()
        Image.new("RGB", (16, 16), (0, 128, 255)).save(buf, format="PNG")
        raw = buf.getvalue()
        calls = []
        real_to_thread = asyncio.to_thread

        async def spy_to_thread(func, *args, **kwargs):
            calls.append(getattr(func, "__name__", str(func)))
            return await real_to_thread(func, *args, **kwargs)

        adapter = VisionAdapter(lambda _m: Obj(), VisionSettings(True, "kourichat-vision"))
        with patch("plugins.astrbot_plugin_roleplay_gateway.vision.asyncio.to_thread", side_effect=spy_to_thread):
            # Provider call will fail on Obj(), which is fine; we only verify validate_image_bytes ran via to_thread.
            await adapter.describe([ImageAttachment(ImageSource("p", "s", "1", "u"), raw)], "看看")
        self.assertIn("validate_image_bytes", calls)

    async def test_console_admin_vision_test_surfaces_specific_failure_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            plugin = Obj(
                config={"vision": {"model": "kourichat-vision"}},
                _profiles=lambda: Obj(vision_provider=lambda _m: Obj()),
            )
            admin = ConsoleAdmin(plugin, data)
            fake_result = Obj(text="", failures=(Obj(reason="vision_timeout"),))
            with patch("plugins.astrbot_plugin_roleplay_gateway.vision.VisionAdapter.describe", new=AsyncMock(return_value=fake_result)):
                with self.assertRaises(ValueError) as ctx:
                    await admin.execute({"op": "vision_test", "model": "kourichat-vision"})
            self.assertEqual(str(ctx.exception), "vision_timeout")

    async def test_online_lookup_closes_pooled_http_session_on_close(self):
        created = []

        class _FakeSession:
            def __init__(self):
                self.closed = False
                self.close_calls = 0
                created.append(self)

            async def close(self):
                self.closed = True
                self.close_calls += 1

        service = OnlineLookupService(LookupSettings(enabled=True), search=lambda _q: [])
        fake = _FakeSession()
        service._http_session = fake
        await service.close()
        self.assertEqual(fake.close_calls, 1)
        self.assertIsNone(service._http_session)


if __name__ == "__main__":
    unittest.main()
