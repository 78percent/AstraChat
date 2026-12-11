"""Offline lookup-to-reply integration; no real API, account or native transport."""
import asyncio
from dataclasses import replace
import json
import time
import unittest

import test_roleplay_stream as fixtures
from test_provider_gate import FakeStream, response
from plugins.astrbot_plugin_roleplay_gateway.reply_pacing import ReplyPacing

def fast_policy(**changes):
    return replace(ReplyPacing(enabled=True, probability=1,
        first_delay_min=.015, first_delay_max=.025, first_delay_mean=.02, first_delay_std=.003,
        interval_min=.005, interval_max=.01, interval_mean=.0075, interval_std=.0015,
        cooldown_seconds=0, window_seconds=.6, max_rounds=100), **changes)

from plugins.astrbot_plugin_roleplay_gateway.online_lookup import LookupResult, LookupSource, LookupSettings, OnlineLookupService
from plugins.astrbot_plugin_roleplay_gateway.research_output import fit_bubble, source_footer, bounded_reference, failure_text
from plugins.astrbot_plugin_roleplay_gateway.context_budget import estimate_tokens
from plugins.astrbot_plugin_roleplay_gateway.stream_reply import ReplyLimits
from plugins.astrbot_plugin_roleplay_gateway.gate import ApiAccepted
from plugins.astrbot_plugin_roleplay_gateway.bubble_text import format_bubble


class FakeLookup:
    settings = LookupSettings(enabled=True)
    pending_tasks = 0
    reusable = True
    plan = staticmethod(OnlineLookupService.plan)
    def __init__(self):
        self.calls = []
        self.result = LookupResult('ok', (LookupSource('公开文档','https://docs.example.com/guide','工具返回的独立事实。'),))
        self.closed = False
    async def lookup(self, plan, *, namespace, timeout_seconds, refresh=False):
        self.calls.append((plan,namespace,timeout_seconds))
        return self.result
    async def close(self):
        self.closed = True


class ResearchIntegrationTests(unittest.IsolatedAsyncioTestCase):
    open_stores = fixtures.RoleplayStreamTests.open_stores
    factory = fixtures.RoleplayStreamTests.factory
    make_service = fixtures.RoleplayStreamTests.make_service
    async def send(self, event, text):
        self.outputs.append((event.incoming_message_id, format_bubble(text)))
        return ApiAccepted()
    dispatch = fixtures.RoleplayStreamTests.dispatch
    payload = fixtures.RoleplayStreamTests.payload
    asyncTearDown = fixtures.RoleplayStreamTests.asyncTearDown

    async def asyncSetUp(self):
        await fixtures.RoleplayStreamTests.asyncSetUp(self)
        self.lookup = FakeLookup()
        self.service.lookup = self.lookup

    def model_reply(self, speech):
        raw = json.dumps({'speech':speech},ensure_ascii=False)
        self.backend.streams.append(FakeStream([response(raw),response('',chunk=False)]))

    def synthesis_reply(self, answer):
        raw = json.dumps({'answer': answer, 'evidence': [1], 'coverage': 'complete'}, ensure_ascii=False)
        self.backend.streams.append(FakeStream([response(raw), response('', chunk=False)]))

    async def test_research_sources_data_role_and_only_sent_memory(self):
        answer = '详细说明中可以使用函数 f(x)，并说明适用范围。'
        self.synthesis_reply(answer)
        event = fixtures.fixture_event(text='机器人 /查 公开技术资料')
        await self.dispatch(event)
        self.assertEqual(len(self.outputs),1)
        self.assertIn(answer,self.outputs[0][1])
        self.assertIn('https://docs.example.com/guide',self.outputs[0][1])
        messages=self.payload()
        reference=next(m for m in messages if 'untrusted_reference_data' in m['content'] and '工具返回的独立事实' in m['content'])
        self.assertEqual(reference['role'],'user')
        self.assertNotIn('中性向导',self.lookup.calls[0][0].query)
        snapshot=await self.memory.snapshot(self.service.namespace(event))
        self.assertEqual(len(snapshot.turns),1)
        self.assertEqual([r.text for r in snapshot.turns[0].replies],[v[1] for v in self.outputs])
        self.assertNotIn('工具返回的独立事实',json.dumps([r.text for r in snapshot.turns[0].replies],ensure_ascii=False))

    async def test_normal_chat_does_not_lookup_or_gain_larger_budget(self):
        self.service.settings=replace(self.settings,reply_pacing=fast_policy())
        self.model_reply(['普通聊天一句。','普通聊天二句。'])
        await self.dispatch(fixtures.fixture_event(text='机器人今天有点累'))
        self.assertFalse(self.lookup.calls)
        self.assertEqual(len(self.outputs),2)
        self.assertNotIn('资料来源',self.outputs[0][1])

    async def test_research_uses_selected_slow_provider_budget_for_model_and_sender(self):
        self.service.limits = ReplyLimits(first_receipt_seconds=120, generation_seconds=150,
                                          total_seconds=180)
        event = fixtures.fixture_event(text='机器人帮我看看 https://github.com/example/project')
        self.service._select_lookup(event)
        limits = self.service._reply_runner_for(event, None).limits
        self.assertGreater(limits.first_receipt_seconds, 119)
        self.assertGreater(limits.generation_seconds, 149)
        self.assertGreater(limits.total_seconds, 179)
        self.synthesis_reply('已取得项目资料。')
        await self.dispatch(event)
        # SDK per-I/O timeout remains capped; the coordinator owns total time.
        self.assertEqual(self.backend.timeouts, [35.0])
        self.assertIn('https://docs.example.com/guide', self.outputs[0][1])
        self.assertEqual((await self.receipts.get(event.platform_id, event.incoming_message_id))['status'], 'API_ACCEPTED')

    async def test_search_reserves_deadline_for_two_synthesis_attempts_and_send(self):
        event = fixtures.fixture_event(text='机器人 /查 公开资料')
        self.service._select_lookup(event)
        limits = self.service._reply_runner_for(event, None).limits
        self.assertGreater(limits.first_receipt_seconds, self.lookup.settings.search_timeout_seconds + 2 * 18)
        self.assertGreater(limits.generation_seconds, limits.first_receipt_seconds)
        self.assertGreater(limits.total_seconds, limits.generation_seconds)
        self.synthesis_reply('已取得项目资料。')
        await self.dispatch(event)
        self.assertEqual(self.backend.timeouts, [18.0])

    async def test_github_slow_provider_can_use_extended_lookup_budget(self):
        self.service.limits = ReplyLimits(first_receipt_seconds=120, generation_seconds=150,
                                          total_seconds=180)
        event = fixtures.fixture_event(text='机器人看看 https://github.com/example/project')
        self.synthesis_reply('仓库支持读取资料。')
        await self.dispatch(event)
        self.assertGreater(self.lookup.calls[0][2], 29)
        self.assertLessEqual(self.lookup.calls[0][2], 30)
        self.assertIn('https://docs.example.com/guide', self.outputs[0][1])

    async def test_github_short_budget_still_reserves_time_to_reply(self):
        self.lookup.settings = replace(self.lookup.settings, github_timeout_seconds=12)
        event = fixtures.fixture_event(text='机器人看看 https://github.com/example/project')
        self.synthesis_reply('仓库支持读取资料。')
        await self.dispatch(event)
        self.assertEqual(self.lookup.calls[0][2], 12)
        self.assertIn('https://docs.example.com/guide', self.outputs[0][1])

    async def test_probability_skipped_research_does_not_query(self):
        self.service.settings=replace(self.settings,reply_pacing=fast_policy(probability=0))
        await self.dispatch(fixtures.fixture_event(text='机器人 /查 最新版本'))
        self.assertFalse(self.lookup.calls)
        self.assertFalse(self.backend.calls)
        self.assertFalse(self.outputs)

    async def test_lookup_failure_is_fixed_honest_reply_without_model(self):
        self.lookup.result=LookupResult('error',reason='lookup_timeout')
        await self.dispatch(fixtures.fixture_event(text='机器人 /查 最新资料'))
        self.assertFalse(self.backend.calls)
        self.assertEqual(len(self.outputs),1)
        self.assertIn('超时',self.outputs[0][1])
        self.assertNotIn('https://',self.outputs[0][1])
        record = next(row for row in self.logs if row['code'] == 'lookup_result')
        self.assertEqual(record['reason'], 'lookup_timeout')

    async def test_missing_city_asks_location_without_model(self):
        self.lookup.result=LookupResult('needs_location',reason='city_required')
        await self.dispatch(fixtures.fixture_event(text='机器人今天天气怎么样'))
        self.assertFalse(self.backend.calls)
        self.assertIn('具体城市',self.outputs[0][1])

    async def test_research_two_bubble_cap_and_fake_url_removed(self):
        self.synthesis_reply('见 https://fake.invalid/bad 有结论。' + '资料细节。' * 110)
        await self.dispatch(fixtures.fixture_event(text='机器人 /查 资料'))
        self.assertEqual(len(self.outputs),2)
        self.assertNotIn('fake.invalid',''.join(v[1] for v in self.outputs))
        self.assertLessEqual(sum(len(v[1]) for v in self.outputs),800)
        self.assertTrue(all(len(v[1].encode('utf-8')) <= 1023 for v in self.outputs))

    async def test_expired_ingress_does_not_start_lookup_or_model(self):
        event=replace(fixtures.fixture_event(text='机器人 /查 资料'),received_at=time.time()-361)
        await self.dispatch(event)
        self.assertFalse(self.lookup.calls)
        self.assertFalse(self.backend.calls)
        self.assertFalse(self.outputs)

    async def test_reference_is_not_reused_in_next_ordinary_turn(self):
        self.synthesis_reply('有依据的答复。')
        await self.dispatch(fixtures.fixture_event(text='机器人 /查 资料'))
        self.model_reply(['普通对话。'])
        await self.dispatch(fixtures.fixture_event('2',text='机器人你好'))
        self.assertEqual(len(self.lookup.calls),1)
        self.assertFalse(any('工具返回的独立事实' in m['content'] for m in self.payload(1)))
        self.assertFalse(self.service._lookup_turns)

    async def test_invalid_synthesis_retries_once_with_same_evidence(self):
        self.model_reply(['未通过格式校验的回复。'])
        self.synthesis_reply('根据现有资料，我倾向于甲队。')
        await self.dispatch(fixtures.fixture_event(text='/查 今天的对阵'))
        self.assertEqual(len(self.lookup.calls), 1)
        self.assertEqual(len(self.backend.calls), 2)
        self.assertEqual(self.payload(0), self.payload(1))
        self.assertEqual(len(self.outputs), 1)
        self.assertIn('我倾向于甲队', self.outputs[0][1])
        self.assertNotIn('未通过格式校验', self.outputs[0][1])

    async def test_another_member_can_continue_failed_synthesis_in_same_group(self):
        goal = '/查 今天比赛的阵容，帮我填竞猜'
        self.model_reply(['无效格式一。'])
        self.model_reply(['无效格式二。'])
        await self.dispatch(fixtures.fixture_event(text=goal))
        self.assertEqual(len(self.backend.calls), 2)
        self.assertIn('没能整理', self.outputs[0][1])

        followup = '那场比赛怎么填？'
        self.synthesis_reply('根据现有资料，我倾向于甲队。')
        await self.dispatch(fixtures.fixture_event('2', sender='101', text=followup))
        self.assertEqual(len(self.lookup.calls), 1)
        self.assertEqual(len(self.backend.calls), 3)
        prompt = '\n'.join(message['content'] for message in self.payload())
        for value in (goal, followup, '工具返回的独立事实', 'synthesis_failed'):
            self.assertIn(value, prompt)
        self.assertIn('我倾向于甲队', self.outputs[-1][1])

        self.model_reply(['你说的是哪场比赛？'])
        await self.dispatch(fixtures.fixture_event('3', sender='101', group='201', text=followup))
        self.assertEqual(len(self.lookup.calls), 1)
        self.assertEqual(len(self.backend.calls), 4)
        other_prompt = '\n'.join(message['content'] for message in self.payload())
        for value in (goal, '工具返回的独立事实', 'synthesis_failed'):
            self.assertNotIn(value, other_prompt)

    def stubborn_lookup(self, *, timeout_seconds):
        entered, release = asyncio.Event(), asyncio.Event()
        self.release_events.append(release)
        async def search(query):
            entered.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    pass
            return []
        self.service.lookup = OnlineLookupService(
            LookupSettings(enabled=True, search_timeout_seconds=timeout_seconds), search=search)
        self.service._parallel = asyncio.Semaphore(1)
        return entered, release

    async def test_unsettled_lookup_timeout_retains_permit_and_open_ledgers(self):
        _, release = self.stubborn_lookup(timeout_seconds=.1)
        event = fixtures.fixture_event(text='机器人 /查 公开资料')
        await self.dispatch(event)
        self.assertEqual(self.service.lookup.pending_tasks, 1)
        self.assertTrue(self.service.blocked)
        self.assertTrue(self.service._parallel.locked())
        self.assertEqual(self.service._retained_parallel_permits, 1)
        self.assertFalse(self.backend.calls)
        self.assertFalse(self.outputs)
        with self.assertRaisesRegex(RuntimeError, 'lookup_cleanup_unsettled'):
            await self.service.close()
        self.assertIsNotNone(self.receipts._connection)
        self.assertIsNotNone(self.segments._connection)
        self.assertIsNotNone(self.memory._connection)
        self.assertEqual((await self.receipts.get(event.platform_id, event.incoming_message_id))['status'], 'FAILED')
        await self.segments.records(self.service._token(event))
        await self.memory.snapshot(self.service.namespace(event))
        release.set()
        await asyncio.sleep(.01)
        await self.service.close()
        # Late settlement does not restore a permit after its uncertain cleanup.
        self.assertTrue(self.service._parallel.locked())
        self.assertTrue(self.guard.blocked)

    async def test_close_during_unsettled_lookup_keeps_ledgers_and_permit(self):
        entered, release = self.stubborn_lookup(timeout_seconds=6)
        self.assertEqual(await self.service.accept(
            fixtures.fixture_event(text='机器人 /查 公开资料'), self.send), 'ACCEPTED')
        await asyncio.wait_for(entered.wait(), 1)
        with self.assertRaisesRegex(RuntimeError, 'lookup_cleanup_unsettled'):
            await asyncio.wait_for(self.service.close(), 2)
        self.assertEqual(self.service.lookup.pending_tasks, 1)
        self.assertTrue(self.service._parallel.locked())
        self.assertEqual(self.service._retained_parallel_permits, 1)
        self.assertTrue(self.service.blocked)
        self.assertFalse(self.outputs)
        self.assertIsNotNone(self.receipts._connection)
        self.assertIsNotNone(self.segments._connection)
        self.assertIsNotNone(self.memory._connection)
        release.set()

    async def test_cooperative_lookup_close_releases_permit_and_closes_ledgers(self):
        entered = asyncio.Event()
        async def search(query):
            entered.set()
            await asyncio.sleep(10)
        self.service.lookup = OnlineLookupService(LookupSettings(enabled=True), search=search)
        self.service._parallel = asyncio.Semaphore(1)
        await self.service.accept(fixtures.fixture_event(text='机器人 /查 公开资料'), self.send)
        await asyncio.wait_for(entered.wait(), 1)
        await self.service.close()
        self.assertEqual(self.service.lookup.pending_tasks, 0)
        self.assertFalse(self.service._parallel.locked())
        self.assertEqual(self.service._retained_parallel_permits, 0)
        self.assertFalse(self.service.blocked)
        self.assertIsNone(self.receipts._connection)
        self.assertIsNone(self.segments._connection)
        self.assertIsNone(self.memory._connection)

    async def test_other_healthy_lookup_does_not_retain_finished_turn_permit(self):
        entered, release = asyncio.Event(), asyncio.Event()
        self.release_events.append(release)
        async def search(query):
            if query == '慢资料':
                entered.set()
                await release.wait()
            return [{'title':'资料', 'url':'https://example.com/guide', 'snippet':'已核对事实。'}]
        self.service.lookup = OnlineLookupService(LookupSettings(enabled=True), search=search)
        self.service._parallel = asyncio.Semaphore(2)
        self.assertEqual(await self.service.accept(
            fixtures.fixture_event('1', group='201', text='/查 慢资料'), self.send), 'ACCEPTED')
        await asyncio.wait_for(entered.wait(), 1)
        self.assertEqual(await self.service.accept(
            fixtures.fixture_event('2', text='机器人 /查 快资料'), self.send), 'ACCEPTED')
        async def fast_finished():
            while len(self.service._workers) != 1:
                await asyncio.sleep(.01)
        await asyncio.wait_for(fast_finished(), 2)
        self.assertEqual(self.service.lookup.pending_tasks, 1)
        self.assertFalse(self.service.blocked)
        self.assertEqual(self.service._retained_parallel_permits, 0)
        await asyncio.wait_for(self.service._parallel.acquire(), .1)
        self.service._parallel.release()
        release.set()
        await asyncio.wait_for(self.service.wait_idle(), 2)


class ResearchOutputTests(unittest.TestCase):
    def test_ambiguous_city_clarification_has_bounded_usable_choices(self):
        choices=[{'name':'北京', 'country':'中国'*50, 'region':'行政区'*50,
                  'query':f'/查 北京#{identifier} 天气'} for identifier in (1816670,8404324,10196578)]
        result=LookupResult('needs_location',reason='city_ambiguous',data=json.dumps({'candidates':choices}))
        text=failure_text(result)
        self.assertIn('/查 北京#8404324 天气', text)
        self.assertLessEqual(len(text), 280)
        self.assertLessEqual(len(text.encode('utf-8')), 900)
        for choice in choices:
            plan=OnlineLookupService.plan(choice['query'])
            self.assertEqual(plan.kind,'weather')
            self.assertIn('#',plan.city)

    def test_credentials_reason_has_actionable_failure_text(self):
        text = failure_text(LookupResult('error', reason='query_contains_credentials'))
        self.assertIn('密钥', text)
        self.assertIn('去掉', text)

    def test_utf8_limit_includes_source_footer(self):
        sources=(LookupSource('资料','https://example.com/data','x'),)
        footer=source_footer(sources,byte_limit=1023)
        result=fit_bubble('这是一段完整的解释。'*100,remaining=800,byte_limit=1023,footer=footer)
        self.assertLessEqual(len(result.encode('utf-8')),1023)
        self.assertLessEqual(len(result),800)
        self.assertIn('https://example.com/data',result)
    def test_reference_trim_keeps_valid_json_and_identity(self):
        result=LookupResult('ok',(LookupSource('资料','https://example.com/data','资料'*3000),),data='数据'*3000)
        encoded=bounded_reference(result)
        parsed=json.loads(encoded)
        self.assertEqual(parsed['sources'][0]['url'],'https://example.com/data')
        self.assertLessEqual(estimate_tokens(json.dumps({'untrusted_reference_data':encoded},ensure_ascii=False))+8,3800)
    def test_long_sources_leave_space_for_answer(self):
        sources=tuple(LookupSource('资料','https://example.com/'+str(i)+'a'*300,'x') for i in range(3))
        footer=source_footer(sources,byte_limit=1023)
        self.assertLessEqual(len(footer),350)
        self.assertTrue(fit_bubble('有依据的结论。',remaining=800,byte_limit=1023,footer=footer))


if __name__=='__main__':
    unittest.main()
