"""Loopback account API; viewing an account never selects the runtime owner."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import re
import threading
import time
import uuid
from urllib.parse import parse_qs

from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from scripts.console_data_bridge import BridgeError
from scripts.paths import ROOT
from scripts.wechat.accounts.configuration import (
    PLATFORM, initialize_account, public_configuration, save_model_settings,
)
from scripts.wechat.accounts.paths import resolve_account_paths
from scripts.wechat.accounts.registry import Registry
from scripts.wechat.accounts.runtime import NativeRuntimeManager, read_state
from scripts.wechat.accounts.offline import AccountOfflineConsole
from scripts.wechat.accounts.login_sessions import list_login_sessions

ACCOUNT_ROUTE = re.compile(r'/api/native/accounts/([a-f0-9]{32})/(conversations|configuration|proxy|control|offline)')


class NativeAccountsController:
    def __init__(self):
        self.registry = Registry()
        self._workspaces = {}
        self._workspace_lock = threading.RLock()
        self._mutation_lock = threading.RLock()
        self._discovery_stamps = {}
        self.runtime = NativeRuntimeManager(self.registry, self.workspace)
        self.wake = threading.Event()
        self.worker = None

    @contextmanager
    def _owned(self):
        with self.runtime._io_lock:
            acquired_here = self.runtime._lease is None
            self.runtime._acquire_lease()
            try:
                yield
            finally:
                if acquired_here:
                    self.runtime._release_idle_lease()

    def workspace(self, account_id):
        with self._owned(), self._workspace_lock:
            self._account(account_id)
            if account_id not in self._workspaces:
                self._workspaces[account_id] = AccountOfflineConsole(account_id, self.runtime)
            return self._workspaces[account_id]

    @staticmethod
    def _params(query):
        params = parse_qs(query, keep_blank_values=True)
        if any(len(values) != 1 for values in params.values()):
            raise BridgeError('invalid_request', 400)
        return {key: values[0] for key, values in params.items()}

    def _account(self, account_id, *, write=False):
        account = self.registry.get_account(account_id)
        pending = read_state(ROOT / 'runtime/wechat-native/legacy-import.pending.json')
        if pending.get('account_id') == account_id:
            raise BridgeError('legacy_import_incomplete', 409)
        if write:
            if account['archived_at'] is not None:
                raise BridgeError('account_archived', 409)
        return account

    def _discover(self, account_id):
        path = resolve_account_paths(account_id).discoveries
        if not path.is_file():
            return
        stamp = path.stat().st_mtime_ns
        if self._discovery_stamps.get(account_id) == stamp:
            return
        value = read_state(path)
        if value.get('account_id') != account_id:
            return
        for row in value.get('conversations', []):
            try:
                self.registry.observe(account_id, row.get('kind'), row.get('peer_id'),
                                      row.get('source_name'), row.get('seen_at'))
            except (ValueError, AttributeError):
                continue
        self._discovery_stamps[account_id] = stamp

    def _application(self, account_id):
        state = self.runtime.status()
        if state['account_id'] != account_id:
            return 'saved'
        if state['state'] == 'failed':
            return 'failed'
        permissions = read_state(resolve_account_paths(account_id).permissions)
        if (state['state'] == 'running' and state['connection_state'] == 'connected'
                and permissions.get('session_id') == state.get('session_id')
                and permissions.get('revision') == state.get('permission_revision')):
            return 'applied'
        return 'applying'

    def _permission_change_ready(self, account_id):
        state = self.runtime.status()
        if state['account_id'] == account_id:
            desired = read_state(resolve_account_paths(account_id).permissions)
            if (desired.get('session_id') != state.get('session_id')
                    or desired.get('revision') != state.get('permission_revision')):
                raise BridgeError('permissions_applying', 409)

    def _permissions(self, account_id, previous):
        allowed = self.registry.allowed(account_id)
        state = self.runtime.status()
        paths = resolve_account_paths(account_id)
        if state['account_id'] == account_id and allowed != previous:
            atomic_json(paths.permissions, {'account_id': account_id, 'session_id': state['session_id'],
                        'revision': uuid.uuid4().hex, **allowed})
        self.workspace(account_id).sync_allowed(allowed)
        return self._application(account_id)

    def _bootstrap_peers(self, account_id, value):
        from scripts.console_container_snapshot import session_id
        paths = resolve_account_paths(account_id)
        config = read_state(paths.astrbot / 'config/astrbot_plugin_roleplay_gateway_config.json')
        peers = self.registry.list_conversations(account_id)
        for session in value.get('sessions', []):
            if session.get('channel') != 'native':
                continue
            for peer in peers:
                if peer['kind'] != session.get('kind'):
                    continue
                namespace = {'platform_id': config.get('native_platform_id', PLATFORM),
                             'kind': peer['kind'], 'peer_id': peer['peer_id'],
                             'persona_id': session['personaId']}
                if session_id('native', namespace) == session['id']:
                    session['peerId'] = peer['peer_id']
                    session['peerLabel'] = peer['remark'] or peer['source_name'] or peer['peer_id']
                    break
        return value

    def _get(self, path, query):
        params = self._params(query)
        if path == '/api/native/login-sessions' and not params:
            return list_login_sessions(self.registry)
        if path == '/api/native/accounts' and not params:
            runtime = self.runtime.status()
            accounts = self.registry.list_accounts(include_archived=True)
            for account in accounts:
                active = runtime['account_id'] == account['id']
                cached = self.runtime._login_cache.get(account['id'])
                login = cached[1] if cached and time.monotonic() - cached[0] < 45 else {}
                account.update(login_state=runtime['login_state'] if active else login.get('login_state', 'unknown'),
                               runtime_state=runtime['state'] if active else 'stopped')
            return {'accounts': accounts, 'runtime': runtime}
        if path == '/api/native/legacy-preview' and not params:
            from scripts.wechat.accounts.migration import preview_legacy_import
            return preview_legacy_import(self.registry)
        route = ACCOUNT_ROUTE.fullmatch(path)
        if route is None:
            raise BridgeError('not_found', 404)
        account_id, action = route.groups()
        self._account(account_id)
        if action == 'conversations' and not set(params) - {'registered'}:
            registered = params.get('registered')
            if registered not in (None, 'true', 'false'):
                raise BridgeError('invalid_registered', 400)
            self._discover(account_id)
            return {'conversations': self.registry.list_conversations(account_id,
                    registered=None if registered is None else registered == 'true'),
                    'application': self._application(account_id)}
        workspace = self.workspace(account_id)
        if action == 'configuration' and not params:
            paths = resolve_account_paths(account_id)
            with workspace.lock:
                current = workspace.current()
                return public_configuration(replace(paths, astrbot=current / 'data') if current else paths)
        if action == 'proxy' and not set(params) - {'path', 'query'}:
            inner, inner_query = params.get('path'), params.get('query', '')
            if inner == '/api/offline' and not inner_query:
                return workspace.status()
            if inner == '/api/control/status' and not inner_query:
                return workspace.manage({'op': 'status'})
            if inner == '/api/launcher' and not inner_query:
                state = self.runtime.status()
                active = state['account_id'] == account_id
                ready = active and state['state'] == 'running'
                return {'stage': 'ready' if ready else state['state'] if active else 'stopped',
                        'connected': ready, 'active': active, 'canStart': not active,
                        'canReconnect': False, 'message': state['reason'] if active else ''}
            value = workspace.fetch(inner, inner_query)
            return self._bootstrap_peers(account_id, value) if inner == '/api/live/bootstrap' else value
        raise BridgeError('not_found', 404)

    def get(self, path, query=''):
        try:
            return self._get(path, query)
        except ValueError as exc:
            raise BridgeError(str(exc), 400) from None

    def _control(self, payload):
        op = payload.get('op')
        if op == 'register_account':
            account = self.registry.register_account(payload.get('selfId'), payload.get('name', ''))
            self._account(account['id'], write=True)
            paths = resolve_account_paths(account['id'])
            if not paths.config.exists():
                initialize_account(account, paths)
            self.workspace(account['id'])
            self.wake.set()
            return {'account': account}
        if op == 'import_legacy':
            if payload.get('confirmed') is not True:
                raise BridgeError('legacy_confirmation_required', 400)
            if not self.runtime._operation.acquire(False):
                raise BridgeError('runtime_busy', 409)
            try:
                self.runtime._acquire_lease()
                if self.runtime.status()['account_id'] is not None:
                    raise BridgeError('account_stop_required', 409)
                from scripts.wechat.accounts.migration import import_legacy_account
                result = import_legacy_account(self.registry, confirmed=True)
                account_id = result['account']['id']
                if result['imported']:
                    self.workspace(account_id).replace_from_stopped()
                    self.workspace(account_id).sync_allowed(self.registry.allowed(account_id))
                return result
            finally:
                self.runtime._release_idle_lease()
                self.runtime._operation.release()
        account_id = payload.get('accountId')
        self._account(account_id, write=True)
        if op in ('start', 'stop', 'switch'):
            return {'runtime': self.runtime.command(op, account_id)}
        if op == 'rename_account':
            return {'account': self.registry.rename_account(account_id, payload.get('name'))}
        if op == 'archive_account':
            self.runtime.assert_editable(account_id)
            return {'account': self.registry.archive_account(account_id)}
        state = self.runtime.status()
        if self.runtime._operation.locked() and account_id in (state['account_id'], state.get('target_account_id')):
            raise BridgeError('runtime_busy', 409)
        previous = self.registry.allowed(account_id)
        if op == 'register_conversation':
            row = self.registry.register_conversation(account_id, payload.get('kind'), payload.get('peerId'),
                                                      payload.get('remark', ''))
        elif op == 'update_conversation':
            current = self.registry.get_conversation(account_id, payload.get('conversationId'))
            if payload.get('enabled') is not None and payload['enabled'] != current['enabled']:
                self._permission_change_ready(account_id)
            row = self.registry.update_conversation(account_id, payload.get('conversationId'),
                                                     remark=payload.get('remark'), enabled=payload.get('enabled'))
        elif op == 'remove_conversation':
            current = self.registry.get_conversation(account_id, payload.get('conversationId'))
            if current['enabled']:
                self._permission_change_ready(account_id)
            row = self.registry.remove_conversation(account_id, payload.get('conversationId'))
        else:
            raise BridgeError('invalid_action', 400)
        return {'conversation': row, 'application': self._permissions(account_id, previous)}

    def post(self, path, payload):
        try:
            with self._mutation_lock, self._owned():
                if path == '/api/native/control':
                    return self._control(payload)
                route = ACCOUNT_ROUTE.fullmatch(path)
                if route is None:
                    raise BridgeError('not_found', 404)
                account_id, action = route.groups()
                self._account(account_id, write=True)
                workspace = self.workspace(account_id)
                state = self.runtime.status()
                if self.runtime._operation.locked() and account_id in (state['account_id'], state.get('target_account_id')):
                    raise BridgeError('runtime_busy', 409)
                if action == 'control':
                    if payload.get('op') == 'native_disable':
                        raise BridgeError('invalid_action', 400)
                    result = workspace.manage(payload)
                    self.wake.set()
                    return result
                if action == 'offline':
                    result = workspace.recover(payload)
                    self.wake.set()
                    return result
                if action == 'configuration':
                    self.runtime.assert_editable(account_id)
                    workspace.refresh_stopped()
                    status = workspace.status()
                    if status['pending'] or status['error']:
                        raise BridgeError(status['error'] or 'offline_pending', 409)
                    result = save_model_settings(resolve_account_paths(account_id), payload)
                    workspace.replace_from_stopped()
                    workspace.sync_allowed(self.registry.allowed(account_id))
                    return result
                raise BridgeError('not_found', 404)
        except ValueError as exc:
            raise BridgeError(str(exc), 400) from None

    def start(self):
        if self.worker is not None:
            return
        def run():
            last_probe = 0
            while True:
                state = self.runtime.status()
                for account in self.registry.list_accounts():
                    try:
                        self._discover(account['id'])
                        if not self.runtime._operation.locked() and state['account_id'] == account['id']:
                            workspace = self.workspace(account['id'])
                            if workspace.refresh():
                                workspace.sync_allowed(self.registry.allowed(account['id']))
                    except Exception:
                        workspace = self._workspaces.get(account['id'])
                        if workspace is not None:
                            workspace.online = False
                if not self.runtime._operation.locked() and time.monotonic() - last_probe >= 15:
                    scan_started = time.monotonic()
                    try:
                        self.runtime.apply_login_sessions(list_login_sessions(self.registry), observed_at=scan_started)
                    except Exception:
                        pass
                    last_probe = time.monotonic()
                self.wake.wait(5)
                self.wake.clear()
        self.worker = threading.Thread(target=run, name='native-account-sync', daemon=True)
        self.worker.start()
