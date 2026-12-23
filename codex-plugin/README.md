# Codex CLI Statusline & MCP Plugin

`ai-quota-meter` exposes a Codex-compatible custom statusline entrypoint via the exact same unified stdio MCP server (`../mcp_server/server.py`).

## Quick Enable (Codex CLI)

1. Register the stdio MCP server (no LLM inference, zero quota consumed):
   ```bash
   codex mcp add ai_quota_meter -- python3 -X utf8 /absolute/path/to/ai-quota-meter/mcp_server/server.py
   ```
   Or on Windows PowerShell, run `../scripts/install_codex_statusline.ps1`.
2. Start a new Codex CLI session, run `/statusline`, choose **Choose a status line provider**, and select **AI Quota Meter**.

## Design Notes
- Codex polls the statusline resource (`ui://ai-quota-meter/statusline`) about once per second.
- `server.py` serves cached results immediately (`<2 ms`) and refreshes `agy usage --json` / `codex app-server` asynchronously on a TTL timer (`cache_ttl_seconds`, default 60s), so polling never blocks or rate-limits your CLI.
