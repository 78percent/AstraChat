"""Explicitly started Windows-to-AstrBot bridge; never auto-reconnect or reload.

Receive polling, channel cleanup and BridgeGuard ownership stay on one OS thread.
With images enabled, a bounded worker serializes downloads and sends using the
DLL's independent operation scheduler. Cleanup drains it before unloading.
CLI output and status files contain static diagnostics only.
"""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import signal
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.wechat.native.files import atomic_json as atomic_status
from scripts.wechat.native.bridge_core import (
    BridgeCore, BridgeError, BridgeJournal, BridgeSettings, decode_frame, handshake_ack,
    _identifier, person,
)
from scripts.wechat_native_transport import TransportError

CONFIG = ROOT / "config/wechat-native-bridge.local.json"
DATA = ROOT / "runtime/wechat-native"
UPSTREAM = ROOT / "work/helper-native-upstream"


def read_image_enabled(path=None):
    """Read only the plugin's public image switch; never return other settings."""
    path = Path(path) if path is not None else ROOT / 'runtime/astrbot/config/astrbot_plugin_roleplay_gateway_config.json'
    try:
        if path.stat().st_size > 1024 * 1024:
            return None
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        vision = value.get('vision', {}) if isinstance(value, dict) else {}
        enabled = vision.get('enabled') if isinstance(vision, dict) else None
        return enabled if type(enabled) is bool else None
    except (OSError, ValueError, UnicodeError):
        return None


def load_settings(path=CONFIG):
    try:
        if Path(path).stat().st_size > 65536:
            raise BridgeError("config_too_large")
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise BridgeError("config_unavailable") from None
    return BridgeSettings.parse(raw)



@contextlib.contextmanager
def single_bridge(path):
    """The local run marker and SQLite are owned by only one host process."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise BridgeError("bridge_already_running") from None
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise BridgeError("bridge_already_running") from None
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)


def default_transport(settings):
    from scripts.wechat_native_transport import (
        NativeTransport,
        VOICE_COMMIT,
        WECHAT42012_COMMIT,
        WECHAT42053_COMMIT,
        WECHAT42157_COMMIT,
    )
    if settings.upstream_commit == WECHAT42157_COMMIT:
        upstream = ROOT / "work/helper-native-42157-study"
    elif settings.upstream_commit == WECHAT42053_COMMIT:
        upstream = ROOT / "work/helper-native-42053-study"
    elif settings.upstream_commit == WECHAT42012_COMMIT:
        upstream = ROOT / "work/helper-native-42012-study"
    else:
        upstream = ROOT / "work/helper-native-voice-upstream" if settings.upstream_commit == VOICE_COMMIT else UPSTREAM
    return NativeTransport(upstream, expected_self=settings.expected_self,
                           commit=settings.upstream_commit, private_peer=settings.private_peer,
                           private_peers=settings.private_peers)


def default_voice(core):
    from scripts.wechat.native.bridge_core import VOICE_COMMITS
    if core.settings.upstream_commit not in VOICE_COMMITS:
        return None
    from scripts.wechat.voice.bridge import VoiceBridge
    from scripts.wechat.voice.runtime import VoiceRuntime
    directory = getattr(core, 'directory', None)
    runtime = (VoiceRuntime(directory / 'voice-config.json', directory=directory / 'voice')
               if core.settings.account_id and directory is not None else VoiceRuntime())
    return VoiceBridge(core, runtime)


def default_connect(*args, **kwargs):
    # Lazy import keeps offline policy tests independent of this dependency.
    from websockets.sync.client import connect
    return connect(*args, **kwargs)


def check(settings, *, transport_factory=default_transport):
    transport = transport_factory(settings)
    report = transport.preflight()
    if transport.self_id != settings.expected_self:
        raise BridgeError("account_binding_changed")
    return {"mode": "check", "ready": report.get("ready") is True,
            "enabled": settings.enabled, "native_module_loaded": False}


def recover(settings, *, directory=DATA, transport_factory=default_transport,
            wall=time.time, write_status=atomic_status):
    """Explicit recovery after clean preflight; never unload, edit ledger or resend."""
    directory = Path(directory)
    status_path = directory / "bridge-status.json"
    with single_bridge(directory / "bridge.lock"):
        try:
            previous = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise BridgeError("previous_status_unreadable") from None
        if not isinstance(previous, dict):
            raise BridgeError("previous_status_unreadable")
        verified = check(settings, transport_factory=transport_factory)
        if verified.get("ready") is not True:
            raise BridgeError("recovery_preflight_not_ready")
        # NativeTransport.preflight rejects any existing bridge and verifies the
        # fixed source, DLLs, current process/core and expected logged-in account.
        previous.update(stage="stopped", reason="recovered_after_clean_preflight",
                        cleanup_required=False, manual_recovery_required=False,
                        native_pending=False, connected=False, updated_at=wall())
        write_status(status_path, previous)
        return {"mode": "recover", "stage": "stopped", "reason": "recovered_after_clean_preflight",
                "cleanup_required": False, "manual_recovery_required": False,
                "native_module_loaded": False, "ledger_unchanged": True}


def _previous_run(path):
    if not path.exists():
        return
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BridgeError("previous_status_unreadable") from None
    if (not isinstance(previous, dict) or previous.get("cleanup_required") is not False
            or previous.get("manual_recovery_required") is not False):
        raise BridgeError("previous_native_session_unresolved")


def run_bridge(settings, *, directory=DATA, transport_factory=default_transport,
               connector=default_connect, stop=None, wall=time.time,
               monotonic=time.monotonic, sleep=time.sleep, write_status=atomic_status,
               max_cycles=None, voice_factory=default_voice, image_enabled_reader=None):
    """Dependency-injected loop. Tests supply fake transport and fake websocket."""
    if not settings.enabled:
        raise BridgeError("bridge_disabled")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stop = stop if stop is not None else threading.Event()
    status_path, sentinel = directory / "bridge-status.json", directory / "bridge.stop"
    with single_bridge(directory / "bridge.lock"):
        _previous_run(status_path)
        report = {"version": 1, "stage": "starting", "reason": "starting",
                  "cleanup_required": False, "manual_recovery_required": False,
                  "native_pending": False, "connected": False, "counts": {}}
        transport, ws, journal, core = None, None, None, None
        voice = scheduled = images = operations = None
        pending_dispatches = {}
        cancelled_dispatches = set()
        permission_revision = sent_revision = acknowledged_revision = ''
        discovered = {}
        status_broken = False
        normal_stop = False
        started_intent = False
        native_owner = threading.get_ident()
        def native(method, *args):
            if threading.get_ident() != native_owner:
                raise BridgeError("native_thread_changed")
            return method(*args)
        def save(stage, reason):
            report.update(stage=stage, reason=reason, updated_at=wall())
            if core is not None:
                report["counts"] = dict(core.counts)
                report["ack_results"] = dict(core.ack_results)
                report["last_ack"] = core.last_ack
                report["last_event"] = core.last_event
            if voice is not None:
                report["voice"] = {**voice.runtime.status(), "counts": dict(voice.counts),
                                   "last_input": dict(voice.last_input)}
            if images is not None:
                report['images'] = dict(images.counts)
            write_status(status_path, report)
            if settings.account_id:
                write_status(directory / 'managed-status.json', {
                    'account_id': settings.account_id, 'session_id': settings.session_id,
                    'state': stage, 'connected': report['connected'],
                    'permission_revision': acknowledged_revision, 'reason': reason,
                    'updated_at': report['updated_at'],
                    **{key: report[key] for key in ('cleanup_required', 'native_pending', 'manual_recovery_required')},
                })
        def stopping():
            return stop.is_set() or sentinel.exists()
        def send_frame(frame):
            ws.send(json.dumps(frame, ensure_ascii=False, separators=(",", ":")))
        def poll_checked():
            # Only the pre-poll read-only check can be retried. Keep the same
            # connection; never retry a receive/send with an unknown outcome.
            for delay in (.2, .5, 1.0, 2.0, None):
                if stopping():
                    return None
                try:
                    return native(transport.poll)
                except TransportError as exc:
                    cause = exc.__cause__
                    if (str(exc) != 'runtime_check_failed' or not isinstance(cause, PermissionError)
                            or delay is None or pending_dispatches):
                        raise
                    report['poll_check_retries'] = report.get('poll_check_retries', 0) + 1
                    code = getattr(cause, 'winerror', None)
                    if isinstance(code, int):
                        report['last_check_winerror'] = code
                    sleep(delay)

        permissions_stat = None

        def refresh_permissions():
            nonlocal permission_revision, permissions_stat
            if not settings.account_id or core is None:
                return
            with core.dispatch_gate:
                perm_path = directory / 'permissions.json'
                try:
                    st = perm_path.stat()
                    sig = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
                    if permissions_stat == sig and permission_revision:
                        return
                    value = json.loads(perm_path.read_text(encoding='utf-8-sig'))
                    if (value.get('account_id') != settings.account_id or value.get('session_id') != settings.session_id
                            or not isinstance(value.get('revision'), str) or not value['revision']):
                        raise ValueError()
                    candidate = BridgeSettings.parse({
                        **{key: getattr(core.settings, key) for key in core.settings.__dataclass_fields__},
                        'allowed_rooms': value['groups'], 'private_peers': value['private_ids']})
                    permissions_stat = sig
                except (OSError, ValueError, KeyError, TypeError):
                    permissions_stat = None
                    core.active = False
                    raise BridgeError('permissions_unavailable') from None
                if permission_revision != value['revision']:
                    core.settings = candidate
                    permission_revision = value['revision']
                    transport.private_peers = frozenset(candidate.private_peers)
                    # Retain acknowledgements, but never revive old reply bindings.
                    for mid, event in tuple(core.events.items()):
                        if not core.allows(event['room']):
                            core.revoked_ids.add(mid)
                    for request, pending in tuple(pending_dispatches.items()):
                        if not core.allows(pending[2].room):
                            cancelled_dispatches.add(request)
        def sync_permissions():
            nonlocal sent_revision
            refresh_permissions()
            if voice is not None:
                voice.revoke_disallowed()
            if settings.account_id and sent_revision != permission_revision:
                send_frame({'type': 'permissions', 'session': core.session,
                            'account_id': settings.account_id, 'session_id': settings.session_id,
                            'revision': permission_revision, 'groups': list(core.settings.allowed_rooms),
                            'private_ids': list(core.settings.private_peers)})
                sent_revision = permission_revision
        def discover(raw):
            if (not settings.account_id or type(getattr(raw, 'type', None)) is not int
                    or raw.type not in {1, 3, 34, 43, 47, 49}
                    or _identifier(getattr(raw, 'receiver', None)) != settings.expected_self):
                return
            peer = _identifier(getattr(raw, 'sender', None))
            if not peer or peer == settings.expected_self or (not peer.endswith('@chatroom') and not person(peer)):
                return
            kind = 'group' if peer.endswith('@chatroom') else 'private'
            name = getattr(raw, 'source_name', '')
            if isinstance(name, bytes):
                name = name.decode('utf-8', errors='replace')
            if not isinstance(name, str):
                name = ''
            name = ''.join(char for char in name if ord(char) >= 32).strip()[:200] or None
            existing = discovered.get((kind, peer))
            changed = existing is None or existing.get('source_name') != name
            discovered[(kind, peer)] = {'kind': kind, 'peer_id': peer, 'source_name': name, 'seen_at': wall()}
            if changed:
                write_status(directory / 'discovered.json', {'account_id': settings.account_id,
                             'session_id': settings.session_id, 'conversations': list(discovered.values())})
        try:
            save("starting", "starting")
            if stopping():
                normal_stop = True
                report["reason"] = "stop_requested"
            else:
                transport = transport_factory(settings)
                native(transport.preflight)
                if transport.self_id != settings.expected_self:
                    raise BridgeError("account_binding_changed")
                client_session = uuid.uuid4().hex
                save("connecting", "connecting")
                # Avoid library debug logs accidentally recording authorization or text.
                wire_logger = logging.getLogger("wechat_native_bridge.wire")
                wire_logger.disabled = True
                ws = connector(settings.url,
                               additional_headers={"Authorization": "Bearer " + settings.token},
                               open_timeout=8, close_timeout=2, max_size=16384, max_queue=32,
                               ping_interval=20, ping_timeout=20, logger=wire_logger, proxy=None)
                hello = {"type": "hello", "version": 1, "platform_id": settings.platform_id,
                            "self_id": settings.expected_self, "session": client_session,
                            "capabilities": ["scheduled_text_v1"]}
                if settings.account_id:
                    hello.update(account_id=settings.account_id, session_id=settings.session_id)
                send_frame(hello)
                session = handshake_ack(decode_frame(ws.recv(timeout=8)), client_session)
                if settings.session_id and session != settings.session_id:
                    raise BridgeError('managed_session_mismatch')
                report["connected"] = True
                journal = BridgeJournal(directory / "bridge-ledger.sqlite3")
                core = BridgeCore(settings, journal, session)
                core.directory = directory
                core.refresh_permissions = refresh_permissions
                sync_permissions()
                from scripts.wechat.native.scheduled_bridge import ScheduledBridge
                scheduled = ScheduledBridge(core, directory / 'scheduled-ledger.sqlite3')
                if stopping():
                    normal_stop = True
                    report["reason"] = "stop_requested"
                else:
                    report["cleanup_required"] = True
                    save("loading", "loading")  # Durable marker before the first side effect.
                    started_intent = True
                    native(transport.start)
                    voice = voice_factory(core)
                    if settings.image_enabled:
                        from scripts.wechat.native.image_bridge import ImageBridge, NativeOperations
                        operations = NativeOperations()
                        images = ImageBridge(core, transport, operations)
                    save("running", "ready")
                    heartbeat, cycles = monotonic(), 0
                    image_settings_checked = monotonic() - 1
                    while not stopping():
                        if max_cycles is not None and cycles >= max_cycles:
                            normal_stop = True
                            report["reason"] = "test_cycle_limit"
                            break
                        cycles += 1
                        activity = False
                        sync_permissions()
                        if image_enabled_reader is not None and monotonic() - image_settings_checked >= 1:
                            image_settings_checked = monotonic()
                            flag = image_enabled_reader()
                            from scripts.wechat.native.bridge_core import VOICE_COMMITS
                            if type(flag) is bool and (not flag or settings.upstream_commit in VOICE_COMMITS):
                                core.settings = replace(core.settings, image_enabled=flag)
                                if flag and images is None:
                                    from scripts.wechat.native.image_bridge import ImageBridge, NativeOperations
                                    operations = NativeOperations()
                                    images = ImageBridge(core, transport, operations)
                        for _ in range(32):
                            if stopping():
                                break
                            raw = poll_checked()
                            if raw is None:
                                break
                            activity = True
                            discover(raw)
                            refresh_permissions()
                            if settings.account_id and acknowledged_revision != permission_revision:
                                continue
                            if voice is not None and getattr(raw, "type", None) == 34:
                                voice.observe(raw, wall())
                                continue
                            event = (images.observe(raw, wall()) if images is not None and getattr(raw, 'type', None) == 3
                                     else core.observe(raw, wall()))
                            if event is not None:
                                send_frame(event)
                                core.mark_forwarded(event)
                        if images is not None:
                            for ready in images.poll():
                                send_frame(ready)
                        if voice is not None:
                            events, responses = voice.poll(wall())
                            for event in events:
                                send_frame(event)
                                core.mark_forwarded(event)
                            for response in responses:
                                send_frame(response)
                        for _ in range(32):
                            if stopping():
                                break
                            try:
                                raw_frame = ws.recv(timeout=.01)
                            except TimeoutError:
                                break
                            activity = True
                            frame = decode_frame(raw_frame)
                            if frame.get('type') == 'permissions_ack':
                                if (frame.get('session') != core.session or frame.get('account_id') != settings.account_id
                                        or frame.get('session_id') != settings.session_id):
                                    raise BridgeError('permissions_ack_invalid')
                                if frame.get('revision') == permission_revision:
                                    acknowledged_revision = permission_revision
                                    save('running', 'ready')
                                continue
                            if frame.get("type") == "event_ack":
                                core.acknowledge(frame)
                                continue
                            if voice is not None and frame.get("type") == "prepare_voice":
                                response = voice.prepare(frame, wall())
                                if response is not None:
                                    send_frame(response)
                                continue
                            if voice is not None and frame.get("type") == "cancel_voice":
                                voice.cancel(frame)
                                continue
                            voice_commit = voice is not None and frame.get("type") == "commit_voice"
                            delivery_core = scheduled if frame.get('type') == 'scheduled_send' else core
                            audio = None
                            if voice_commit:
                                prepared, immediate, audio = voice.commit(frame, wall())
                            else:
                                prepared, immediate = delivery_core.prepare(frame, wall())
                            if prepared is None:
                                send_frame(immediate)
                                continue
                            refresh_permissions()
                            if stopping() or not core.allows(prepared.room) or wall() >= prepared.expires_at:
                                send_frame(delivery_core.cancel_before_dispatch(prepared))
                                continue
                            # Intention is already fsynced by SQLite. Never cancel this call.
                            core.counts["dispatches"] += 1
                            if operations is not None:
                                def dispatch(item=prepared, captured_audio=audio):
                                    # The physical native scheduler is shared by image
                                    # download and send. Queuing never extends permission.
                                    with core.dispatch_gate:
                                        refresh_permissions()
                                        if (stopping() or item.request_id in cancelled_dispatches or item.reply_to in core.revoked_ids
                                                or not core.allows(item.room) or wall() >= item.expires_at):
                                            return None
                                        if captured_audio is not None:
                                            return transport.send_voice(item.room, captured_audio['path'], captured_audio['duration_ms'])
                                        return transport.send(item.room, item.text)
                                try:
                                    future = operations.submit(dispatch)
                                except BridgeError:
                                    send_frame(delivery_core.cancel_before_dispatch(prepared))
                                    continue
                                pending_dispatches[prepared.request_id] = (future, delivery_core, prepared, audio, frame, voice_commit)
                                continue
                            try:
                                with core.dispatch_gate:
                                    refresh_permissions()
                                    if stopping() or not core.allows(prepared.room):
                                        send_frame(delivery_core.cancel_before_dispatch(prepared))
                                        continue
                                    if audio is not None:
                                        outcome = native(transport.send_voice, prepared.room,
                                                         audio["path"], audio["duration_ms"])
                                    else:
                                        outcome = native(transport.send, prepared.room, prepared.text)
                            except BaseException as error:
                                result = delivery_core.complete(prepared, None, transport.pid)
                                try:
                                    send_frame(result)
                                except Exception:
                                    pass
                                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                                    raise
                                raise BridgeError("native_send_unknown") from error
                            result = (voice.completed(prepared, outcome, transport.pid, audio)
                                      if voice_commit else delivery_core.complete(prepared, outcome, transport.pid))
                            send_frame(result)
                            if voice_commit:
                                voice.release(frame)
                            if result["status"] == "unknown":
                                raise BridgeError("native_completion_unverified")
                        for request_id, pending in tuple(pending_dispatches.items()):
                            future, delivery_core, prepared, audio, frame, voice_commit = pending
                            if not future.done():
                                continue
                            del pending_dispatches[request_id]
                            try:
                                outcome = future.result()
                            except BaseException as error:
                                send_frame(delivery_core.complete(prepared, None, transport.pid))
                                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                                    raise
                                raise BridgeError('native_send_unknown') from error
                            if outcome is None:
                                result = delivery_core.cancel_before_dispatch(prepared)
                            else:
                                result = (voice.completed(prepared, outcome, transport.pid, audio)
                                          if voice_commit else delivery_core.complete(prepared, outcome, transport.pid))
                            send_frame(result)
                            if voice_commit:
                                voice.release(frame)
                            if result['status'] == 'unknown':
                                raise BridgeError('native_completion_unverified')
                        if monotonic() - heartbeat >= 5:
                            save("running", "ready")
                            heartbeat = monotonic()
                        if not activity:
                            sleep(.1)
                    if stopping():
                        normal_stop = True
                        report["reason"] = "stop_requested"
        except BridgeError as error:
            # All BridgeError values originate from static diagnostic constants here/core.
            report["reason"] = str(error)
        except KeyboardInterrupt:
            if getattr(transport, "pending", False):
                normal_stop = False
                report["reason"] = "native_execution_unknown"
            else:
                normal_stop = True
                report["reason"] = "stop_requested"
        except Exception as error:
            # TransportError contains our static diagnostic codes, not remote
            # exception messages. Keep the cause so migration/runtime failures
            # are actionable instead of collapsing every disconnect to one code.
            report["reason"] = str(error) if isinstance(error, TransportError) else "bridge_operation_failed"
            # Static type and code location diagnose disconnects without
            # exposing exception messages, credentials or conversation data.
            report["error_type"] = type(error).__name__
            cause = error.__cause__
            if cause is not None:
                report["error_cause_type"] = type(cause).__name__
                if isinstance(getattr(cause, "winerror", None), int):
                    report["error_winerror"] = cause.winerror
                cause_trace = cause.__traceback__
                while cause_trace is not None and cause_trace.tb_next is not None:
                    cause_trace = cause_trace.tb_next
                if cause_trace is not None:
                    report["error_cause_location"] = f"{cause_trace.tb_frame.f_code.co_name}:{cause_trace.tb_lineno}"
            trace = error.__traceback__
            while trace is not None and trace.tb_next is not None:
                trace = trace.tb_next
            if trace is not None:
                report["error_location"] = f"{trace.tb_frame.f_code.co_name}:{trace.tb_lineno}"
        finally:
            if core is not None:
                with core.dispatch_gate:
                    core.active = False
            if operations is not None:
                # Never unload a DLL while an independent remote task may own it.
                if not operations.close():
                    transport.pending = True
                    report['reason'] = 'native_operation_drain_timeout'
                    normal_stop = False
                for pending in pending_dispatches.values():
                    future, delivery_core, prepared, audio, frame, voice_commit = pending
                    if not future.done():
                        continue
                    try:
                        outcome = None if future.cancelled() else future.result()
                        result = (delivery_core.cancel_before_dispatch(prepared) if outcome is None else
                                  voice.completed(prepared, outcome, transport.pid, audio) if voice_commit else
                                  delivery_core.complete(prepared, outcome, transport.pid))
                    except BaseException:
                        result = delivery_core.complete(prepared, None, transport.pid)
                    if result['status'] == 'unknown':
                        normal_stop = False
                        report['reason'] = 'native_send_unknown'
                    elif voice_commit:
                        voice.release(frame)
                    try:
                        send_frame(result)
                    except Exception:
                        pass
            if voice is not None:
                try:
                    voice.runtime.close()
                except Exception:
                    report["reason"] = "voice_shutdown_failed"
                    normal_stop = False
            if transport is not None:
                try:
                    cleanup = native(transport.close)
                    clean = (isinstance(cleanup, dict) and cleanup.get("state") == "CLEAN"
                             and cleanup.get("dll_unloaded") is True)
                    report["cleanup_required"] = not clean
                    report["manual_recovery_required"] = not clean
                    report["native_pending"] = bool(transport.pending)
                except BaseException:
                    report["cleanup_required"] = started_intent
                    report["manual_recovery_required"] = started_intent
                    report["native_pending"] = bool(getattr(transport, "pending", False))
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
            report["connected"] = False
            if scheduled is not None:
                scheduled.close()
            if journal is not None:
                try:
                    journal.close()
                except Exception:
                    report["reason"] = "journal_close_failed"
                    normal_stop = False
            stage = "stopped" if normal_stop else "failed"
            if report["manual_recovery_required"]:
                stage = "unknown"
            try:
                save(stage, report["reason"])
            except BaseException:
                status_broken = True
            if status_broken:
                report["stage"] = "failed"
                report["reason"] = "status_write_failed"
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local native WeChat bridge (explicit start only)")
    parser.add_argument("--mode", choices=("check", "run", "recover"), default="check")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--account-id', default='')
    parser.add_argument('--session-id', default='')
    args = parser.parse_args(argv)
    stop = threading.Event()
    # A signal requests a stop; it must never interrupt an outstanding native call.
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        number = getattr(signal, name, None)
        if number is not None:
            signal.signal(number, lambda *_: stop.set())
    try:
        settings = load_settings(args.config)
        if args.account_id or args.session_id:
            settings = replace(settings, account_id=args.account_id or settings.account_id,
                               session_id=args.session_id or settings.session_id)
        if settings.account_id and not settings.session_id:
            raise BridgeError('managed_session_required')
        if args.mode == "check":
            report = check(settings)
        elif args.mode == "recover":
            report = recover(settings, directory=args.data)
        else:
            image_config = args.data.parent / 'astrbot/config/astrbot_plugin_roleplay_gateway_config.json'
            reader = (lambda: read_image_enabled(image_config)) if settings.account_id else read_image_enabled
            report = run_bridge(settings, directory=args.data, stop=stop, image_enabled_reader=reader)
    except (BridgeError, TransportError) as error:
        report = {"stage": "failed", "reason": str(error)}
    except BaseException:
        report = {"stage": "failed", "reason": "bridge_setup_failed"}
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report.get("ready") is True or report.get("stage") == "stopped" else 1


if __name__ == "__main__":
    raise SystemExit(main())
