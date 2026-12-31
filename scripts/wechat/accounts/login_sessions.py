"""On-demand, read-only WeChat identities; no bridge configuration is required.

The console uses a short-lived native Python subprocess so helper imports never
enter the console runtime. Only IDs, optional display names and PIDs leave it.
"""
from __future__ import annotations

import contextlib
import ctypes
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
HELPERS = (
    'helper-native-42157-study', 'helper-native-42053-study',
    'helper-native-42012-study', 'helper-native-voice-upstream',
    'helper-native-upstream',
)
REASONS = frozenset({
    'unsupported_platform', 'native_runtime_missing', 'native_helper_missing',
    'native_helper_unavailable', 'login_sessions_timeout',
    'login_sessions_unavailable', 'wechat_process_not_found',
    'account_not_ready', 'account_read_failed',
})


def _empty(reason):
    return {'sessions': [], 'reason': reason}


def _display_name(value):
    """Project only a usable nickname, never a registry label or a fallback."""
    if (not isinstance(value, str) or len(value) > 64
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    return value.strip() or None


def _helper_root():
    for name in HELPERS:
        root = ROOT / 'work' / name
        if ((root / 'native/run_selftest.py').is_file()
                and (root / 'wxbot_framework/account.py').is_file()
                and (root / 'wxbot_framework/native_profiles.py').is_file()):
            return root
    return None


def _read_session(native, account, pid):
    # QUERY_INFORMATION | VM_READ only. Never allocate/write remote memory,
    # create a remote thread, inject a DLL, or open a receive channel.
    handle = native.K.OpenProcess(0x410, False, pid)
    if not handle:
        raise OSError('account_read_failed')
    try:
        core = native.modules(pid).get('weixin.dll')
        if not core:
            return None
        base = core[0]

        def read(address, size):
            if type(size) is not int or not 0 < size <= 1024:
                raise ValueError('account_read_failed')
            buffer = ctypes.create_string_buffer(size)
            count = ctypes.c_size_t()
            if (not native.K.ReadProcessMemory(handle, address, buffer, size,
                                               ctypes.byref(count))
                    or count.value != size):
                raise OSError('account_read_failed')
            return buffer.raw

        self_id = account.read_current_account(read, base)
        if not self_id:
            return None
        self_id = account.validate_account(self_id)
        session = {'self_id': self_id, 'pid': pid}
        profile_reader = getattr(account, 'read_current_profile', None)
        if callable(profile_reader):
            try:
                profile = profile_reader(read, base)
            except Exception:
                # A nickname is optional; its failure must not hide an otherwise
                # valid identity. The final identity read still rejects switches.
                profile = None
            if isinstance(profile, dict) and profile.get('wxid') == self_id:
                name = _display_name(profile.get('name'))
                if name is not None:
                    session['display_name'] = name
        # This reader has no evidenced avatar source. Do not guess an offset,
        # fetch a remote image, or attach an unrelated local picture.
        # Do not pair a previous account ID with a name read during a switch.
        if account.read_current_account(read, base) != self_id:
            return None
        return session
    finally:
        native.K.CloseHandle(handle)


def _detect():
    """Called only inside the subprocess, never by a polling worker."""
    if sys.platform != 'win32':
        return _empty('unsupported_platform')
    root = _helper_root()
    if root is None:
        return _empty('native_helper_missing')
    sys.path[:0] = [str(root / 'native'), str(root)]
    try:
        # These modules define the read-only process enumeration and checked
        # account object chain. Their run/listen/send functions are never used.
        native = importlib.import_module('run_selftest')
        account = importlib.import_module('wxbot_framework.account')
    except Exception:
        return _empty('native_helper_unavailable')
    try:
        pids = sorted({pid for pid in native.wechat_candidates()
                       if type(pid) is int and pid > 0})
    except Exception:
        return _empty('login_sessions_unavailable')
    if not pids:
        return _empty('wechat_process_not_found')
    sessions = []
    failed = False
    for pid in pids:
        try:
            session = _read_session(native, account, pid)
        except Exception:
            failed = True
            continue
        if session is not None:
            sessions.append(session)
    if sessions:
        return {'sessions': sessions}
    return _empty('account_read_failed' if failed else 'account_not_ready')


def list_login_sessions(registry):
    """Return current identities plus matching active registry IDs, without writes."""
    if sys.platform != 'win32':
        return _empty('unsupported_platform')
    python = ROOT / '.runtime/wechat-native/.venv/Scripts/python.exe'
    if not python.is_file():
        return _empty('native_runtime_missing')
    if _helper_root() is None:
        return _empty('native_helper_missing')
    try:
        result = subprocess.run(
            [str(python), '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--detect'],
            cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if result.returncode:
            return _empty('login_sessions_unavailable')
        report = json.loads(result.stdout.decode('utf-8'))
        if not isinstance(report, dict) or not isinstance(report.get('sessions'), list):
            return _empty('login_sessions_unavailable')
        registered = {row['self_id']: row['id'] for row in registry.list_accounts()}
        sessions = []
        for item in report['sessions']:
            if not isinstance(item, dict):
                return _empty('login_sessions_unavailable')
            self_id, pid = item.get('self_id'), item.get('pid')
            if (not isinstance(self_id, str) or not 1 <= len(self_id) <= 128
                    or any(ord(char) < 32 for char in self_id)
                    or type(pid) is not int or pid <= 0):
                return _empty('login_sessions_unavailable')
            session = {'self_id': self_id, 'pid': pid,
                       'registered_account_id': registered.get(self_id)}
            name = _display_name(item.get('display_name'))
            if name is not None:
                session['display_name'] = name
            sessions.append(session)
        if sessions:
            return {'sessions': sessions}
        reason = report.get('reason')
        return _empty(reason if reason in REASONS else 'login_sessions_unavailable')
    except subprocess.TimeoutExpired:
        return _empty('login_sessions_timeout')
    except (OSError, ValueError, TypeError):
        return _empty('login_sessions_unavailable')


def main():
    if sys.argv[1:] != ['--detect']:
        report = _empty('login_sessions_unavailable')
    else:
        # Keep third-party diagnostics out of the public JSON channel; never
        # return exception text, local paths, credentials, or message content.
        with open(os.devnull, 'w', encoding='utf-8') as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                try:
                    report = _detect()
                except Exception:
                    report = _empty('login_sessions_unavailable')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
