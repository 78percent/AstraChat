"""Desktop WeChat roleplay gateway for AstrBot v4.29.1."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import tempfile
import time
import uuid

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import filter
from astrbot.api.star import Context, Star, StarTools, register

from .gate import (
    GateService,
    GateSettings,
    ReceiptStore,
    ConfigurationError,
    STREAM_PROVIDER_ID,
)


PLUGIN_NAME = "astrbot_plugin_roleplay_gateway"


@register(PLUGIN_NAME, "Local", "个人微信角色回复、隔离记忆及资料查询", "0.8.0")
class RoleplayGateway(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        from .online_lookup import LookupSettings
        self.lookup_settings = LookupSettings.from_mapping(config.get("online_lookup", {}))
        self.native_settings: GateSettings | None = None
        self.native_service: GateService | None = None
        self.native_server = None
        self._native_token = None
        self._shared_parallel = getattr(context, "_roleplay_shared_parallel", None)
        if self._shared_parallel is None:
            self._shared_parallel = asyncio.Semaphore(3)
            try:
                setattr(context, "_roleplay_shared_parallel", self._shared_parallel)
            except AttributeError:
                # Minimal fixed-receipt test contexts can be immutable.
                pass
        self._startup_lock = asyncio.Lock()
        self._terminated = False
        self._status_instance_id = uuid.uuid4().hex
        self._status_started_at = time.time()
        self.console_admin = None
        self._console_busy = False

    def _console_pending(self) -> bool:
        """A durable edit barrier; no runtime database is opened by the host editor."""
        return (StarTools.get_data_dir(PLUGIN_NAME) / 'console-offline-pending.json').exists()

    def _write_runtime_status(self, phase: str) -> None:
        """Publish service readiness independently of the configured log level.

        This is a startup/termination snapshot, not a platform-login heartbeat.
        No identity, message, persona, key, or exception text is included.
        """
        def state(service, enabled, *, socket_ready=True):
            ready = (service is not None and not self._terminated and socket_ready
                     and not getattr(service, "blocked", False)
                     and not getattr(service, "_closing", False))
            try:
                # Temporary management pauses block messages, not startup of
                # an otherwise configured/ready transport. This snapshot is
                # not refreshed when the host removes its pending marker.
                active = enabled(include_console_pause=False) is True and not self._terminated
            except Exception:
                active = False
            lookup = getattr(service, "lookup", None)
            return {"ready": ready, "enabled": active,
                    "lookup_enabled": bool(ready and lookup is not None
                                           and getattr(lookup, "reusable", False))}

        record = {
            "schema_version": 1, "instance_id": self._status_instance_id,
            "pid": os.getpid(), "started_at_unix": self._status_started_at,
            "updated_at_unix": time.time(), "phase": phase,
            "terminated": self._terminated,
            "lookup_enabled": self.lookup_settings.enabled,
            "services": {
                "native": state(self.native_service, self._native_enabled,
                                socket_ready=self.native_server is not None),
            },
        }
        temporary = None
        try:
            directory = StarTools.get_data_dir(PLUGIN_NAME)
            directory.mkdir(parents=True, exist_ok=True)
            destination = directory / "runtime-status.json"
            # A late close from an older plugin must not erase a newer reload.
            if destination.exists():
                try:
                    previous = json.loads(destination.read_text(encoding="utf-8"))
                    if (previous.get("instance_id") != self._status_instance_id
                            and previous.get("started_at_unix", 0) > self._status_started_at):
                        return
                except (ValueError, TypeError, AttributeError):
                    pass
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                             prefix=".runtime-status-", suffix=".tmp", delete=False) as stream:
                temporary = stream.name
                json.dump(record, stream, ensure_ascii=True, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
            temporary = None
        except OSError:
            self._emit({"component": "roleplay_gateway", "code": "runtime_status_write_failed"})
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    @staticmethod
    def _emit(record: dict) -> None:
        # Records contain identifiers/status only, never message text or exceptions.
        failed = (record.get("code") in {"provider_attempt_failed", "lookup_synthesis_failed"}
                  or record.get("code") == "lookup_delivery" and record.get("mode") in {"synthesis_failed", "insufficient", "empty"}
                  or record.get("code") == "lookup_result" and record.get("status") in {"error", "empty", "denied"}
                  or record.get("code") == "stream_result" and record.get("status") in {"FAILED", "UNKNOWN"})
        log = logger.warning if failed else logger.info
        log(f"roleplay_gateway {json.dumps(record, ensure_ascii=True)}")

    def _make_lookup(self):
        from .online_tools import create_lookup_service
        return create_lookup_service(
            self._profiles().data, self.config.get("online_lookup", {}),
            search_model=lambda: self.config.get("console_search_model", ""),
            config=lambda: self.config)

    def _lookup_unchanged(self) -> bool:
        try:
            return self.lookup_settings == type(self.lookup_settings).from_mapping(
                self.config.get("online_lookup", {}))
        except (TypeError, ValueError):
            return False

    async def _stream_provider(self, *, allow_missing: bool = False):
        """Resolve the one configured provider without starting a model request."""
        from .model_profiles import selected, profile_models
        router = self._profiles()
        profile = selected(self.config)
        if profile == 'deepseek':
            getter = getattr(self.context, "get_provider_by_id", None)
            if not callable(getter):
                raise ConfigurationError("provider_lookup_unavailable")
            provider = getter(STREAM_PROVIDER_ID)
            if inspect.isawaitable(provider):
                provider = await provider
            if provider is None:
                if allow_missing:
                    return None
                raise ConfigurationError("neutral_stream_provider_missing")
            router._deepseek_provider = provider
        try:
            provider = router.resolve()
            self._check_stream_provider(provider, profile_models(self.config)[profile], profile)
            return provider
        except Exception:
            if allow_missing:
                return None
            raise

    def _profiles(self):
        from .model_profiles import ModelProfiles
        router = getattr(self, '_model_profiles', None)
        if router is None:
            directory = StarTools.get_data_dir(PLUGIN_NAME)
            router = self._model_profiles = ModelProfiles(self, directory.parents[1].resolve())
        return router

    @staticmethod
    def _check_stream_provider(provider, expected_model='deepseek-flash', profile='deepseek') -> None:
        from .model_profiles import check_provider
        try:
            check_provider(provider, profile, expected_model)
        except ValueError:
            raise ConfigurationError('neutral_stream_provider_boundary_changed') from None

    async def initialize(self) -> None:
        async with self._startup_lock:
            self._write_runtime_status("initializing")
            try:
                await self._initialize_native_service(allow_missing=True)
            finally:
                self._write_runtime_status("initialized")
        await self._initialize_console()

    async def _initialize_console(self):
        if self.console_admin is not None or self._terminated:
            return
        from .native_settings import bridge_token
        try:
            bridge_token(self.config)
        except (TypeError, ValueError):
            return
        from .console.admin import ConsoleAdmin
        directory = StarTools.get_data_dir(PLUGIN_NAME)
        admin = ConsoleAdmin(self, directory.parents[1].resolve())
        try:
            await admin.start()
            self.console_admin = admin
        except Exception as error:
            reason = str(error) if isinstance(error, (ValueError, RuntimeError)) and re.fullmatch(r"[a-z_]{1,100}", str(error)) else ""
            self._emit({'component': 'roleplay_gateway', 'code': 'console_unavailable',
                        'error_type': type(error).__name__, **({'reason': reason} if reason else {})})
            suffix = f": {reason}" if reason else ""
            logger.warning(f"console unavailable ({type(error).__name__}){suffix}")

    @filter.on_astrbot_loaded()
    async def on_astrbot_loaded(self) -> None:
        # Cold boot loads plugins before providers; hot reload can start directly.
        async with self._startup_lock:
            self._write_runtime_status("loading")
            try:
                await self._initialize_native_service(allow_missing=False)
            finally:
                self._write_runtime_status("loaded")

    def _native_enabled(self, *, include_console_pause=True) -> bool:
        if include_console_pause and (self._console_busy or self._console_pending()):
            return False
        from .native_settings import settings_from_config, bridge_token
        try:
            current = settings_from_config(self.config)
            return (self._lookup_unchanged() and not self._terminated and current.enabled and current == self.native_settings
                    and self.config.get("native_voice_enabled", False) == getattr(self, "_native_voice_enabled", False)
                    and self.config.get("native_group_voice_ai_wake", False) == getattr(self, "_native_group_voice_ai_wake", False)
                    and bridge_token(self.config) == self._native_token)
        except (TypeError, ValueError):
            return False

    @staticmethod
    async def _ensure_permitted_namespaces(memory, settings):
        from .memory_store import Namespace
        for kind, peers in (("group", settings.allowed_group_ids),
                            ("private", settings.allowed_private_ids)):
            for peer in peers:
                await memory.snapshot(Namespace(settings.platform_id, kind, peer,
                                                settings.persona_id), limit=0)

    async def _apply_native_permissions(self, settings, removed, revision):
        updates = {'native_allowed_group_ids': sorted(settings.allowed_group_ids),
                   'native_allowed_private_ids': sorted(settings.allowed_private_ids),
                   'native_permission_revision': revision}
        self.native_settings = settings
        self.config.update(updates)
        service = self.native_service
        if service is not None:
            service.settings = settings
            await self._ensure_permitted_namespaces(service.memory, settings)
        admin = self.console_admin
        features = getattr(admin, 'features', None) if admin is not None else None
        if features is not None:
            await features.revoke_conversations(removed)
        if service is not None:
            await service.revoke_conversations(removed)
        def persist():
            from .native_settings import settings_from_config
            from .storage import atomic_json
            self.config.update(updates)
            current = settings_from_config(self.config)
            self.native_settings = current
            if self.native_service is not None:
                self.native_service.settings = current
            if self.native_server is not None:
                self.native_server.settings = current
            data = StarTools.get_data_dir(PLUGIN_NAME).parents[1].resolve()
            path = data / 'config/astrbot_plugin_roleplay_gateway_config.json'
            disk = json.loads(path.read_text(encoding='utf-8-sig'))
            disk.update(updates)
            atomic_json(path, disk)
        if admin is not None:
            async with admin.lock:
                persist()
        else:
            persist()

    async def _disable_native(self):
        """Release only the native service after its owning host has stopped."""
        self.config['native_enabled'] = False
        admin = self.console_admin
        features = getattr(admin, 'features', None) if admin is not None else None
        if features is not None and self.native_service is not None:
            current = self.native_service.settings
            removed = {f'{current.platform_id}:{kind}:{peer}' for kind, peers in
                       (('group', current.allowed_group_ids), ('private', current.allowed_private_ids)) for peer in peers}
            await features.revoke_conversations(removed)
        if self.native_server is not None:
            await self.native_server.close()
            self.native_server = None
        if self.native_service is not None:
            await self.native_service.close()
            self.native_service = None
        self._write_runtime_status('native_disabled')
        return {'nativeDisabled': True, 'nativeQuiesced': True}

    async def _initialize_native_service(self, *, allow_missing: bool) -> None:
        if self._terminated or self.native_service is not None:
            return
        from .native_settings import settings_from_config, bridge_token
        service = server = None
        try:
            settings = settings_from_config(self.config)
            self.native_settings = settings
            self._native_voice_enabled = self.config.get("native_voice_enabled", False)
            if type(self._native_voice_enabled) is not bool:
                raise ValueError("invalid_native_voice_enabled")
            self._native_group_voice_ai_wake = self.config.get("native_group_voice_ai_wake", False)
            if (type(self._native_group_voice_ai_wake) is not bool
                    or (self._native_group_voice_ai_wake and not self._native_voice_enabled)):
                raise ValueError("invalid_native_group_voice_ai_wake")
            if not settings.enabled:
                return
            provider = await self._stream_provider(allow_missing=allow_missing)
            if provider is None:
                self._emit({"component": "roleplay_gateway", "code": "native_waiting_for_providers"})
                return
            from .native_bridge import NativeBridgeServer
            self._native_token = bridge_token(self.config)
            directory = StarTools.get_data_dir(PLUGIN_NAME)
            service = await self._create_service(
                settings, directory / "native", directory.parents[1].resolve(), provider,
                self._native_enabled, "_roleplay_native_safety_guard",
            )
            server_options = ({"research_enabled": True} if getattr(service, "lookup", None) is not None else {})
            server_options['image_enabled'] = self.config.get('vision', {}).get('enabled', False)
            if self._native_voice_enabled:
                server_options["voice_enabled"] = True
            server = NativeBridgeServer(settings, self._native_token,
                                        accept=service.accept, emit=self._emit,
                                        permissions_changed=self._apply_native_permissions,
                                        account_id=self.config.get('native_account_id', ''),
                                        session_id=self.config.get('native_session_id', ''), **server_options)
            await server.start(host="0.0.0.0", port=6198)
            self.native_service, self.native_server = service, server
            self._emit({"component": "roleplay_gateway", "code": "native_initialized",
                        "probability": settings.reply_pacing.probability})
        except BaseException as error:
            cleanup_failed = False
            try:
                if server is not None:
                    await server.close()
            except Exception:
                cleanup_failed = True
            finally:
                try:
                    if service is not None:
                        await service.close()
                except Exception:
                    cleanup_failed = True
            reason = str(error) if isinstance(error, (ConfigurationError, ValueError)) and re.fullmatch(r"[a-z_]{1,100}", str(error)) else ""
            self._emit({"component": "roleplay_gateway", "code": "native_initialization_failed",
                        "error_type": type(error).__name__, "cleanup_failed": cleanup_failed,
                        **({"reason": reason} if reason else {})})
            suffix = f": {reason}" if reason else ""
            logger.warning(f"native initialization failed ({type(error).__name__}){suffix}")
            if isinstance(error, asyncio.CancelledError):
                raise

    async def _create_service(self, settings, directory, data_root, provider, enabled, guard_attr):
        existing_guard = getattr(self.context, guard_attr, None)
        if existing_guard is not None:
            existing_guard.ensure_available()
        store = ReceiptStore(directory / "receipts.sqlite3")
        segment_store = None
        memory = None
        members = learning = None
        lookup = None
        try:
            from .neutral_stream import StreamSafetyGuard
            from .provider_gate import FailFastOpenAI
            from .segment_delivery import SegmentLedger
            FailFastOpenAI(provider)  # Version/SDK/config check only; no request.
            guard = getattr(self.context, guard_attr, None)
            if guard is None:
                guard = StreamSafetyGuard()
                setattr(self.context, guard_attr, guard)
            guard.ensure_available()
            segment_store = SegmentLedger(directory / "segments.sqlite3")
            from .model_profiles import selected, profile_models, reply_limits, memory_timeout
            check_provider = lambda value: self._check_stream_provider(
                value, profile_models(self.config)[selected(self.config)], selected(self.config))
            class OfficialNeutralAdapter(FailFastOpenAI):
                async def consume(self, parts, on_delta, *, timeout_seconds=25.0, json_output=False):
                    # A pooled adapter revalidates the route on every request.
                    check_provider(self.provider)
                    return await super().consume(parts, on_delta, timeout_seconds=timeout_seconds,
                                                 json_output=json_output)
            def factory():
                current_provider = self._profiles().resolve()
                check_provider(current_provider)
                return OfficialNeutralAdapter(current_provider)
            from .memory_store import MemoryStore
            from .persona import load_persona
            from .roleplay_stream import RoleplayStreamService
            persona_root = data_root / "roleplay" / "personas"
            persona_path = persona_root / settings.persona_filename
            if (not persona_path.resolve().is_relative_to(persona_root.resolve())
                    or not persona_path.resolve().is_relative_to(data_root)):
                raise ConfigurationError("persona_path_outside_runtime")
            persona = load_persona(persona_path, persona_id=settings.persona_id,
                                   name=settings.persona_name)
            if persona.revision != settings.persona_sha256:
                raise ConfigurationError("persona_revision_changed_reimport_required")
            memory = MemoryStore(directory / "memory.sqlite3")
            await memory.open()
            await self._ensure_permitted_namespaces(memory, settings)
            from .member_memory import MemberMemoryStore
            from .memory_learning import MemoryLearning
            from .message_aggregation import AggregationSettings
            from .vision import VisionAdapter, VisionSettings
            members = MemberMemoryStore(memory)
            await members.open()
            learning = MemoryLearning(members, factory, timeout=memory_timeout(self.config))
            lookup = self._make_lookup()
            lookup_options = {"lookup": lookup} if lookup is not None else {}
            if self.config.get("native_voice_enabled", False):
                lookup_options["voice_enabled"] = True
                lookup_options["group_voice_ai_wake"] = self.config.get("native_group_voice_ai_wake", False)
            lookup_options['limits'] = reply_limits(self.config)
            service = RoleplayStreamService(
                settings, store, segment_store, factory, persona=persona, memory=memory,
                aggregation=AggregationSettings.from_mapping(self.config.get('message_aggregation', {})),
                member_memory=members, memory_learning=learning,
                vision=VisionAdapter(self._profiles().vision_provider,
                                     VisionSettings(**self.config.get('vision', {}))),
                emit=self._emit, enabled=enabled, guard=guard,
                shared_parallel=self._shared_parallel,
                **lookup_options,
            )
            from dataclasses import replace
            from .context_budget import ContextBudget
            service.context_budget = replace(ContextBudget(), recent_turns=self.config.get('console_context_limit', 12))
            service.worldbook_source = lambda namespace: (self.console_admin.features.worlds(namespace.persona_id,
                {'channel': 'native', 'kind': namespace.kind, 'peerId': namespace.peer_id})
                if self.console_admin is not None and self.console_admin.features is not None else [])
            await segment_store.open()
            await store.open()
            return service
        except BaseException:
            try:
                if learning is not None:
                    await learning.close()
                if members is not None:
                    await members.close()
                if lookup is not None:
                    await lookup.close()
            finally:
                await store.close()
                if segment_store is not None:
                    await segment_store.close()
                if memory is not None:
                    await memory.close()
            raise

    async def terminate(self) -> None:
        if self.console_admin is not None:
            await self.console_admin.close()
            self.console_admin = None
        async with self._startup_lock:
            self._terminated = True
            self._write_runtime_status("terminating")
            try:
                await self._terminate_services()
            finally:
                if getattr(self, '_model_profiles', None) is not None:
                    await self._model_profiles.close()
                self._write_runtime_status("terminated")

    async def _terminate_services(self) -> None:
        # Stop new bridge work before closing the service; settle both on error.
        try:
            if self.native_server is not None:
                await self.native_server.close()
                self.native_server = None
        finally:
            if self.native_service is not None:
                await self.native_service.close()
                self.native_service = None
