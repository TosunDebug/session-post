"""One local SQLite store per trust boundary. No networking or execution."""

import hashlib
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

_APP_ID = 0x53504F53
_SCHEMA = (
    """CREATE TABLE sessions (
        session_id TEXT PRIMARY KEY, project TEXT NOT NULL, label TEXT NOT NULL,
        token_hash BLOB NOT NULL UNIQUE
    )""",
    """CREATE TABLE grants (
        owner TEXT REFERENCES sessions, peer TEXT REFERENCES sessions,
        PRIMARY KEY (owner, peer), CHECK (owner <> peer)
    )""",
    """CREATE VIEW pairs AS
        SELECT a.owner, a.peer FROM grants a JOIN grants b
        ON a.owner=b.peer AND a.peer=b.owner""",
    """CREATE TABLE messages (
        message_id TEXT PRIMARY KEY, sender_id TEXT NOT NULL REFERENCES sessions,
        recipient_id TEXT NOT NULL REFERENCES sessions, body TEXT NOT NULL,
        reply_to TEXT REFERENCES messages, created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL, delivered_at INTEGER, acked_at INTEGER,
        request_key TEXT NOT NULL, UNIQUE (sender_id, request_key)
    )""",
    "CREATE INDEX pending ON messages(recipient_id) WHERE acked_at IS NULL",
)


class MailboxError(ValueError):
    """Stable API code. Never include credentials or message text in errors."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _text(value, *, body=False):
    size = 16384 if body else 128
    if (not isinstance(value, str) or len(value) > size or not value.strip()
            or "\0" in value or (not body and not value.isprintable())):
        raise MailboxError("invalid_input")
    try:
        if body and len(value.encode("utf-8")) > size:
            raise MailboxError("invalid_input")
    except UnicodeEncodeError:
        raise MailboxError("invalid_input") from None
    return value


def _store_path(path):
    raw = os.fspath(path)
    if (not isinstance(raw, str) or not raw.strip() or "\0" in raw
            or raw.replace("\\", "/").startswith("//")
            or raw.lower().startswith(("file:", ":memory:"))):
        raise MailboxError("invalid_input")
    if os.name == "nt":
        import ctypes

        if ":" in os.path.splitdrive(raw)[1]:
            raise MailboxError("invalid_input")
        if ctypes.windll.kernel32.GetDriveTypeW(Path(raw).absolute().anchor) == 4:
            raise MailboxError("invalid_input")
    target = Path(raw).absolute()
    if os.name == "nt":
        for parent in reversed(target.parents):
            if parent.is_symlink() or parent.is_junction():
                raise MailboxError("invalid_input")
    else:
        # macOS temporary directories can be under /var.
        target = target.parent.resolve(strict=True) / target.name
    if target.is_symlink() or (os.name == "nt" and target.is_junction()):
        raise MailboxError("invalid_input")
    if target.exists() and (not target.is_file() or target.stat().st_nlink != 1):
        raise MailboxError("invalid_input")
    return target


def _public(row, now):
    result = dict(row)
    del result["request_key"]
    if row["expires_at"] <= now:
        result["body"] = None
    if row["acked_at"] is not None:
        result["state"] = "acked"
    elif row["expires_at"] <= now:
        result["state"] = "expired"
    elif row["delivered_at"] is not None:
        result["state"] = "delivered"
    else:
        result["state"] = "queued"
    return result


def _paired(db, owner, peer):
    if not db.execute("SELECT 1 FROM pairs WHERE owner=? AND peer=?", (owner, peer)).fetchone():
        raise MailboxError("not_paired")


def _message(db, mid):
    row = db.execute("SELECT * FROM messages WHERE message_id=?", (_text(mid),)).fetchone()
    if row is None:
        raise MailboxError("not_found")
    return row


def _require_delivery(row, now):
    if row["expires_at"] <= now:
        raise MailboxError("expired")
    if row["delivered_at"] is None:
        raise MailboxError("not_delivered")


class Mailbox:
    """Connections belong to individual operations. Callers may share an instance."""

    def __init__(self, path, *, timeout=3.0):
        if type(timeout) not in (int, float) or not 0 <= timeout <= 30:
            raise MailboxError("invalid_input")
        self._timeout = timeout
        try:
            self._path = _store_path(path)
            if not self._path.exists():
                self._path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass  # A concurrent opener just created the same file.
        except MailboxError:
            raise
        except (OSError, TypeError, ValueError, RuntimeError):
            raise MailboxError("store_error") from None
        with self._connection(write=False, initializing=True) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] == _APP_ID:
                return
        with self._connection(write=True, initializing=True) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] == _APP_ID:
                return
            if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise MailboxError("store_error")
            for statement in _SCHEMA:
                db.execute(statement)
            db.execute(f"PRAGMA application_id={_APP_ID}")
            db.execute("PRAGMA user_version=1")

    @contextmanager
    def _connection(self, *, write, initializing=False):
        try:
            uri = self._path.as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=self._timeout)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if (app_id, version) != (_APP_ID, 1) and not (
                    initializing and (app_id, version) == (0, 0)
                ):
                    raise MailboxError("store_error")
                yield db
        except sqlite3.Error:
            raise MailboxError("store_error") from None

    @contextmanager
    def _session(self, token, *, write=False):
        if not isinstance(token, str) or len(token) != 64 or not token.isascii():
            raise MailboxError("unauthorized")
        with self._connection(write=write) as db:
            actor = db.execute(
                "SELECT session_id, project, label FROM sessions WHERE token_hash=?",
                (hashlib.sha256(token.encode()).digest(),),
            ).fetchone()
            if actor is None:
                raise MailboxError("unauthorized")
            yield db, actor

    def register(self, project, label):
        project, label = _text(project), _text(label)
        sid, token = uuid.uuid4().hex, secrets.token_hex(32)
        with self._connection(write=True) as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)",
                       (sid, project, label, hashlib.sha256(token.encode()).digest()))
        return dict(session_id=sid, project=project, label=label, token=token)

    def identify(self, token):
        with self._session(token) as (_, actor):
            return dict(actor)

    def allow(self, token, peer_id):
        return self._grant(token, peer_id, True)

    def revoke(self, token, peer_id):
        return self._grant(token, peer_id, False)

    def _grant(self, token, peer_id, allowed):
        with self._session(token, write=True) as (db, actor):
            owner = actor["session_id"]
            if owner == _text(peer_id):
                raise MailboxError("invalid_input")
            if not db.execute("SELECT 1 FROM sessions WHERE session_id=? AND project=?",
                              (peer_id, actor["project"])).fetchone():
                raise MailboxError("not_found")
            sql = ("INSERT OR IGNORE INTO grants VALUES (?, ?)" if allowed else
                   "DELETE FROM grants WHERE owner=? AND peer=?")
            db.execute(sql, (owner, peer_id))
            return dict(session_id=owner, peer_id=peer_id, allowed=allowed)

    def send(self, token, recipient_id, body, key, *, ttl=86400, reply_to=None):
        _text(body, body=True)
        _text(key)
        _text(recipient_id)
        if reply_to is not None:
            _text(reply_to)
        if type(ttl) is not int or not 1 <= ttl <= 604800:
            raise MailboxError("invalid_input")
        with self._session(token, write=True) as (db, actor):
            sender = actor["session_id"]
            _paired(db, sender, recipient_id)
            now = int(time.time())
            prior = db.execute("SELECT * FROM messages WHERE sender_id=? AND request_key=?",
                               (sender, key)).fetchone()
            if prior is not None:
                if (prior["recipient_id"] != recipient_id or prior["body"] != body
                        or prior["reply_to"] != reply_to
                        or prior["expires_at"] - prior["created_at"] != ttl):
                    raise MailboxError("conflict")
                return _public(prior, now)
            if reply_to is not None:
                parent = _message(db, reply_to)
                if parent["recipient_id"] != sender or parent["sender_id"] != recipient_id:
                    raise MailboxError("not_found")
                _require_delivery(parent, now)
            mid = uuid.uuid4().hex
            db.execute("""INSERT INTO messages (message_id, sender_id, recipient_id,
                        body, reply_to, created_at, expires_at, request_key)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                       (mid, sender, recipient_id, body, reply_to, now, now + ttl, key))
            return _public(_message(db, mid), now)

    def inbox(self, token, *, limit=50):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MailboxError("invalid_input")
        with self._session(token) as (db, actor):
            now = int(time.time())
            rows = db.execute("""SELECT m.* FROM messages m JOIN pairs p
                ON p.owner=m.recipient_id AND p.peer=m.sender_id
                WHERE m.recipient_id=? AND m.acked_at IS NULL AND m.expires_at>?
                ORDER BY m.rowid LIMIT ?""", (actor["session_id"], now, limit))
            return [_public(row, now) for row in rows]

    def status(self, token, message_id):
        return self._access(token, message_id, "status")

    def peek(self, token, message_id):
        return self._access(token, message_id, "peek")

    def receive(self, token, message_id):
        return self._access(token, message_id, "receive")

    def ack(self, token, message_id):
        return self._access(token, message_id, "ack")

    def _access(self, token, message_id, action):
        with self._session(token, write=action in ("receive", "ack")) as (db, actor):
            row = _message(db, message_id)
            sender, recipient = row["sender_id"], row["recipient_id"]
            if actor["session_id"] != recipient and not (
                action == "status" and actor["session_id"] == sender
            ):
                raise MailboxError("not_found")
            _paired(db, sender, recipient)
            now = int(time.time())
            if action == "status" or (action == "ack" and row["acked_at"] is not None):
                return _public(row, now)
            if action == "ack":
                _require_delivery(row, now)
                db.execute("UPDATE messages SET acked_at=? WHERE message_id=?", (now, message_id))
            elif row["expires_at"] <= now:
                raise MailboxError("expired")
            elif action == "peek":
                return _public(row, now)
            elif row["delivered_at"] is None:
                db.execute("UPDATE messages SET delivered_at=? WHERE message_id=?", (now, message_id))
            return _public(_message(db, message_id), now)
