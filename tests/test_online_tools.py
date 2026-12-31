"""Lookup service factory tests without live network access."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.astrbot_plugin_roleplay_gateway import online_tools as tools


class FactoryTests(unittest.TestCase):
    def test_disabled_returns_none(self):
        self.assertIsNone(tools.create_lookup_service(Path("unused-fixture"), {}, search_model=lambda: ""))

    def test_enabled_factory_uses_lazy_kouri_chat_and_validated_settings(self):
        from plugins.astrbot_plugin_roleplay_gateway.online_lookup import OnlineLookupService
        service = tools.create_lookup_service(
            Path("unused-fixture"), {"enabled": True, "max_sources": 2}, search_model=lambda: "glm-5.1"
        )
        self.assertIsInstance(service, OnlineLookupService)
        self.assertTrue(service.settings.enabled)
        self.assertEqual(service.settings.max_sources, 2)

    def test_lookup_config_changes_require_reload(self):
        import gateway_fixture as fixture
        config = {}
        plugin = fixture.adapter.RoleplayGateway(object(), config)
        self.assertTrue(plugin._lookup_unchanged())
        config["online_lookup"] = {"enabled": True}
        self.assertFalse(plugin._lookup_unchanged())
        config["online_lookup"] = {"enabled": False}
        self.assertTrue(plugin._lookup_unchanged())
        config["online_lookup"] = {"enabled": "false"}
        self.assertFalse(plugin._lookup_unchanged())


if __name__ == "__main__":
    unittest.main()
