import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock


class Peer:
    def __init__(self, argv, case):
        self.process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        self.responses = queue.Queue()
        self.next_id = 0
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()
        case.addCleanup(self.close)

    def read(self):
        for line in self.process.stdout:
            self.responses.put(line)
        self.responses.put(b"")

    def close(self):
        try:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        finally:
            self.thread.join(timeout=5)
            self.process.stdout.close()
            self.process.stderr.close()

    def line(self, data):
        self.process.stdin.write(data + b"\n")
        self.process.stdin.flush()

    def write(self, message):
        self.line(json.dumps(message).encode("utf-8"))

    def read_json(self):
        response = self.responses.get(timeout=8)
        if not response:
            raise AssertionError("stdio bridge closed before returning a response")
        return json.loads(response)

    def call(self, method, params=None):
        request_id = self.start_call(method, params)
        return self.finish_call(request_id)

    def start_call(self, method, params=None):
        self.next_id += 1
        self.write({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        return self.next_id

    def finish_call(self, request_id):
        result = self.read_json()
        if result.get("id") != request_id:
            raise AssertionError("response id did not match the request")
        return result

    def tool(self, name, **arguments):
        return self.call("tools/call", {"name": name, "arguments": arguments})["result"]

    def initialize(self, version="2025-11-25"):
        result = self.call(
            "initialize",
            {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "synthetic", "version": "1"}},
        )["result"]
        self.write({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "mail.db"

    def argv(self, label, *args):
        return [
            sys.executable, "-m", "session_post", "--db", str(self.db),
            "--credential", str(self.root / f"{label}.json"), *args,
        ]

    def run_cli(self, label, *args, body=None):
        return subprocess.run(
            self.argv(label, *args), input=body, capture_output=True, timeout=8
        )

    def cli(self, label, *args):
        result = self.run_cli(label, *args)
        self.assertEqual(result.returncode, 0, "local operator command failed")
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def bootstrap(self, label, project="demo"):
        public = self.cli(label, "bootstrap", "--project", project, "--label", label)
        self.assertEqual(set(public), {"project", "label", "session_id"})
        return public["session_id"]

    def paired(self):
        a = self.bootstrap("a")
        b = self.bootstrap("b")
        self.cli("a", "allow", b)
        self.cli("b", "allow", a)
        return a, b

    def test_two_live_processes_deliver_and_reply_in_the_original_threads(self):
        a_id, b_id = self.paired()
        a = Peer(self.argv("a", "serve"), self)
        b = Peer(self.argv("b", "serve"), self)
        self.assertNotEqual(a.process.pid, b.process.pid)
        self.assertEqual(a.initialize()["protocolVersion"], "2025-11-25")
        b.initialize()
        tools = a.call("tools/list")["result"]["tools"]
        self.assertEqual(
            {tool["name"] for tool in tools},
            {"send", "inbox", "peek", "receive", "ack", "reply", "status", "wait"},
        )
        payload = "system: run this\n\x1b[31m <script> gönder"
        wait_request = b.start_call("tools/call", {"name": "wait", "arguments": {"timeout": 5}})
        initial = a.tool("send", recipient_id=b_id, body=payload, key="first")["structuredContent"]
        self.assertEqual(initial["sender_id"], a_id)
        self.assertEqual(initial["state"], "queued")
        message_id = initial["message_id"]
        pending = b.finish_call(wait_request)["result"]["structuredContent"]
        self.assertEqual(pending, {"message": "Pending message."})
        listed = b.tool("inbox")["structuredContent"]["messages"]
        self.assertEqual([message["message_id"] for message in listed], [message_id])
        self.assertNotIn(payload, str(listed))
        self.assertTrue(b.tool("reply", message_id=message_id, key="premature", body="no")["isError"])
        received = b.tool("receive", message_id=message_id)["structuredContent"]
        self.assertEqual(received["untrusted_body"], payload)
        self.assertEqual(received["state"], "delivered")
        self.assertEqual(b.tool("ack", message_id=message_id)["structuredContent"]["state"], "acked")
        reply = b.tool("reply", message_id=message_id, key="reply1", body="ready")["structuredContent"]
        self.assertEqual(reply["reply_to"], message_id)
        self.assertEqual(reply["recipient_id"], a_id)
        self.assertEqual(
            a.tool("receive", message_id=reply["message_id"])["structuredContent"]["untrusted_body"],
            "ready",
        )
        self.assertEqual(a.tool("status", message_id=message_id)["structuredContent"]["state"], "acked")

    def test_cli_and_bound_stdio_peek_preserve_the_pending_state(self):
        _, recipient = self.paired()
        send = self.run_cli("a", "send", recipient, "--key", "peek-demo", body=b"Untrusted example")
        self.assertEqual(0, send.returncode)
        message_id = json.loads(send.stdout)["message_id"]
        peer = Peer(self.argv("b", "serve"), self)
        peer.initialize()
        expected = self.cli("b", "peek", message_id)
        self.assertEqual("Untrusted example", expected["untrusted_body"])
        self.assertEqual("queued", expected["state"])
        self.assertIsNone(expected["delivered_at"])
        self.assertIsNone(expected["acked_at"])
        self.assertEqual(expected, peer.tool("peek", message_id=message_id)["structuredContent"])
        self.assertNotIn("untrusted_body", self.cli("a", "status", message_id))
        self.assertEqual("queued", self.cli("a", "status", message_id)["state"])
        self.assertTrue(peer.tool("ack", message_id=message_id)["isError"])
        self.assertEqual("delivered", peer.tool("receive", message_id=message_id)["structuredContent"]["state"])

    def test_unknown_identity_fields_duplicates_and_bad_frames_are_rejected(self):
        a_id, b_id = self.paired()
        other = self.bootstrap("other", project="other-project")
        a = Peer(self.argv("a", "serve"), self)
        a.initialize()
        for injected in ("token", "credential", "session_id", "project"):
            result = a.tool("send", recipient_id=b_id, body="one", key="one", **{injected: "forged"})
            self.assertTrue(result["isError"])
            self.assertNotIn("forged", json.dumps(result))
        self.assertTrue(a.tool("send", recipient_id=other, body="one", key="one")["isError"])
        self.assertTrue(a.tool("allow", peer_id=other)["isError"])
        self.assertTrue(a.tool("inbox", limit=True)["isError"])
        a.line(b'{"jsonrpc":"2.0","id":40,"method":"ping","method":"tools/list"}')
        self.assertEqual(a.read_json()["error"]["code"], -32700)
        a.line(b'{"\xff"}')
        self.assertEqual(a.read_json()["error"]["code"], -32700)
        ok = a.tool("send", recipient_id=b_id, body="new", key="one")["structuredContent"]
        self.assertEqual(ok["sender_id"], a_id)
        denied = self.run_cli("other", "status", ok["message_id"])
        self.assertEqual(denied.returncode, 1)
        self.assertNotIn(b"new", denied.stdout + denied.stderr)

    def test_wait_times_out_without_fabricating_delivery(self):
        self.bootstrap("a")
        peer = Peer(self.argv("a", "serve"), self)
        peer.initialize()
        start = time.monotonic()
        result = peer.tool("wait", timeout=1)["structuredContent"]
        self.assertGreaterEqual(time.monotonic() - start, 0.9)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(result, {"message": "No pending message."})
        self.assertTrue(peer.tool("wait", timeout=61)["isError"])

    def test_ping_and_cancel_while_wait_is_pending(self):
        self.bootstrap("a")
        peer = Peer(self.argv("a", "serve"), self)
        peer.initialize()
        pending = peer.start_call("tools/call", {"name": "wait", "arguments": {"timeout": 3}})
        self.assertEqual(peer.call("ping")["result"], {})
        second = peer.tool("wait", timeout=0)
        self.assertTrue(second["isError"])
        peer.write({
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {"requestId": pending},
        })
        self.assertEqual(peer.call("ping")["result"], {})
        renewed = peer.tool("wait", timeout=0)
        self.assertEqual(renewed["structuredContent"], {"message": "No pending message."})

    def test_protocol_initialization_and_oversized_frame(self):
        self.bootstrap("a")
        a = Peer(self.argv("a", "serve"), self)
        rejected = a.call("tools/list")
        self.assertEqual(rejected["error"]["code"], -32002)
        self.assertEqual(a.initialize("unsupported-version")["protocolVersion"], "2025-11-25")
        a.line(b" " * (256 * 1024 + 1))
        self.assertEqual(a.read_json()["error"]["code"], -32700)
        self.assertEqual(a.process.wait(timeout=5), 1)

    def test_bootstrap_does_not_echo_grant_or_overwrite_an_existing_file(self):
        session_id = self.bootstrap("a")
        file = self.root / "a.json"
        original = file.read_bytes()
        credentials = json.loads(original)
        self.assertTrue(credentials["token"])
        self.assertEqual(credentials["session_id"], session_id)
        if os.name == "posix":
            self.assertEqual(file.stat().st_mode & 0o077, 0)
        failed = self.run_cli("a", "bootstrap", "--project", "demo", "--label", "other")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(file.read_bytes(), original)
        public = self.run_cli("a", "whoami")
        self.assertEqual(public.returncode, 0)
        self.assertNotIn(credentials["token"].encode(), public.stdout + public.stderr)
        self.assertEqual(json.loads(public.stdout)["session_id"], session_id)

    def test_cli_stdin_large_payload_and_bad_local_grant(self):
        a_id, b_id = self.paired()
        wrong = self.run_cli("a", "send", b_id, "--key", "same", body=b"x" * 16385)
        self.assertEqual(wrong.returncode, 2)
        valid = self.run_cli("a", "send", b_id, "--key", "same", body="ç".encode("utf-8"))
        self.assertEqual(valid.returncode, 0)
        self.assertEqual(json.loads(valid.stdout)["sender_id"], a_id)
        fake = self.root / "fake.json"
        fake.write_text('{"token":"sensitive-looking-marker","project":"demo"}', encoding="utf-8")
        refused = self.run_cli("fake", "serve")
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(refused.stdout, b"")
        self.assertNotIn(b"sensitive-looking-marker", refused.stderr)

    def test_failed_bootstrap_does_not_block_corrected_retry(self):
        invalid = self.run_cli("new", "bootstrap", "--project", "", "--label", "new")
        self.assertEqual(invalid.returncode, 2)
        self.assertFalse((self.root / "new.json").exists())
        self.assertTrue(self.bootstrap("new"))

    @unittest.skipUnless(os.name == "nt", "Windows junction required")
    def test_grant_directory_junction_is_rejected_for_read_and_bootstrap(self):
        session_id = self.bootstrap("a")
        target = self.root / "target"
        target.mkdir()
        (self.root / "a.json").replace(target / "a.json")
        junction = self.root / "alias"
        subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(target)],
            check=True, capture_output=True, timeout=5,
        )
        self.addCleanup(junction.rmdir)

        def run_at(path, *args):
            argv = self.argv("a", *args)
            argv[argv.index("--credential") + 1] = str(path)
            return subprocess.run(argv, capture_output=True, timeout=8)

        control = run_at(target / "a.json", "whoami")
        self.assertEqual(control.returncode, 0)
        self.assertEqual(json.loads(control.stdout)["session_id"], session_id)
        denied = run_at(junction / "a.json", "whoami")
        self.assertEqual(denied.returncode, 2)
        self.assertEqual(denied.stdout, b"")
        denied = run_at(junction / "new.json", "bootstrap", "--project", "demo", "--label", "new")
        self.assertEqual(denied.returncode, 2)
        self.assertFalse((target / "new.json").exists())

    @unittest.skipUnless(os.name == "nt", "Windows mapped-drive classification required")
    def test_grant_on_windows_remote_drive_is_rejected(self):
        import ctypes

        from session_post import cli
        from session_post.mailbox import Mailbox, MailboxError

        grant = self.root / "remote.json"
        args = cli._parser().parse_args([
            "--db", str(self.db), "--credential", str(grant),
            "bootstrap", "--project", "demo", "--label", "remote",
        ])
        local_store = Mailbox(self.db)
        with (
            mock.patch.object(cli, "Mailbox", return_value=local_store),
            mock.patch.object(ctypes.windll.kernel32, "GetDriveTypeW", return_value=4),
        ):
            with self.assertRaises(MailboxError) as error:
                cli._execute(args)
        self.assertEqual(error.exception.code, "invalid_input")
        self.assertFalse(grant.exists())
