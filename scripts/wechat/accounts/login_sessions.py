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
import struct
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
    'contact_cache_unavailable', 'expected_account_not_logged_in',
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


def _native_python():
    bundled = ROOT / '.runtime/wechat-native/.venv/Scripts/python.exe'
    if bundled.is_file():
        return bundled
    try:
        import pefile  # noqa: F401
        return Path(sys.executable)
    except Exception:
        return None


def _scan_contacts_for_pid(native, account, contacts_mod, pid, expected_self=None):
    # QUERY_INFORMATION | VM_READ only. Never allocate/write remote memory,
    # create a remote thread, inject a DLL, or open a receive channel.
    from plugins.astrbot_plugin_roleplay_gateway.gate import native_group_id, native_person_id
    from wxbot_framework.native_profiles import select_memory_profile

    handle = native.K.OpenProcess(0x410, False, pid)
    if not handle:
        raise OSError('account_read_failed')
    try:
        core = native.modules(pid).get('weixin.dll')
        if not core:
            return None
        base = core[0]

        def read(address, size):
            if type(size) is not int or not 0 < size <= 1024 * 1024:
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
        if expected_self and self_id != expected_self:
            return None
        profile = select_memory_profile(read, base)
        if profile is None:
            return None
        reader = contacts_mod._DirectoryReader(read)
        _, cache = contacts_mod._directory_cache(reader, base, profile.rva)
        items = []
        seen = set()
        for key, record in contacts_mod._directory_records(reader, cache):
            deleted, flags = struct.unpack('<II', reader.read(record + 0x68, 8))
            if key == self_id:
                continue
            if key.endswith('@chatroom'):
                if native_group_id(key) is None:
                    continue
                kind = 'group'
            else:
                if deleted or not (flags & 1) or native_person_id(key) is None:
                    continue
                kind = 'private'
            if (kind, key) in seen:
                continue
            seen.add((kind, key))
            remark = ''
            nickname = ''
            try:
                remark = reader.string(record + 0x78, 256)
            except (OSError, ValueError, struct.error):
                pass
            try:
                nickname = reader.string(record + 0xD8, 256)
            except (OSError, ValueError, struct.error):
                pass
            label = _display_name(remark) or _display_name(nickname) or key
            items.append({'kind': kind, 'peer_id': key, 'name': label})
        reader.verify()
        if account.read_current_account(read, base) != self_id:
            return None
        items.sort(key=lambda row: (row['kind'], (row['name'] or row['peer_id']).casefold()))
        return {'self_id': self_id, 'contacts': items}
    finally:
        native.K.CloseHandle(handle)


def _detect_contacts(expected_self=None):
    """On-demand, strictly read-only WeChat ContactCache scan in subprocess."""
    if sys.platform != 'win32':
        return {'contacts': [], 'reason': 'unsupported_platform'}
    root = _helper_root()
    if root is None:
        return {'contacts': [], 'reason': 'native_helper_missing'}
    sys.path[:0] = [str(root / 'native'), str(root)]
    try:
        native = importlib.import_module('run_selftest')
        account = importlib.import_module('wxbot_framework.account')
        contacts_mod = importlib.import_module('wxbot_framework.contacts')
    except Exception:
        return {'contacts': [], 'reason': 'native_helper_unavailable'}
    try:
        pids = sorted({pid for pid in native.wechat_candidates()
                       if type(pid) is int and pid > 0})
    except Exception:
        return {'contacts': [], 'reason': 'login_sessions_unavailable'}
    if not pids:
        return {'contacts': [], 'reason': 'wechat_process_not_found'}
    found_any_session = False
    failed = False
    for pid in pids:
        try:
            result = _scan_contacts_for_pid(native, account, contacts_mod, pid, expected_self=expected_self)
        except Exception:
            failed = True
            continue
        if result is not None:
            return {'contacts': result['contacts'], 'self_id': result['self_id'], 'reason': None}
        found_any_session = True
    if expected_self and found_any_session:
        return {'contacts': [], 'reason': 'expected_account_not_logged_in'}
    return {'contacts': [], 'reason': 'contact_cache_unavailable' if failed else 'account_not_ready'}


def scan_wechat_contacts(expected_self=None):
    """Read real WeChat friends and groups from memory on demand (read-only)."""
    if sys.platform != 'win32':
        return {'contacts': [], 'reason': 'unsupported_platform'}
    python = _native_python()
    if python is None:
        return {'contacts': [], 'reason': 'native_runtime_missing'}
    if _helper_root() is None:
        return {'contacts': [], 'reason': 'native_helper_missing'}
    args = [str(python), '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--scan-contacts']
    if isinstance(expected_self, str) and expected_self.strip():
        args.append(expected_self.strip())
    try:
        result = subprocess.run(
            args, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if result.returncode:
            return {'contacts': [], 'reason': 'contact_cache_unavailable'}
        report = json.loads(result.stdout.decode('utf-8'))
        if not isinstance(report, dict) or not isinstance(report.get('contacts'), list):
            return {'contacts': [], 'reason': 'contact_cache_unavailable'}
        cleaned = []
        for item in report['contacts']:
            if not isinstance(item, dict):
                continue
            kind, peer_id = item.get('kind'), item.get('peer_id')
            if kind not in ('private', 'group') or not isinstance(peer_id, str) or not 1 <= len(peer_id) <= 128:
                continue
            name = _display_name(item.get('name')) or peer_id
            cleaned.append({'kind': kind, 'peer_id': peer_id, 'name': name})
        reason = report.get('reason')
        return {'contacts': cleaned, 'reason': reason if reason in REASONS else None}
    except subprocess.TimeoutExpired:
        return {'contacts': [], 'reason': 'login_sessions_timeout'}
    except (OSError, ValueError, TypeError):
        return {'contacts': [], 'reason': 'contact_cache_unavailable'}


def list_login_sessions(registry):
    """Return current identities plus matching active registry IDs, without writes."""
    if sys.platform != 'win32':
        return _empty('unsupported_platform')
    python = _native_python()
    if python is None:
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
    if sys.argv[1:] == ['--detect']:
        with open(os.devnull, 'w', encoding='utf-8') as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                try:
                    report = _detect()
                except Exception:
                    report = _empty('login_sessions_unavailable')
    elif len(sys.argv) in (2, 3) and sys.argv[1] == '--scan-contacts':
        expected = sys.argv[2] if len(sys.argv) == 3 else None
        with open(os.devnull, 'w', encoding='utf-8') as quiet:
            with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
                try:
                    report = _detect_contacts(expected)
                except Exception:
                    report = {'contacts': [], 'reason': 'contact_cache_unavailable'}
    else:
        report = _empty('login_sessions_unavailable')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
