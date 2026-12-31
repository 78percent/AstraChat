"""One managed native account; all container IO is tied to its owning account."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid

from scripts.paths import ROOT
from scripts.console_data_bridge import BridgeError, manage_live
from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from .configuration import ensure_startable, write_bridge_configuration
from .paths import resolve_account_paths

CONTAINER = 'astrachat-native'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def read_state(path):
    try:
        value = json.loads(Path(path).read_text('utf-8'))
        return value if isinstance(value, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


@dataclass(frozen=True)
class NativeRuntimeRef:
    account_id: str
    container_name: str
    host_data_root: Path
    offline_root: Path
    session_id: str


class NativeRuntimeManager:
    def __init__(self, registry, workspace):
        self.registry, self.workspace = registry, workspace
        self.root = ROOT / 'runtime/wechat-native'
        self.active_path = self.root / 'managed-active.json'
        self._state_lock = threading.RLock()
        self._io_lock = threading.RLock()
        self._operation = threading.Lock()
        self._process = None
        self._lease = None
        self._login_cache = {}
        old = read_state(self.active_path)
        self._state = {'account_id': old.get('account_id'), 'session_id': old.get('session_id'),
                       'state': 'failed' if old.get('account_id') else 'stopped',
                       'reason': 'runtime_recovered' if old.get('account_id') else '',
                       'login_state': 'unknown', 'connection_state': 'disconnected', 'target_account_id': None}

    def _publish(self, **fields):
        with self._state_lock:
            self._state.update(fields)
            atomic_json(self.active_path, self._state)

    def ref(self, account_id):
        paths = resolve_account_paths(account_id)
        return NativeRuntimeRef(account_id, CONTAINER, paths.astrbot, paths.offline,
                                self._state.get('session_id') or '')

    def _acquire_lease(self):
        if self._lease is not None:
            return
        from scripts.wechat_native_bridge import single_bridge
        lease = single_bridge(self.root / 'managed-runtime.lock')
        try:
            lease.__enter__()
        except Exception:
            raise BridgeError('native_runtime_owned', 409) from None
        self._lease = lease
        # Another manager may have completed an operation since this object was
        # created. Only the new exclusive owner may adopt that persisted state.
        saved = read_state(self.active_path)
        if saved:
            with self._state_lock:
                self._state.update(saved)
                self._state['target_account_id'] = None

    def _release_idle_lease(self):
        with self._state_lock:
            idle = not self._state.get('account_id') and not self._state.get('target_account_id')
        if self._lease is not None and idle:
            self._lease.__exit__(None, None, None)
            self._lease = None

    def _container(self, *, required=True):
        try:
            result = subprocess.run(['docker', 'inspect', CONTAINER], capture_output=True,
                                    timeout=12, creationflags=HIDDEN)
        except (OSError, subprocess.TimeoutExpired):
            raise BridgeError('native_container_unavailable') from None
        if result.returncode:
            if not required and b'No such' in result.stderr:
                return None
            raise BridgeError('native_container_unavailable')
        try:
            values = json.loads(result.stdout)
            if not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], dict):
                raise ValueError()
            return values[0]
        except (ValueError, TypeError):
            raise BridgeError('native_container_unavailable') from None

    def _assert_owner(self, account_id, *, running=True):
        info = self._container()
        labels = info.get('Config', {}).get('Labels') or {}
        if (labels.get('astrachat.account') != account_id
                or labels.get('astrachat.session') != self._state.get('session_id')):
            raise BridgeError('native_container_owner_mismatch', 409)
        if running and info.get('State', {}).get('Running') is not True:
            raise BridgeError('native_container_not_running', 409)
        return info

    def status(self):
        with self._state_lock:
            value = dict(self._state)
        account_id = value.get('account_id')
        if account_id:
            report = read_state(resolve_account_paths(account_id).status)
            matching = (report.get('account_id') == account_id and report.get('session_id') == value.get('session_id'))
            updated_at = report.get('updated_at')
            fresh = (matching and type(updated_at) in (int, float) and -2 <= time.time() - updated_at < 20)
            connected = fresh and report.get('connected') is True
            if value['state'] in ('running', 'failed') and connected:
                value.update(login_state='logged_in', connection_state='connected')
            elif value['state'] == 'running':
                value.update(state='failed', reason=report.get('reason') or 'bridge_disconnected',
                             connection_state='disconnected', login_state='unknown')
            value['permission_revision'] = report.get('permission_revision') if matching else None
        return value

    @contextmanager
    def io(self, account_id):
        with self._io_lock:
            acquired_here = self._lease is None
            self._acquire_lease()
            try:
                if self._state.get('account_id') != account_id:
                    raise BridgeError('account_not_running', 409)
                self._assert_owner(account_id)
                yield self.ref(account_id)
            finally:
                if acquired_here:
                    self._release_idle_lease()

    def assert_editable(self, account_id):
        state = self.status()
        if account_id in (state.get('account_id'), state.get('target_account_id')):
            raise BridgeError('account_stop_required', 409)

    @staticmethod
    def _python():
        path = ROOT / '.runtime/wechat-native/.venv/Scripts/python.exe'
        if not path.is_file():
            raise BridgeError('native_runtime_missing')
        return path

    def _bridge_command(self, account_id, mode, session_id=''):
        paths = resolve_account_paths(account_id)
        return [str(self._python()), '-X', 'utf8', '-u', str(ROOT / 'scripts/wechat_native_bridge.py'),
                '--mode', mode, '--config', str(paths.config), '--data', str(paths.bridge),
                '--account-id', account_id, '--session-id', session_id or uuid.uuid4().hex]

    def probe(self, account_id, *, force=False):
        with self._io_lock:
            acquired_here = self._lease is None
            self._acquire_lease()
            try:
                return self._probe(account_id, force=force)
            finally:
                if acquired_here:
                    self._release_idle_lease()

    def _probe(self, account_id, *, force=False):
        current = self.status()
        if current['account_id'] == account_id and current['state'] == 'running':
            return {'login_state': 'logged_in', 'reason': ''}
        cached = self._login_cache.get(account_id)
        if cached and not force and time.monotonic() - cached[0] < 15:
            return cached[1]
        try:
            result = subprocess.run(self._bridge_command(account_id, 'check'), cwd=ROOT,
                                    capture_output=True, timeout=25, creationflags=HIDDEN)
            lines = result.stdout.decode('utf-8', errors='replace').splitlines()
            report = json.loads(lines[-1]) if lines else {}
            reason = report.get('reason') or ''
            value = {'login_state': 'logged_in' if report.get('ready') is True else
                     'logged_out' if reason in ('account_not_ready', 'expected_account_mismatch',
                                               'wechat_process_not_unique', 'wechat_account_not_found') else 'unknown',
                     'reason': reason, 'ready': report.get('ready') is True}
        except (OSError, ValueError, subprocess.TimeoutExpired, BridgeError):
            value = {'login_state': 'unknown', 'reason': 'account_status_unavailable', 'ready': False}
        self._login_cache[account_id] = (time.monotonic(), value)
        return value

    def apply_login_sessions(self, report, *, observed_at=None):
        """Update cached login states from one lightweight process scan."""
        sessions = report.get('sessions') if isinstance(report, dict) else None
        reason = report.get('reason') if isinstance(report, dict) else ''
        stamp = time.monotonic() if observed_at is None else observed_at
        if not isinstance(sessions, list):
            return
        active_self_ids = {item.get('self_id') for item in sessions if isinstance(item, dict) and item.get('self_id')}
        # Fail-closed: if the scan returned no sessions with an error reason (not clean absence), mark unknown.
        clean_absence = reason in ('', 'wechat_process_not_found', 'account_not_ready')
        scan_failed = not sessions and not clean_absence
        current = self.status()
        with self._state_lock:
            for account in self.registry.list_accounts():
                account_id = account.get('id')
                if not account_id:
                    continue
                existing = self._login_cache.get(account_id)
                if existing is not None and existing[0] > stamp:
                    continue
                if current['account_id'] == account_id and current['state'] == 'running':
                    value = {'login_state': 'logged_in', 'reason': '', 'ready': True}
                elif account.get('self_id') in active_self_ids:
                    value = {'login_state': 'logged_in', 'reason': '', 'ready': True}
                elif scan_failed:
                    value = {'login_state': 'unknown', 'reason': reason or 'account_status_unavailable', 'ready': False}
                else:
                    value = {'login_state': 'logged_out', 'reason': reason or 'wechat_account_not_found', 'ready': False}
                self._login_cache[account_id] = (stamp, value)

    def command(self, action, account_id):
        if action not in ('start', 'stop', 'switch'):
            raise BridgeError('invalid_runtime_action', 400)
        account = self.registry.get_account(account_id)
        if account.get('archived_at'):
            raise BridgeError('account_archived', 409)
        if not self._operation.acquire(False):
            raise BridgeError('runtime_busy', 409)
        try:
            with self._io_lock:
                self._acquire_lease()
                state = self.status()
                if action == 'start' and state['account_id'] == account_id and state['state'] == 'running':
                    self._operation.release()
                    return state
                if action == 'stop' and state['account_id'] is None:
                    self._release_idle_lease()
                    self._operation.release()
                    return state
                if action == 'stop' and state['account_id'] != account_id:
                    raise BridgeError('account_not_running', 409)
                if action == 'start' and state['account_id'] not in (None, account_id):
                    raise BridgeError('account_switch_required', 409)
                self._publish(target_account_id=account_id, reason='')
        except Exception:
            with self._io_lock:
                with self._state_lock:
                    self._state['target_account_id'] = None
                self._release_idle_lease()
            self._operation.release()
            raise

        def operate():
            try:
                with self._io_lock:
                    # A failed session of this same account must be drained
                    # before preflight or configuration can replace its files.
                    if action != 'stop' and self._state.get('account_id') == account_id:
                        self._stop()
                    if action != 'stop':
                        self._prepare(account)
                    if self._state['account_id']:
                        self._stop()
                    if action != 'stop':
                        self._start(account)
            except Exception as exc:
                code = getattr(exc, 'code', str(exc))
                if not isinstance(code, str) or not code.replace('_', '').isalnum():
                    code = 'runtime_operation_failed'
                current = self.status()
                # A failed precheck must not stop the existing account.
                self._publish(reason=code, state=current['state'] if current['state'] == 'running' else 'failed')
            finally:
                try:
                    self._publish(target_account_id=None)
                finally:
                    try:
                        with self._io_lock:
                            self._release_idle_lease()
                    finally:
                        self._operation.release()
        threading.Thread(target=operate, name='native-account-operation', daemon=True).start()
        return self.status()

    def _prepare(self, account):
        self._acquire_lease()
        paths = resolve_account_paths(account['id'])
        if self._state.get('account_id') != account['id']:
            workspace = self.workspace(account['id'])
            workspace.refresh_stopped()
            local = workspace.status()
            if local['pending'] or local['error']:
                raise BridgeError(local['error'] or 'offline_pending', 409)
        ensure_startable(paths)
        # The legacy bridge is a separate deployment, never stop it implicitly.
        from scripts.wechat_native_bridge import single_bridge
        try:
            with single_bridge(self.root / 'bridge.lock'):
                pass
        except Exception:
            raise BridgeError('legacy_native_running', 409) from None
        probe = self.probe(account['id'], force=True)
        if not probe.get('ready'):
            raise BridgeError(probe['reason'] or 'account_not_logged_in', 409)

    def _compose(self, account_id, *args):
        self._acquire_lease()
        if args and args[0] == 'stop':
            self._assert_owner(account_id, running=False)
        paths = resolve_account_paths(account_id)
        env = dict(os.environ, ASTRACHAT_NATIVE_DATA=str(paths.astrbot),
                   ASTRACHAT_NATIVE_MODEL_ENV=str(paths.model_env), ASTRACHAT_NATIVE_ACCOUNT_ID=account_id,
                   ASTRACHAT_NATIVE_SESSION_ID=self._state.get('session_id') or '')
        try:
            result = subprocess.run(['docker', 'compose', '-f', str(ROOT / 'compose.wechat-native.yaml'), *args],
                                    cwd=ROOT, env=env, capture_output=True, timeout=120, creationflags=HIDDEN)
        except (OSError, subprocess.TimeoutExpired):
            raise BridgeError('native_container_unavailable') from None
        if result.returncode:
            raise BridgeError('native_container_operation_failed')

    def _start(self, account):
        self._acquire_lease()
        account_id, session = account['id'], uuid.uuid4().hex
        existing = self._container(required=False)
        if existing is not None:
            labels = existing.get('Config', {}).get('Labels') or {}
            if (existing.get('State', {}).get('Running') is True
                    or not labels.get('astrachat.account') or not labels.get('astrachat.session')):
                raise BridgeError('native_container_in_use', 409)
        paths = resolve_account_paths(account_id)
        self._publish(account_id=account_id, session_id=session, state='starting',
                      login_state='logged_in', connection_state='disconnected', reason='')
        config = write_bridge_configuration(account, paths, self.registry.allowed(account_id), session)
        (paths.bridge / 'bridge.stop').unlink(missing_ok=True)
        self._compose(account_id, 'up', '-d', '--no-build', '--force-recreate', 'astrbot')
        deadline = time.monotonic() + 90
        while True:
            try:
                self._assert_owner(account_id)
                manage_live({'op': 'status'}, container=CONTAINER)
                break
            except BridgeError as exc:
                if exc.code == 'native_container_owner_mismatch':
                    raise
                if time.monotonic() >= deadline:
                    raise BridgeError('astrbot_not_ready') from None
                time.sleep(1)
        workspace = self.workspace(account_id)
        refreshed = workspace.refresh()
        local = workspace.status()
        if local['pending'] or local['error'] or not refreshed:
            raise BridgeError(local['error'] or 'offline_refresh_unavailable', 409)
        with (paths.bridge / 'managed-worker.log').open('ab') as log:
            self._process = subprocess.Popen(self._bridge_command(account_id, 'run', session), cwd=ROOT,
                                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=HIDDEN)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            report = read_state(paths.status)
            if (report.get('account_id') == account_id and report.get('session_id') == session
                    and report.get('state') == 'running' and report.get('connected') is True
                    and report.get('permission_revision') == config['permission_revision']):
                self._publish(state='running', connection_state='connected')
                return
            if self._process.poll() is not None:
                self._process = None
                raise BridgeError(report.get('reason') or 'native_worker_exited')
            time.sleep(.25)
        proc = self._process
        self._process = None
        if proc is not None and proc.poll() is None:
            # Signal graceful stop first so an already-injected DLL can unload cleanly.
            try:
                (paths.bridge / 'bridge.stop').write_text('stop\n', encoding='ascii')
                proc.wait(timeout=10)
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
        raise BridgeError('bridge_not_ready')

    def _stop(self):
        self._acquire_lease()
        account_id, session = self._state['account_id'], self._state['session_id']
        paths = resolve_account_paths(account_id)
        container = self._container(required=False)
        if container is not None:
            self._assert_owner(account_id, running=False)
        self._publish(state='stopping', reason='')
        from scripts.wechat_native_bridge import single_bridge
        try:
            with single_bridge(paths.bridge / 'bridge.lock'):
                bridge_active = False
        except Exception:
            bridge_active = True
        if bridge_active:
            owner = read_state(paths.status)
            if owner.get('account_id') != account_id or owner.get('session_id') != session:
                raise BridgeError('native_bridge_owner_mismatch', 409)
            revision = uuid.uuid4().hex
            atomic_json(paths.permissions, {'account_id': account_id, 'session_id': session,
                                           'revision': revision, 'groups': [], 'private_ids': []})
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                report = read_state(paths.status)
                if (report.get('account_id') == account_id and report.get('session_id') == session
                        and report.get('permission_revision') == revision):
                    break
                if report.get('connected') is False:
                    break
                time.sleep(.15)
            else:
                raise BridgeError('permissions_stop_pending', 409)
            (paths.bridge / 'bridge.stop').write_text('stop\n', encoding='ascii')
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                try:
                    with single_bridge(paths.bridge / 'bridge.lock'):
                        break
                except Exception:
                    time.sleep(.2)
            else:
                raise BridgeError('native_stop_pending', 409)
        report = read_state(paths.status)
        if bridge_active and (report.get('account_id') != account_id or report.get('session_id') != session
                              or report.get('state') not in ('stopped', 'failed')
                              or any(report.get(key) is not False for key in
                                     ('cleanup_required', 'manual_recovery_required', 'native_pending'))):
            raise BridgeError('native_cleanup_required', 409)
        if any(report.get(key) is True for key in
                ('cleanup_required', 'manual_recovery_required', 'native_pending')):
            raise BridgeError('native_cleanup_required', 409)
        workspace = self.workspace(account_id)
        snapshot_error = ''
        # Accepted offline commands still need the live service. Drain them
        # after closing host ingress and before native_disable closes its stores.
        try:
            self._assert_owner(account_id)
            workspace.refresh()
            local = workspace.status()
            if local['pending'] or local['error']:
                snapshot_error = 'final_snapshot_unavailable'
        except Exception:
            snapshot_error = 'final_snapshot_unavailable'
        try:
            self._assert_owner(account_id)
            quiesced = manage_live({'op': 'native_disable'}, container=CONTAINER)
            if not quiesced.get('nativeDisabled') or not quiesced.get('nativeQuiesced'):
                raise BridgeError('native_quiesce_failed')
            refreshed = workspace.refresh()
            local = workspace.status()
            if not refreshed or local['pending'] or local['error'] or not workspace.online:
                raise BridgeError('final_snapshot_unavailable')
        except Exception:
            snapshot_error = 'final_snapshot_unavailable'
        if snapshot_error:
            workspace.mark_stale()
        if container is not None:
            self._compose(account_id, 'stop', 'astrbot')
            stopped = self._assert_owner(account_id, running=False)
            if stopped.get('State', {}).get('Running') is True:
                raise BridgeError('native_container_stop_pending', 409)
        workspace.online = False
        workspace.sync_allowed(self.registry.allowed(account_id))
        if self._process is not None:
            try:
                self._process.wait(timeout=2)
            except Exception:
                pass
            self._process = None
        self._publish(account_id=None, session_id=None, state='stopped', login_state='unknown',
                      connection_state='disconnected', reason=snapshot_error)
