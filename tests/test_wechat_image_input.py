"""Native image reception with real image decoding and no WeChat/API calls."""
import base64
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.wechat.native.image_bridge import ImageBridge, NativeOperations, image_snapshot
from scripts.wechat.native.bridge_core import BridgeCore, BridgeError, BridgeJournal, WECHAT42012_COMMIT
from scripts.wechat_native_transport import NativeTransport, TransportError
from tests import test_wechat_native_bridge as bridge_tests
from tests.test_wechat_native_bridge_core import SESSION, incoming, send_frame, settings
from tests.test_vision import PNG


def image(**changes):
    xml = b'<msg><img cdnmidimgurl="synthetic-cdn-key" aeskey="' + b'a' * 32 + b'" length="69"/></msg>'
    defaults = dict(type=3, image_xml=b'wxid_member:\n' + xml)
    defaults.update(changes)
    return incoming(**defaults)


def image_settings(**changes):
    return settings(upstream_commit=WECHAT42012_COMMIT, image_enabled=True, **changes)


class ImageInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.journal = BridgeJournal(Path(self.tmp.name) / 'ledger.sqlite3')
        self.addCleanup(self.journal.close)
        self.core = BridgeCore(image_settings(), self.journal, SESSION)
        self.downloads = []
        def download(metadata, destination):
            self.downloads.append((metadata, destination))
            destination.write_bytes(PNG)
            return True
        self.bridge = ImageBridge(self.core, SimpleNamespace(download_image=download, pending=False))
        self.addCleanup(self.bridge.operations.close)

    def complete(self, raw=None, now=100):
        event = self.bridge.observe(raw or image(), now)
        if event is not None and event.get('image_pending'):
            self.bridge.inputs[event['id']][1].result(timeout=5)
            ready = self.bridge.poll()[0]
            event.update({key: ready[key] for key in ('image_data', 'image_mime', 'image_error')})
        return event

    def test_group_identity_and_original_receive_time_survive_download(self):
        event = self.complete()
        self.assertEqual(event['sender'], 'wxid_member')
        self.assertEqual(event['room'], '12345@chatroom')
        self.assertEqual(event['id'], '33')
        self.assertEqual(event['received_at'], 100)
        self.assertEqual(event['input_modality'], 'image')
        self.assertEqual(event['text'], '[图片]')
        self.assertEqual(event['image_mime'], 'image/png')
        self.assertEqual(base64.b64decode(event['image_data']), PNG)
        self.assertFalse(self.downloads[0][1].exists())
        self.assertNotIn('aeskey', str(event))

    def test_only_observed_image_gets_longer_reply_window(self):
        self.core.mark_forwarded(self.complete())
        prepared, immediate = self.core.prepare(send_frame(expires_at=408), 400)
        self.assertIsNotNone(prepared)
        self.assertIsNone(immediate)
        self.core.mark_forwarded(self.core.observe(incoming(native_message_id=34), 100))
        prepared, immediate = self.core.prepare(send_frame(reply_to='34', expires_at=408), 400)
        self.assertIsNone(prepared)
        self.assertEqual(immediate['status'], 'rejected')

    def test_private_sender_is_bound_without_requiring_group_prefix(self):
        private = image(sender=b'wxid_friend', image_xml=b'<msg><img filekey="synthetic-key" aeskey="' + b'b'*32 + b'"/></msg>')
        event, metadata = image_snapshot(private, image_settings(private_peer='wxid_friend'), SESSION, 100)
        self.assertEqual(event['sender'], 'wxid_friend')
        self.assertEqual(event['kind'], 'private')
        self.assertEqual(metadata.filekey, 'synthetic-key')

    def test_wrong_binding_filters_before_xml_or_download_and_disabled_filters(self):
        class WrongMessage:
            type = 3
            receiver = b'wxid_other'
            @property
            def image_xml(self):
                raise AssertionError('must not read unrelated image')
        self.assertIsNone(self.bridge.observe(WrongMessage(), 100))
        self.core.settings = replace(self.core.settings, image_enabled=False)
        self.assertIsNone(self.bridge.observe(image(), 100))
        self.assertEqual(self.downloads, [])

    def test_duplicate_never_downloads_twice(self):
        self.assertIsNotNone(self.complete())
        self.assertIsNone(self.bridge.observe(image(), 101))
        self.assertEqual(len(self.downloads), 1)

    def test_unknown_native_task_preserves_workspace_until_manual_recovery(self):
        workspace = Path(self.tmp.name) / 'native-pending'
        workspace.mkdir()
        def download(metadata, destination):
            destination.write_bytes(b'partial-native-write')
            self.bridge.transport.pending = True
            raise TransportError('native_image_download_unknown')
        self.bridge.transport.download_image = download
        with patch('scripts.wechat.native.image_bridge.tempfile.mkdtemp', return_value=str(workspace)):
            event = self.bridge.observe(image(), 100)
            with self.assertRaisesRegex(TransportError, 'native_image_download_unknown'):
                self.bridge.inputs[event['id']][1].result(timeout=5)
        self.assertTrue((workspace / 'image.bin').exists())

    def test_invalid_xml_and_downloaded_bytes_produce_honest_failure(self):
        bad = self.complete(image(image_xml=b'wxid_member:\n<!DOCTYPE msg><msg/>'))
        self.assertEqual(bad['image_error'], 'image_metadata_invalid')
        self.assertEqual(bad['image_data'], '')
        self.assertEqual(self.downloads, [])
        def download(metadata, destination):
            destination.write_bytes(b'not an image')
            return True
        self.bridge.transport.download_image = download
        event = self.complete(image(native_message_id=34))
        self.assertEqual(event['image_error'], 'image_invalid')
        self.assertEqual(event['image_data'], '')

    def test_metadata_cannot_choose_url_or_local_path_and_large_size_is_rejected(self):
        for attrs in ('filekey="https://evil.invalid/image"', 'filekey="C:/private/file"',
                      'filekey="synthetic-key" length="8388609"'):
            raw = image(image_xml=('wxid_member:\n<msg><img ' + attrs + ' aeskey="' + 'a'*32 + '"/></msg>').encode())
            event, metadata = image_snapshot(raw, self.core.settings, SESSION, 100)
            self.assertIsNone(metadata)
            self.assertEqual(event['text'], '[图片]')


class NativeImageDownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.destination = Path(self.tmp.name) / 'image.bin'
        self.transport = NativeTransport(Path(self.tmp.name), commit=WECHAT42012_COMMIT)
        self.transport.pid, self.transport.self_id = 31, 'wxid_robot'
        self.transport.started = self.transport.loaded = True
        self.transport.channel = SimpleNamespace(pending=False)
        self.transport._check_runtime = Mock()
        self.calls = []
        def run(mode, **kwargs):
            self.calls.append((mode, kwargs))
            self.destination.write_bytes(PNG)
            return {'pid': 31, 'code': 0, 'cleanup_code': 0, 'success': True,
                    'report': {'completion_success': True, 'operation': 'image_download',
                               'image_path': str(self.destination), 'bytes_written': len(PNG)}}
        self.transport._api = SimpleNamespace(native=SimpleNamespace(run=run, TEXT_DLL='fake.dll'))
        self.metadata = SimpleNamespace(filekey='synthetic-key', aeskey='a'*32, image_type=2)

    def test_download_calls_existing_pinned_helper_without_second_listener(self):
        self.assertTrue(self.transport.download_image(self.metadata, self.destination))
        mode, options = self.calls[0]
        self.assertEqual(mode, '--download-image')
        self.assertTrue(options['keep_loaded'])
        self.assertFalse(options['preserve_report'])
        self.assertEqual(options['download_image']['destination'], str(self.destination))
        self.assertFalse(self.transport.pending)

    def test_invalid_keys_existing_path_and_unsupported_profile_do_not_call_native(self):
        for metadata in (SimpleNamespace(filekey='https://invalid.test', aeskey='a'*32, image_type=2),
                         SimpleNamespace(filekey='synthetic-key', aeskey='invalid', image_type=2)):
            with self.assertRaises(TransportError):
                self.transport.download_image(metadata, self.destination)
        self.destination.write_bytes(PNG)
        with self.assertRaises(TransportError):
            self.transport.download_image(self.metadata, self.destination)
        self.assertEqual(self.calls, [])

    def test_unknown_native_execution_retains_runtime_for_manual_recovery(self):
        def run(*args, **kwargs):
            raise TimeoutError('must-not-escape')
        self.transport._api.native.run = run
        with self.assertRaisesRegex(TransportError, 'native_image_download_unknown'):
            self.transport.download_image(self.metadata, self.destination)
        self.assertTrue(self.transport.pending)
        self.assertFalse(self.transport.started)


class ImageRunnerTests(unittest.TestCase):
    setUp = bridge_tests.RunnerTests.setUp
    connect = bridge_tests.RunnerTests.connect

    def test_runner_forwards_validated_image_and_keeps_native_thread(self):
        self.transport.events = [image()]
        def download(metadata, destination):
            self.transport.record('download_image')
            destination.write_bytes(PNG)
            return True
        self.transport.download_image = download
        self.socket.send_reply = False
        options = dict(directory=self.directory, transport_factory=lambda _: self.transport,
                       connector=self.connect, stop=self.stop, wall=lambda: self.now,
                       monotonic=lambda: 1., sleep=lambda _: None, max_cycles=1, voice_factory=lambda _: None)
        from scripts.wechat_native_bridge import run_bridge
        report = run_bridge(image_settings(), **options)
        event = next(item for item in self.socket.sent if item['type'] == 'event')
        self.assertEqual(event['input_modality'], 'image')
        self.assertTrue(event['image_pending'])
        self.assertEqual(event['image_data'], '')
        self.assertEqual(report['stage'], 'stopped')

    def test_image_enable_reader_hot_switches_only_flag(self):
        self.transport.events = [image()]
        def download(metadata, destination):
            destination.write_bytes(PNG)
            return True
        self.transport.download_image = download
        self.socket.send_reply = False
        from scripts.wechat_native_bridge import run_bridge
        report = run_bridge(replace(image_settings(), image_enabled=False), directory=self.directory,
            transport_factory=lambda _: self.transport, connector=self.connect, stop=self.stop,
            wall=lambda: self.now, monotonic=lambda: 1., sleep=lambda _: None, max_cycles=1,
            voice_factory=lambda _: None, image_enabled_reader=lambda: True)
        event = next(item for item in self.socket.sent if item['type'] == 'event')
        self.assertTrue(event['image_pending'])
        self.assertEqual(report['stage'], 'stopped')

    def test_polling_continues_and_ready_result_keeps_original_message_identity(self):
        self.transport.events = [image(), incoming(native_message_id=34)]
        release = threading.Event()
        original_poll = self.transport.poll
        def poll():
            raw = original_poll()
            if raw is not None and raw.native_message_id == 34:
                release.set()
            return raw
        self.transport.poll = poll
        def download(metadata, destination):
            self.assertTrue(release.wait(3), 'listener must keep polling during download')
            destination.write_bytes(PNG)
            return True
        self.transport.download_image = download
        self.socket.send_reply = False
        original_send = self.socket.send
        def send(raw):
            original_send(raw)
            import json
            if json.loads(raw)['type'] == 'image_ready':
                self.stop.set()
        self.socket.send = send
        import time
        from scripts.wechat_native_bridge import run_bridge
        report = run_bridge(image_settings(), directory=self.directory,
            transport_factory=lambda _: self.transport, connector=self.connect, stop=self.stop,
            wall=lambda: self.now, monotonic=time.monotonic, sleep=time.sleep, max_cycles=100,
            voice_factory=lambda _: None)
        ready = next(item for item in self.socket.sent if item['type'] == 'image_ready')
        self.assertEqual(ready['id'], '33')
        self.assertEqual(ready['sender'], 'wxid_member')
        self.assertEqual(base64.b64decode(ready['image_data']), PNG)
        self.assertEqual(report['stage'], 'stopped')

    def test_expired_send_queued_behind_image_is_never_dispatched(self):
        self.transport.events = [image()]
        release = threading.Event()
        def download(metadata, destination):
            release.wait(3)
            destination.write_bytes(PNG)
            return True
        self.transport.download_image = download
        self.socket.on_result = lambda _: self.stop.set()
        import time
        def sleep(seconds):
            self.now = 110
            release.set()
            time.sleep(.01)
        from scripts.wechat_native_bridge import run_bridge
        report = run_bridge(image_settings(), directory=self.directory,
            transport_factory=lambda _: self.transport, connector=self.connect, stop=self.stop,
            wall=lambda: self.now, monotonic=time.monotonic, sleep=sleep, max_cycles=100,
            voice_factory=lambda _: None)
        self.assertNotIn('send', self.transport.calls)
        result = next(item for item in self.socket.sent if item['type'] == 'send_result')
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual(report['stage'], 'stopped')

    def test_shutdown_settles_queued_unsent_intent_as_rejected(self):
        self.transport.events = [image()]
        release = threading.Event()
        def download(metadata, destination):
            release.wait(3)
            destination.write_bytes(PNG)
            return True
        self.transport.download_image = download
        def sleep(seconds):
            self.stop.set()
            release.set()
        from scripts.wechat_native_bridge import run_bridge
        run_bridge(image_settings(), directory=self.directory,
            transport_factory=lambda _: self.transport, connector=self.connect, stop=self.stop,
            wall=lambda: self.now, monotonic=lambda: 1., sleep=sleep, max_cycles=3,
            voice_factory=lambda _: None)
        with closing(sqlite3.connect(self.directory / 'bridge-ledger.sqlite3')) as connection:
            status = connection.execute('SELECT status FROM outbound').fetchone()[0]
        self.assertEqual(status, 'rejected')
        self.assertNotIn('send', self.transport.calls)


class NativeOperationTests(unittest.TestCase):
    def test_capacity_and_shutdown_never_cancel_an_active_native_lease(self):
        operations = NativeOperations(capacity=1)
        release = threading.Event()
        future = operations.submit(lambda: release.wait(3))
        with self.assertRaisesRegex(BridgeError, 'native_operation_capacity'):
            operations.submit(lambda: None)
        self.assertFalse(operations.close(timeout=0))
        self.assertFalse(future.cancelled())
        release.set()
        future.result(timeout=3)

    def test_receive_is_immediate_and_send_waits_for_download_lease(self):
        operations = NativeOperations()
        self.addCleanup(operations.close)
        acquired, release = threading.Event(), threading.Event()
        calls = []
        def download():
            acquired.set()
            release.wait(3)
            calls.append('download_done')
        first = operations.submit(download)
        self.assertTrue(acquired.wait(1))
        second = operations.submit(lambda: calls.append('send'))
        self.assertFalse(second.done())
        release.set()
        first.result(timeout=3)
        second.result(timeout=3)
        self.assertEqual(calls, ['download_done', 'send'])

    def test_image_observe_returns_pending_before_native_download_finishes(self):
        with tempfile.TemporaryDirectory() as directory, closing(BridgeJournal(Path(directory) / 'ledger.sqlite3')) as journal:
            core = BridgeCore(image_settings(), journal, SESSION)
            release = threading.Event()
            def download(metadata, destination):
                release.wait(2)
                destination.write_bytes(PNG)
                return True
            bridge = ImageBridge(core, SimpleNamespace(download_image=download, pending=False))
            self.addCleanup(bridge.operations.close)
            event = bridge.observe(image(), 100)
            self.assertTrue(event['image_pending'])
            self.assertEqual(event['received_at'], 100)
            self.assertEqual(bridge.poll(), [])
            release.set()
            bridge.inputs[event['id']][1].result(timeout=3)
            ready = bridge.poll()[0]
            self.assertEqual(ready['type'], 'image_ready')
            self.assertEqual(ready['id'], event['id'])
            self.assertEqual(base64.b64decode(ready['image_data']), PNG)


if __name__ == '__main__':
    unittest.main()
