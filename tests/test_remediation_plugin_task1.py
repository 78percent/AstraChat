"""Regression tests for Task 1: plugin P0/P1 correctness and concurrency fixes."""
from __future__ import annotations

import asyncio
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

from plugins.astrbot_plugin_roleplay_gateway.console.admin import ConsoleAdmin, config_version
from plugins.astrbot_plugin_roleplay_gateway.console.member_memory import read_member_view
from plugins.astrbot_plugin_roleplay_gateway.console.runtime import apply_runtime
from plugins.astrbot_plugin_roleplay_gateway.gate import ApiAccepted, Envelope, GateSettings, ReceiptStore
from plugins.astrbot_plugin_roleplay_gateway.memory_store import MemoryStore, Namespace
from plugins.astrbot_plugin_roleplay_gateway.message_aggregation import AggregationSettings
from plugins.astrbot_plugin_roleplay_gateway.native_bridge import NativeBridgeServer
from plugins.astrbot_plugin_roleplay_gateway.native_settings import settings_from_config as native_settings
from plugins.astrbot_plugin_roleplay_gateway.neutral_stream import StreamSafetyGuard
from plugins.astrbot_plugin_roleplay_gateway.persona import PersonaSnapshot
from plugins.astrbot_plugin_roleplay_gateway.roleplay_stream import RoleplayStreamService
from plugins.astrbot_plugin_roleplay_gateway.segment_delivery import SegmentLedger
from plugins.astrbot_plugin_roleplay_gateway.stream_reply import ReplyLimits


def _make_event(incoming="1", *, sender="wxid_user1", kind="group", group="123@chatroom",
                text="你好", mentions=("wxid_bot",), modality="text", received_at=1000.0):
    return Envelope(
        "wechat-native-sakura", "wxid_bot", sender, incoming, kind,
        group_id=group if kind == "group" else None,
        text=text, mentions=mentions, received_at=received_at, input_modality=modality,
    )


class Task1RoleplayStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.receipts = ReceiptStore(self.base / "receipts.sqlite3")
        self.segments = SegmentLedger(self.base / "segments.sqlite3")
        self.memory = MemoryStore(self.base / "memory.sqlite3")
        await self.receipts.open()
        await self.segments.open()
        await self.memory.open()
        self.settings = GateSettings(
            enabled=True, mode="roleplay_stream", platform_id="wechat-native-sakura",
            bot_self_id="wxid_bot", id_kind="wechat_native",
            admin_private_ids=frozenset({"wxid_user1"}),
            allowed_group_ids=frozenset({"123@chatroom"}),
            allowed_private_ids=frozenset({"wxid_user1"}),
            send_timeout_seconds=1.0,
        )
        self.persona = PersonaSnapshot("demo", "a" * 64, "测试角色", "你是测试角色。")
        self.guard = StreamSafetyGuard()
        self.service = RoleplayStreamService(
            self.settings, self.receipts, self.segments, lambda: Obj(),
            persona=self.persona, memory=self.memory, guard=self.guard,
            limits=ReplyLimits(first_receipt_seconds=2, generation_seconds=3, total_seconds=4, cleanup_seconds=0.2),
            segment_interval=0.001, emit=lambda _row: None, enabled=lambda: True,
        )

    async def asyncTearDown(self):
        await self.service.close()
        await self.memory.close()
        await self.segments.close()
        await self.receipts.close()
        self.temp.cleanup()

    async def test_unwoken_group_followup_joins_active_aggregation_window(self):
        self.service.aggregation = AggregationSettings(True, 0.2, 0.6)
        first = _make_event("1", text="机器人你好", mentions=("wxid_bot",))
        followup = _make_event("2", sender="wxid_user2", text="顺便问一下", mentions=())
        # Create an active batch manually to test eligibility_reason directly.
        from plugins.astrbot_plugin_roleplay_gateway.message_aggregation import AggregationWindow
        now = asyncio.get_running_loop().time()
        self.service._batches[first.session] = AggregationWindow(first, self.service.aggregation, now=now)
        self.assertIsNone(self.service.eligibility_reason(followup))
        # Outside any batch and without group_voice_ai_wake, unwoken group message stays rejected.
        self.service._batches.clear()
        self.assertEqual(self.service.eligibility_reason(followup), "wake_not_matched")

    async def test_group_voice_ai_wake_is_reachable(self):
        self.service.group_voice_ai_wake = True
        self.service.voice_intent = Obj(close=AsyncMock())
        voice_event = _make_event("10", text="在吗", mentions=(), modality="voice")
        self.assertIsNone(self.service.eligibility_reason(voice_event))

    async def test_aggregation_batch_caps_at_memory_store_limit_32(self):
        from plugins.astrbot_plugin_roleplay_gateway.memory_store import MAX_BATCH_INPUTS
        from plugins.astrbot_plugin_roleplay_gateway.message_aggregation import AggregationWindow
        self.assertEqual(MAX_BATCH_INPUTS, 32)
        self.service.aggregation = AggregationSettings(True, 5.0, 20.0)
        now = asyncio.get_running_loop().time()
        first = _make_event("1", text="msg 1")
        batch = AggregationWindow(first, self.service.aggregation, now=now)
        batch.senders = {"1": AsyncMock(return_value=ApiAccepted())}
        for i in range(2, 33):
            batch.append(_make_event(str(i), text=f"msg {i}", mentions=()), now=now)
        self.assertEqual(len(batch.items), 32)
        self.service._batches[first.session] = batch
        thirty_third = _make_event("33", text="msg 33", mentions=())
        result = await self.service._admit(thirty_third, AsyncMock(return_value=ApiAccepted()))
        self.assertEqual(result, "REJECTED")
        self.assertEqual(len(batch.items), 32)

    async def test_zombie_aggregation_window_removed_on_duplicate_with_inserted_false(self):
        self.service.aggregation = AggregationSettings(True, 5.0, 20.0)
        event = _make_event("99", text="重复消息")
        # Simulate key already tracked in _queued_epochs (inserted=False) while no batch exists.
        self.service._queued_epochs[(event.platform_id, "99")] = 0
        with patch.object(RoleplayStreamService.__mro__[1], "_admit", new=AsyncMock(return_value="DUPLICATE")):
            result = await self.service._admit(event, AsyncMock(return_value=ApiAccepted()))
        self.assertEqual(result, "DUPLICATE")
        self.assertNotIn(event.session, self.service._batches)

    async def test_unwoken_group_chatter_keeps_wake_not_matched_during_busy_or_frozen_batch(self):
        from plugins.astrbot_plugin_roleplay_gateway.message_aggregation import AggregationWindow
        self.service.aggregation = AggregationSettings(True, 5.0, 20.0)
        first = _make_event("1", text="机器人你好", mentions=("wxid_bot",))
        chatter = _make_event("2", sender="wxid_user2", text="随便聊聊", mentions=(), received_at=1000.0)
        self.service._busy_intervals[first.session] = [(995.0, 1005.0)]
        self.assertEqual(self.service.eligibility_reason(chatter), "wake_not_matched")
        self.service._busy_intervals.clear()
        window = AggregationWindow(first, self.service.aggregation, now=asyncio.get_running_loop().time())
        window.freeze()
        self.service._batches[first.session] = window
        self.assertEqual(self.service.eligibility_reason(chatter), "wake_not_matched")

    async def test_unwoken_event_cannot_start_new_turn_after_batch_closes(self):
        self.service.aggregation = AggregationSettings(True, 5.0, 20.0)
        chatter = _make_event("50", sender="wxid_user2", text="没艾特", mentions=())
        # Directly enter _admit with batch is None (simulating a race where open batch popped before lock).
        result = await self.service._admit(chatter, AsyncMock(return_value=ApiAccepted()))
        self.assertEqual(result, "IGNORED")
        self.assertEqual(getattr(result, "reason", None), "wake_not_matched")
        self.assertNotIn(chatter.session, self.service._batches)

    async def test_record_catches_memory_commit_value_error_without_blocking_guard(self):
        from plugins.astrbot_plugin_roleplay_gateway.provider_gate import SpeakerInput
        from plugins.astrbot_plugin_roleplay_gateway.segment_delivery import AttemptToken
        event = _make_event("70", text="你好")
        token = AttemptToken(event.platform_id, event.session, "b" * 64, 0, 0)
        ns = self.service.namespace(event)
        self.service._memory_contexts[token] = (ns, 0, (SpeakerInput("wxid_user1", "u1", "70", "你好"),))
        logs = []
        self.service.emit = logs.append
        row = Obj(sequence=1, outgoing_message_id=None, text="回复",
                  delivery_status="API_ACCEPTED", delivery_ref="ref-1", commit_allowed=True)
        res = Obj(sent=(row,), complete=True, reason="complete", unknown=0)
        with patch.object(RoleplayStreamService.__mro__[1], "_record", new=AsyncMock()), \
                patch.object(self.memory, "commit_turn", side_effect=ValueError("invalid_memory_inputs")):
            await self.service._record(event, token, res, "complete")
        self.assertFalse(self.guard.blocked)
        self.assertTrue(any(r.get("code") == "memory_commit_rejected" for r in logs))


class Task1NativeBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 1000.0
        self.sent_packets = []
        self.settings = GateSettings(
            enabled=True, mode="roleplay_stream", platform_id="wechat-native-sakura",
            bot_self_id="wxid_bot", id_kind="wechat_native",
            admin_private_ids=frozenset({"wxid_peer"}),
            allowed_group_ids=frozenset({"123@chatroom"}),
            allowed_private_ids=frozenset({"wxid_peer"}),
            send_timeout_seconds=3.5,
        )
        self.server = NativeBridgeServer(
            self.settings, token="a" * 64, accept=AsyncMock(return_value="ACCEPTED"),
            clock=lambda: self.now, voice_enabled=True,
        )

        class _FakeWs:
            def __init__(self, sink):
                self.sink = sink

            async def send_json(self, packet):
                self.sink.append(packet)

            async def close(self):
                pass

        from plugins.astrbot_plugin_roleplay_gateway.native_bridge import _Binding, _Connection
        self.conn = _Connection(_FakeWs(self.sent_packets), "a" * 32, self.now, scheduled=True)
        self.server._connection = self.conn
        self.event = _make_event("1", sender="wxid_peer", kind="private", mentions=(), modality="voice", received_at=1000.0)
        self.binding = _Binding(self.event, 1300.0, self.now)
        self.binding.admitted = True
        self.binding.ready.set()
        self.conn.events[self.event.incoming_message_id] = self.binding

    async def test_voice_prepare_fallback_sends_plain_text_not_commit_voice(self):
        async def resolve_fallback():
            await asyncio.sleep(0.01)
            req_id = self.sent_packets[-1]["request_id"]
            await self.server._frame(self.conn, {
                "type": "voice_prepared", "session": self.conn.session,
                "request_id": req_id, "status": "fallback",
            })

        task = asyncio.create_task(resolve_fallback())
        await self.server._prepare_voice(self.conn, self.binding, self.event, "你好")
        await task
        self.assertNotIn("你好", self.binding.prepared)

        async def resolve_send():
            await asyncio.sleep(0.01)
            req_id = self.sent_packets[-1]["request_id"]
            await self.server._frame(self.conn, {
                "type": "send_result", "session": self.conn.session,
                "request_id": req_id, "status": "native_completed",
            })

        send_task = asyncio.create_task(resolve_send())
        await self.server._send(self.conn, self.binding, self.event, "你好")
        await send_task
        self.assertEqual(self.sent_packets[-1]["type"], "send")
        self.assertNotIn("handle", self.sent_packets[-1])

    async def test_voice_prepare_timeout_sends_plain_text_not_commit_voice_none(self):
        with patch("plugins.astrbot_plugin_roleplay_gateway.native_bridge.asyncio.wait_for", side_effect=TimeoutError):
            await self.server._prepare_voice(self.conn, self.binding, self.event, "超时文本")
        self.assertEqual(self.sent_packets[-1]["type"], "cancel_voice")
        self.assertNotIn("超时文本", self.binding.prepared)

        async def resolve_send():
            await asyncio.sleep(0.01)
            req_id = self.sent_packets[-1]["request_id"]
            await self.server._frame(self.conn, {
                "type": "send_result", "session": self.conn.session,
                "request_id": req_id, "status": "native_completed",
            })

        send_task = asyncio.create_task(resolve_send())
        await self.server._send(self.conn, self.binding, self.event, "超时文本")
        await send_task
        self.assertEqual(self.sent_packets[-1]["type"], "send")
        self.assertNotIn("handle", self.sent_packets[-1])

    async def test_send_scheduled_uses_injected_clock_and_caps_timeout_at_8s(self):
        async def resolve_send():
            await asyncio.sleep(0.01)
            await self.server._frame(self.conn, {
                "type": "send_result", "session": self.conn.session,
                "request_id": "a" * 32, "status": "native_completed",
            })

        task = asyncio.create_task(resolve_send())
        await self.server.send_scheduled("group", "123@chatroom", "早安", "a" * 32, "b" * 32)
        await task
        self.assertEqual(self.sent_packets[-1]["expires_at"], 1003.5)

        # When send_timeout_seconds > 10, expires_at must stay capped at <= now + 8 to satisfy host's <= now + 10 rule.
        from dataclasses import replace as dc_replace
        self.server.settings = dc_replace(self.server.settings, send_timeout_seconds=20.0)
        async def resolve_send2():
            await asyncio.sleep(0.01)
            await self.server._frame(self.conn, {
                "type": "send_result", "session": self.conn.session,
                "request_id": "c" * 32, "status": "native_completed",
            })
        task2 = asyncio.create_task(resolve_send2())
        await self.server.send_scheduled("group", "123@chatroom", "晚安", "c" * 32, "d" * 32)
        await task2
        self.assertEqual(self.sent_packets[-1]["expires_at"], 1008.0)


class Task1ConsoleAdminAndMemberTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_member_view_handles_missing_memory_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            history = base / "memory.sqlite3"
            store = MemoryStore(history)
            await store.open()
            await store.close()
            sidecar = base / "memory.sqlite3.members.sqlite3"
            ns = Namespace("wechat-native-sakura", "group", "123@chatroom", "demo")
            with closing(sqlite3.connect(sidecar)) as db:
                db.execute("CREATE TABLE member_state (namespace TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute("INSERT INTO member_state VALUES (?, ?)", (
                    json.dumps(ns.values),
                    json.dumps({"enabled": True, "interval": 10, "revision": 1, "last_error": "", "entries": [], "fingerprints": {}}),
                ))
                db.commit()
            view = read_member_view(history, ns)
            self.assertEqual(view["entries"], [])
            self.assertTrue(view["settings"]["enabled"])

    async def test_apply_runtime_prunes_idle_adapters_and_returns_old_lookup(self):
        old_lookup = Obj(close=AsyncMock())
        new_lookup = Obj(close=AsyncMock())
        active_adapter = Obj(name="active")
        idle_adapter = Obj(name="idle")
        service = Obj(
            lookup=old_lookup,
            _available=[idle_adapter],
            _adapters=[active_adapter, idle_adapter],
            _attempts=[Obj(adapter=active_adapter)],
        )
        plugin = Obj(
            native_service=service,
            native_server=Obj(research_enabled=False, settings=None, image_enabled=False),
            lookup_settings=None,
            _make_lookup=lambda: new_lookup,
        )
        persona = PersonaSnapshot("demo", "a" * 64, "测试", "你是测试。")
        cfg = {
            "mode": "roleplay_stream", "native_enabled": True, "native_self_id": "wxid_bot",
            "native_bridge_token": "a" * 64,
            "native_allowed_group_ids": ["123@chatroom"], "native_allowed_private_ids": [],
            "persona_id": "demo", "persona_name": "测试", "persona_filename": "demo.txt",
            "persona_sha256": "a" * 64, "online_lookup": {"enabled": True},
        }
        replaced = apply_runtime(plugin, cfg, native_settings(cfg), persona, reset_adapters=True)
        self.assertIs(replaced, old_lookup)
        self.assertEqual(service._available, [])
        self.assertEqual(service._adapters, [active_adapter])

    async def test_console_admin_rejects_incomplete_pacing_with_value_error_not_key_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            cfg = {
                "native_enabled": True, "native_bot_self_id": "wxid_bot",
                "native_allowed_group_ids": ["123@chatroom"], "native_allowed_private_ids": [],
                "persona_id": "demo", "persona_name": "测试", "persona_filename": "demo.txt",
                "persona_sha256": "a" * 64, "console_profile": "deepseek",
                "console_model": "deepseek-chat", "console_profiles": {"deepseek": {"model": "deepseek-chat"}},
                "reply_pacing": {},
            }
            plugin = Obj(config=dict(cfg), native_service=None, native_server=None,
                         _stream_provider=AsyncMock(return_value=None), _write_runtime_status=lambda _x: None)
            admin = ConsoleAdmin(plugin, data)
            with self.assertRaises(ValueError) as ctx:
                await admin.execute({
                    "op": "settings", "configVersion": config_version(cfg),
                    "profile": "deepseek", "model": "deepseek-chat",
                    "pacing": {"max_bubbles": 2},
                    "nativeReplyProbability": 0.6, "contextLimit": 12,
                })
            self.assertEqual(str(ctx.exception), "invalid_reply_pacing")
            # NaN/inf/bool in delay bounds must also raise invalid_reply_pacing cleanly.
            with self.assertRaises(ValueError) as ctx2:
                await admin.execute({
                    "op": "settings", "configVersion": config_version(cfg),
                    "profile": "deepseek", "model": "deepseek-chat",
                    "pacing": {"max_bubbles": 2, "max_characters": 100,
                               "first_delay_min": float("nan"), "first_delay_max": 5,
                               "interval_min": 1, "interval_max": 2},
                    "nativeReplyProbability": 0.6, "contextLimit": 12,
                })
            self.assertEqual(str(ctx2.exception), "invalid_reply_pacing")

    async def test_console_admin_apply_allows_switching_away_from_missing_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "config").mkdir(parents=True)
            (data / "roleplay/personas").mkdir(parents=True)
            persona_bytes = "你是测试角色。".encode("utf-8")
            sha = hashlib.sha256(persona_bytes).hexdigest()
            filename = f"demo-{sha}.txt"
            (data / "roleplay/personas" / filename).write_bytes(persona_bytes)
            base_cfg = {
                "mode": "roleplay_stream", "native_enabled": True, "native_self_id": "wxid_bot",
                "native_bridge_token": "a" * 64,
                "native_allowed_group_ids": ["123@chatroom"], "native_allowed_private_ids": [],
                "persona_id": "demo", "persona_name": "测试", "persona_filename": filename,
                "persona_sha256": sha, "console_profile": "kouri",
                "console_model": "gpt-4o-mini",
                "console_profiles": {"deepseek": {"model": "deepseek-chat"}, "kouri": {"model": "gpt-4o-mini"}},
                "reply_pacing": {
                    "enabled": True, "first_delay_min": 5, "first_delay_max": 10,
                    "first_delay_mean": 7.5, "first_delay_std": 1.25,
                    "interval_min": 3, "interval_max": 5, "interval_mean": 4.0, "interval_std": 0.5,
                    "max_bubbles": 4, "max_characters": 125, "cooldown_seconds": 15,
                    "window_seconds": 60, "max_rounds": 3,
                },
                "native_reply_probability": 0.6, "console_context_limit": 12,
            }
            cfg_path = data / "config/astrbot_plugin_roleplay_gateway_config.json"
            cfg_path.write_text(json.dumps(base_cfg), encoding="utf-8")
            next_cfg = dict(base_cfg, console_profile="deepseek", console_model="deepseek-chat")

            async def stream_provider(*, allow_missing=False):
                if not allow_missing:
                    raise RuntimeError("model_provider_unavailable")
                return None

            router = Obj(resolve=lambda _c: None)
            plugin = Obj(
                config=dict(base_cfg), native_service=None, native_server=None,
                _stream_provider=stream_provider, _profiles=lambda: router,
                _write_runtime_status=lambda _x: None, _console_busy=False,
            )
            admin = ConsoleAdmin(plugin, data)
            admin.status = lambda: {"ok": True}
            result = await admin.apply(next_cfg, native_settings(next_cfg))
            self.assertTrue(result["changed"])
            self.assertEqual(plugin.config["console_profile"], "deepseek")

    async def test_apply_runtime_does_not_mutate_lookup_if_validate_deadlines_fails(self):
        old_lookup = Obj(close=AsyncMock())
        make_lookup = unittest.mock.MagicMock()
        service = Obj(lookup=old_lookup, _available=[], _adapters=[], _attempts=[])
        plugin = Obj(
            native_service=service,
            native_server=Obj(research_enabled=False, settings=None, image_enabled=False),
            lookup_settings=None,
            _make_lookup=make_lookup,
        )
        persona = PersonaSnapshot("demo", "a" * 64, "测试", "你是测试。")
        cfg = {
            "mode": "roleplay_stream", "native_enabled": True, "native_self_id": "wxid_bot",
            "native_bridge_token": "a" * 64,
            "native_allowed_group_ids": ["123@chatroom"], "native_allowed_private_ids": [],
            "persona_id": "demo", "persona_name": "测试", "persona_filename": "demo.txt",
            "persona_sha256": "a" * 64, "online_lookup": {"enabled": True},
            "reply_pacing": {
                "enabled": True, "first_delay_min": 100, "first_delay_max": 120,
                "first_delay_mean": 110, "first_delay_std": 5,
                "interval_min": 10, "interval_max": 20, "interval_mean": 15, "interval_std": 2,
                "max_bubbles": 4, "max_characters": 125, "cooldown_seconds": 15,
                "window_seconds": 60, "max_rounds": 3,
            },
        }
        with self.assertRaises(ValueError):
            apply_runtime(plugin, cfg, native_settings(cfg), persona, reset_adapters=True)
        self.assertIs(service.lookup, old_lookup)
        make_lookup.assert_not_called()

    async def test_console_admin_rollback_completes_even_if_previous_router_resolve_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "config").mkdir(parents=True)
            (data / "roleplay/personas").mkdir(parents=True)
            persona_bytes = "你是测试角色。".encode("utf-8")
            sha = hashlib.sha256(persona_bytes).hexdigest()
            filename = f"demo-{sha}.txt"
            (data / "roleplay/personas" / filename).write_bytes(persona_bytes)
            base_cfg = {
                "mode": "roleplay_stream", "native_enabled": True, "native_self_id": "wxid_bot",
                "native_bridge_token": "a" * 64,
                "native_allowed_group_ids": ["123@chatroom"], "native_allowed_private_ids": [],
                "persona_id": "demo", "persona_name": "测试", "persona_filename": filename,
                "persona_sha256": sha, "console_profile": "kouri",
                "console_model": "gpt-4o-mini",
                "console_profiles": {"deepseek": {"model": "deepseek-chat"}, "kouri": {"model": "gpt-4o-mini"}},
                "reply_pacing": {
                    "enabled": True, "first_delay_min": 5, "first_delay_max": 10,
                    "first_delay_mean": 7.5, "first_delay_std": 1.25,
                    "interval_min": 3, "interval_max": 5, "interval_mean": 4.0, "interval_std": 0.5,
                    "max_bubbles": 4, "max_characters": 125, "cooldown_seconds": 15,
                    "window_seconds": 60, "max_rounds": 3,
                },
                "native_reply_probability": 0.6, "console_context_limit": 12,
            }
            cfg_path = data / "config/astrbot_plugin_roleplay_gateway_config.json"
            cfg_path.write_text(json.dumps(base_cfg), encoding="utf-8")
            next_cfg = dict(base_cfg, console_profile="deepseek", console_model="deepseek-chat")

            class _Router:
                def resolve(self, cfg):
                    if cfg["console_profile"] == "kouri":
                        raise RuntimeError("kouri_key_missing")

            service = Obj(wait_idle=AsyncMock(), _available=[], _adapters=[], _attempts=[], lookup=None)
            plugin = Obj(
                config=dict(base_cfg), native_service=service, native_server=None,
                _stream_provider=AsyncMock(return_value=None), _profiles=lambda: _Router(),
                _write_runtime_status=lambda _x: None, _console_busy=False,
            )
            admin = ConsoleAdmin(plugin, data)
            with patch("plugins.astrbot_plugin_roleplay_gateway.console.admin.apply_runtime",
                       side_effect=[RuntimeError("boom"), None]) as mock_apply:
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    await admin.apply(next_cfg, native_settings(next_cfg))
            self.assertEqual(mock_apply.call_count, 2)
            self.assertEqual(plugin.config["console_profile"], "kouri")


if __name__ == "__main__":
    unittest.main()
