"""Clear-only recovery and conversation worldbooks; synthetic stores only."""
import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

from plugins.astrbot_plugin_roleplay_gateway.console.features import ConsoleFeatures
from plugins.astrbot_plugin_roleplay_gateway.console.memory import namespace_key, version
from plugins.astrbot_plugin_roleplay_gateway.memory_store import MemoryStore, Namespace, MemoryInput, MemoryReply
from plugins.astrbot_plugin_roleplay_gateway.persona import PersonaSnapshot
from plugins.astrbot_plugin_roleplay_gateway.roleplay_stream import RoleplayStreamService
from plugins.astrbot_plugin_roleplay_gateway.reply_pacing import ReplyPacing
from plugins.astrbot_plugin_roleplay_gateway.segment_delivery import AttemptToken
from plugins.astrbot_plugin_roleplay_gateway.provider_gate import SpeakerInput


def entry(content="default", identity="world"):
    return dict(id=identity, title="World", content=content, enabled=True, mode="always", position="after", keywords=[])


def scope(peer="123@chatroom", kind="group"):
    return dict(channel="native", kind=kind, peerId=peer)


class ClearBackupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = MemoryStore(self.root / "memory.sqlite3")
        await self.store.open()
        self.ns = Namespace("wechat-native-sakura", "group", "123@chatroom", "role")
        self.other = Namespace("wechat-native-sakura", "group", "456@chatroom", "role")
        for ns in (self.ns, self.other):
            await self.seed(self.store, ns)

    async def seed(self, store, ns):
        await store.commit_turn(ns, expected_epoch=0, batch_id="one", persona_revision="rev",
            inputs=(MemoryInput("1", "wxid_user", "User", "original input"),),
            replies=(MemoryReply(0, "reply", "original reply"),), complete=True)

    async def asyncTearDown(self):
        await self.store.close()
        self.temp.cleanup()

    async def change(self, action, ns=None, **fields):
        ns = ns or self.ns
        snap = await self.store.snapshot(ns)
        return await self.store.console_change(ns, dict(action=action,
            version=f"{snap.epoch}:{snap.last_sequence}:{snap.summary_revision}", **fields))

    def backups(self, ns=None):
        return sorted((self.root / "console-backups").glob(namespace_key(ns or self.ns) + "-*.json"))

    async def test_non_clear_changes_never_create_recovery_files(self):
        await self.change("edit", sequence=1, role="user", index=0, text="edited")
        await self.change("summary", text="new summary")
        await self.change("delete_message", sequence=1, role="assistant", index=0)
        await self.change("delete_group", role="user", messages=[dict(sequence=1,index=0)])
        await self.change("delete_turn", ns=self.other, sequence=1)
        self.assertEqual(list((self.root / "console-backups").glob("*.json")), [])

    async def test_clear_replaces_only_its_scope_and_restore_never_backs_up(self):
        await self.change("summary", text="saved summary")
        await self.change("clear", ns=self.other)
        other_backup = self.backups(self.other)[0].read_bytes()
        await self.change("clear")  # old caller defaults to backup enabled
        first = self.backups()[0]
        saved = first.read_bytes()
        restored = await self.change("restore", backupId=first.stem)
        self.assertEqual(restored.summary, "saved summary")
        self.assertEqual(restored.turns[0].inputs[0].text, "original input")
        self.assertEqual([p.read_bytes() for p in self.backups()], [saved])
        await self.change("edit", sequence=1, role="user", index=0, text="newest input")
        await self.change("clear", backupBeforeClear=True)
        self.assertEqual(len(self.backups()), 1)
        self.assertNotEqual(first, self.backups()[0])
        self.assertIn("newest input", self.backups()[0].read_text("utf-8"))
        self.assertEqual(self.backups(self.other)[0].read_bytes(), other_backup)
        await self.change("clear", backupBeforeClear=False)
        self.assertEqual(len(self.backups()), 1)
        with self.assertRaisesRegex(ValueError, "invalid_backup"):
            await self.change("restore", backupId=self.backups(self.other)[0].stem)

    async def test_backup_false_and_old_alias_are_strict_and_compatible(self):
        for fields in (dict(backupBeforeClear=False), dict(backup=False)):
            await self.change("clear", **fields)
            self.assertEqual(self.backups(), [])
        for fields in (dict(backupBeforeClear=0), dict(backupBeforeClear="false"),
                       dict(backupBeforeClear=None), dict(backupBeforeClear=False, backup=True)):
            with self.assertRaisesRegex(ValueError, "invalid_backup_flag"):
                await self.change("clear", **fields)

    async def test_manual_backup_removed_and_version_safety_unchanged(self):
        with self.assertRaisesRegex(ValueError, "invalid_action"):
            await self.change("backup")
        await self.change("summary", text="after")
        with self.assertRaisesRegex(ValueError, "revision_conflict"):
            await self.store.console_change(self.ns, dict(action="clear", version="0:1:0"))
        self.assertEqual(self.backups(), [])

    async def test_account_and_persona_backup_isolation(self):
        second = MemoryStore(self.root / "account2" / "memory.sqlite3")
        await second.open()
        try:
            await self.seed(second, self.ns)
            await second.console_change(self.ns, dict(action="clear", version="0:1:0"))
            persona = Namespace(self.ns.platform_id, self.ns.kind, self.ns.peer_id, "another-role")
            await self.seed(self.store, persona)
            await self.change("clear", ns=persona)
            await self.change("clear")
            self.assertEqual(len(list((second.path.parent / "console-backups").glob("*.json"))), 1)
            self.assertEqual(len(self.backups(persona)), 1)
            self.assertEqual(len(self.backups()), 1)
        finally:
            await second.close()


class ScopedWorldbookTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.memory = MemoryStore(self.root / "memory.sqlite3")
        await self.memory.open()
        self.parts = []
        async def consume(adapter, parts, callback):
            self.parts.append(parts)
            await callback("Synthetic response")
        self.service = Obj(settings=Obj(allowed_group_ids={"123@chatroom", "456@chatroom"},
            allowed_private_ids={"wxid_friend"}, platform_id="wechat-native-sakura", reply_pacing=ReplyPacing()),
            persona=PersonaSnapshot("role", "rev", "Role", "Persona prompt"), memory=self.memory,
            _closing=False, blocked=False, _lease_adapter=lambda:Obj(pending_tasks=0, reusable=True),
            _consume_reply=consume, _available=[], _block=lambda _:None)
        self.plugin = Obj(config={"persona_id":"role"}, native_service=self.service, native_server=None,
            _native_enabled=lambda:True, _shared_parallel=asyncio.Semaphore(1))
        self.admin = Obj(plugin=self.plugin, data=self.root)
        self.features = ConsoleFeatures(self.admin)

    async def asyncTearDown(self):
        await self.features.close()
        await self.memory.close()
        self.temp.cleanup()

    async def save(self, values, selected=None):
        return await self.features.manage(dict(action="worldbook", revision=self.features.state["revision"],
            personaId="role", entries=values, **({"scope":selected} if selected else {})))

    async def test_scoped_override_fallback_empty_override_and_reload(self):
        await self.save([entry("inherited")])
        before = await self.features.manage(dict(scope=scope()))
        self.assertTrue(before["inherited"])
        result = await self.save([entry("only room one")], scope())
        self.assertEqual(result["scope"], scope())
        self.assertFalse(result["inherited"])
        self.assertEqual(self.features.worlds("role", scope()), [entry("only room one")])
        self.assertEqual(self.features.worlds("role", scope("456@chatroom")), [entry("inherited")])
        self.assertEqual(self.features.worlds("role"), [entry("inherited")])
        await self.save([], scope("wxid_friend", "private"))
        reloaded = ConsoleFeatures(self.admin, recover_runs=False)
        self.assertEqual(reloaded.worlds("role", scope("wxid_friend", "private")), [])
        self.assertEqual(reloaded.worlds("other-role", scope()), [])
        other = ConsoleFeatures(Obj(plugin=self.plugin, data=self.root / "other-account"))
        self.assertEqual(other.worlds("role", scope()), [])

    async def test_invalid_scope_and_stale_persona_or_revision_do_not_mutate(self):
        for selected in ({}, {"channel":"other","kind":"group","peerId":"123@chatroom"},
                         scope("wxid_friend"), scope("123@chatroom", "private"),
                         {**scope(),"accountId":"cross-account"}):
            with self.assertRaisesRegex(ValueError, "invalid_worldbook_scope"):
                await self.features.manage(dict(action="worldbook", revision=0, personaId="role", entries=[], scope=selected))
        await self.save([entry()], scope())
        for values in (dict(revision=0, personaId="role"), dict(revision=1, personaId="other-role")):
            with self.assertRaisesRegex(ValueError, "revision_conflict"):
                await self.features.manage(dict(action="worldbook", entries=[], scope=scope(), **values))

    async def test_scheduled_generation_uses_target_scope(self):
        await self.save([entry("GLOBAL")])
        await self.save([entry("ROOM_ONE_ONLY")], scope())
        for target in self.features.targets(private=True):
            await self.features.render(dict(mode="persona", targetId=target["id"], content="hello"))
            prompt = str(self.parts[-1])
            if target["peer"] == "123@chatroom":
                self.assertIn("ROOM_ONE_ONLY", prompt)
                self.assertNotIn("GLOBAL", prompt)
            else:
                self.assertIn("GLOBAL", prompt)
                self.assertNotIn("ROOM_ONE_ONLY", prompt)

    async def test_dialogue_lookup_receives_actual_memory_namespace(self):
        await self.save([entry("GLOBAL")])
        await self.save([entry("ROOM_ONE_ONLY")], scope())
        ns = Namespace("wechat-native-sakura", "group", "123@chatroom", "role")
        event = Obj(platform_id=ns.platform_id, incoming_message_id="1", sender_id="wxid_friend", display_name="Friend", text="hello")
        captured = []
        def lookup(namespace):
            captured.append(namespace)
            return self.features.worlds(namespace.persona_id, scope(namespace.peer_id, namespace.kind))
        service = Obj(voice_intent=None, namespace=lambda _:ns, memory=self.memory, _memory_epochs={},
            _queued_epochs={(event.platform_id,"1"):0}, _batch_inputs=lambda _:[event], memory_learning=None,
            _prepare_images=AsyncMock(return_value=((SpeakerInput("wxid_friend", "Friend", "1", "hello"),),"")), member_memory=None, _lookup_turns={},
            _input_key=lambda _:"input", _voice_modes={}, settings=self.service.settings,
            persona=self.service.persona, worldbook_source=lookup, _memory_contexts={},
            _token=lambda _:AttemptToken("fixture", "session", "batch", 0, 0))
        # The final token is immaterial to lookup; preserve the real dataclass from the service contract.
        _, parts = await RoleplayStreamService._prepare_prompt(service, event)
        self.assertEqual(captured, [ns])
        self.assertIn("ROOM_ONE_ONLY", str(parts))
        self.assertNotIn("GLOBAL", str(parts))


if __name__ == "__main__":
    unittest.main()
