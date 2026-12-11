"""Offline/sync contracts against synthetic complete stores; never touch real accounts."""
import asyncio
from dataclasses import asdict
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.console_offline import OfflineConsole
from scripts.console_export_snapshot import export_snapshot, CONFIG, NATIVE_STORE, PLUGIN
from scripts.console_offline_admin import execute_offline
from scripts.console_container_snapshot import collect
from scripts.console_data_bridge import BridgeError, request_args
from plugins.astrbot_plugin_roleplay_gateway.console_admin import atomic_json
from plugins.astrbot_plugin_roleplay_gateway.reply_pacing import ReplyPacing
from plugins.astrbot_plugin_roleplay_gateway.memory_store import MemoryStore, Namespace, MemoryInput, MemoryReply


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='offline-console-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'runtime'
        prompt = '中性测试人设，喜欢星空。'
        revision = hashlib.sha256(prompt.encode()).hexdigest()
        filename = 'test-role-' + revision + '.txt'
        (self.data / 'roleplay/personas').mkdir(parents=True)
        (self.data / 'roleplay/personas' / filename).write_text(prompt, encoding='utf-8')
        self.config = {'mode': 'roleplay_stream', 'provider_id': 'deepseek-flash-official',
            'persona_id': 'test-role', 'persona_name': '星星', 'persona_filename': filename,
            'persona_sha256': revision, 'reply_pacing': asdict(ReplyPacing(enabled=True)), 'native_reply_probability': 1.0,
            'native_enabled': False, 'native_allowed_group_ids': ['123@chatroom']}
        atomic_json(self.data / CONFIG, self.config)
        atomic_json(self.data / 'cmd_config.json', {'provider': [{'id': 'deepseek-flash-official', 'model': 'deepseek-flash', 'enable': True, 'api_key': 'NEVER_EXPORT_PROVIDER_KEY'}]})
        self.ns = Namespace('wechat-native-sakura', 'private', 'wxid_fixture', 'test-role')
        async def seed():
            store = MemoryStore(self.data / PLUGIN / NATIVE_STORE)
            await store.open()
            for i in range(45):
                await store.commit_turn(self.ns, expected_epoch=0, batch_id=str(i), persona_revision=revision,
                    inputs=(MemoryInput(str(i), 'wxid_fixture', '测试者', '问题 ' + str(i)),),
                    replies=(MemoryReply(0, 'reply-' + str(i), '回答 ' + str(i)),), complete=True)
            await store.close()
        asyncio.run(seed())
        self.calls = []
        def remote(payload):
            self.calls.append(payload)
            try:
                return asyncio.run(execute_offline(self.data, payload))
            except ValueError as exc:
                raise BridgeError(str(exc), 409 if str(exc) == 'revision_conflict' else 400)
        def fetch(path, query):
            args = request_args(path, query)
            return collect(args[0], *([args[1], *map(int, args[2:])] if len(args) > 1 else []), data=self.data)
        self.remote = remote
        self.options = dict(root=self.root / 'local', exporter=lambda: export_snapshot(self.data),
                            remote=remote, fetch_remote=fetch, marker=self.root / 'pending.json')
        self.workspace = OfflineConsole(**self.options)
        self.workspace.install(export_snapshot(self.data))

    def boot(self):
        return self.workspace.fetch('/api/live/bootstrap', '')

    def detail(self):
        s = self.boot()['sessions'][0]
        return self.workspace.fetch('/api/live/session', f"id={s['id']}&epoch={s['epoch']}")

    def settings(self):
        b = self.boot()
        return {'op': 'settings', 'configVersion': b['configVersion'], 'model': 'deepseek-flash',
                'profile': 'deepseek', 'searchModel': 'test-search', 'imageModel': '',
                'nativeReplyProbability': 1.0, 'contextLimit': 15,
                'pacing': {k: v for k, v in b['config']['pacing'].items() if k != 'enabled'}}

    def summary(self, text='离线修改'):
        s = self.detail()['session']
        return self.workspace.manage({'op': 'context', 'action': 'summary', 'id': s['id'], 'version': s['version'], 'text': text})

    def test_complete_snapshot_pagination_without_docker(self):
        with patch('subprocess.run', side_effect=AssertionError('must remain offline')):
            detail = self.detail()
            self.assertEqual(len(detail['turns']), 20)
            s = detail['session']
            older = self.workspace.fetch('/api/live/session', f"id={s['id']}&epoch={s['epoch']}&before={detail['nextBefore']}")
            self.assertEqual(len(older['turns']), 20)
            oldest = self.workspace.fetch('/api/live/session', f"id={s['id']}&epoch={s['epoch']}&before={older['nextBefore']}")
            self.assertEqual(len(oldest['turns']), 5)
        with zipfile.ZipFile(io.BytesIO(export_snapshot(self.data))) as z:
            self.assertNotIn(b'NEVER_EXPORT_PROVIDER_KEY', z.read('cmd_config.json'))

    def test_offline_context_reopens_and_runtime_is_untouched(self):
        self.summary()
        self.workspace = OfflineConsole(**self.options)
        self.assertEqual(self.detail()['summary'], '离线修改')
        self.assertEqual(self.workspace.status()['pending'], 1)
        remote = collect(data=self.data)['sessions'][0]
        self.assertEqual(remote['epoch'], 0)
        self.assertTrue(self.workspace.marker.exists())

    def test_clear_without_backup_survives_offline_sync(self):
        session = self.detail()['session']
        self.workspace.manage({'op': 'context', 'action': 'clear', 'id': session['id'],
                               'version': session['version'], 'backup': False})
        self.assertEqual(self.detail()['turns'], [])
        self.assertEqual(self.detail().get('backups', []), [])
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertFalse(list((self.data / PLUGIN / 'native/console-backups').glob('*.json')))
        self.assertEqual(next(call for call in self.calls if call.get('action') == 'clear')['backup'], False)

    def test_conversation_features_and_member_settings_survive_offline_sync(self):
        payload = self.settings()
        payload.update(aggregation={'enabled': True, 'quiet_seconds': 7, 'max_seconds': 20},
                       vision={'enabled': True, 'model': 'fixture-vision'})
        self.workspace.manage(payload)
        detail = self.detail()
        session = detail['session']
        self.workspace.manage({'op': 'context', 'action': 'member_settings', 'id': session['id'],
            'version': session['version'], 'enabled': True, 'interval': 25,
            'expectedRevision': detail['memberMemory']['settings']['revision']})
        self.workspace = OfflineConsole(**self.options)
        self.assertEqual(self.boot()['config']['aggregation'], payload['aggregation'])
        self.assertEqual(self.boot()['config']['vision'], payload['vision'])
        self.assertEqual(self.detail()['memberMemory']['settings']['interval'], 25)
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        remote_boot = collect(data=self.data)
        self.assertEqual(remote_boot['config']['aggregation'], payload['aggregation'])
        self.assertEqual(remote_boot['config']['vision'], payload['vision'])
        # A fresh exported replica must include the sidecar, not only main history.
        self.workspace.install(export_snapshot(self.data))
        settings = self.detail()['memberMemory']['settings']
        self.assertEqual((settings['enabled'], settings['interval']), (True, 25))

    def test_all_five_surfaces_save_and_sync(self):
        self.summary()
        self.workspace.manage(self.settings())
        b = self.boot()
        self.workspace.manage({'op': 'persona_save', 'configVersion': b['configVersion'], 'name': '新角色', 'prompt': '新的中性人设。'})
        features = self.workspace.manage({'op': 'features'})
        self.workspace.manage({'op': 'features', 'action': 'worldbook', 'revision': features['revision'],
            'personaId': features['personaId'], 'entries': [{'id': 'entry-1', 'title': '设定', 'content': '住在测试小镇',
                'enabled': True, 'mode': 'always', 'position': 'after', 'keywords': []}]})
        features = self.workspace.manage({'op': 'features'})
        self.workspace.manage({'op': 'features', 'action': 'save_task', 'revision': features['revision'], 'task': {
            'targetId': features['targets'][0]['id'], 'content': '稍后提醒', 'mode': 'fixed', 'enabled': False,
            'repeat': 'daily', 'at': '2026-11-01T12:00:00+08:00'}})
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertFalse(self.workspace.marker.exists())
        self.assertEqual(self.boot()['persona']['name'], '新角色')
        features = self.workspace.manage({'op': 'features'})
        self.assertEqual(features['entries'][0]['content'], '住在测试小镇')
        self.assertEqual(features['tasks'][0]['content'], '稍后提醒')
        self.assertFalse(features['running'])

    def test_conflict_preserves_both_versions_and_does_not_retry(self):
        self.summary('本地内容')
        s = collect(data=self.data)['sessions'][0]
        self.remote({'op': 'context', 'action': 'summary', 'id': s['id'], 'version': s['version'], 'text': '服务端内容'})
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['error'], 'revision_conflict')
        calls = len(self.calls)
        self.workspace.refresh()
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(self.detail()['summary'], '本地内容')
        self.workspace.recover({'action': 'use_runtime', 'confirm': True})
        self.assertEqual(self.detail()['summary'], '服务端内容')
        archives = list((self.workspace.root / 'archives').iterdir())
        self.assertEqual(len(archives), 1)
        self.assertEqual(json.loads((archives[0] / 'state.json').read_text('utf-8'))['queue'][0]['payload']['text'], '本地内容')

    def test_uncertain_delivery_and_process_crash_never_replay(self):
        self.summary()
        def dropped(payload):
            result = self.remote(payload)
            if payload['op'] == 'context':
                raise BridgeError('management_unavailable')
            return result
        self.workspace.remote = dropped
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['error'], 'sync_uncertain')
        self.workspace = OfflineConsole(**self.options)
        count = len(self.calls)
        self.workspace.refresh()
        self.assertEqual(len(self.calls), count)

    def test_runtime_absent_keeps_edit_pending_without_uncertainty(self):
        self.summary()
        self.workspace.remote = lambda _: (_ for _ in ()).throw(BridgeError('runtime_unavailable'))
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 1)
        self.assertEqual(self.workspace.status()['error'], '')

    def test_settings_lost_success_is_acknowledged_without_second_write(self):
        self.workspace.manage(self.settings())
        def dropped(payload):
            result = self.remote(payload)
            if payload['op'] == 'settings':
                raise BridgeError('management_unavailable')
            return result
        self.workspace.remote = dropped
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['error'], 'sync_uncertain')
        self.workspace = OfflineConsole(**self.options)
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertEqual(sum(p['op'] == 'settings' for p in self.calls), 1)
        self.assertFalse(self.workspace.marker.exists())

    def test_settings_lost_request_retries_after_serialized_base_check(self):
        self.workspace.manage(self.settings())
        state = self.workspace.state()
        state.update(error='sync_uncertain', sending=state['queue'][0]['id'])
        # Also migrate the single settings entry made by the previous release.
        state['queue'][0].pop('configVersionAfter')
        self.workspace.save_state(state)
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertEqual(sum(p['op'] == 'settings' for p in self.calls), 1)

    def test_uncertain_settings_never_overwrites_external_config(self):
        self.workspace.manage(self.settings())
        state = self.workspace.state()
        state.update(error='sync_uncertain', sending=state['queue'][0]['id'])
        self.workspace.save_state(state)
        config = json.loads((self.data / CONFIG).read_text('utf-8'))
        config['console_context_limit'] = 22
        atomic_json(self.data / CONFIG, config)
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['error'], 'revision_conflict')
        self.assertFalse(any(p['op'] == 'settings' for p in self.calls))

    def test_definite_settings_rejection_can_be_corrected(self):
        base = self.settings()['configVersion']
        self.workspace.manage(self.settings())
        def reject(payload):
            if payload['op'] == 'settings':
                raise BridgeError('model_key_missing', 400)
            return self.remote(payload)
        self.workspace.remote = reject
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['error'], 'model_key_missing')
        self.assertIsNone(self.workspace.state()['sending'])
        self.workspace.manage({**self.settings(), 'contextLimit': 18})
        self.assertEqual(self.workspace.status()['pending'], 1)
        self.assertEqual(self.workspace.state()['queue'][0]['payload']['configVersion'], base)
        self.workspace.remote = self.remote
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertEqual(self.boot()['config']['contextBudget']['recent_turns'], 18)

    def test_paused_sync_still_allows_local_edits(self):
        self.summary()
        state = self.workspace.state()
        state.update(error='sync_uncertain', sending=state['queue'][0]['id'])
        self.workspace.save_state(state)
        self.workspace.manage(self.settings())
        self.assertEqual(self.workspace.status()['pending'], 2)
        self.assertEqual(self.workspace.status()['error'], 'sync_uncertain')
        self.assertEqual(self.boot()['config']['contextBudget']['recent_turns'], 15)
        self.workspace.refresh()
        self.assertEqual(self.calls, [])

    def test_interrupted_submission_recovers_only_after_server_ownership(self):
        self.summary()
        state = self.workspace.state()
        state['sending'] = state['queue'][0]['id']
        self.workspace.save_state(state)
        reopened = OfflineConsole(**self.options)
        self.assertEqual(reopened.status()['error'], '')
        reopened.recover_interrupted()
        self.assertEqual(reopened.status()['error'], 'sync_uncertain')
        count = len(self.calls)
        reopened.refresh()
        self.assertEqual(len(self.calls), count)

    def test_legacy_runtime_never_receives_offline_mutations(self):
        self.summary()
        calls = []
        def old_runtime(payload):
            calls.append(payload)
            return {'available': True}
        self.workspace.remote = old_runtime
        self.workspace.refresh()
        self.assertEqual(calls, [{'op': 'status'}])
        self.assertEqual(self.workspace.status()['pending'], 1)
        self.assertTrue(self.workspace.status()['runtimeNeedsRestart'])

    def test_backup_and_restore_id_mapping(self):
        s = self.detail()['session']
        self.workspace.manage({'op': 'context', 'action': 'clear', 'id': s['id'],
                               'version': s['version'], 'backupBeforeClear': True})
        d = self.detail()
        self.workspace.manage({'op': 'context', 'action': 'restore', 'id': d['session']['id'],
            'version': d['session']['version'], 'backupId': d['backups'][0]['id']})
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['error'], '')
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertEqual(self.detail()['summary'], '')

    def test_new_task_id_mapping_allows_followup_edit(self):
        f = self.workspace.manage({'op': 'features'})
        f = self.workspace.manage({'op': 'features', 'action': 'save_task', 'revision': f['revision'], 'task': {
            'targetId': f['targets'][0]['id'], 'content': '初版', 'mode': 'fixed', 'enabled': False,
            'repeat': 'daily', 'at': '2026-11-01T12:00:00+08:00'}})
        self.workspace.manage({'op': 'features', 'action': 'save_task', 'revision': f['revision'],
            'task': {**f['tasks'][0], 'content': '修改版'}})
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertEqual(self.workspace.manage({'op': 'features'})['tasks'][0]['content'], '修改版')

    def test_invalid_edit_never_publishes_or_enqueues(self):
        before = self.workspace.current()
        with self.assertRaises(BridgeError):
            self.workspace.manage({**self.settings(), 'nativeReplyProbability': 9})
        self.assertEqual(self.workspace.current(), before)
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertFalse(self.workspace.marker.exists())

    def test_failed_edits_do_not_accumulate_full_snapshot_copies(self):
        for _ in range(9):
            with self.assertRaises(BridgeError):
                self.workspace.manage({**self.settings(), 'nativeReplyProbability': 9})
        generations = list((self.workspace.root / 'generations').iterdir())
        # Five recent replicas, the protected active replica, and this attempt.
        self.assertLessEqual(len(generations), 7)
        self.assertEqual(self.detail()['summary'], '')
        self.assertEqual(self.workspace.status()['pending'], 0)

    def test_zip_path_escape_is_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as z:
            z.writestr('../escape.txt', b'bad')
        before = self.workspace.current()
        with self.assertRaisesRegex(ValueError, 'invalid_offline_snapshot'):
            self.workspace.install(buffer.getvalue())
        self.assertEqual(self.workspace.current(), before)

    def test_failed_publish_does_not_claim_saved_edit(self):
        before = self.workspace.current()
        with patch.object(self.workspace, '_publish', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.summary()
        self.assertEqual(self.workspace.current(), before)
        self.assertEqual(self.detail()['summary'], '')

    def test_key_edits_map_revisions_and_download_redacts_secret(self):
        profiles = self.boot()['config']['modelProfiles']
        result = self.workspace.manage({'op': 'model_key', 'action': 'save', 'keyRevision': profiles['kouri']['keyRevision'], 'apiKey': 'synthetic-key-123456789'})
        self.workspace.manage({'op': 'model_key', 'action': 'delete', 'keyRevision': result['kouri']['keyRevision']})
        self.assertNotIn('synthetic-key', json.dumps(self.workspace.recover({'action': 'export'})))
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()['pending'], 0)
        self.assertFalse(self.boot()['config']['modelProfiles']['kouri']['keyConfigured'])
