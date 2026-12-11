import hashlib
import json
from types import SimpleNamespace
import unittest
from test_member_memory import MemberMemoryTests
from plugins.astrbot_plugin_roleplay_gateway.console_admin import ConsoleAdmin
from plugins.astrbot_plugin_roleplay_gateway.console_member_memory import read_member_view


class MemberConsoleTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = MemberMemoryTests.asyncSetUp
    asyncTearDown = MemberMemoryTests.asyncTearDown
    turn = MemberMemoryTests.turn
    seed = MemberMemoryTests.seed

    async def test_read_only_projection_is_identified_without_account_ids(self):
        await self.seed()
        before = self.memory.path.read_bytes()
        view = read_member_view(self.history.path, self.ns)
        self.assertEqual(view['entries'][0]['ownerLabel'], '同名')
        self.assertNotEqual(view['entries'][0]['ownerId'], 'a')
        self.assertNotIn('owner_id', json.dumps(view))
        self.assertEqual(before, self.memory.path.read_bytes())

    async def test_backup_clear_restore_contains_member_memory(self):
        entry = await self.seed()
        snapshot = await self.history.snapshot(self.ns)
        version = lambda s: f'{s.epoch}:{s.last_sequence}:{s.summary_revision}'
        await self.history.console_change(self.ns, {'action': 'backup', 'version': version(snapshot)})
        backup = next((self.history.path.parent/'console-backups').glob('*.json'))
        cleared = await self.history.console_change(self.ns, {'action': 'clear', 'version': version(snapshot)})
        self.assertEqual(await self.memory.list_entries(self.ns), ())
        await self.history.console_change(self.ns, {'action': 'restore', 'version': version(cleared), 'backupId': backup.stem})
        self.assertEqual((await self.memory.list_entries(self.ns))[0].content, entry.content)

    async def test_owner_console_settings_and_entry_delete(self):
        entry = await self.seed()
        service = SimpleNamespace(memory=self.history, member_memory=self.memory)
        plugin = SimpleNamespace(native_service=service)
        admin = ConsoleAdmin(plugin, self.history.path.parent)
        identifier = hashlib.sha256(json.dumps(['native', *self.ns.values], ensure_ascii=False).encode()).hexdigest()[:32]
        settings = await self.memory.settings(self.ns)
        await admin.context_change({'id': identifier, 'version': '0:1:0', 'action': 'member_settings',
                                    'enabled': True, 'interval': 25, 'expectedRevision': settings.revision})
        self.assertEqual((await self.memory.settings(self.ns)).interval, 25)
        await admin.context_change({'id': identifier, 'version': '0:1:0', 'action': 'member_forget',
                                    'entryId': entry.id, 'entryRevision': entry.revision})
        self.assertEqual(await self.memory.list_entries(self.ns), ())

    async def test_restore_after_only_member_edit_and_settings_change(self):
        entry = await self.seed()
        snapshot = await self.history.snapshot(self.ns)
        version = f'{snapshot.epoch}:{snapshot.last_sequence}:{snapshot.summary_revision}'
        await self.history.console_change(self.ns, {'action': 'backup', 'version': version})
        backup = next((self.history.path.parent/'console-backups').glob('*.json'))
        original_settings = await self.memory.settings(self.ns)
        await self.memory.edit_entry(self.ns, entry.id, 'changed only entry', expected_revision=entry.revision)
        await self.memory.configure(self.ns, enabled=False, interval=37)
        await self.history.console_change(self.ns, {'action': 'restore', 'version': version, 'backupId': backup.stem})
        self.assertEqual((await self.memory.list_entries(self.ns))[0].content, entry.content)
        restored = await self.memory.settings(self.ns)
        self.assertEqual((restored.enabled, restored.interval), (original_settings.enabled, original_settings.interval))

del MemberMemoryTests
