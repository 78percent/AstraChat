"""Account-owned replicas; live SQLite is accessed only by its writer container."""
from __future__ import annotations

import asyncio
import json
import time

from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from scripts.console.offline import OfflineConsole, export_runtime, is_read
from scripts.console_data_bridge import BridgeError, fetch_live, manage_live, request_args
from scripts.console_export_snapshot import CONFIG, PLUGIN, export_snapshot
from .paths import resolve_account_paths


class AccountOfflineConsole(OfflineConsole):
    def __init__(self, account_id, runtime):
        self.paths = resolve_account_paths(account_id)
        self.account_id, self.runtime = self.paths.account_id, runtime
        self.stale_path = self.paths.offline / 'snapshot-stale.json'
        self._recovered = False
        super().__init__(root=self.paths.offline,
                         marker=self.paths.astrbot / PLUGIN / 'console-offline-pending.json',
                         exporter=self._export_live, remote=self._manage_live,
                         fetch_remote=self._fetch_live)
        # The IO lock also protects this stopped-data check from an account start.
        # An active account with no replica must wait for a container export.
        with self.runtime._io_lock:
            if self.current() is None and self.runtime.status().get('account_id') != self.account_id:
                self.install(export_snapshot(self.paths.astrbot))
                self.online = False
            self.recover_interrupted()

    def recover_interrupted(self):
        # OfflineConsole.start() calls this too; recovery belongs to construction.
        with self.lock:
            if not self._recovered:
                super().recover_interrupted()
                self._recovered = True

    def _manage_live(self, payload):
        with self.runtime.io(self.account_id) as ref:
            return manage_live(payload, container=ref.container_name)

    def _fetch_live(self, path, query):
        with self.runtime.io(self.account_id) as ref:
            return fetch_live(path, query, container=ref.container_name)

    def _export_live(self):
        with self.runtime.io(self.account_id) as ref:
            return export_runtime(container=ref.container_name)

    def status(self):
        value = super().status()
        value['online'] = bool(value['online'] and
                               self.runtime.status().get('account_id') == self.account_id)
        value['stale'] = self.stale_path.exists()
        if value['stale']:
            value['error'] = 'final_snapshot_unavailable'
        return value

    def mark_stale(self):
        # Keep queue errors/mappings untouched so a later export can reconcile.
        with self.lock:
            atomic_json(self.stale_path, {'account_id': self.account_id,
                                         'error': 'final_snapshot_unavailable',
                                         'marked_at': time.time()})

    def install(self, body):
        with self.lock:
            super().install(body)
            self.stale_path.unlink(missing_ok=True)
            if self.runtime.status().get('account_id') != self.account_id:
                self.online = False

    def manage(self, payload):
        # Serialize callback use with refresh_stopped's temporary local adapters.
        # Always acquire runtime IO before replica locks, as refresh() does.
        with self.runtime._io_lock:
            with self.lock:
                if self.runtime.status().get('account_id') != self.account_id:
                    self.online = False
                if self.stale_path.exists() and not is_read(payload):
                    raise BridgeError('final_snapshot_unavailable', 409)
            return super().manage(payload)

    def refresh(self):
        """Synchronize only the owning container; report an installed generation."""
        try:
            with self.runtime.io(self.account_id):
                before = self.current()
                super().refresh()
                return self.current() != before
        except BridgeError as exc:
            self.online = False
            if exc.code == 'account_not_running':
                return False
            raise
        except Exception:
            self.online = False
            raise

    def _require_stopped(self):
        # The caller owns runtime._io_lock. A target may be prepared before it
        # becomes the active account; an active owner is never opened locally.
        if self.runtime.status().get('account_id') == self.account_id:
            raise BridgeError('account_stop_required', 409)

    def refresh_stopped(self):
        """Apply queued edits to confirmed-stopped data, then export a new replica.

        The caller must hold runtime._io_lock across the stopped-state check and
        this call. This is an explicit preparation/configuration operation; the
        background worker never falls back to writing stopped account data.
        """
        self._require_stopped()
        from scripts.console.offline_admin import execute_offline
        from scripts.console_container_snapshot import collect, SnapshotError

        def local_manage(payload):
            self._require_stopped()
            try:
                return asyncio.run(execute_offline(self.paths.astrbot, payload))
            except ValueError as exc:
                code = str(exc)
                raise BridgeError(code, 409 if code == 'revision_conflict' else 400) from None

        def local_fetch(path, query):
            self._require_stopped()
            args = request_args(path, query)
            try:
                return collect(args[0], *([args[1], *map(int, args[2:])] if len(args) > 1 else []),
                               data=self.paths.astrbot)
            except SnapshotError as exc:
                code = str(exc)
                raise BridgeError(code, 409 if code == 'session_changed' else 503) from None

        def local_export():
            self._require_stopped()
            return export_snapshot(self.paths.astrbot)

        with self.lock:
            # Registry targets must exist in the stopped writer configuration
            # before replaying tasks that were created in the local replica.
            self._write_allowed(self.paths.astrbot / CONFIG,
                                self.runtime.registry.allowed(self.account_id))
            before = self.current()
            callbacks = self.remote, self.fetch_remote, self.exporter
            try:
                self.remote, self.fetch_remote, self.exporter = local_manage, local_fetch, local_export
                super().refresh()
                return self.current() != before
            finally:
                self.remote, self.fetch_remote, self.exporter = callbacks
                self.online = False

    def replace_from_stopped(self):
        """Install stopped data after external config edits; never discard a queue.

        The caller must hold runtime._io_lock and confirm this account is stopped.
        """
        self._require_stopped()
        if not self.work_lock.acquire(False):
            raise BridgeError('reader_busy', 409)
        try:
            with self.lock:
                if self.current() and self.state().get('queue'):
                    raise BridgeError('offline_pending', 409)
                self.install(export_snapshot(self.paths.astrbot))
                self.online = False
                return True
        finally:
            self.work_lock.release()

    def sync_allowed(self, allowed):
        """Mirror registry targets into the replica without queuing a settings edit."""
        with self.lock:
            current = self.current()
            if current is None:
                return False
            self._write_allowed(current / 'data' / CONFIG, allowed)
            return True

    @staticmethod
    def _write_allowed(path, allowed):
        config = json.loads(path.read_text('utf-8-sig'))
        config.update(native_enabled=True, native_allowed_group_ids=list(allowed['groups']),
                      native_allowed_private_ids=list(allowed['private_ids']))
        # These registry-owned fields are outside ConsoleAdmin.config_version.
        atomic_json(path, config)

    def recover(self, payload):
        if payload.get('action') != 'use_runtime':
            return super().recover(payload)
        if payload.get('confirm') is not True:
            raise BridgeError('invalid_action', 400)
        with self.runtime._io_lock:
            if self.runtime.status().get('account_id') == self.account_id:
                with self.runtime.io(self.account_id):
                    result = super().recover(payload)
            else:
                self._require_stopped()
                # Explicit recovery archives the replica and its rejected queue;
                # it does not replay that queue against stopped authoritative data.
                with self.lock:
                    previous = self.exporter
                    def local_export():
                        self._require_stopped()
                        self._write_allowed(self.paths.astrbot / CONFIG,
                                            self.runtime.registry.allowed(self.account_id))
                        return export_snapshot(self.paths.astrbot)
                    try:
                        self.exporter = local_export
                        result = super().recover(payload)
                    finally:
                        self.exporter = previous
                        self.online = False
            # Base recovery publishes directly rather than calling install().
            with self.lock:
                self.stale_path.unlink(missing_ok=True)
                self.sync_allowed(self.runtime.registry.allowed(self.account_id))
                return {**result, **self.status()}
