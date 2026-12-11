"""Existing editor rules against an isolated replica. Never starts a bot or model."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from plugins.astrbot_plugin_roleplay_gateway.console.admin import ConsoleAdmin
from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from plugins.astrbot_plugin_roleplay_gateway.console.features import ConsoleFeatures
from plugins.astrbot_plugin_roleplay_gateway.memory_store import MemoryStore
from plugins.astrbot_plugin_roleplay_gateway.model_profiles import ModelProfiles, profile_models, selected, reply_limits
from plugins.astrbot_plugin_roleplay_gateway.persona import load_persona
from scripts.console_export_snapshot import CONFIG, NATIVE_STORE, PLUGIN


class OfflineAdmin(ConsoleAdmin):
    async def execute(self, payload):
        if payload.get('op') == 'vision_models':
            model = payload.get('model') or self.plugin.config.get('vision', {}).get('model', '')
            return {'models': [model] if model else [], 'catalogUnavailable': True, 'capabilityVerified': False}
        return await super().execute(payload)

    async def apply(self, config, native):
        # Keep the same timing constraints as online apply, without probing a model.
        limits = reply_limits(config)
        native.reply_pacing.validate_deadlines(first=limits.first_receipt_seconds,
            generation=limits.generation_seconds, total=limits.total_seconds,
            send_timeout=native.send_timeout_seconds)
        previous = self.plugin.config
        names_path = self.data / 'roleplay/personas/console-names.json'
        names = json.loads(names_path.read_text('utf-8')) if names_path.exists() else {}
        names.setdefault(previous['persona_id'], previous['persona_name'])
        names[config['persona_id']] = config['persona_name']
        atomic_json(self.data / CONFIG, config)
        atomic_json(names_path, names)
        self.plugin.config = config
        if self.plugin.native_service is not None:
            self.plugin.native_service.settings = native
        return {**self.status(), 'changed': True}

    async def models(self, payload=None):
        return {'models': [profile_models(self.plugin.config)[(payload or {}).get('profile', selected(self.plugin.config))]],
                'catalogUnavailable': True}


async def execute_offline(data, payload):
    from plugins.astrbot_plugin_roleplay_gateway.native_settings import settings_from_config as native_settings
    data = Path(data)
    config = json.loads((data / CONFIG).read_text('utf-8-sig'))
    plugin = SimpleNamespace(config=config, native_service=None,
                             native_server=None, _console_busy=False)
    admin = OfflineAdmin(plugin, data)
    router = ModelProfiles(plugin, data)
    plugin._profiles = lambda: router
    store = None
    try:
        persona = load_persona(data / 'roleplay/personas' / config['persona_filename'],
                              persona_id=config['persona_id'], name=config['persona_name'])
        # Native targets remain editable even before the first conversation.
        service = plugin.native_service = SimpleNamespace(settings=native_settings(config),
            persona=persona, _closing=False, blocked=False)
        path = data / PLUGIN / NATIVE_STORE
        if path.exists():
            from plugins.astrbot_plugin_roleplay_gateway.member_memory import MemberMemoryStore

            store = MemoryStore(path)
            await store.open()
            service.memory = store
            service.member_memory = MemberMemoryStore(store)
            await service.member_memory.open()

            async def clear_memory(_ns, mutation):
                return await mutation()

            service.clear_memory = clear_memory
        admin.features = ConsoleFeatures(admin, recover_runs=False)
        if payload.get('op') in ('model_test', 'vision_test') or (payload.get('op') == 'features' and payload.get('action') == 'preview'):
            raise ValueError('offline_requires_runtime')
        return await admin.execute(payload) if payload.get('op') != 'status' else admin.status()
    finally:
        member_memory = getattr(plugin.native_service, 'member_memory', None)
        if member_memory is not None:
            await member_memory.close()
        if store is not None:
            await store.close()
