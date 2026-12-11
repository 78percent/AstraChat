"""Desktop WeChat gateway lifecycle."""
import json
from unittest.mock import patch
import unittest
import gateway_fixture as fixture
from plugins.astrbot_plugin_roleplay_gateway import native_bridge


class FakeServer:
    fail = False

    def __init__(self, settings, token, *, accept, emit, voice_enabled=False, image_enabled=False,
                 permissions_changed=None, account_id="", session_id=""):
        self.settings, self.accept = settings, accept
        self.image_enabled = image_enabled
        self.voice_enabled = voice_enabled
        self.started = self.closed = False

    async def start(self, *, host, port):
        if self.fail:
            raise OSError("fixture_bind_failed")
        self.started = host == "0.0.0.0" and port == 6198

    async def close(self):
        self.closed = True


class NativePluginTests(unittest.IsolatedAsyncioTestCase):
    def test_lookup_errors_are_visible_at_warning_level(self):
        with patch.object(fixture.adapter, 'logger') as logger:
            record = {'code': 'lookup_result', 'status': 'error', 'reason': 'lookup_timeout'}
            fixture.adapter.RoleplayGateway._emit(record)
            logger.warning.assert_called_once()
            self.assertIn('lookup_timeout', logger.warning.call_args.args[0])
            logger.info.assert_not_called()
            fixture.adapter.RoleplayGateway._emit({'code': 'lookup_result', 'status': 'ok'})
            logger.info.assert_called_once()
            logger.reset_mock()
            fixture.adapter.RoleplayGateway._emit({'code': 'provider_attempt_failed', 'reason': 'provider_request_failed'})
            logger.warning.assert_called_once()
            logger.info.assert_not_called()

    async def test_offline_pending_marker_blocks_and_releases_admission(self):
        await self.plugin.initialize()
        marker = self.plugin_data / 'console-offline-pending.json'
        self.assertTrue(self.plugin._native_enabled())
        marker.write_text('{}', encoding='utf-8')
        self.assertFalse(self.plugin._native_enabled())
        self.plugin._write_runtime_status('pending_test')
        status = json.loads((self.plugin_data / 'runtime-status.json').read_text('utf-8'))
        self.assertTrue(status['services']['native']['ready'])
        self.assertTrue(status['services']['native']['enabled'])
        self.assertFalse(self.plugin._native_enabled())
        marker.unlink()
        self.assertTrue(self.plugin._native_enabled())
        self.plugin._console_busy = True
        self.plugin._write_runtime_status('saving_test')
        status = json.loads((self.plugin_data / 'runtime-status.json').read_text('utf-8'))
        self.assertTrue(status['services']['native']['enabled'])
        self.assertFalse(self.plugin._native_enabled())
    async def asyncSetUp(self):
        await fixture.RoleplayFixture.asyncSetUp(self)
        self.config.update(native_enabled=True, native_self_id="wxid_bot",
                           native_allowed_group_ids=["123@chatroom"], native_admin_ids=[],
                           native_bridge_token="a"*64, native_reply_probability=1.0)
        self.plugin = fixture.adapter.RoleplayGateway(self.context, self.config)
        self.plugin._emit = self.logs.append
        FakeServer.fail = False
        self.server_patch = patch.object(native_bridge, "NativeBridgeServer", FakeServer)
        self.server_patch.start()

    async def asyncTearDown(self):
        await fixture.RoleplayFixture.asyncTearDown(self)
        self.server_patch.stop()
        FakeServer.fail = False

    async def test_native_memory_and_parallel_limit(self):
        await self.plugin.initialize()
        self.assertTrue(self.plugin.native_server.started)
        self.assertEqual(self.plugin.native_service.settings.reply_pacing.probability, 1.0)
        self.assertEqual(self.plugin.native_service.memory.path.parent, self.plugin_data / "native")
        self.assertIs(self.plugin.native_service._parallel, self.plugin._shared_parallel)
        self.assertTrue(self.plugin._native_enabled())
        native = self.plugin.native_server
        await self.plugin.terminate()
        self.assertTrue(native.closed)
        self.assertIsNone(self.plugin.native_service)
        self.assertIsNone(self.plugin.native_server)

    async def test_native_bind_failure_is_reported(self):
        FakeServer.fail = True
        await self.plugin.initialize()
        self.assertIsNone(self.plugin.native_service)
        self.assertIsNone(self.plugin.native_server)
        self.assertTrue(any(row.get("code") == "native_initialization_failed" for row in self.logs))

    async def test_binding_or_probability_change_disables_until_reload(self):
        await self.plugin.initialize()
        for key, value in (("native_self_id", "wxid_other"), ("native_reply_probability", .5),
                           ("native_bridge_token", "b"*64), ("native_enabled", False)):
            old = self.config[key]
            self.config[key] = value
            self.assertFalse(self.plugin._native_enabled())
            self.config[key] = old
        self.assertTrue(self.plugin._native_enabled())

    async def test_cold_start_defers_native_socket_until_provider_ready(self):
        self.context.get_provider_by_id = lambda name: None
        await self.plugin.initialize()
        self.assertIsNone(self.plugin.native_server)
        self.context.get_provider_by_id = lambda name: self.provider
        await self.plugin.on_astrbot_loaded()
        self.assertTrue(self.plugin.native_server.started)
        original = self.plugin.native_server
        await self.plugin.on_astrbot_loaded()
        self.assertIs(self.plugin.native_server, original)

    async def test_voice_addressee_flag_is_reload_bound(self):
        self.config.update(native_voice_enabled=True, native_group_voice_ai_wake=True)
        await self.plugin.initialize()
        self.assertTrue(self.plugin.native_service.group_voice_ai_wake)
        self.assertTrue(self.plugin._native_enabled())
        self.config['native_group_voice_ai_wake'] = False
        self.assertFalse(self.plugin._native_enabled())

    async def test_voice_addressee_requires_voice_and_strict_boolean(self):
        self.config.update(native_voice_enabled=False, native_group_voice_ai_wake=True)
        await self.plugin.initialize()
        self.assertIsNone(self.plugin.native_service)
        self.config.update(native_voice_enabled=True, native_group_voice_ai_wake='true')
        await self.plugin._initialize_native_service(allow_missing=False)
        self.assertIsNone(self.plugin.native_service)
