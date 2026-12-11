"""Persistent member-memory boundaries; all history is synthetic."""
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from plugins.astrbot_plugin_roleplay_gateway.memory_store import MemoryInput, MemoryReply, MemoryStore, Namespace
from plugins.astrbot_plugin_roleplay_gateway.member_memory import MemberMemoryStore
from plugins.astrbot_plugin_roleplay_gateway.provider_gate import SpeakerInput
from plugins.astrbot_plugin_roleplay_gateway.context_budget import estimate_tokens


class MemberMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.history = MemoryStore(Path(self.temp.name) / 'history.db')
        await self.history.open()
        self.memory = MemberMemoryStore(self.history)
        await self.memory.open()
        self.ns = Namespace('test', 'group', 'room', 'role')

    async def asyncTearDown(self):
        await self.memory.close()
        await self.history.close()
        self.temp.cleanup()

    async def turn(self, index, *, complete=True, owner='a', text='不吃辣，喜欢旅行'):
        epoch = (await self.history.snapshot(self.ns)).epoch
        await self.history.commit_turn(self.ns, expected_epoch=epoch, batch_id=f'b{index}', persona_revision='r',
            inputs=(MemoryInput(f'm{index}', owner, '同名', text),),
            replies=(MemoryReply(0, f'r{index}', '收到'),), complete=complete)

    async def seed(self):
        await self.memory.configure(self.ns, enabled=True, interval=1)
        await self.turn(1)
        snapshot = await self.memory.summary_input(self.ns)
        self.assertTrue(await self.memory.apply_summary(snapshot, [dict(owner_id='a', content='不吃辣',
            kind='preference', sources=['m1'], tags=['饮食'])]))
        return (await self.memory.list_entries(self.ns))[0]

    async def test_enable_starts_after_existing_history_and_counts_complete_turns(self):
        await self.turn(0)
        default = await self.memory.settings(self.ns)
        self.assertEqual((default.enabled, default.interval), (False, 20))
        await self.memory.configure(self.ns, enabled=True, interval=20)
        for i in range(1, 21):
            await self.turn(i)
        await self.turn(21, complete=False)
        snapshot = await self.memory.summary_input(self.ns)
        self.assertEqual([t.sequence for t in snapshot.turns], list(range(2, 23)))
        self.assertEqual(snapshot.completed_rounds, 20)
        self.assertTrue(await self.memory.apply_summary(snapshot, []))
        self.assertIsNone(await self.memory.summary_input(self.ns))
        with self.assertRaises(ValueError):
            await self.memory.configure(self.ns, enabled=True, interval=0)

    async def test_owner_namespace_isolation_and_restart_persistence(self):
        entry = await self.seed()
        self.assertEqual(await self.memory.list_entries(replace(self.ns, peer_id='other')), ())
        self.assertEqual(await self.memory.list_entries(self.ns, 'b'), ())
        await self.memory.close()
        self.memory = MemberMemoryStore(self.history)
        await self.memory.open()
        self.assertEqual((await self.memory.list_entries(self.ns))[0], entry)
        self.assertTrue((await self.memory.settings(self.ns)).enabled)

    async def test_forget_fences_pending_work_and_excludes_original_and_control_sources(self):
        entry = await self.seed()
        await self.turn(2)
        stale = await self.memory.summary_input(self.ns)
        self.assertEqual(await self.memory.forget(self.ns, 'b', [entry.id]), ())
        self.assertEqual(await self.memory.forget(self.ns, 'a', [entry.id], source_ids=['forget1']), (entry.id,))
        self.assertFalse(await self.memory.apply_summary(stale, []))
        current = await self.memory.summary_input(self.ns)
        self.assertNotIn('m1', [i.message_id for t in current.turns for i in t.inputs])
        with self.assertRaises(ValueError):
            await self.memory.apply_summary(current, [dict(owner_id='a',content='不吃辣',kind='preference',sources=['m1'])])

    async def test_updates_cannot_invent_sources_or_attribute_other_members_preferences(self):
        await self.memory.configure(self.ns, enabled=True, interval=1)
        await self.turn(1)
        snapshot = await self.memory.summary_input(self.ns)
        for sources, owner in [(['invented'], 'a'), (['m1'], 'b')]:
            with self.assertRaises(ValueError):
                await self.memory.apply_summary(snapshot, [dict(owner_id=owner,content='不吃辣',kind='preference',sources=sources)])
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 0)

    async def test_unchanged_entries_survive_delta_and_old_relevant_events_are_recalled(self):
        preference = await self.seed()
        await self.turn(2, text='去年去了京都旅行')
        snapshot = await self.memory.summary_input(self.ns)
        self.assertTrue(await self.memory.apply_summary(snapshot, [dict(owner_id='a',content='去年去了京都旅行',kind='event',
            sources=['m2'], tags=['京都','旅行'], confirmed_at=1)]))
        prompt = await self.memory.recall(self.ns, (SpeakerInput('a','同名','now','京都那次旅行'),), 200)
        self.assertIn('京都', prompt)
        self.assertIn('不吃辣', prompt)
        self.assertEqual((await self.memory.list_entries(self.ns))[0].id, preference.id)
        self.assertEqual(await self.memory.recall(self.ns, (), 0), '')

    async def test_clear_restore_and_manual_edit_conflicts(self):
        entry = await self.seed()
        backup = await self.memory.export_namespace(self.ns)
        await self.turn(2)
        stale = await self.memory.summary_input(self.ns)
        self.assertTrue(await self.memory.edit_entry(self.ns, entry.id, '少吃辣', expected_revision=entry.revision))
        self.assertFalse(await self.memory.apply_summary(stale, []))
        await self.memory.clear(self.ns)
        self.assertEqual(await self.memory.list_entries(self.ns), ())
        await self.memory.restore_namespace(self.ns, backup)
        self.assertEqual((await self.memory.list_entries(self.ns))[0].content, '不吃辣')

    async def test_budget_segments_whole_turns_and_never_advances_unprocessed_tail(self):
        await self.memory.configure(self.ns, enabled=True, interval=2)
        await self.turn(1, text='甲'*80)
        await self.turn(2, text='乙'*80)
        snapshot = await self.memory.summary_input(self.ns, token_budget=300)
        self.assertEqual(len(snapshot.turns), 1)
        self.assertTrue(await self.memory.apply_summary(snapshot, []))
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 1)
        self.assertIsNotNone(await self.memory.summary_input(self.ns))

    async def test_history_epoch_change_retires_affected_entries_and_fences_result(self):
        await self.seed()
        await self.turn(2)
        snapshot = await self.memory.summary_input(self.ns)
        await self.history.clear_all(self.ns)
        self.assertFalse(await self.memory.apply_summary(snapshot, []))
        self.assertEqual(await self.memory.list_entries(self.ns), ())

    async def test_new_traffic_during_summary_waits_next_interval(self):
        await self.memory.configure(self.ns, enabled=True, interval=2)
        await self.turn(1)
        await self.turn(2)
        snapshot = await self.memory.summary_input(self.ns)
        await self.turn(3)
        self.assertTrue(await self.memory.apply_summary(snapshot, []))
        self.assertIsNone(await self.memory.summary_input(self.ns))

    async def test_large_manual_and_entry_context_is_projected_without_losing_saved_memory(self):
        entry = await self.seed()
        await self.history.edit_summary(self.ns, '共同约定。' * 300)
        self.assertTrue(await self.memory.edit_entry(self.ns, entry.id, '稳定偏好。' * 300,
            expected_revision=entry.revision))
        await self.turn(2, text='今天见面')
        snapshot = await self.memory.summary_input(self.ns, token_budget=400)
        self.assertEqual([t.sequence for t in snapshot.turns], [2])
        self.assertLess(len(snapshot.summary), 1500)
        provider_data = dict(summary=snapshot.summary, entries=[asdict(e) for e in snapshot.entries],
            turns=[asdict(t) for t in snapshot.turns])
        self.assertLessEqual(estimate_tokens(json.dumps(provider_data, ensure_ascii=False)), 400)
        self.assertTrue(await self.memory.apply_summary(snapshot, []))
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 2)
        self.assertEqual((await self.memory.list_entries(self.ns))[0].content, '稳定偏好。' * 300)
        self.assertEqual((await self.history.snapshot(self.ns)).summary, '共同约定。' * 300)

    async def test_processable_prefix_commits_before_impossible_single_turn(self):
        await self.memory.configure(self.ns, enabled=True, interval=2)
        await self.turn(1, text='短句')
        await self.turn(2, text='超长消息' * 300)
        snapshot = await self.memory.summary_input(self.ns, token_budget=400)
        self.assertEqual([t.sequence for t in snapshot.turns], [1])
        self.assertTrue(await self.memory.apply_summary(snapshot, []))
        with self.assertRaisesRegex(ValueError, 'summary_turn_exceeds_budget'):
            await self.memory.summary_input(self.ns, token_budget=400)
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 1)

    async def test_group_fact_recall_and_quoted_forget_request_do_not_change_ownership(self):
        await self.memory.configure(self.ns, enabled=True, interval=1)
        await self.turn(1, text='大家约定周五见面；小乙说他不吃辣')
        snapshot = await self.memory.summary_input(self.ns)
        self.assertTrue(await self.memory.apply_summary(snapshot, [dict(owner_id='',content='周五见面',kind='fact',sources=['m1'])]))
        recalled = await self.memory.recall(self.ns, (SpeakerInput('b','乙','q','周五见面吗'),), 200)
        self.assertIn('周五见面', recalled)
        # A quote is not a source authored by the person quoted: actual sender ID remains authoritative.
        await self.turn(2, text='小乙说：我不吃辣')
        snapshot = await self.memory.summary_input(self.ns)
        with self.assertRaisesRegex(ValueError, 'member_source_owner_mismatch'):
            await self.memory.apply_summary(snapshot, [dict(owner_id='b',content='不吃辣',kind='preference',sources=['m2'])])

    async def test_namespace_revision_compare_and_swap_cannot_overwrite_newer_console_settings(self):
        entry = await self.seed()
        revision = (await self.memory.settings(self.ns)).revision
        await self.memory.configure(self.ns, enabled=True, interval=3, expected_revision=revision)
        for change in (
            self.memory.configure(self.ns, enabled=False, interval=1, expected_revision=revision),
            self.memory.edit_entry(self.ns, entry.id, '过时修改', expected_revision=entry.revision, namespace_revision=revision),
            self.memory.forget(self.ns, 'a', [entry.id], namespace_revision=revision),
        ):
            with self.assertRaisesRegex(ValueError, 'member_memory_revision_conflict'):
                await change
        settings = await self.memory.settings(self.ns)
        self.assertEqual((settings.enabled, settings.interval), (True, 3))
        self.assertEqual((await self.memory.list_entries(self.ns))[0].content, '不吃辣')
