import unittest
from plugins.astrbot_plugin_roleplay_gateway.console_admin import config_version
from plugins.astrbot_plugin_roleplay_gateway.conversation_settings import feature_settings


class ConversationSettingsTests(unittest.TestCase):
    def test_defaults_and_versions(self):
        values = feature_settings({})
        self.assertEqual(values['aggregation'], {'enabled': False, 'quiet_seconds': 7, 'max_seconds': 20})
        self.assertEqual(values['vision'], {'enabled': False, 'model': ''})
        self.assertNotEqual(config_version({}), config_version({'message_aggregation': {'enabled': True}}))
        self.assertNotEqual(config_version({}), config_version({'vision': {'enabled': False, 'model': 'fixture-vision'}}))

    def test_reject_invalid_config_without_network(self):
        for config in ({'vision': {'enabled': True}}, {'vision': {'enabled': 'yes'}},
                       {'message_aggregation': {'quiet_seconds': 21}}, {'vision': {'key': 'no'}}):
            with self.assertRaises(ValueError):
                feature_settings(config)
