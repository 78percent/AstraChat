"""Clock-driven aggregation and real roleplay integration, with no live traffic."""
import asyncio
from dataclasses import replace
import unittest

from test_roleplay_stream import RoleplayStreamTests, fixture_event, reply_stream
from plugins.astrbot_plugin_roleplay_gateway.message_aggregation import AggregationSettings, AggregationWindow


class WindowTests(unittest.TestCase):
    def test_quiet_seven_max_twenty_and_duplicate_does_not_extend(self):
        window = AggregationWindow(fixture_event(), AggregationSettings(True), now=0)
        self.assertEqual(window.deadline, 7)
        self.assertTrue(window.append(fixture_event('2'), now=5))
        self.assertEqual(window.deadline, 12)
        self.assertFalse(window.append(fixture_event('2'), now=9))
        self.assertEqual(window.deadline, 12)
        self.assertTrue(window.append(fixture_event('3'), now=11))
        self.assertTrue(window.append(fixture_event('4'), now=17))
        self.assertEqual(window.deadline, 20)
        self.assertFalse(window.append(fixture_event('5'), now=20))
        self.assertEqual(len(window.freeze()), 4)
        self.assertFalse(window.append(fixture_event('6'), now=21))

    def test_configuration_validation(self):
        self.assertEqual(AggregationSettings.from_mapping({}), AggregationSettings())
        for values in ({'enabled': 1}, {'quiet_seconds': 0}, {'max_seconds': 6},
                       {'quiet_seconds': float('nan')}, {'unknown': True}):
            with self.assertRaises(ValueError):
                AggregationSettings.from_mapping(values)


class AggregationIntegration(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = RoleplayStreamTests.asyncSetUp
    asyncTearDown = RoleplayStreamTests.asyncTearDown
    open_stores = RoleplayStreamTests.open_stores
    factory = RoleplayStreamTests.factory
    make_service = RoleplayStreamTests.make_service
    send = RoleplayStreamTests.send
    payload = RoleplayStreamTests.payload

    async def test_group_members_share_one_model_call_and_history(self):
        self.service.aggregation = AggregationSettings(True, .2, .6)
        first = fixture_event()
        second = replace(fixture_event('2', sender='101', text='我想问另一个问题'), mentions=())
        self.assertEqual(await self.service.accept(first, self.send), 'ACCEPTED')
        self.assertEqual(await self.service.accept(second, self.send), 'ACCEPTED')
        self.assertEqual(await self.service.accept(second, self.send), 'DUPLICATE')
        await self.service.wait_idle()
        self.assertEqual(len(self.backend.calls), 1)
        snapshot = await self.memory.snapshot(self.service.namespace(first))
        self.assertEqual(len(snapshot.turns), 1)
        self.assertEqual([i.sender_id for i in snapshot.turns[0].inputs], ['100', '101'])
        self.assertIn('我想问另一个问题', str(self.payload()))
        self.assertEqual((await self.receipts.get('fixture-qq', '2'))['status'], 'SENT')

    async def test_generation_drops_messages_then_requires_fresh_wake(self):
        self.service.aggregation = AggregationSettings(True, .01, .03)
        blocked = reply_stream(block=True)
        self.backend.streams.append(blocked)
        await self.service.accept(fixture_event(), self.send)
        await asyncio.wait_for(blocked.entered.wait(), 2)
        self.assertEqual(await self.service.accept(fixture_event('2'), self.send), 'IGNORED')
        blocked.release.set()
        await self.service.wait_idle()
        self.assertEqual(len(self.backend.calls), 1)
        self.assertEqual(await self.service.accept(replace(fixture_event('3', text='普通聊天'), mentions=()), self.send), 'IGNORED')
        self.assertEqual(await self.service.accept(fixture_event('4'), self.send), 'ACCEPTED')
        await self.service.wait_idle()
        self.assertEqual(len(self.backend.calls), 2)

    async def test_private_rooms_collect_independently(self):
        self.service.aggregation = AggregationSettings(True, .2, .8)
        for item in (fixture_event('1', kind='private'), fixture_event('2', kind='private'),
                     fixture_event('3', kind='private', sender='101')):
            self.assertEqual(await self.service.accept(item, self.send), 'ACCEPTED')
        await self.service.wait_idle()
        self.assertEqual(len(self.backend.calls), 2)
        self.assertEqual(len((await self.memory.snapshot(self.service.namespace(fixture_event(kind='private')))).turns[0].inputs), 2)

    async def test_delayed_busy_voice_cannot_enter_new_collection(self):
        import time
        self.service.aggregation = AggregationSettings(True, .2, .8)
        first = fixture_event('1')
        now = time.time()
        self.service._busy_intervals[first.session] = [(now - 3, now - 1)]
        await self.service.accept(first, self.send)
        delayed = replace(fixture_event('2', text='上一轮忙碌时的话'), mentions=(),
                          input_modality='voice', received_at=now - 2)
        self.assertEqual(await self.service.accept(delayed, self.send), 'IGNORED')
        self.assertEqual(await self.service._admit(delayed, self.send), 'IGNORED')
        await self.service.wait_idle()
        snapshot = await self.memory.snapshot(self.service.namespace(first))
        self.assertEqual([i.message_id for i in snapshot.turns[0].inputs], ['1'])

    async def test_pending_image_starts_collection_and_vision_reaches_chat(self):
        from types import SimpleNamespace
        from plugins.astrbot_plugin_roleplay_gateway.vision import VisionResult
        self.service.aggregation = AggregationSettings(True, .01, .04)
        calls = []
        async def describe(images, text):
            calls.append((images, text))
            return VisionResult(text='图片1是一只白猫。', sources=tuple(image.source for image in images))
        self.service.vision = SimpleNamespace(settings=SimpleNamespace(enabled=True), describe=describe)
        future = asyncio.get_running_loop().create_future()
        item = replace(fixture_event(kind='private', text='[图片]'), input_modality='image', image_future=future)
        await self.service.accept(item, self.send)
        await asyncio.sleep(.04)
        self.assertEqual(await self.service.accept(fixture_event('2', kind='private'), self.send), 'IGNORED')
        self.assertEqual(len(self.backend.calls), 0)
        future.set_result((b'fixture-image', ''))
        await self.service.wait_idle()
        self.assertEqual(len(calls), 1)
        self.assertIn('白猫', str(self.payload()))
        snapshot = await self.memory.snapshot(self.service.namespace(item))
        self.assertIn('白猫', snapshot.turns[0].inputs[0].text)

    async def test_runtime_commits_then_summarizes_and_recalls_member(self):
        import json
        from test_provider_gate import FakeStream, response
        from plugins.astrbot_plugin_roleplay_gateway.member_memory import MemberMemoryStore
        from plugins.astrbot_plugin_roleplay_gateway.memory_learning import MemoryLearning
        members = MemberMemoryStore(self.memory)
        await members.open()
        self.service.member_memory = members
        self.service.memory_learning = MemoryLearning(members, self.factory)
        first = fixture_event('1', text='机器人，我不吃辣。')
        namespace = self.service.namespace(first)
        await members.configure(namespace, enabled=True, interval=1)
        summary = json.dumps({'updates': [{'owner_id': '100', 'content': '不吃辣', 'kind': 'preference', 'sources': ['1']}]}, ensure_ascii=False)
        self.backend.streams.extend([reply_stream(), FakeStream([response(summary), response(summary, chunk=False)])])
        await self.service.accept(first, self.send)
        await self.service.wait_idle()
        self.assertEqual((await members.list_entries(namespace))[0].content, '不吃辣')
        await members.configure(namespace, enabled=False, interval=1)
        await self.service.accept(fixture_event('2', text='机器人推荐个晚饭'), self.send)
        await self.service.wait_idle()
        self.assertIn('不吃辣', str(self.payload()))

    async def test_mixed_batch_uses_image_delivery_binding_without_changing_history(self):
        from types import SimpleNamespace
        from plugins.astrbot_plugin_roleplay_gateway.vision import VisionResult
        self.service.aggregation = AggregationSettings(True, .2, .8)
        async def describe(images, text):
            return VisionResult(text='图片内容是测试物品。', sources=tuple(image.source for image in images))
        self.service.vision = SimpleNamespace(settings=SimpleNamespace(enabled=True), describe=describe)
        sent_from = []
        async def image_sender(event, text):
            sent_from.append(event.incoming_message_id)
            return await self.send(event, text)
        first = fixture_event('1')
        second = replace(fixture_event('2', text='[图片]'), input_modality='image', image_data=b'fixture-image')
        await self.service.accept(first, self.send)
        await self.service.accept(second, image_sender)
        await self.service.wait_idle()
        self.assertEqual(sent_from, ['2'])
        self.assertEqual([i.message_id for i in (await self.memory.snapshot(self.service.namespace(first))).turns[0].inputs], ['1', '2'])


# Avoid discovering the imported fixture suite a second time.
del RoleplayStreamTests
