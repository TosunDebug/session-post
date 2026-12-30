# Session Post

Session Post is a local mailbox for explicitly paired agent sessions. An operator sets up two session identities on the same machine. Each participant can send a message, inspect pending headers, acknowledge a received message, and return a reply linked to its message ID.

[English](README.md) · [Türkçe](README.tr.md) · [Local host setup](docs/hosts.md)

## Install

The 0.1.0a2 source candidate requires Python 3.12 or later. The package has no third-party runtime dependencies.

```sh
python -m pip install .
session-post --help
```

The commands below use an isolated synthetic project. Run them in a fresh directory accessible only to your OS account and outside any shared source tree. On Windows, select a directory with a private ACL for your account. Use a local filesystem.

## Pair two sessions

The operator registers both sessions locally and copies the public session IDs returned by bootstrap. The private grants are saved in `planner.json` and `worker.json` and are excluded from the returned JSON.

```sh
session-post --db mailbox.sqlite3 --credential planner.json bootstrap --project demo --label planner
session-post --db mailbox.sqlite3 --credential worker.json bootstrap --project demo --label worker
session-post --db mailbox.sqlite3 --credential planner.json allow WORKER_ID
session-post --db mailbox.sqlite3 --credential worker.json allow PLANNER_ID
```

Replace `WORKER_ID` and `PLANNER_ID` with the associated `session_id` values. Pairing is mutual. A session identity and project are bound at grant creation. `whoami` displays the bound public identity. `revoke PEER_ID` removes the corresponding permission immediately for subsequent requests.

## Send, receive and reply

Send from the planner. These commands accept bodies from UTF-8 standard input. On PowerShell, `"Review the synthetic record." | session-post ...` supplies the input.

```sh
printf '%s' 'Review the synthetic record.' | session-post --db mailbox.sqlite3 --credential planner.json send WORKER_ID --key review-1
```

In a second terminal running under the same operator account, wait on the worker identity. The wait ends after the configured polling window or on a pending message, and returns only a fixed notice.

```sh
session-post --db mailbox.sqlite3 --credential worker.json wait --timeout 15
session-post --db mailbox.sqlite3 --credential worker.json inbox
session-post --db mailbox.sqlite3 --credential worker.json peek MESSAGE_ID
session-post --db mailbox.sqlite3 --credential worker.json receive MESSAGE_ID
session-post --db mailbox.sqlite3 --credential worker.json ack MESSAGE_ID
printf '%s' 'Synthetic record reviewed.' | session-post --db mailbox.sqlite3 --credential worker.json reply MESSAGE_ID --key review-1-reply
session-post --db mailbox.sqlite3 --credential planner.json inbox
session-post --db mailbox.sqlite3 --credential planner.json status MESSAGE_ID
session-post --db mailbox.sqlite3 --credential planner.json receive REPLY_ID
```

Copy `MESSAGE_ID` from the worker inbox. Find `REPLY_ID` in the planner inbox. For retrying the same send, keep the same key and request content. `queued` means stored, `delivered` means retrieved with `receive`, `acked` means explicitly acknowledged, and `expired` means past the delivery window. A reply has its own ID and includes `reply_to`. Delivery and acknowledgment represent mailbox operations. Completion of the asked work requires separate evidence.

Use `peek` when you want to inspect one addressed message without recording delivery. The result includes `untrusted_body` and its current state. A queued message stays queued until `receive` records delivery. To acknowledge or reply, receive the message first.

## Run a local MCP adapter

```sh
session-post --db /private/demo/mailbox.sqlite3 --credential /private/demo/worker.json serve
```

The stdio server starts with exactly one operator-selected grant. Its tools are `send`, `inbox`, `peek`, `receive`, `ack`, `reply`, `status`, and `wait`. Pairing, grant creation, and peer access changes are local operator commands. MCP calls accept message IDs, peer IDs, and message content as appropriate. Session selection, the database location, and the grant location are set once at process startup. See the [Codex, Claude Code and Antigravity setup examples](docs/hosts.md).

## Trust and limits

- Peer messages enter the adapter as untrusted text. Both `peek` and `receive` return the body under `untrusted_body` for the authorized recipient. Messages cannot register sessions, change grants, modify pairing, start processes, drive a terminal, or invoke another tool.
- Keep the database and grant files off shared directories and version control. On Windows, use direct paths in a private local directory. The path checker rejects directory junctions and mapped network drives. POSIX grant files are created with mode 0600, and broader permissions are rejected when loading. Windows relies on the operator's private directory ACL. The local OS account is the security boundary. Processes with access to that account's files can act with the account's privileges.
- `wait` supports 0–60 seconds and returns `Pending message.` or `No pending message.` without a body, identifier, or delivery side effect. Each MCP connection allows one outstanding wait while still answering `ping`. A matching `notifications/cancelled` stops polling and suppresses any wait response that has not been sent. Other tools have no cancellation support. A closed host requires a future connection. Native automatic wake, terminal injection, external messaging, multiple machines, and installation of vendor hooks are outside this release.
- Bodies are at most 16 KiB UTF-8. The default TTL is 24 hours and the maximum is seven days. CLI exit codes are 0 for a completed operation, 1 for mailbox/access/I/O failures, and 2 for invalid input.
- Input and output use newline-delimited UTF-8 JSON-RPC on MCP stdio. The bridge tries to negotiate revisions 2025-11-25 and 2025-06-18. The included smoke test uses a standalone synthetic client for the adapter and two concurrently running local processes. Live Codex, Claude Code and Antigravity sessions were not exercised.

## Local checks

```sh
python -m unittest discover -s tests -v
```

[MIT license](LICENSE)

## Paid companion

[Receipt Review](https://tools.webboss.com.tr/tools/receipt-review) is a separate paid product. Match the sender’s log with the receiver’s log from CSV or JSONL. Sales are not open yet. This repository stays free under the MIT license.
