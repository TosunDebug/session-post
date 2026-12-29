"""Synthetic mailbox contract tests. No host sessions or model calls."""

import sqlite3
import unittest
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import session_post


def post(args):
    path, token, peer, key = args
    return session_post.Mailbox(path).send(token, peer, "C-001", key)["message_id"]


class MailboxTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(session_post, "Mailbox"), "Mailbox API is missing")
        self.path = Path(self.enterContext(TemporaryDirectory())) / "mail db.sqlite"
        self.box = session_post.Mailbox(self.path)
        self.a, self.b = [self.box.register("demo", "same label") for _ in range(2)]
        self.ta, self.tb = self.a["token"], self.b["token"]
        self.aid, self.bid = self.a["session_id"], self.b["session_id"]

    def pair(self):
        self.box.allow(self.ta, self.bid)
        self.box.allow(self.tb, self.aid)

    def denied(self, code, method, *args, **kwargs):
        with self.assertRaises(session_post.MailboxError) as exc:
            method(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)

    def test_identity_and_project(self):
        self.assertNotEqual(self.aid, self.bid)
        self.assertEqual(self.box.identify(self.ta),
                         dict(session_id=self.aid, project="demo", label="same label"))
        self.denied("unauthorized", self.box.inbox, self.aid)
        other = self.box.register("elsewhere", "same label")
        self.denied("not_found", self.box.allow, self.ta, other["session_id"])
        self.denied("invalid_input", self.box.allow, self.ta, self.aid)
        self.assertNotIn(self.ta.encode(), self.path.read_bytes())

    def test_pairing_and_revocation(self):
        self.box.allow(self.ta, self.bid)
        self.denied("not_paired", self.box.send, self.ta, self.bid, "hello", "k")
        self.pair()
        mid = self.box.send(self.ta, self.bid, "hello", "k")["message_id"]
        self.box.revoke(self.ta, self.bid)
        self.assertEqual(self.box.inbox(self.tb), [])
        self.denied("not_paired", self.box.receive, self.tb, mid)
        self.denied("not_paired", self.box.send, self.tb, self.aid, "hello", "k")

    def test_lifecycle_after_reopen(self):
        self.pair()
        queued = self.box.send(self.ta, self.bid, "line 1\nÇalışma", "k")
        mid = queued["message_id"]
        box = session_post.Mailbox(self.path)
        self.assertEqual(box.inbox(self.tb), [queued])
        self.assertEqual(box.status(self.ta, mid)["state"], "queued")
        self.denied("not_delivered", box.ack, self.tb, mid)
        self.denied("not_found", box.receive, self.ta, mid)
        self.denied("not_found", box.status, box.register("demo", "c")["token"], mid)
        delivered = box.receive(self.tb, mid)
        self.assertEqual(delivered["state"], "delivered")
        self.assertEqual(box.receive(self.tb, mid), delivered)
        self.assertEqual(box.inbox(self.tb), [delivered])
        acked = box.ack(self.tb, mid)
        self.assertEqual(acked["state"], "acked")
        self.assertEqual(box.ack(self.tb, mid), acked)
        self.assertEqual(box.status(self.ta, mid), acked)
        self.assertEqual(box.inbox(self.tb), [])
        self.assertEqual(box.send(self.ta, self.bid, queued["body"], "k"), acked)

    def test_reply_only_after_delivery_to_the_correct_pair(self):
        self.pair()
        mid = self.box.send(self.ta, self.bid, "question", "k")["message_id"]
        self.denied("not_delivered", self.box.send, self.tb, self.aid, "yes", "k", reply_to=mid)
        self.box.receive(self.tb, mid)
        self.denied("not_found", self.box.send, self.ta, self.bid, "yes", "z", reply_to=mid)
        c = self.box.register("demo", "third")
        self.box.allow(self.tb, c["session_id"])
        self.box.allow(c["token"], self.bid)
        self.denied("not_found", self.box.send, self.tb, c["session_id"], "x", "y", reply_to=mid)
        self.box.ack(self.tb, mid)
        reply = self.box.send(self.tb, self.aid, "yes", "k", reply_to=mid)
        self.assertEqual(reply["reply_to"], mid)
        self.assertEqual(self.box.inbox(self.ta), [reply])
        self.denied("conflict", self.box.send, self.tb, self.aid, "yes", "k")

    def test_peek_reads_visible_message_without_delivery_or_acknowledgment(self):
        self.pair()
        message = self.box.send(self.ta, self.bid, "Example context", "context")
        message_id = message["message_id"]
        before = self.path.read_bytes()
        self.assertEqual(message, self.box.peek(self.tb, message_id))
        self.assertEqual("queued", self.box.status(self.ta, message_id)["state"])
        self.assertEqual(before, self.path.read_bytes())
        self.denied("not_delivered", self.box.ack, self.tb, message_id)
        self.denied("not_delivered", self.box.send, self.tb, self.aid, "answer", "reply",
                    reply_to=message_id)
        self.denied("not_found", self.box.peek, self.ta, message_id)
        other = self.box.register("demo", "third")
        self.denied("not_found", self.box.peek, other["token"], message_id)
        self.box.revoke(self.ta, self.bid)
        self.denied("not_paired", self.box.peek, self.tb, message_id)
        self.pair()
        with patch("time.time", return_value=message["expires_at"]):
            self.denied("expired", self.box.peek, self.tb, message_id)

    def test_duplicate_key_cannot_change_content_or_duration(self):
        self.pair()
        message = self.box.send(self.ta, self.bid, "one", "key")
        self.denied("conflict", self.box.send, self.ta, self.bid, "two", "key")
        self.denied("conflict", self.box.send, self.ta, self.bid, "one", "key", ttl=60)
        self.assertEqual(self.box.inbox(self.tb), [message])

    def test_expiry_at_boundary_does_not_refresh_on_retry(self):
        self.pair()
        with patch("time.time", return_value=100):
            mid = self.box.send(self.ta, self.bid, "one", "k", ttl=5)["message_id"]
            self.box.receive(self.tb, mid)
        with patch("time.time", return_value=105):
            self.assertEqual(self.box.inbox(self.tb), [])
            self.denied("expired", self.box.receive, self.tb, mid)
            self.denied("expired", self.box.ack, self.tb, mid)
            self.denied("expired", self.box.send, self.tb, self.aid, "answer", "k", reply_to=mid)
            self.assertEqual(self.box.send(self.ta, self.bid, "one", "k", ttl=5)["state"], "expired")

    def test_independent_processes_retry_and_preserve_distinct_messages(self):
        self.pair()
        keys = ["same"] * 6 + ["first", "second"]
        with ProcessPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(post, [(self.path, self.ta, self.bid, key) for key in keys]))
        self.assertEqual(len(set(ids[:6])), 1)
        self.assertEqual(len(set(ids)), 3)
        self.assertCountEqual([m["message_id"] for m in self.box.inbox(self.tb)], set(ids))

    def test_limits_and_bad_inputs(self):
        self.pair()
        for ttl in (0, -1, True, 604801, 0.5):
            self.denied("invalid_input", self.box.send, self.ta, self.bid, "a", "k", ttl=ttl)
        for body in ("", " ", None, "x\0", "ü" * 8193, "\ud800"):
            self.denied("invalid_input", self.box.send, self.ta, self.bid, body, "k")
        self.denied("invalid_input", self.box.inbox, self.tb, limit=101)
        self.denied("invalid_input", self.box.send, self.ta, self.bid, "a", "x" * 129)
        self.assertEqual(self.box.inbox(self.tb), [])
        one = self.box.send(self.ta, self.bid, "ü" * 8192, "k", ttl=604800)
        self.box.send(self.ta, self.bid, "another", "b")
        self.assertEqual(self.box.inbox(self.tb, limit=1), [one])

    def test_foreign_store_and_non_local_names(self):
        for path in (":memory:", "//server/share/db", "file:mail?mode=memory", ""):
            self.denied("invalid_input", session_post.Mailbox, path)
        other = self.path.with_name("foreign.db")
        conn = sqlite3.connect(other)
        try:
            conn.execute("CREATE TABLE unrelated (id integer)")
        finally:
            conn.close()
        before = other.read_bytes()
        self.denied("store_error", session_post.Mailbox, other)
        self.assertEqual(before, other.read_bytes())

    def test_ack_survives_expiry_but_content_is_no_longer_returned(self):
        self.pair()
        with patch("time.time", return_value=300):
            mid = self.box.send(self.ta, self.bid, "private", "one", ttl=1)["message_id"]
            self.box.receive(self.tb, mid)
            self.box.ack(self.tb, mid)
        with patch("time.time", return_value=301):
            self.assertEqual(self.box.status(self.ta, mid)["state"], "acked")
            self.assertIsNone(self.box.status(self.tb, mid)["body"])
            self.assertIsNone(self.box.send(self.ta, self.bid, "private", "one", ttl=1)["body"])
            self.denied("expired", self.box.receive, self.tb, mid)

    def test_locked_writer_does_not_leave_a_partial_message(self):
        self.pair()
        box = session_post.Mailbox(self.path, timeout=0)
        lock = sqlite3.connect(self.path)
        try:
            lock.execute("BEGIN IMMEDIATE")
            self.assertEqual(box.inbox(self.tb), [])
            self.denied("store_error", box.send, self.ta, self.bid, "not written", "same")
        finally:
            lock.close()
        self.assertEqual(box.inbox(self.tb), [])
        sent = box.send(self.ta, self.bid, "retry", "same")
        self.assertEqual(box.inbox(self.tb), [sent])

    def test_same_key_cannot_change_recipient(self):
        self.pair()
        third = self.box.register("demo", "third")
        self.box.allow(self.ta, third["session_id"])
        self.box.allow(third["token"], self.aid)
        self.box.send(self.ta, self.bid, "hello", "key")
        self.denied("conflict", self.box.send, self.ta, third["session_id"], "hello", "key")
        self.assertEqual(self.box.inbox(third["token"]), [])

    def test_unknown_database_version_never_gets_reinitialized(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA user_version=999")
        finally:
            db.close()
        before = self.path.read_bytes()
        self.denied("store_error", session_post.Mailbox, self.path)
        self.denied("store_error", self.box.register, "demo", "another")
        self.assertEqual(before, self.path.read_bytes())
