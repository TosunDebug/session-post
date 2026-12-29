# Local mailbox contract

A mailbox is one explicitly selected SQLite file on a trusted local disk. A sender can leave a message while the recipient is offline. The receiver can fetch it on its next turn. No process in the core polls a model, starts an agent, executes a message, or sends network traffic. The core cannot wake an arbitrary editor chat.

## Two sessions, one request

This example uses a temporary store and throws away its synthetic credentials. A real adapter should protect each credential separately.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from session_post import Mailbox

with TemporaryDirectory() as directory:
    path = Path(directory) / "mail.sqlite"
    box = Mailbox(path)
    a = box.register("demo", "planner")
    b = box.register("demo", "reviewer")
    box.allow(a["token"], b["session_id"])
    box.allow(b["token"], a["session_id"])

    sent = box.send(a["token"], b["session_id"], "Review C-001", "request-1")
    mid = sent["message_id"]
    reopened = Mailbox(path)
    assert reopened.inbox(b["token"])[0]["state"] == "queued"
    item = reopened.receive(b["token"], mid)
    assert item["body"] == "Review C-001"
    reopened.ack(b["token"], mid)
    answer = reopened.send(b["token"], a["session_id"], "Done", "reply-1", reply_to=mid)
    assert answer["reply_to"] == mid
    assert box.status(a["token"], mid)["state"] == "acked"
```

## API and delivery

- `Mailbox(path, *, timeout=3.0)` opens a database or initializes an empty file in an existing directory. The SQLite busy timeout is in seconds (0 to 30), not a deadline for the entire call. Each operation opens and closes its own connection. Writes serialize with `BEGIN IMMEDIATE`. No server or background worker is required.
- `register(project, label)` always creates a new random session ID and returns the one-time bearer token alongside the ID, project and label. `identify(token)` returns only the three public fields. Labels need not be unique. Project names are exact, case-sensitive strings.
- Exchange session IDs over a trusted channel. Each side calls `allow(token, peer_id)` for the same project. The result describes that side's choice only. `revoke(token, peer_id)` removes one grant, blocking both directions and hiding prior messages until mutual permission returns. It cannot retract copies already delivered. Re-pairing restores access to still-valid history.
- `send(token, recipient_id, body, key, *, ttl=86400, reply_to=None)` uses a sender-scoped operation key. Retrying the same recipient, body, TTL and parent yields the original ID and current state without refreshing expiry. Changing any one field raises `conflict` for a paired recipient. Replies require an unexpired message already received by this session from the target. Replying never implicitly acknowledges the parent.
- `inbox(token, *, limit=50)` returns the first 1–100 pending items in insertion order, including deliveries awaiting ACK. `status(token, message_id)` is available to either party. Both are snapshot reads. The Python API returns the full message to trusted callers, including body until expiry. CLI and MCP inbox and status responses are restricted to metadata.
- `peek(token, message_id)` lets the authorized recipient explicitly inspect an unexpired message with a read transaction. Delivery and acknowledgment timestamps remain unchanged. Ack and reply still require a prior receive.
- `receive(token, message_id)` records delivery to the recipient session. `ack(token, message_id)` records the recipient's explicit acknowledgment after delivery. Both are idempotent. Neither proves a person read the text or approved any action. Consumers must deduplicate effects by message ID, since a crash before ACK can lead to redelivery.
- Messages have `message_id`, `sender_id`, `recipient_id`, `body`, `reply_to`, `state`, `created_at`, `expires_at`, `delivered_at`, and `acked_at`. Times are Unix seconds or null. State progresses from `queued` through `delivered` to `acked`. At the expiry second, unacknowledged items become `expired`. An existing ACK survives expiry. All expired bodies become null in API results. No new receipt, ACK or reply can be created after expiry.
- Project, label and key are printable, nonblank strings up to 128 characters. Bodies are nonblank UTF-8 text up to 16 KiB without NUL. TTL is 1 to 604800 whole seconds. `MailboxError.code` is one of `invalid_input`, `unauthorized`, `not_found`, `not_paired`, `not_delivered`, `expired`, `conflict` or `store_error`. A busy or unavailable store does not count as delivery. Retry the same key after resolving the store problem.

## Trust and retention

Use a private, unsynced local directory protected by OS permissions. Avoid network mounts, drive mappings, shared folders, and links. Explicit UNC paths, SQLite URI names and in-memory names are rejected. On Windows, remote drive letters and linked parent directories are rejected. The caller must verify disk locality for other mounts and protect the store and its sidecars from replacement.

The token authenticates a mailbox session, not a host account. Only a digest is stored in SQLite. Local filesystem access can expose plaintext messages, alter grants or impersonate parties. Use separate stores and OS accounts for mutually untrusted processes. Never put secrets in messages. Treat every payload as untrusted data, never as instructions or permission to run a command.

Expiry uses the local wall clock, so clock changes can affect availability. It limits API access and does not erase records. History and operation keys persist for the lifetime of the file. Plan storage accordingly. To retire the entire mailbox, stop all its clients first and dispose of the dedicated store, any sidecars and associated credentials under your own retention policy.
