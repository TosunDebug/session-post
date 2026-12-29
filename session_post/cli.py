"""Operator bootstrap and local session commands."""

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from .bridge import MAX_BODY, VERSION, Session, public_error, serve
from .mailbox import Mailbox, MailboxError, _store_path


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        # Argparse's default failure text can reflect arbitrary argument values.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid command or arguments. Use --help.\n")


def _parser():
    parser = _Parser(prog="session-post", description="Local mailbox for explicitly paired sessions.")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--db", type=Path, required=True, help="Operator-selected local mailbox database")
    parser.add_argument(
        "--credential", type=Path, required=True, help="Path to this session's private grant file"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    bootstrap = commands.add_parser("bootstrap", help="Create a session and a new grant file")
    bootstrap.add_argument("--project", required=True)
    bootstrap.add_argument("--label", required=True)

    commands.add_parser("whoami", help="Print the bound session's public identity")
    for action in ("allow", "revoke"):
        command = commands.add_parser(action, help=f"Locally {action} one peer")
        command.add_argument("peer_id")

    send = commands.add_parser("send", help="Send a message body read from UTF-8 stdin")
    send.add_argument("recipient_id")
    reply = commands.add_parser("reply", help="Reply with a body read from UTF-8 stdin")
    reply.add_argument("message_id")
    for command in (send, reply):
        command.add_argument("--key", required=True, help="Stable retry key for this message")
        command.add_argument("--ttl", type=int, default=86400, help="Message lifetime in seconds")

    for action in ("peek", "receive", "ack", "status"):
        command = commands.add_parser(action)
        command.add_argument("message_id")

    inbox = commands.add_parser("inbox", help="Print pending message headers")
    inbox.add_argument("--limit", type=int, default=50)
    wait = commands.add_parser("wait", help="Wait for a fixed pending-mail notice")
    wait.add_argument("--timeout", type=int, default=5, help="Polling time in seconds, 0 to 60")
    commands.add_parser("serve", help="Start a stdio MCP adapter bound to this grant")
    return parser


def _bootstrap(store, path, project, label):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    created = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb") as output:
            registration = store.register(project, label)
            grant = {"format": 1, "session_id": registration["session_id"], "token": registration["token"]}
            output.write(json.dumps(grant, ensure_ascii=True).encode("ascii") + b"\n")
            output.flush()
            os.fsync(output.fileno())
    except (MailboxError, OSError):
        try:
            if os.path.samestat(created, path.lstat()):
                path.unlink()
        except OSError:
            pass
        raise
    return {field: registration[field] for field in ("project", "label", "session_id")}


def _load_grant(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError
        if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError
        raw = source.read(8193)
    if len(raw) > 8192:
        raise ValueError
    grant = json.loads(raw.decode("utf-8"))
    if (
        not isinstance(grant, dict)
        or set(grant) != {"format", "session_id", "token"}
        or type(grant["format"]) is not int
        or grant["format"] != 1
        or not isinstance(grant["session_id"], str)
        or not isinstance(grant["token"], str)
    ):
        raise ValueError
    return grant


def _body():
    data = sys.stdin.buffer.read(MAX_BODY + 1)
    if len(data) > MAX_BODY:
        raise ValueError
    return data.decode("utf-8")


def _execute(args):
    db = args.db
    credential = _store_path(args.credential)
    store = Mailbox(db)
    action = args.command
    if action == "bootstrap":
        return _bootstrap(store, credential, args.project, args.label)
    grant = _load_grant(credential)
    token = grant["token"]
    identity = store.identify(token)
    if identity["session_id"] != grant["session_id"]:
        raise ValueError
    if action == "whoami":
        return identity
    if action == "allow":
        return store.allow(token, args.peer_id)
    if action == "revoke":
        return store.revoke(token, args.peer_id)

    # A short independent SQLite busy timeout keeps polling from waiting behind a writer.
    waiting_store = Mailbox(db, timeout=0.05) if action in {"serve", "wait"} else store
    session = Session(store, waiting_store, token, identity["session_id"])
    if action == "serve":
        return serve(session, sys.stdin.buffer, sys.stdout.buffer)

    arguments = {
        name: getattr(args, name)
        for name in ("recipient_id", "message_id", "key", "ttl", "limit", "timeout")
        if hasattr(args, name)
    }
    if action in {"send", "reply"}:
        arguments["body"] = _body()
    return session.call(action, arguments)


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        result = _execute(args)
        if args.command == "serve":
            return result
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except MailboxError as error:
        code = public_error(error)
        print(f"Session Post: {code}", file=sys.stderr)
        return 2 if code == "invalid_input" else 1
    except (ValueError, RecursionError):
        print("Session Post: invalid input or grant", file=sys.stderr)
        return 2
    except OSError:
        print("Session Post: local I/O failed", file=sys.stderr)
        return 1
