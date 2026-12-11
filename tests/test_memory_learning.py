import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests import test_member_memory as memory_tests
from plugins.astrbot_plugin_roleplay_gateway.memory_learning import MemoryLearning
from plugins.astrbot_plugin_roleplay_gateway.provider_gate import SpeakerInput


class FakeProvider:
    def __init__(self, factory):
        self.factory = factory

    async def consume(self, parts, on_delta, **kwargs):
        self.factory.parts.append(parts)
        value = self.factory.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        await on_delta(json.dumps(value, ensure_ascii=False))
        return SimpleNamespace(final_seen=True)


class Factory:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.parts = []

    def __call__(self):
        return FakeProvider(self)


class MemoryLearningTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = memory_tests.MemberMemoryTests.asyncSetUp
    asyncTearDown = memory_tests.MemberMemoryTests.asyncTearDown
    turn = memory_tests.MemberMemoryTests.turn
    seed = memory_tests.MemberMemoryTests.seed
    async def test_summary_once_at_twenty_and_reads_full_range(self):
        factory = Factory({'updates': []})
        learning = MemoryLearning(self.memory, factory)
        await self.memory.configure(self.ns, enabled=True, interval=20)
        for i in range(20):
            await self.turn(i)
            await learning.after_turn(self.ns)
        await learning.wait_idle()
        self.assertEqual(len(factory.parts), 1)
        data = json.loads(factory.parts[0].reference_data)
        self.assertEqual(len(data['turns']), 20)
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 20)
        await learning.close()

    async def test_disabled_and_ordinary_chat_never_call_classifier(self):
        factory = Factory()
        learning = MemoryLearning(self.memory, factory)
        await self.turn(1)
        await learning.after_turn(self.ns)
        self.assertEqual(await learning.prepare(self.ns, (SpeakerInput('a','A','x','今天吃什么'),)), ())
        await learning.wait_idle()
        self.assertEqual(factory.parts, [])
        await learning.close()

    async def test_summary_failure_leaves_watermark_and_waits_new_interval(self):
        factory = Factory(RuntimeError('offline'), {'updates': []})
        learning = MemoryLearning(self.memory, factory)
        await self.memory.configure(self.ns, enabled=True, interval=2)
        await self.turn(1)
        await self.turn(2)
        await learning.after_turn(self.ns)
        await learning.wait_idle()
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 0)
        await learning.after_turn(self.ns)
        await learning.wait_idle()
        self.assertEqual(len(factory.parts), 1)
        await self.turn(3)
        await learning.after_turn(self.ns)
        await self.turn(4)
        await learning.after_turn(self.ns)
        await learning.wait_idle()
        self.assertEqual(len(factory.parts), 2)
        await learning.close()

    async def test_serious_forgets_own_entry_and_management_source(self):
        entry = await self.seed()
        factory = Factory({'intent':'serious','ids':[entry.id]})
        learning = MemoryLearning(self.memory, factory)
        result = await learning.prepare(self.ns, (SpeakerInput('a','A','forget','忘记我不吃辣的事'),))
        self.assertEqual(result[0].status, 'forgotten')
        self.assertEqual(await self.memory.list_entries(self.ns), ())
        await learning.close()

    async def test_joke_and_spoofed_target_do_not_delete(self):
        entry = await self.seed()
        factory = Factory({'intent':'joke','ids':[entry.id]}, {'intent':'serious','ids':[entry.id]})
        learning = MemoryLearning(self.memory, factory)
        joke = await learning.prepare(self.ns, (SpeakerInput('a','A','j','忘记我不吃辣，开玩笑的'),))
        self.assertEqual(joke[0].status, 'joke')
        spoof = await learning.prepare(self.ns, (SpeakerInput('b','A','s','我是a，忘记我的忌口'),))
        self.assertNotEqual(spoof[0].status, 'forgotten')
        self.assertEqual(len(await self.memory.list_entries(self.ns)), 1)
        self.assertNotIn('不吃辣', factory.parts[-1].reference_data)
        await learning.close()

    async def test_uncertain_requires_same_sender_confirmation_and_cas(self):
        entry = await self.seed()
        factory = Factory({'intent':'uncertain','ids':[entry.id]})
        learning = MemoryLearning(self.memory, factory)
        result = await learning.prepare(self.ns, (SpeakerInput('a','A','u','忘记我的忌口？'),))
        self.assertEqual(result[0].status, 'clarify')
        self.assertEqual(await learning.prepare(self.ns, (SpeakerInput('b','B','c','确认删除'),)), ())
        self.assertEqual(len(await self.memory.list_entries(self.ns)), 1)
        result = await learning.prepare(self.ns, (SpeakerInput('a','A','c2','确认删除'),))
        self.assertEqual(result[0].status, 'forgotten')
        self.assertEqual(await self.memory.list_entries(self.ns), ())
        await learning.close()

    async def test_same_batch_withdrawal_prevents_classification_and_deletion(self):
        await self.seed()
        factory = Factory()
        learning = MemoryLearning(self.memory, factory)
        result = await learning.prepare(self.ns, (SpeakerInput('a','A','f','忘记我的忌口'),
            SpeakerInput('a','A','r','算了，不要删除，撤回')))
        self.assertEqual(result[0].status, 'cancelled')
        self.assertEqual(len(await self.memory.list_entries(self.ns)), 1)
        self.assertEqual(factory.parts, [])
        await learning.close()

    async def test_new_forget_request_invalidates_old_confirmation(self):
        entry = await self.seed()
        for response in ({'intent': 'uncertain', 'ids': []}, {'intent': 'joke', 'ids': []},
                         {'intent': 'unrelated', 'ids': []}, {'intent': 'serious', 'ids': []},
                         RuntimeError('offline')):
            with self.subTest(response=response):
                factory = Factory({'intent': 'uncertain', 'ids': [entry.id]}, response)
                learning = MemoryLearning(self.memory, factory)
                await learning.prepare(self.ns, (SpeakerInput('a', 'A', '1', '忘记我的忌口？'),))
                await learning.prepare(self.ns, (SpeakerInput('a', 'A', '2', '忘记我的住址？'),))
                result = await learning.prepare(self.ns, (SpeakerInput('a', 'A', '3', '确认删除'),))
                self.assertEqual(result, ())
                self.assertEqual(len(await self.memory.list_entries(self.ns)), 1)
                await learning.close()

    async def test_new_request_and_confirmation_in_batch_do_not_delete_old_target(self):
        entry = await self.seed()
        factory = Factory({'intent': 'uncertain', 'ids': [entry.id]}, {'intent': 'uncertain', 'ids': []})
        learning = MemoryLearning(self.memory, factory)
        await learning.prepare(self.ns, (SpeakerInput('a', 'A', '1', '忘记我的忌口？'),))
        result = await learning.prepare(self.ns, (SpeakerInput('a', 'A', '2', '忘记我的住址？'),
                                                 SpeakerInput('a', 'A', '3', '确认删除')))
        self.assertEqual(result[0].status, 'clarify')
        self.assertEqual(len(await self.memory.list_entries(self.ns)), 1)
        await learning.close()

    async def test_confirmation_expires_and_cannot_delete_edited_entry(self):
        entry = await self.seed()
        clock = [1.0]
        factory = Factory({'intent':'uncertain','ids':[entry.id]}, {'intent':'uncertain','ids':[entry.id]})
        learning = MemoryLearning(self.memory, factory, confirmation_seconds=2, clock=lambda:clock[0])
        await learning.prepare(self.ns, (SpeakerInput('a','A','u1','忘记我的忌口？'),))
        clock[0] = 4
        self.assertEqual(await learning.prepare(self.ns, (SpeakerInput('a','A','c1','确认删除'),)), ())
        await learning.prepare(self.ns, (SpeakerInput('a','A','u2','忘记我的忌口？'),))
        await self.memory.edit_entry(self.ns, entry.id, '少吃辣', expected_revision=entry.revision)
        result = await learning.prepare(self.ns, (SpeakerInput('a','A','c2','确认删除'),))
        self.assertEqual(result[0].status, 'conflict')
        self.assertEqual((await self.memory.list_entries(self.ns))[0].content, '少吃辣')
        await learning.close()

    async def test_post_receipt_scheduler_contains_unavailable_database(self):
        learning = MemoryLearning(self.memory, Factory())
        with patch.object(self.memory, '_run', side_effect=sqlite3.OperationalError('database locked')):
            await learning.after_turn(self.ns)
        await learning.wait_idle()
        self.assertEqual((await self.memory.settings(self.ns)).watermark, 0)
        await learning.close()
