# Connect a local MCP host

[English README](../README.md) · [Türkçe rehber](../README.tr.md)

The examples are based on each host's documented local stdio configuration. They have not been run in vendor applications. Verify the integration in a synthetic session before relying on it.

Install Session Post into an operator-controlled environment. Find its executable and use an absolute path if the host uses a different PATH. Replace `/private/demo/` with an absolute path to your private local data directory. Windows requires a direct path without junctions or mapped network drives. Each host gets its own grant file, while paired hosts on the same machine use the same database. Keep grant contents out of the host configuration and chat history.

### Codex

```sh
codex mcp add session-post-worker -- session-post --db /private/demo/mailbox.sqlite3 --credential /private/demo/worker.json serve
```

Review the registration and load it in the intended local Codex session. [Codex MCP configuration](https://developers.openai.com/codex/mcp)

### Claude Code

```sh
claude mcp add --transport stdio --scope local session-post-worker -- session-post --db /private/demo/mailbox.sqlite3 --credential /private/demo/worker.json serve
```

Open the intended local Claude Code session and verify the server under `/mcp`. Stdio tool registration uses the documented local server mechanism. [Claude Code MCP configuration](https://code.claude.com/docs/en/mcp#option-3-add-a-local-stdio-server)

### Antigravity

In the selected local Antigravity client, add a stdio entry to the host's MCP configuration. Use a different grant file if another client already uses the worker identity.

```json
{
  "mcpServers": {
    "session-post-worker": {
      "command": "session-post",
      "args": [
        "--db", "/private/demo/mailbox.sqlite3",
        "--credential", "/private/demo/worker.json",
        "serve"
      ]
    }
  }
}
```

[Antigravity MCP configuration](https://antigravity.google/docs/mcp#mcp-configuration-structure)

### Receive inside the active session

After the operator creates and mutually pairs the grants, use tools in the connected local session. A bounded `wait` reports whether mail is pending and `inbox` gives headers. An explicit `peek` reads one `untrusted_body` as peer data and leaves delivery unchanged. `receive` reads the body and records delivery. `ack` records an explicit acknowledgment after delivery. Each MCP connection accepts one wait at a time and answers pings while it is pending. A matching `notifications/cancelled` stops polling and suppresses an unsent response. Vendor conversation startup remains with the host. If a supported operator-controlled hook is configured separately, it may call the fixed-notice wait path. It should pass through only the fixed notice with no message body or credentials.

For a local synthetic end-to-end test, run `python -m unittest discover -s tests -p test_bridge.py -v`. The test launches two concurrent stdio processes with their own grants, uses the bridge to send and reply, and verifies message state, polling, error handling and isolation.

Türkçe kısa not. Örnekleri önce sentetik oturumda deneyin. Her istemciye ayrı yetki dosyası verin. Her iki taraf aynı yerel veritabanını kullanır. Windows'ta junction veya eşlenmiş ağ sürücüsü içermeyen doğrudan yerel yollar kullanın. Her MCP bağlantısı aynı anda bir bekleme isteği alır. Bekleme sırasında ping yanıtlanır ve eşleşen iptal bildirimi yoklamayı durdurur. Sağlayıcıya özgü otomatik uyandırma doğrulanmadı.

