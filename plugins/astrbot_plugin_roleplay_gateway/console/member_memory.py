"""Read-only console projection and same-transaction recovery of member state."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from ..memory_store import MemoryInput
from ..member_memory import _fingerprint


def speaker_key(sender):
    return hashlib.sha256(str(sender).encode()).hexdigest()[:24] if sender else ''


def read_member_view(history_path, namespace):
    path = Path(history_path)
    sidecar = path.with_name(path.name + '.members.sqlite3')
    result = {'settings': {'enabled': False, 'interval': 20, 'revision': 0, 'last_error': ''}, 'entries': []}
    if not sidecar.exists():
        return result
    with closing(sqlite3.connect(sidecar.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        row = db.execute('SELECT payload FROM member_state WHERE namespace=?', (json.dumps(namespace.values),)).fetchone()
        if row is None:
            return result
        state = json.loads(row[0])
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        where = 'platform_id=? AND kind=? AND peer_id=? AND persona_id=?'
        ns = db.execute(f'SELECT epoch FROM memory_namespaces WHERE {where}', namespace.values).fetchone()
        if ns is None:
            result['settings'] = {key: state.get(key, result['settings'].get(key)) for key in result['settings']}
            return result
        records = db.execute(f'SELECT inputs_json FROM memory_turns WHERE {where} AND epoch=?', (*namespace.values, ns[0]))
        inputs = [MemoryInput(**item) for row in records for item in json.loads(row[0])]
    actual = {item.message_id: _fingerprint(item) for item in inputs}
    names = {item.sender_id: (item.display_name if item.display_name != item.sender_id else '用户 ••••'+item.sender_id[-4:]) for item in inputs}
    result['settings'] = {key: state.get(key, result['settings'].get(key)) for key in result['settings']}
    result['entries'] = [{'id': entry['id'], 'ownerId': speaker_key(entry['owner_id']),
        'ownerLabel': names.get(entry['owner_id'], '群核心记忆' if not entry['owner_id'] else '用户 ••••'+entry['owner_id'][-4:]),
        'content': entry['content'], 'kind': entry['kind'], 'revision': entry['revision']}
        for entry in state.get('entries', []) if all(actual.get(source) == state.get('fingerprints', {}).get(source)
                                                  for source in entry['sources'])]
    return result


def attach_members(db, history_path):
    path = Path(history_path).with_name(Path(history_path).name + '.members.sqlite3')
    if not path.exists():
        return False
    if 'members' not in {row[1] for row in db.execute('PRAGMA database_list')}:
        db.execute('ATTACH DATABASE ? AS members', (str(path.resolve()),))
    return True


def member_backup(db, namespace):
    row = db.execute('SELECT payload FROM members.member_state WHERE namespace=?', (json.dumps(namespace.values),)).fetchone()
    return json.loads(row[0]) if row else None


def replace_members(db, namespace, state, *, epoch, sequence, clear=False):
    key = json.dumps(namespace.values)
    if state is None:
        db.execute('DELETE FROM members.member_state WHERE namespace=?', (key,))
        return
    required = {'enabled', 'interval', 'watermark', 'revision', 'last_error', 'entries', 'exclusions', 'fingerprints', 'epoch', 'segmented', 'retry_after'}
    if not isinstance(state, dict) or set(state) != required or type(state['revision']) is not int or not isinstance(state['entries'], list):
        raise ValueError('invalid_member_backup')
    state = json.loads(json.dumps(state))
    state.update(epoch=epoch, revision=state['revision']+1, segmented=False, retry_after=0)
    if clear:
        state.update(entries=[], fingerprints={}, watermark=sequence, last_error='')
    db.execute('INSERT OR REPLACE INTO members.member_state(namespace,payload) VALUES (?,?)',
               (key, json.dumps(state, ensure_ascii=False)))
