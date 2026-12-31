"""Authenticated local management, executed in the live plugin's event loop.

Bound to container loopback only. Browser requests go through the loopback host
console; the bridge credential is read inside the container and never returned.
"""
from __future__ import annotations
import asyncio
import copy
import hashlib
import hmac
import json
import logging
import math
from pathlib import Path
import re
import uuid

logger = logging.getLogger(__name__)

from ..memory_store import Namespace, MemorySnapshot
from ..persona import load_persona
from ..context_budget import build_prompt, ContextBudget
from ..provider_gate import SpeakerInput
from ..roleplay_stream import ROLEPLAY_BOUNDARY
from ..native_settings import settings_from_config as native_settings
from ..model_profiles import selected, profile_models, model_id, profile_name, public_profiles
from ..conversation_settings import feature_settings
from ..storage import atomic_json, prune_backups
from .runtime import apply_runtime
from .personas import list_personas
from .search_settings import apply_endpoint, save_search_key
from .context import context_change, member_change


def config_version(config, *, legacy=False):
    # A hash of non-secret, user-editable fields only.
    keys = ('persona_id', 'persona_name', 'persona_filename', 'persona_sha256',
            'console_model', 'reply_pacing', 'native_reply_probability', 'console_context_limit')
    values = {k: config.get(k) for k in keys}
    values.update(console_model=config.get('console_model') or '', console_context_limit=config.get('console_context_limit', 12))
    values.update(console_search_model=config.get('console_search_model', ''), console_image_model=config.get('console_image_model', ''))
    # Preserve existing optimistic revisions until a custom route is configured.
    for name, default in (('console_search_protocol', 'kouri'), ('console_search_url', ''), ('console_search_params', '{}')):
        if not legacy and config.get(name, default) != default:
            values[name] = config[name]
    values.update(console_profile=selected(config), console_profiles=profile_models(config))
    values.update(feature_settings(config))
    if not legacy and config.get('online_lookup', {}).get('enabled') is True:
        values['lookup_enabled'] = True
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


class ConsoleAdmin:
    def __init__(self, plugin, data_root):
        self.plugin, self.data = plugin, Path(data_root)
        self.runner = None
        self.lock = asyncio.Lock()
        self.features = None

    def services(self):
        return [('native', self.plugin.native_service)]

    def status(self):
        return {'available': True, 'offlineEditingSupported': 1, 'settingsSaveSupported': 1,
                'configVersion': config_version(self.plugin.config),
                'model': profile_models(self.plugin.config)[selected(self.plugin.config)],
                'modelProfiles': public_profiles(self.plugin.config, self.data),
                'personaRevision': self.plugin.config.get('persona_sha256'),
                'services': {key: {'ready': s is not None and not s._closing and not getattr(s, 'blocked', False),
                                  'personaRevision': s.persona.revision if s is not None and hasattr(s, 'persona') else None,
                                  'recentTurns': getattr(s, 'context_budget', ContextBudget()).recent_turns}
                             for key, s in self.services()}}

    async def start(self):
        from aiohttp import web
        from .features import ConsoleFeatures
        self.features = ConsoleFeatures(self)
        app = web.Application(client_max_size=1024 * 1024)
        app.router.add_get('/status', self.handle)
        app.router.add_post('/manage', self.handle)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, '127.0.0.1', 6199).start()
            self.features.start()
        except BaseException:
            await self.runner.cleanup()
            self.runner = None
            raise

    async def close(self):
        if self.features is not None:
            await self.features.close()
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    async def handle(self, request):
        from aiohttp import web
        token = self.plugin.config.get('native_bridge_token', '')
        if (not re.fullmatch('[a-f0-9]{64}', token) or request.headers.get('Origin') is not None
                or not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token)):
            return web.json_response({'ok': False, 'error': 'unauthorized'}, status=403)
        try:
            if request.method == 'GET':
                # A reconciliation read must observe a completed mutation, not its
                # temporary in-memory state before commit or rollback.
                async with self.lock:
                    result = self.status()
            else:
                payload = await request.json()
                if not isinstance(payload, dict):
                    raise ValueError('invalid_request')
                async with self.lock:
                    result = await self.execute(payload)
            return web.json_response({'ok': True, 'data': result}, headers={'Cache-Control': 'no-store'})
        except (ValueError, FileNotFoundError) as exc:
            code = str(exc)
            if not re.fullmatch('[a-z_]{1,100}', code):
                code = 'invalid_request'
            return web.json_response({'ok': False, 'error': code}, status=409 if code == 'revision_conflict' else 400)
        except Exception as exc:
            logger.warning("console_admin request failed: %s", type(exc).__name__)
            return web.json_response({'ok': False, 'error': 'management_failed'}, status=503)

    async def execute(self, payload):
        op = payload.get('op')
        if op == 'search_key':
            return save_search_key(self.data, self.plugin.config, payload)
        if op == 'native_disable':
            result = await self.plugin._disable_native()
            path = self.data / 'config/astrbot_plugin_roleplay_gateway_config.json'
            config = json.loads(path.read_text('utf-8-sig'))
            config['native_enabled'] = False
            atomic_json(path, config)
            return result
        if op == 'features':
            if self.features is None:
                raise ValueError('feature_service_unavailable')
            return await self.features.manage(payload)
        if op == 'models':
            return await self.models(payload)
        if op == 'vision_models':
            model = payload.get('model') or self.plugin.config.get('vision', {}).get('model') or 'kourichat-vision'
            result = await self.plugin._profiles().catalog('kouri', model_id('kouri', model))
            return {**result, 'capabilityVerified': False}
        if op == 'vision_test':
            from io import BytesIO
            from PIL import Image
            from ..vision import VisionAdapter, VisionSettings, ImageAttachment, ImageSource
            model = model_id('kouri', payload.get('model'))
            data = BytesIO()
            Image.new('RGB', (24, 24), (255, 0, 0)).save(data, format='PNG')
            adapter = VisionAdapter(self.plugin._profiles().vision_provider, VisionSettings(True, model), timeout_seconds=40)
            result = await adapter.describe([ImageAttachment(ImageSource('probe', 'probe', 'probe', 'probe'), data.getvalue())],
                                            '请简短说出图片的主要颜色。')
            if not result.text or result.failures:
                reason = result.failures[0].reason if result.failures else 'vision_test_failed'
                if not isinstance(reason, str) or not re.fullmatch('[a-z_]{1,100}', reason):
                    reason = 'vision_test_failed'
                raise ValueError(reason)
            return {'ok': True, 'model': model, 'description': result.text}
        if op in ('model_key', 'model_test'):
            router = self.plugin._profiles()
            if op == 'model_key':
                return await router.save_key(payload)
            profile = profile_name(payload.get('profile'))
            return await router.probe(profile, model_id(profile, payload.get('model')))
        if op == 'personas':
            return self.personas()
        if op == 'persona_read':
            candidate = next((p for p in self.personas()['personas'] if p['filename'] == payload.get('filename')), None)
            if candidate is None:
                raise ValueError('invalid_persona')
            persona = load_persona(self.data / 'roleplay/personas' / candidate['filename'], persona_id=candidate['id'], name=candidate['name'])
            return {**candidate, 'prompt': persona.prompt}
        if op == 'context':
            return await self.context_change(payload)
        if op not in ('settings', 'persona_save', 'persona_select', 'persona_delete'):
            raise ValueError('invalid_action')
        config = copy.deepcopy(dict(self.plugin.config))
        if payload.get('configVersion') != config_version(config):
            # Older pending edits carry the revision from before endpoint fields existed.
            if ('searchEndpoint' in payload or 'onlineLookupEnabled' in payload
                    or payload.get('configVersion') != config_version(config, legacy=True)):
                raise ValueError('revision_conflict')
        if op == 'persona_delete':
            candidate = next((p for p in self.personas()['personas'] if p['filename'] == payload.get('filename')), None)
            if candidate is None:
                raise ValueError('invalid_persona')
            if candidate['active']:
                raise ValueError('active_persona_delete')
            root = self.data / 'roleplay/personas'
            archive = root / 'deleted'
            archive.mkdir(exist_ok=True)
            for path in root.glob(candidate['id'] + '-*'):
                if path.is_file() and re.fullmatch(re.escape(candidate['id']) + r'-[a-f0-9]{64}\.(txt|md|json|png)', path.name):
                    path.replace(archive / (uuid.uuid4().hex + '-' + path.name))
            return self.personas()
        if op == 'settings':
            if 'onlineLookupEnabled' in payload:
                enabled = payload['onlineLookupEnabled']
                if type(enabled) is not bool:
                    raise ValueError('invalid_lookup_enabled')
                config['online_lookup'] = {**config.get('online_lookup', {}), 'enabled': enabled}
            if 'searchEndpoint' in payload:
                apply_endpoint(config, payload['searchEndpoint'])
            if 'aggregation' in payload:
                config['message_aggregation'] = payload['aggregation']
            if 'vision' in payload:
                config['vision'] = payload['vision']
            feature_settings(config)
            profile = profile_name(payload.get('profile', selected(config)))
            model = model_id(profile, payload.get('model'))
            models = profile_models(config)
            models[profile] = model
            config['console_profile'] = profile
            config['console_profiles'] = {p: {'model': m} for p, m in models.items()}
            config['console_model'] = model
            for field in ('searchModel', 'imageModel'):
                value = payload.get(field, config.get('console_' + ('search_model' if field == 'searchModel' else 'image_model'), ''))
                if not isinstance(value, str) or len(value) > 160 or any(ord(c) < 32 for c in value):
                    raise ValueError('invalid_settings')
                config['console_' + ('search_model' if field == 'searchModel' else 'image_model')] = value.strip()
            pacing = payload.get('pacing')
            allowed = {'probability', 'first_delay_min', 'first_delay_max', 'interval_min', 'interval_max',
                       'max_bubbles', 'max_characters', 'cooldown_seconds', 'window_seconds', 'max_rounds'}
            if not isinstance(pacing, dict) or set(pacing) - allowed:
                raise ValueError('invalid_reply_pacing')
            # Older offline saves may still carry the obsolete global probability.
            pacing = {key: value for key, value in pacing.items() if key != 'probability'}
            config['reply_pacing'] = {**config.get('reply_pacing', {}), **pacing}
            p = config['reply_pacing']
            max_bubbles = p.get('max_bubbles')
            max_characters = p.get('max_characters')
            if (isinstance(max_bubbles, bool) or not isinstance(max_bubbles, int)
                    or isinstance(max_characters, bool) or not isinstance(max_characters, int)):
                raise ValueError('invalid_reply_pacing')
            if max_bubbles > 4 or max_characters > 125:
                raise ValueError('native_reply_limit')
            for prefix in ('first_delay', 'interval'):
                lo, hi = p.get(prefix + '_min'), p.get(prefix + '_max')
                if (isinstance(lo, bool) or isinstance(hi, bool)
                        or not isinstance(lo, (int, float)) or not isinstance(hi, (int, float))
                        or not math.isfinite(lo) or not math.isfinite(hi)):
                    raise ValueError('invalid_reply_pacing')
                p[prefix + '_mean'], p[prefix + '_std'] = (lo + hi) / 2, (hi - lo) / 4
            probability, limit = payload.get('nativeReplyProbability'), payload.get('contextLimit')
            if type(probability) not in (int, float) or not 0 <= probability <= 1 or type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError('invalid_settings')
            config['native_reply_probability'], config['console_context_limit'] = probability, limit
        else:
            if op == 'persona_save':
                identity = payload.get('id') or 'role_' + uuid.uuid4().hex[:12]
                name, prompt = payload.get('name'), payload.get('prompt')
                if (not isinstance(identity, str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,63}', identity)
                        or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000):
                    raise ValueError('invalid_persona')
                encoded = prompt.encode('utf-8')
                revision = hashlib.sha256(encoded).hexdigest()
                filename = identity + '-' + revision + '.txt'
                path = self.data / 'roleplay/personas' / filename
                if not path.exists():
                    path.write_bytes(encoded)
                elif path.read_bytes() != encoded:
                    raise ValueError('persona_revision_mismatch')
            else:
                candidate = next((p for p in self.personas()['personas'] if p['filename'] == payload.get('filename')), None)
                if candidate is None:
                    raise ValueError('invalid_persona')
                identity, name, filename = candidate['id'], candidate['name'], candidate['filename']
                path = self.data / 'roleplay/personas' / filename
            persona = load_persona(path, persona_id=identity, name=name)
            build_prompt(persona, MemorySnapshot(Namespace('console', 'private', 'check', identity), 0, 0, '', (), 0),
                         (SpeakerInput('check', '预检', '1', '你好'),), runtime_boundary=ROLEPLAY_BOUNDARY)
            config.update(persona_id=identity, persona_name=persona.name, persona_filename=filename, persona_sha256=persona.revision)
        native = native_settings(config)
        current = self.plugin.config
        if config_version(config) == config_version(current):
            return {**self.status(), 'changed': False}
        return await self.apply(config, native)

    async def models(self, payload=None):
        payload = payload or {}
        profile = profile_name(payload.get('profile', selected(self.plugin.config)))
        model = payload.get('model') or profile_models(self.plugin.config)[profile]
        return await self.plugin._profiles().catalog(profile, model_id(profile, model))

    def personas(self):
        return list_personas(self.data, self.plugin.config)

    async def apply(self, config, native):
        plugin = self.plugin
        previous = copy.deepcopy(dict(plugin.config))
        provider = await plugin._stream_provider(allow_missing=True)
        old_model = provider.get_model() if provider is not None else None
        router = plugin._profiles() if hasattr(plugin, '_profiles') else None
        if router is None and provider is None:
            raise RuntimeError('model_provider_unavailable')
        next_profile = selected(config)
        next_model = profile_models(config)[next_profile]
        # Saving a route is local configuration. Network generation belongs only
        # to the explicit model_test action; resolve() still validates the route.
        persona = load_persona(self.data / 'roleplay/personas' / config['persona_filename'],
                               persona_id=config['persona_id'], name=config['persona_name'])
        path = self.data / 'config/astrbot_plugin_roleplay_gateway_config.json'
        # Externally saved configuration must not be overwritten by this editor.
        disk_bytes = path.read_bytes()
        disk = json.loads(disk_bytes.decode('utf-8-sig'))
        if config_version(disk) != config_version(previous) or any(previous.get(k) != v for k, v in disk.items()):
            raise ValueError('revision_conflict')
        plugin._console_busy = True
        written = False
        try:
            await asyncio.wait_for(asyncio.gather(*(s.wait_idle() for _, s in self.services() if s is not None)), 35)
            if path.read_bytes() != disk_bytes:
                raise ValueError('revision_conflict')
            backup = self.data / 'plugin_data/astrbot_plugin_roleplay_gateway/console-config-backups' / (uuid.uuid4().hex + '.json')
            atomic_json(backup, disk)
            prune_backups(backup.parent)
            atomic_json(path, config)
            written = True
            plugin.config.clear()
            plugin.config.update(config)
            if router is not None:
                router.resolve(config)
            elif provider is not None:
                provider.set_model(next_model)
            replaced_lookup = apply_runtime(plugin, config, native, persona,
                                            reset_adapters=router is not None)
            names_path = self.data / 'roleplay/personas/console-names.json'
            try:
                names = json.loads(names_path.read_text(encoding='utf-8'))
            except (ValueError, OSError):
                names = {}
            names.setdefault(previous['persona_id'], previous['persona_name'])
            names[persona.persona_id] = persona.name
            atomic_json(names_path, names)
            if replaced_lookup is not None and hasattr(replaced_lookup, 'close'):
                try:
                    await replaced_lookup.close()
                except Exception:
                    pass
            return {**self.status(), 'changed': True}
        except BaseException:
            if not written:
                raise
            # Restore disk and all in-process settings as a unit on failure.
            atomic_json(path, previous)
            plugin.config.clear()
            plugin.config.update(previous)
            if provider is not None and old_model is not None:
                try:
                    provider.set_model(old_model)
                except Exception:
                    pass
            if router is not None:
                try:
                    router.resolve(previous)
                except Exception:
                    pass
            old_persona = load_persona(self.data / 'roleplay/personas' / previous['persona_filename'],
                                      persona_id=previous['persona_id'], name=previous['persona_name'])
            rollback_lookup = apply_runtime(plugin, previous, native_settings(previous), old_persona,
                                            reset_adapters=router is not None)
            if rollback_lookup is not None and hasattr(rollback_lookup, 'close'):
                try:
                    await rollback_lookup.close()
                except Exception:
                    pass
            raise
        finally:
            plugin._console_busy = False
            plugin._write_runtime_status('console_applied')

    async def context_change(self, payload):
        return await context_change(self, payload)

    async def member_change(self, service, namespace, payload):
        return await member_change(service, namespace, payload)
