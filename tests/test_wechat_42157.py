"""Offline contracts for the isolated 4.2.1.57 bridge; no real accounts."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import wechat_native_bridge as bridge
from scripts import wechat_native_transport as transport
from scripts.wechat.accounts import login_sessions
from scripts.wechat.native.bridge_core import BridgeSettings


class Profile42157Tests(unittest.TestCase):
    def setUp(self):
        self.commit = getattr(transport, 'WECHAT42157_COMMIT', None)
        self.assertIsNotNone(self.commit, '4.2.1.57 candidate is not registered')

    def test_new_core_fingerprint_is_required_and_old_size_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = root / 'Weixin.dll'
            with core.open('wb') as stream:
                stream.truncate(211900976)
            for relative in transport.DLLS:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'synthetic bridge')
            client = transport.NativeTransport(root, commit=self.commit)
            with patch.object(
                transport,
                '_digest',
                return_value='1854c90a8a228c3f4e33b355f64e70a82c4c32d99b3dc7314418ec11a84ba7c4',
            ):
                self.assertEqual(client._verify_core({'weixin.dll': (100, str(core))}, full=True), 100)
            with patch.object(transport, '_digest', return_value='0' * 64):
                with self.assertRaisesRegex(transport.TransportError, 'client_fingerprint_mismatch'):
                    client._verify_core({'weixin.dll': (100, str(core))}, full=True)
            with core.open('wb') as stream:
                stream.truncate(204154920)
            with self.assertRaisesRegex(transport.TransportError, 'client_fingerprint_mismatch'):
                client._verify_core({'weixin.dll': (100, str(core))}, full=True)

    def test_candidate_uses_separate_checkout_and_keeps_account_binding(self):
        settings = BridgeSettings.parse({
            'enabled': True,
            'expected_self': 'wxid_robot',
            'allowed_room': '12345@chatroom',
            'token': 'a' * 64,
            'platform_id': 'wechat-native-sakura',
            'url': 'ws://127.0.0.1:6198/wechat-native/ws',
            'upstream_commit': self.commit,
            'private_peer': 'wxid_peer',
            'image_enabled': True,
        })
        with patch.object(transport, 'NativeTransport') as factory:
            bridge.default_transport(settings)
        args, kwargs = factory.call_args
        self.assertEqual(args[0], bridge.ROOT / 'work/helper-native-42157-study')
        self.assertEqual(kwargs['expected_self'], 'wxid_robot')
        self.assertEqual(kwargs['private_peer'], 'wxid_peer')
        self.assertEqual(kwargs['commit'], self.commit)
        self.assertEqual(login_sessions.HELPERS[0], 'helper-native-42157-study')

    def test_candidate_uses_v6_receive_and_normal_unload(self):
        from types import SimpleNamespace
        from tests.test_wechat_native_transport import Fixture

        fixture = Fixture()
        fixture.client.commit = self.commit
        fixture.api.receive.ReceivedMediaMessageV6 = object
        fixture.api.account = SimpleNamespace(
            select_account_process=lambda candidates, expected=None: candidates[0][0],
        )
        with patch.object(transport, 'verify_upstream', return_value={'source_clean': True}), \
                patch.object(transport, '_check_module_cache'):
            fixture.start()
            self.assertEqual(
                fixture.api.receive.ReceiveChannel.call_args.kwargs['poll_export'],
                b'WxPollMediaMessageV6',
            )
            self.assertEqual(fixture.client.close()['state'], 'CLEAN')
