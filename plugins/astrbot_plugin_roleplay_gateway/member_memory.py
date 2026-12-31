"""Durable member deltas in a sidecar, checked against the actual history DB.

Network work never runs in a transaction. Source IDs always identify real input
messages; the empty owner denotes the group. Manual core summary is read only.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid

from .context_budget import estimate_tokens
from .memory_store import MemoryInput, MemoryReply, MemoryStore, Namespace, StoredTurn, _offload


@dataclass(frozen=True)
class MemorySettings:
    enabled: bool = False
    interval: int = 20
    watermark: int = 0
    completed_rounds: int = 0
    revision: int = 0
    last_error: str = ''


@dataclass(frozen=True)
class MemoryEntry:
    id: str
    owner_id: str
    content: str
    kind: str
    sources: tuple[str, ...]
    revision: int
    tags: tuple[str, ...] = ()
    evidence: str = 'fact'
    created_at: float = 0
    confirmed_at: float = 0
    valid_until: float | None = None


@dataclass(frozen=True)
class SummaryInput:
    namespace: Namespace
    epoch: int
    history_revision: int
    revision: int
    watermark: int
    end_sequence: int
    turns: tuple[StoredTurn, ...]
    entries: tuple[MemoryEntry, ...]
    summary: str
    completed_rounds: int
    source_fingerprints: tuple[tuple[str, str], ...]
    range_end_sequence: int


def _fingerprint(item):
    return hashlib.sha256(json.dumps(asdict(item), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _entry(value):
    value = dict(value)
    value['sources'] = tuple(value['sources'])
    value['tags'] = tuple(value.get('tags', ()))
    return MemoryEntry(**value)


class MemberMemoryStore:
    def __init__(self, history: MemoryStore):
        self.history = history
        self.path = history.path.with_name(history.path.name + '.members.sqlite3')
        self._lock = threading.Lock()
        self._opened = False
        self._conn: sqlite3.Connection | None = None

    def _open_conn(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None, check_same_thread=False)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA busy_timeout=5000')
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS member_state (namespace TEXT PRIMARY KEY, payload TEXT NOT NULL)')
            db.execute('ATTACH DATABASE ? AS history', (str(self.history.path.resolve()),))
            return db
        except BaseException:
            db.close()
            raise

    def _db(self) -> sqlite3.Connection:
        if not self._opened:
            raise RuntimeError('member_memory_closed')
        if self._conn is None:
            self._conn = self._open_conn()
        return self._conn

    async def open(self):
        def work():
            with self._lock:
                if self._conn is None:
                    self._conn = self._open_conn()
                self._opened = True
        await _offload(work)

    async def close(self):
        def work():
            with self._lock:
                self._opened = False
                if self._conn is not None:
                    try:
                        self._conn.close()
                    finally:
                        self._conn = None
        await _offload(work)

    @staticmethod
    def _default_state(epoch=0):
        return dict(enabled=False, interval=20, watermark=0, revision=0, last_error='',
                    entries=[], exclusions=[], fingerprints={}, epoch=epoch, segmented=False, retry_after=0)

    @staticmethod
    def _history_row(db, namespace):
        where = 'platform_id=? AND kind=? AND peer_id=? AND persona_id=?'
        return db.execute(f'SELECT * FROM history.memory_namespaces WHERE {where}', namespace.values).fetchone()

    @staticmethod
    def _history_turns(db, namespace, epoch):
        where = 'platform_id=? AND kind=? AND peer_id=? AND persona_id=?'
        return tuple(StoredTurn(r['sequence'], r['batch_id'], r['persona_revision'],
            tuple(MemoryInput(**v) for v in json.loads(r['inputs_json'])),
            tuple(MemoryReply(**v) for v in json.loads(r['replies_json'])), bool(r['complete']))
            for r in db.execute(f'SELECT * FROM history.memory_turns WHERE {where} AND epoch=? ORDER BY sequence',
                (*namespace.values, epoch)))

    @classmethod
    def _history(cls, db, namespace):
        row = cls._history_row(db, namespace)
        if row is None:
            return {'epoch': 0, 'last_sequence': 0, 'summary': '', 'summary_revision': 0}, ()
        return row, cls._history_turns(db, namespace, row['epoch'])

    @staticmethod
    def _prune_entries(state, row, turns):
        epoch = row['epoch']
        if not state['entries'] and state['epoch'] == epoch:
            return False
        actual = {i.message_id: _fingerprint(i) for t in turns for i in t.inputs} if state['entries'] else {}
        survivors = [e for e in state['entries'] if all(
            actual.get(source) == state['fingerprints'].get(source) for source in e['sources'])]
        if len(survivors) != len(state['entries']) or state['epoch'] != epoch:
            state['entries'] = survivors
            state['epoch'] = epoch
            state['revision'] += 1
            state['segmented'] = False
            return True
        return False

    async def _run(self, namespace, action, *, read_only=False, need_turns=True):
        if not isinstance(namespace, Namespace):
            raise ValueError('invalid_memory_namespace')
        if not read_only:
            await self.history.snapshot(namespace, limit=0)
        def work():
            with self._lock:
                db = self._db()
                key = json.dumps(namespace.values)
                if read_only:
                    db.execute('BEGIN')
                    try:
                        record = db.execute('SELECT payload FROM member_state WHERE namespace=?', (key,)).fetchone()
                        row = self._history_row(db, namespace)
                        if row is None:
                            row = {'epoch': 0, 'last_sequence': 0, 'summary': '', 'summary_revision': 0}
                        state = json.loads(record[0]) if record else self._default_state(row['epoch'])
                        if need_turns or state['entries']:
                            turns = self._history_turns(db, namespace, row['epoch']) if row['last_sequence'] > 0 else ()
                            self._prune_entries(state, row, turns)
                        else:
                            turns = ()
                        result = action(state, row, turns)
                        db.commit()
                        return result
                    except BaseException:
                        db.rollback()
                        raise
                db.execute('BEGIN IMMEDIATE')
                try:
                    record = db.execute('SELECT payload FROM member_state WHERE namespace=?', (key,)).fetchone()
                    row, turns = self._history(db, namespace)
                    state = json.loads(record[0]) if record else self._default_state(row['epoch'])
                    self._prune_entries(state, row, turns)
                    result = action(state, row, turns)
                    db.execute('INSERT OR REPLACE INTO member_state(namespace,payload) VALUES (?,?)',
                        (key, json.dumps(state, ensure_ascii=False)))
                    db.commit()
                    return result
                except BaseException:
                    db.rollback()
                    raise
        return await _offload(work)

    @staticmethod
    def _settings(state, turns):
        return MemorySettings(state['enabled'], state['interval'], state['watermark'],
            sum(t.complete for t in turns if t.sequence > state['watermark']), state['revision'], state['last_error'])

    async def settings(self, namespace):
        if not isinstance(namespace, Namespace):
            raise ValueError('invalid_memory_namespace')
        def work():
            with self._lock:
                db = self._db()
                key = json.dumps(namespace.values)
                db.execute('BEGIN')
                try:
                    record = db.execute('SELECT payload FROM member_state WHERE namespace=?', (key,)).fetchone()
                    row = self._history_row(db, namespace)
                    epoch = row['epoch'] if row is not None else 0
                    state = json.loads(record[0]) if record else self._default_state(epoch)
                    if state['entries']:
                        effective_row = row if row is not None else {'epoch': 0, 'last_sequence': 0}
                        turns = (self._history_turns(db, namespace, epoch)
                                 if row is not None and row['last_sequence'] > 0 else ())
                        self._prune_entries(state, effective_row, turns)
                        result = self._settings(state, turns)
                    else:
                        if row is not None and row['last_sequence'] > state['watermark']:
                            where = 'platform_id=? AND kind=? AND peer_id=? AND persona_id=?'
                            pending_count = db.execute(
                                f'SELECT COUNT(*) FROM history.memory_turns WHERE {where} AND epoch=? AND sequence>? AND complete=1',
                                (*namespace.values, epoch, state['watermark']),
                            ).fetchone()[0]
                        else:
                            pending_count = 0
                        if state['epoch'] != epoch:
                            state['epoch'] = epoch
                            state['revision'] += 1
                        result = MemorySettings(state['enabled'], state['interval'], state['watermark'],
                                                pending_count, state['revision'], state['last_error'])
                    db.commit()
                    return result
                except BaseException:
                    db.rollback()
                    raise
        return await _offload(work)

    async def configure(self, namespace, *, enabled, interval=20, expected_revision=None):
        if type(enabled) is not bool or type(interval) is not int or not 1 <= interval <= 100000:
            raise ValueError('invalid_member_memory_settings')
        def action(s, r, ts):
            if expected_revision is not None and s['revision'] != expected_revision:
                raise ValueError('member_memory_revision_conflict')
            if enabled and not s['enabled']:
                s['watermark'] = r['last_sequence']
                s['retry_after'] = 0
                s['segmented'] = False
            s['enabled'], s['interval'] = enabled, interval
            s['revision'] += 1
            return self._settings(s, ts)
        return await self._run(namespace, action)

    async def list_entries(self, namespace, owner_id=None):
        return await self._run(namespace, lambda s, r, ts: tuple(_entry(e) for e in s['entries']
            if owner_id is None or e['owner_id'] == owner_id), read_only=True, need_turns=False)

    async def recall(self, namespace, current, token_budget):
        if type(token_budget) is not int or token_budget < 0:
            raise ValueError('invalid_memory_token_budget')
        entries = await self.list_entries(namespace)
        text = ' '.join(i.text for i in current)
        owners = {i.sender_id for i in current}
        words = set(re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]{2}', text.lower()))
        now = time.time()
        ranked = []
        for e in entries:
            if e.owner_id and e.owner_id not in owners and e.owner_id not in text:
                continue
            matching = sum(tag in text for tag in e.tags) * 8 + sum(word in e.content.lower() for word in words)
            stable = e.kind in {'preference', 'fact'}
            if not stable and not matching:
                continue
            age = max(0, now - e.confirmed_at) / 86400
            score = matching * 10 + (12 if stable else 2 / (1 + age / 30))
            if e.valid_until is not None and e.valid_until < now and not matching:
                continue
            if e.evidence != 'fact':
                score -= 2
            ranked.append((-score, e.id, e))
        result = []
        for _, _, entry in sorted(ranked):
            value = json.dumps(dict(owner_id=entry.owner_id, kind=entry.kind, evidence=entry.evidence,
                content=entry.content, valid_until=entry.valid_until), ensure_ascii=False)
            cost = estimate_tokens(value + '\n')
            if cost <= token_budget:
                result.append(value)
                token_budget -= cost
        return '\n'.join(result)

    async def summary_input(self, namespace, token_budget=12000):
        if type(token_budget) is not int or token_budget < 1:
            raise ValueError('invalid_summary_budget')
        def action(s, r, ts):
            pending = tuple(t for t in ts if t.sequence > s['watermark'])
            count = sum(t.complete for t in pending)
            if not s['enabled'] or (not s['segmented'] and count < max(s['interval'], s['retry_after'])) or not pending:
                return None
            if s['segmented']:
                pending = tuple(t for t in pending if t.sequence <= s['segmented'])
                if not pending:
                    return None
            exclusions = {(a, b) for a, b in s['exclusions']}
            clean_turns = tuple(replace(t, inputs=tuple(i for i in t.inputs
                if (i.sender_id, i.message_id) not in exclusions)) for t in pending)
            def payload_cost(summary, entries, turns):
                return estimate_tokens(json.dumps(dict(summary=summary,
                    entries=[asdict(e) for e in entries], turns=[asdict(t) for t in turns]), ensure_ascii=False))
            first = clean_turns[:1]
            base_first_cost = payload_cost('', (), first)
            if base_first_cost > token_budget:
                raise ValueError('summary_turn_exceeds_budget')
            # Context is a read-only projection: reserve room for real new history
            # before selecting old entries/summary. Omitted saved data stays intact.
            owners = {i.sender_id for t in clean_turns for i in t.inputs}
            candidates = tuple(_entry(e) for e in s['entries'] if not e['owner_id'] or e['owner_id'] in owners)
            candidates = tuple(sorted(candidates, key=lambda e: (bool(e.owner_id), -e.confirmed_at, e.id)))
            context_allowance = min(token_budget // 3, token_budget - base_first_cost)
            summary_allowance = context_allowance // 2 if candidates else context_allowance
            summary, lo, hi = '', 0, len(r['summary'])
            while lo <= hi:
                mid = (lo + hi) // 2
                trial = r['summary'][:mid]
                if payload_cost(trial, (), first) - base_first_cost <= summary_allowance:
                    summary, lo = trial, mid + 1
                else:
                    hi = mid - 1
            entries = []
            used_context = payload_cost(summary, (), first) - base_first_cost
            for entry in candidates:
                item_cost = estimate_tokens(json.dumps(asdict(entry), ensure_ascii=False) + ', ')
                if used_context + item_cost <= context_allowance:
                    entries.append(entry)
                    used_context += item_cost
            entries = tuple(entries)
            selected = []
            used_total = payload_cost(summary, entries, ())
            for clean in clean_turns:
                turn_cost = estimate_tokens(json.dumps(asdict(clean), ensure_ascii=False) + ', ')
                if selected and used_total + turn_cost > token_budget:
                    break
                if not selected and payload_cost(summary, entries, (clean,)) > token_budget:
                    break
                selected.append(clean)
                used_total += turn_cost
            fingerprints = tuple((i.message_id, _fingerprint(i)) for t in selected for i in t.inputs)
            return SummaryInput(namespace, r['epoch'], r['summary_revision'], s['revision'], s['watermark'],
                selected[-1].sequence, tuple(selected), entries, summary, sum(t.complete for t in selected),
                fingerprints, pending[-1].sequence)
        return await self._run(namespace, action, read_only=True)

    async def apply_summary(self, snapshot, updates):
        if not isinstance(snapshot, SummaryInput) or not isinstance(updates, (list, tuple)) or len(updates) > 256:
            raise ValueError('invalid_member_summary')
        def action(s, r, ts):
            if (not s['enabled'] or r['epoch'] != snapshot.epoch or r['summary_revision'] != snapshot.history_revision
                    or s['revision'] != snapshot.revision or s['watermark'] != snapshot.watermark):
                return False
            sources = {i.message_id: i for t in snapshot.turns for i in t.inputs}
            actual = {i.message_id: _fingerprint(i) for t in ts for i in t.inputs}
            if any(actual.get(k) != v for k, v in snapshot.source_fingerprints):
                return False
            entries = {e['id']: dict(e) for e in s['entries']}
            now = time.time()
            for update in updates:
                if not isinstance(update, dict):
                    raise ValueError('invalid_member_delta')
                owner, content, kind = update.get('owner_id'), update.get('content'), update.get('kind')
                refs = update.get('sources')
                if (not isinstance(owner, str) or len(owner) > 256 or not isinstance(content, str)
                        or not content.strip() or len(content) > 4000 or '\0' in content
                        or kind not in {'preference','fact','impression','temporary','event'}
                        or not isinstance(refs, (list, tuple)) or not 1 <= len(refs) <= 64
                        or any(not isinstance(ref, str) or ref not in sources for ref in refs)):
                    raise ValueError('invalid_member_delta')
                evidence = update.get('evidence', 'fact')
                if evidence not in {'fact', 'inference', 'reported'}:
                    raise ValueError('invalid_memory_evidence')
                if owner and evidence == 'fact' and any(sources[ref].sender_id != owner for ref in refs):
                    raise ValueError('member_source_owner_mismatch')
                identifier = update.get('id') or uuid.uuid4().hex
                old = entries.get(identifier)
                if update.get('id') and (old is None or old['owner_id'] != owner
                        or update.get('revision') != old['revision']):
                    return False
                tags = update.get('tags', [])
                if not isinstance(tags, (list, tuple)) or len(tags) > 32 or any(
                        not isinstance(v, str) or not v.strip() or len(v) > 80 for v in tags):
                    raise ValueError('invalid_memory_tags')
                valid_until = update.get('valid_until')
                if valid_until is not None and (type(valid_until) not in (int, float) or not 0 <= valid_until < 1e12):
                    raise ValueError('invalid_memory_validity')
                # System retrieval never updates confirmation; only new attributed sources do.
                entries[identifier] = asdict(MemoryEntry(identifier, owner, content, kind,
                    tuple(dict.fromkeys((*(old['sources'] if old else []), *refs))),
                    old['revision'] + 1 if old else 1, tuple(tags), evidence,
                    old['created_at'] if old else now,
                    now if evidence == 'fact' else (old['confirmed_at'] if old else 0), valid_until))
            s['entries'] = list(entries.values())
            s['fingerprints'].update(dict(snapshot.source_fingerprints))
            s['watermark'] = snapshot.end_sequence
            s['revision'] += 1
            s['last_error'] = ''
            s['retry_after'] = 0
            s['segmented'] = snapshot.range_end_sequence if snapshot.end_sequence < snapshot.range_end_sequence else False
            return True
        return await self._run(snapshot.namespace, action)

    async def record_failure(self, namespace, code='summary_failed'):
        def action(s, r, ts):
            s['last_error'] = code if code in {'summary_failed', 'summary_turn_exceeds_budget'} else 'summary_failed'
            s['retry_after'] = sum(t.complete for t in ts if t.sequence > s['watermark']) + s['interval']
            s['segmented'] = False
        await self._run(namespace, action)

    async def forget(self, namespace, owner_id, ids, source_ids=(), expected_revisions=None, namespace_revision=None):
        if not isinstance(owner_id, str) or not isinstance(ids, (list, tuple)) or any(not isinstance(v, str) for v in (*ids, *source_ids)):
            raise ValueError('invalid_memory_forget')
        def action(s, r, ts):
            if namespace_revision is not None and s['revision'] != namespace_revision:
                raise ValueError('member_memory_revision_conflict')
            selected = [e for e in s['entries'] if e['id'] in ids and e['owner_id'] == owner_id]
            if expected_revisions is not None and any(expected_revisions.get(e['id']) != e['revision'] for e in selected):
                return ()
            if expected_revisions is not None and len(selected) != len(set(ids)):
                return ()
            deleted = tuple(e['id'] for e in selected)
            exclusions = {(a,b) for a,b in s['exclusions']}
            for e in selected:
                # Block every referenced source under its actual sender identity.
                source_owners = {i.message_id: i.sender_id for t in ts for i in t.inputs}
                exclusions.update((source_owners.get(ref, owner_id), ref) for ref in e['sources'])
            if selected or source_ids:
                exclusions.update((owner_id, ref) for ref in source_ids)
                s['entries'] = [e for e in s['entries'] if e['id'] not in deleted]
                s['exclusions'] = sorted(exclusions)
                s['revision'] += 1
            return deleted
        return await self._run(namespace, action)

    async def edit_entry(self, namespace, entry_id, content, *, expected_revision, namespace_revision=None):
        if not isinstance(content, str) or not content.strip() or len(content) > 4000:
            raise ValueError('invalid_member_content')
        def action(s, r, ts):
            if namespace_revision is not None and s['revision'] != namespace_revision:
                raise ValueError('member_memory_revision_conflict')
            for entry in s['entries']:
                if entry['id'] == entry_id and entry['revision'] == expected_revision:
                    entry['content'] = content
                    entry['revision'] += 1
                    s['revision'] += 1
                    return True
            return False
        return await self._run(namespace, action)

    async def export_namespace(self, namespace):
        return await self._run(namespace, lambda s, r, ts: dict(version=1, namespace=list(namespace.values),
            state=json.loads(json.dumps(s))))

    async def restore_namespace(self, namespace, backup):
        if (not isinstance(backup, dict) or backup.get('version') != 1
                or backup.get('namespace') != list(namespace.values) or not isinstance(backup.get('state'), dict)):
            raise ValueError('invalid_member_backup')
        incoming = json.loads(json.dumps(backup['state']))
        if (set(incoming) != {'enabled','interval','watermark','revision','last_error','entries','exclusions',
                'fingerprints','epoch','segmented','retry_after'} or type(incoming['enabled']) is not bool
                or type(incoming['interval']) is not int or incoming['interval'] < 1):
            raise ValueError('invalid_member_backup')
        for value in incoming['entries']:
            _entry(value)
        def action(s, r, ts):
            revision = max(s['revision'], incoming['revision']) + 1
            s.clear()
            s.update(incoming)
            s['revision'] = revision
            s['epoch'] = r['epoch']
        await self._run(namespace, action)

    async def clear(self, namespace):
        def action(s, r, ts):
            s['entries'], s['fingerprints'] = [], {}
            s['watermark'] = r['last_sequence']
            s['revision'] += 1
            s['segmented'], s['retry_after'], s['last_error'] = False, 0, ''
        await self._run(namespace, action)
