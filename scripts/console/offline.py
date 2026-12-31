"""Durable local editing workspace and conservative, ordered runtime synchronization."""
from __future__ import annotations

import asyncio
import copy
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile

from scripts.console_export_snapshot import CONFIG, MAX_EXPORT, PLUGIN
from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json

from scripts.paths import ROOT


def is_read(payload):
    return payload.get('op') in ('status', 'personas', 'persona_read', 'models', 'vision_models') or (
        payload.get('op') == 'features' and payload.get('action', 'get') == 'get')


def export_runtime(container=None):
    from scripts.console_data_bridge import CONTAINER, BridgeError
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
    try:
        result = subprocess.run(['docker', 'exec', '-i', container or CONTAINER, 'python', '-'],
            input=(ROOT / 'scripts/console_export_snapshot.py').read_bytes(), capture_output=True, timeout=20, **options)
        if result.returncode or not result.stdout or len(result.stdout) > MAX_EXPORT:
            raise BridgeError('runtime_unavailable')
        return result.stdout
    except (OSError, subprocess.TimeoutExpired):
        raise BridgeError('runtime_unavailable') from None


class OfflineConsole:
    def __init__(self, root=None, *, exporter=None, remote=None, fetch_remote=None, marker=None):
        from scripts.console_data_bridge import manage_live, fetch_live
        self.root = Path(root or ROOT / 'runtime/console-offline')
        self.marker = Path(marker or ROOT / 'runtime/astrbot' / PLUGIN / 'console-offline-pending.json')
        self.exporter, self.remote, self.fetch_remote = exporter or export_runtime, remote or manage_live, fetch_remote or fetch_live
        self.lock = threading.RLock()
        self.work_lock = threading.Lock()
        self.wake = threading.Event()
        self.online = False
        self.runtime_needs_restart = False
        self.runtime_features = {}
        self.worker = None

    def recover_interrupted(self):
        """Call only after the server has exclusively bound its listening port."""
        if self.current() is not None:
            state = self.state()
            if state.get('sending'):
                state['error'] = 'sync_uncertain'
                self.save_state(state)
            self._update_marker(state)

    def _update_marker(self, state):
        # Only replica edits to conversation history need the old edit barrier.
        # A rejected task/configuration must not disable unrelated live replies.
        paused = any(e['payload'].get('op') == 'context' for e in state.get('queue', []))
        if paused:
            atomic_json(self.marker, {'pending': True, 'pauseRuntime': True})
        else:
            self.marker.unlink(missing_ok=True)

    def current(self):
        path = self.root / 'current.json'
        if not path.exists():
            return None
        name = json.loads(path.read_text('utf-8'))['generation']
        if not re.fullmatch('[a-f0-9]{32}', name):
            raise ValueError('invalid_offline_workspace')
        result = self.root / 'generations' / name
        if not result.is_dir() or result.is_symlink():
            raise ValueError('invalid_offline_workspace')
        return result

    def state(self):
        return json.loads((self.current() / 'state.json').read_text('utf-8'))

    def save_state(self, state):
        atomic_json(self.current() / 'state.json', state)

    def status(self):
        with self.lock:
            current = self.current()
            state = self.state() if current else {}
            return {'available': current is not None, 'online': self.online,
                    'pending': len(state.get('queue', [])), 'error': state.get('error', ''),
                    'syncedAt': state.get('syncedAt'), 'updatedAt': state.get('updatedAt'),
                    'runtimeNeedsRestart': self.runtime_needs_restart,
                    'generation': current.name if current else None, 'busy': self.work_lock.locked()}

    def start(self):
        if self.worker is not None:
            return
        self.recover_interrupted()
        def run():
            while True:
                try:
                    self.refresh()
                except Exception:
                    self.online = False
                self.wake.wait(30)
                self.wake.clear()
        self.worker = threading.Thread(target=run, daemon=True, name='console-offline-sync')
        self.worker.start()

    def _new(self):
        # Failed edits also leave full replicas. Bound them while offline,
        # using the same retention policy as successful synchronization.
        if (self.root / 'generations').is_dir():
            self._prune()
        path = self.root / 'generations' / uuid.uuid4().hex
        path.mkdir(parents=True)
        return path

    def _publish(self, path):
        atomic_json(self.root / 'current.json', {'generation': path.name})

    def _unpack(self, body, path):
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            rows = archive.infolist()
            if len(rows) > 10000 or sum(r.file_size for r in rows) > MAX_EXPORT:
                raise ValueError('source_too_large')
            names = set()
            for row in rows:
                name = row.filename
                pure = PurePosixPath(name)
                if (name in names or pure.is_absolute() or '..' in pure.parts or '\\' in name or ':' in name
                        or not (name in (CONFIG, 'cmd_config.json', 'roleplay/conversation-names.json') or name.startswith('roleplay/personas/')
                                or name.startswith(PLUGIN + '/'))):
                    raise ValueError('invalid_offline_snapshot')
                names.add(name)
                target = path / 'data' / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as stream:
                    stream.write(archive.read(row)); stream.flush(); os.fsync(stream.fileno())
        if CONFIG not in names or 'cmd_config.json' not in names:
            raise ValueError('invalid_offline_snapshot')
        # Verify content and schema before making the new generation visible.
        from scripts.console_container_snapshot import collect
        collect(data=path / 'data')

    def install(self, body):
        with self.lock:
            if self.current() and self.state().get('queue'):
                raise ValueError('offline_pending')
            path = self._new()
            self._unpack(body, path)
            now = time.time()
            atomic_json(path / 'state.json', {'queue': [], 'maps': {}, 'error': '', 'sending': None,
                        'syncedAt': now, 'updatedAt': now})
            self._publish(path)
            self.online = True
            self._prune()

    def _prune(self):
        # Only our UUID generations; archives and the active generation are protected.
        current = self.current()
        rows = sorted((self.root / 'generations').iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in rows[5:]:
            if (path != current and re.fullmatch('[a-f0-9]{32}', path.name) and not path.is_symlink()
                    and path.resolve().parent == (self.root / 'generations').resolve()):
                shutil.rmtree(path)

    def _require(self):
        from scripts.console_data_bridge import BridgeError
        current = self.current()
        if current is None:
            self.wake.set()
            raise BridgeError('offline_snapshot_missing')
        return current

    def fetch(self, path, query):
        from scripts.console_data_bridge import request_args, BridgeError
        from scripts.console_container_snapshot import collect, SnapshotError
        args = request_args(path, query)
        with self.lock:
            queued = self.state().get('queue', []) if self.current() else []
            live_read = self.online and (not queued or all(e.get('direct') for e in queued))
        if live_read:
            # Never refresh the UI from a pre-save replica after a confirmed write.
            try:
                result = self.fetch_remote(path, query)
            except BridgeError as exc:
                if exc.code not in ('runtime_unavailable', 'account_not_running'):
                    raise
                self.online = False
                self.wake.set()
            else:
                return {**result, 'offline': self.status()}
        with self.lock:
            data = self._require() / 'data'
            if self.state().get('snapshotStale'):
                raise BridgeError('offline_snapshot_stale', 409)
            try:
                result = collect(args[0], *([args[1], *map(int, args[2:])] if len(args) > 1 else []), data=data)
            except SnapshotError as exc:
                raise BridgeError(str(exc), 409 if str(exc) == 'session_changed' else 503) from None
            result['offline'] = self.status()
            return result

    def manage(self, payload):
        from scripts.console_data_bridge import BridgeError
        if is_read(payload):
            with self.lock:
                queued = self.state().get('queue', []) if self.current() else []
                live_read = self.online and (not queued or all(e.get('direct') for e in queued))
            if live_read:
                try:
                    result = self.remote(payload)
                except BridgeError as exc:
                    if exc.code not in ('runtime_unavailable', 'management_unavailable', 'account_not_running'):
                        raise
                    self.online = False
                    self.wake.set()
                else:
                    return {**result, 'offline': self.status()}
            return self._manage_local(payload)
        if payload.get('op') in ('model_test', 'vision_test') or (
                payload.get('op') == 'features' and payload.get('action') == 'preview'):
            return self._manage_local(payload)
        # Serialize mutations with replica publication, without holding the UI
        # status lock across network calls. Account scope takes runtime IO first.
        with self.work_lock:
            with self.lock:
                state = self.state() if self.current() else {}
                replace_rejected = (payload.get('op') == 'settings' and len(state.get('queue', [])) == 1
                    and state['queue'][0]['payload'].get('op') == 'settings'
                    and not state['queue'][0].get('direct') and not state.get('sending')
                    and state.get('error') and state['error'] not in ('sync_uncertain', 'revision_conflict'))
                if state.get('error') and not replace_rejected:
                    raise BridgeError(state['error'], 409)
                queued = bool(state.get('queue'))
            if not queued:
                try:
                    live = self.remote({'op': 'status'})
                except BridgeError as exc:
                    if exc.code not in ('runtime_unavailable', 'management_unavailable', 'account_not_running'):
                        raise
                    self.online = False
                else:
                    self.online = True
                    self.runtime_needs_restart = live.get('offlineEditingSupported') != 1
                    if self.current() is None:
                        self.install(self.exporter())
                    return self._manage_direct(payload)
            if state.get('snapshotStale'):
                raise BridgeError('offline_snapshot_stale', 409)
            return self._manage_local(payload)

    def _manage_direct(self, payload):
        from scripts.console_data_bridge import BridgeError
        entry = {'id': uuid.uuid4().hex, 'payload': copy.deepcopy(payload), 'direct': True,
                 'configVersionAfter': None, 'backups': [], 'newTasks': [], 'keyRevision': None}
        with self.lock:
            state = self.state()
            state['queue'] = [entry]
            state['sending'] = entry['id']
            state['updatedAt'] = time.time()
            self.save_state(state)
        try:
            result = self.remote(payload)
        except Exception as exc:
            with self.lock:
                state = self.state()
                if isinstance(exc, BridgeError) and exc.status in (400, 409):
                    state.update(queue=[], sending=None, error='')
                else:
                    # The server may have committed. Never replay this request.
                    state['error'] = 'sync_uncertain'
                    self.online = False
                self.save_state(state)
            self.wake.set()
            if state.get('error'):
                raise BridgeError('sync_uncertain', 409) from None
            raise
        with self.lock:
            state = self.state()
            state.update(queue=[], sending=None, error='', snapshotStale=True, updatedAt=time.time())
            self.save_state(state)
            self._update_marker(state)
        self.wake.set()
        return {**result, 'offline': self.status()}

    def _manage_local(self, payload):
        from scripts.console.offline_admin import execute_offline
        from scripts.console_data_bridge import BridgeError
        op = payload.get('op')
        if op in ('models', 'vision_models') and self.online and not self.status()['pending']:
            return self.remote(payload)
        if op in ('model_test', 'vision_test') or (op == 'features' and payload.get('action') == 'preview'):
            if not self.online or self.status()['pending']:
                raise BridgeError('offline_requires_runtime')
            return self.remote(payload)
        with self.lock:
            current = self._require()
            if is_read(payload):
                if self.state().get('snapshotStale'):
                    raise BridgeError('offline_snapshot_stale', 409)
                result = asyncio.run(execute_offline(current / 'data', payload))
                if op == 'status':
                    result['available'] = self.online
                    result['offline'] = self.status()
                if op == 'features':
                    for field in ('running', 'deliveryReady'):
                        result[field] = bool(self.online and not self.state()['queue'] and self.runtime_features.get(field))
                return result
            state = self.state()
            # Local edits remain available while synchronization is paused. A
            # definite settings rejection can be corrected with another save.
            replace_rejected = (op == 'settings' and len(state['queue']) == 1
                and state['queue'][0]['payload'].get('op') == 'settings'
                and state.get('error') and state['error'] not in ('sync_uncertain', 'revision_conflict')
                and not state.get('sending'))
            path = self._new()
            shutil.copytree(current / 'data', path / 'data')
            command = copy.deepcopy(payload)
            if op == 'persona_save' and not command.get('id'):
                command['id'] = 'role_' + uuid.uuid4().hex[:12]
            before = set(p.relative_to(path / 'data').as_posix() for p in (path / 'data').rglob('console-backups/*.json'))
            prior_tasks = []
            if op == 'features':
                prior_tasks = [t['id'] for t in asyncio.run(execute_offline(path / 'data', {'op': 'features'}))['tasks']]
            try:
                result = asyncio.run(execute_offline(path / 'data', command))
            except (ValueError, FileNotFoundError) as exc:
                raise BridgeError(str(exc), 409 if str(exc) == 'revision_conflict' else 400) from None
            after = set(p.relative_to(path / 'data').as_posix() for p in (path / 'data').rglob('console-backups/*.json'))
            entry = {'id': uuid.uuid4().hex, 'payload': command,
                     'configVersionAfter': result.get('configVersion') if op == 'settings' else None,
                     'backups': [Path(p).stem for p in sorted(after - before)],
                     'newTasks': [t['id'] for t in result.get('tasks', []) if t['id'] not in prior_tasks],
                     'keyRevision': result.get('keyRevision') if op == 'search_key' else result.get('kouri', {}).get('keyRevision')}
            if replace_rejected:
                command['configVersion'] = state['queue'][0]['payload']['configVersion']
                state['queue'] = []
                state['error'] = ''
            state['queue'].append(entry)
            state['updatedAt'] = time.time()
            atomic_json(path / 'state.json', state)
            self._update_marker(state)
            self._publish(path)
            self.wake.set()
            return {**result, 'offline': self.status()}

    @staticmethod
    def mapped(payload, mappings):
        result = copy.deepcopy(payload)
        for key in ('id', 'backupId', 'keyRevision'):
            if isinstance(result.get(key), str):
                result[key] = mappings.get(result[key], result[key])
        if isinstance(result.get('task'), dict) and isinstance(result['task'].get('id'), str):
            identity = result['task']['id']
            result['task']['id'] = mappings.get(identity, identity)
        return result

    def _remote_detail(self, payload):
        return self.fetch_remote('/api/live/session', 'id=' + payload['id'] + '&epoch=' + payload['version'].split(':')[0])

    def refresh(self):
        if not self.work_lock.acquire(False):
            return
        try:
            with self.lock:
                state = self.state() if self.current() else {}
                reconcile_settings = (state.get('error') == 'sync_uncertain' and state.get('queue')
                    and state['queue'][0]['payload'].get('op') == 'settings'
                    and not state['queue'][0].get('direct'))
                if state.get('error') and not reconcile_settings:
                    return
            # Read-only availability check happens BEFORE recording an attempted write.
            try:
                live = self.remote({'op': 'status'})
                self.online = True
                self.runtime_needs_restart = live.get('offlineEditingSupported') != 1
            except Exception:
                self.online = False
                return
            if reconcile_settings:
                # Only this version guarantees a serialized status read and a
                # local-only settings save. Never replay non-idempotent edits.
                if live.get('settingsSaveSupported') != 1:
                    return
                with self.lock:
                    state = self.state()
                    entry = state['queue'][0]
                    expected = entry.get('configVersionAfter')
                    if not expected and len(state['queue']) == 1:
                        from plugins.astrbot_plugin_roleplay_gateway.console.admin import config_version
                        expected = config_version(json.loads((self.current() / 'data' / CONFIG).read_text('utf-8-sig')))
                    version = live.get('configVersion')
                    if expected and version == expected:
                        state['queue'].pop(0)
                    elif version != entry['payload'].get('configVersion'):
                        state['error'] = 'revision_conflict'
                        state['sending'] = None
                        self.save_state(state)
                        return
                    state['error'] = ''
                    state['sending'] = None
                    self.save_state(state)
            while True:
                with self.lock:
                    state = self.state() if self.current() else {}
                    if not state.get('queue'):
                        break
                    if self.runtime_needs_restart:
                        return
                    entry = state['queue'][0]
                    if entry.get('direct'):
                        state['error'] = 'sync_uncertain'
                        self.save_state(state)
                        return
                    payload = self.mapped(entry['payload'], state['maps'])
                    # Pre-upgrade queues may expect edit/delete/summary recovery files.
                    # They are no longer generated. Ignore obsolete ID bookkeeping only
                    # when no later restore depends on it; otherwise preserve the whole
                    # queue and stop BEFORE sending a potentially irreversible mutation.
                    if payload.get('op') == 'context' and payload.get('action') != 'clear':
                        obsolete = set(entry.get('backups', []))
                        depends_on_backup = any(command['payload'].get('op') == 'context'
                            and command['payload'].get('action') == 'restore'
                            and command['payload'].get('backupId') in obsolete
                            for command in state['queue'][1:])
                        if payload.get('action') == 'backup' or depends_on_backup:
                            state['error'] = 'legacy_backup_queue_requires_review'
                            self.save_state(state)
                            return
                        if obsolete:
                            entry = {**entry, 'backups': []}
                # Collect generated IDs before submission. Read failure is safe to retry.
                try:
                    before = self._remote_detail(payload) if entry['backups'] else None
                    prior_tasks = self.remote({'op': 'features'})['tasks'] if entry['newTasks'] else []
                except Exception as exc:
                    if getattr(exc, 'code', str(exc)) in ('session_changed', 'session_not_found'):
                        with self.lock:
                            state = self.state(); state['error'] = 'revision_conflict'; self.save_state(state)
                    else:
                        self.online = False
                    return
                with self.lock:
                    state = self.state()
                    state['sending'] = entry['id']
                    self.save_state(state)
                try:
                    replay_payload = payload
                    if payload.get('op') == 'features' and payload.get('action') == 'save_task':
                        replay_payload = {**payload, 'offlineReplay': True}
                    result = self.remote(replay_payload)
                except Exception as exc:
                    with self.lock:
                        state = self.state()
                        code = getattr(exc, 'code', '')
                        # Only explicit rejection is known not to have committed.
                        state['error'] = code if getattr(exc, 'status', 503) in (400, 409) else 'sync_uncertain'
                        state['sending'] = None if state['error'] != 'sync_uncertain' else entry['id']
                        self.save_state(state)
                    return
                try:
                    mappings = {}
                    if entry['keyRevision']:
                        mappings[entry['keyRevision']] = (result['keyRevision'] if payload['op'] == 'search_key'
                                                          else result['kouri']['keyRevision'])
                    if entry['newTasks']:
                        known = {t['id'] for t in prior_tasks}
                        new = [t['id'] for t in result['tasks'] if t['id'] not in known]
                        if len(new) != len(entry['newTasks']):
                            raise ValueError('sync_uncertain')
                        mappings.update(zip(entry['newTasks'], new))
                    if entry['backups']:
                        detail_payload = {**payload, 'version': result['version']}
                        after = self._remote_detail(detail_payload)
                        known = {b['id'] for b in before['backups']}
                        new = [b['id'] for b in after['backups'] if b['id'] not in known]
                        if len(new) != len(entry['backups']):
                            raise ValueError('sync_uncertain')
                        mappings.update(zip(entry['backups'], new))
                    with self.lock:
                        state = self.state()
                        state['queue'].pop(0)
                        state['maps'].update(mappings)
                        state['sending'] = None
                        self.save_state(state)
                except Exception:
                    with self.lock:
                        state = self.state(); state['error'] = 'sync_uncertain'; self.save_state(state)
                    return
            self.runtime_features = self.remote({'op': 'features'})
            body = self.exporter()
            with self.lock:
                # A local edit may have arrived while the snapshot was in flight.
                if self.current() and self.state()['queue']:
                    self.wake.set()
                    return
                self.install(body)
                self.marker.unlink(missing_ok=True)
        finally:
            self.work_lock.release()

    def recover(self, payload):
        from scripts.console_data_bridge import BridgeError
        action = payload.get('action')
        if action == 'refresh':
            self.wake.set()
            return self.status()
        if action == 'export':
            with self.lock:
                self._require()
                state = copy.deepcopy(self.state())
                # Never put API keys into browser downloads.
                for entry in state['queue']:
                    if entry['payload'].get('op') in ('model_key', 'search_key'):
                        entry['payload'].pop('apiKey', None)
                return {'changes': state['queue'], 'error': state.get('error', '')}
        if action != 'use_runtime' or payload.get('confirm') is not True:
            raise BridgeError('invalid_action', 400)
        if not self.work_lock.acquire(False):
            raise BridgeError('reader_busy', 409)
        try:
            body = self.exporter()
            with self.lock:
                # Archive the entire local replica before replacing it, including secrets
                # only on disk in the same user-owned runtime directory.
                current = self._require()
                archive = self.root / 'archives' / (str(int(time.time())) + '-' + uuid.uuid4().hex)
                archive.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(current, archive)
                path = self._new()
                self._unpack(body, path)
                atomic_json(path / 'state.json', {'queue': [], 'maps': {}, 'sending': None, 'error': '',
                            'syncedAt': time.time(), 'updatedAt': time.time()})
                self._publish(path)
                self.marker.unlink(missing_ok=True)
                self.online = True
                return self.status()
        finally:
            self.work_lock.release()
