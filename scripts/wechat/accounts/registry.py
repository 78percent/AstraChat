"""SQLite account and conversation metadata; this database contains no messages."""
from __future__ import annotations

from contextlib import contextmanager
import math
from pathlib import Path
import sqlite3
import time
import uuid

from scripts.paths import ROOT
from plugins.astrbot_plugin_roleplay_gateway.gate import native_group_id, native_person_id
from .paths import validate_account_id

CONNECTOR = "windows-native"


def _text(value, code, *, empty=False, maximum=200):
    if not isinstance(value, str):
        raise ValueError(code)
    value = value.strip()
    if (not empty and not value) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ValueError(code)
    return value


def _identity(value):
    return _text(value, "invalid_peer_id", maximum=128)


def _conversation(row):
    value = dict(row)
    value["registered"] = bool(value["registered"])
    value["enabled"] = bool(value["enabled"])
    return value


class Registry:
    def __init__(self, path: Path = ROOT / "runtime/wechat-native/registry.sqlite3"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    connector TEXT NOT NULL,
                    self_id TEXT NOT NULL COLLATE BINARY,
                    name TEXT NOT NULL,
                    archived_at REAL,
                    UNIQUE(connector, self_id)
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id),
                    kind TEXT NOT NULL CHECK(kind IN ('private','group')),
                    peer_id TEXT NOT NULL COLLATE BINARY,
                    source_name TEXT,
                    remark TEXT NOT NULL DEFAULT '',
                    registered INTEGER NOT NULL DEFAULT 0 CHECK(registered IN (0,1)),
                    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
                    first_seen_at REAL,
                    last_seen_at REAL,
                    CHECK(enabled=0 OR registered=1),
                    UNIQUE(account_id, kind, peer_id)
                );
            """)

    @contextmanager
    def _connection(self, *, write=False):
        # Connections are short-lived and belong to the calling HTTP thread.
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _account(db, identity):
        validate_account_id(identity)
        row = db.execute("SELECT * FROM accounts WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise ValueError("account_not_found")
        return dict(row)

    @staticmethod
    def _peer(account, kind, peer_id):
        peer = _identity(peer_id)
        if kind not in ("private", "group"):
            raise ValueError("invalid_conversation_kind")
        is_group = peer.endswith("@chatroom") and len(peer) > len("@chatroom")
        if (kind == "group") != is_group or (kind == "private" and "@chatroom" in peer):
            raise ValueError("conversation_kind_mismatch")
        if (native_group_id(peer) if kind == "group" else native_person_id(peer)) is None:
            raise ValueError("invalid_peer_id")
        if kind == "private" and peer == account["self_id"]:
            raise ValueError("self_conversation_forbidden")
        return peer

    @staticmethod
    def _conversation(db, identity, conversation_id):
        validate_account_id(conversation_id)
        row = db.execute("SELECT * FROM conversations WHERE account_id=? AND id=?",
                         (identity, conversation_id)).fetchone()
        if row is None:
            raise ValueError("conversation_not_found")
        return _conversation(row)

    def register_account(self, self_id, name):
        peer = _text(self_id, "invalid_self_id", maximum=128)
        if native_person_id(peer) is None:
            raise ValueError("invalid_self_id")
        name = _text(name, "invalid_account_name", empty=True) or peer
        with self._connection(write=True) as db:
            db.execute("INSERT INTO accounts(id,connector,self_id,name) VALUES(?,?,?,?) "
                       "ON CONFLICT(connector,self_id) DO UPDATE SET archived_at=NULL",
                       (uuid.uuid4().hex, CONNECTOR, peer, name))
            return dict(db.execute("SELECT * FROM accounts WHERE connector=? AND self_id=?",
                                   (CONNECTOR, peer)).fetchone())

    def list_accounts(self, include_archived=False):
        with self._connection() as db:
            where = "" if include_archived else " WHERE archived_at IS NULL"
            return [dict(row) for row in db.execute("SELECT * FROM accounts" + where + " ORDER BY rowid")]

    def get_account(self, identity):
        with self._connection() as db:
            return self._account(db, identity)

    def rename_account(self, identity, name):
        name = _text(name, "invalid_account_name")
        with self._connection(write=True) as db:
            self._account(db, identity)
            db.execute("UPDATE accounts SET name=? WHERE id=?", (name, identity))
            return self._account(db, identity)

    def archive_account(self, identity):
        # The runtime controller owns the stopped-account prerequisite.
        with self._connection(write=True) as db:
            self._account(db, identity)
            db.execute("UPDATE accounts SET archived_at=COALESCE(archived_at,?) WHERE id=?",
                       (time.time(), identity))
            return self._account(db, identity)

    def observe(self, account_id, kind, peer_id, source_name=None, seen_at=None):
        stamp = time.time() if seen_at is None else seen_at
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0:
            raise ValueError("invalid_seen_at")
        name = None if source_name is None else _text(source_name, "invalid_source_name", empty=True)
        with self._connection(write=True) as db:
            account = self._account(db, account_id)
            peer = self._peer(account, kind, peer_id)
            db.execute("""INSERT INTO conversations
                (id,account_id,kind,peer_id,source_name,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(account_id,kind,peer_id) DO UPDATE SET
                  source_name=CASE WHEN excluded.source_name IS NOT NULL AND
                    (last_seen_at IS NULL OR excluded.last_seen_at>=last_seen_at)
                    THEN excluded.source_name ELSE source_name END,
                  first_seen_at=MIN(COALESCE(first_seen_at,excluded.first_seen_at),excluded.first_seen_at),
                  last_seen_at=MAX(COALESCE(last_seen_at,excluded.last_seen_at),excluded.last_seen_at)
                """, (uuid.uuid4().hex, account_id, kind, peer, name, stamp, stamp))
            return _conversation(db.execute("SELECT * FROM conversations WHERE account_id=? AND kind=? AND peer_id=?",
                                             (account_id, kind, peer)).fetchone())

    def list_conversations(self, account_id, registered=None):
        if registered is not None and type(registered) is not bool:
            raise ValueError("invalid_registered")
        with self._connection() as db:
            self._account(db, account_id)
            query = "SELECT * FROM conversations WHERE account_id=?"
            args = [account_id]
            if registered is not None:
                query += " AND registered=?"
                args.append(int(registered))
            return [_conversation(row) for row in db.execute(query + " ORDER BY rowid", args)]

    def get_conversation(self, account_id, conversation_id):
        with self._connection() as db:
            self._account(db, account_id)
            return self._conversation(db, account_id, conversation_id)

    def register_conversation(self, account_id, kind, peer_id, remark=""):
        remark = _text(remark, "invalid_remark", empty=True)
        with self._connection(write=True) as db:
            account = self._account(db, account_id)
            peer = self._peer(account, kind, peer_id)
            db.execute("""INSERT INTO conversations(id,account_id,kind,peer_id,remark,registered,enabled)
                VALUES(?,?,?,?,?,1,0) ON CONFLICT(account_id,kind,peer_id) DO UPDATE SET
                  remark=CASE WHEN registered=0 AND excluded.remark<>'' THEN excluded.remark ELSE remark END,
                  enabled=CASE WHEN registered=0 THEN 0 ELSE enabled END, registered=1
                """, (uuid.uuid4().hex, account_id, kind, peer, remark))
            return _conversation(db.execute("SELECT * FROM conversations WHERE account_id=? AND kind=? AND peer_id=?",
                                             (account_id, kind, peer)).fetchone())

    def update_conversation(self, account_id, conversation_id, remark=None, enabled=None):
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("invalid_enabled")
        if remark is not None:
            remark = _text(remark, "invalid_remark", empty=True)
        with self._connection(write=True) as db:
            self._account(db, account_id)
            current = self._conversation(db, account_id, conversation_id)
            if enabled and not current["registered"]:
                raise ValueError("conversation_not_registered")
            db.execute("UPDATE conversations SET remark=?,enabled=? WHERE account_id=? AND id=?",
                       (current["remark"] if remark is None else remark,
                        current["enabled"] if enabled is None else enabled, account_id, conversation_id))
            return self._conversation(db, account_id, conversation_id)

    def remove_conversation(self, account_id, conversation_id):
        with self._connection(write=True) as db:
            self._account(db, account_id)
            self._conversation(db, account_id, conversation_id)
            db.execute("UPDATE conversations SET registered=0,enabled=0 WHERE account_id=? AND id=?",
                       (account_id, conversation_id))
            return self._conversation(db, account_id, conversation_id)

    def allowed(self, account_id):
        with self._connection() as db:
            self._account(db, account_id)
            rows = db.execute("SELECT kind,peer_id FROM conversations WHERE account_id=? "
                              "AND registered=1 AND enabled=1 ORDER BY rowid", (account_id,)).fetchall()
            return {"groups": [row["peer_id"] for row in rows if row["kind"] == "group"],
                    "private_ids": [row["peer_id"] for row in rows if row["kind"] == "private"]}
