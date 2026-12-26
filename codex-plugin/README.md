# Codex CLI Statusline & MCP Plugin

`ai-quota-meter` exposes a Codex-compatible custom statusline entrypoint via the exact same unified stdio MCP server (`../mcp_server/server.py`).

## Quick Enable (Codex CLI)

1. Register the stdio MCP server without running model inference.
   ```bash
   codex mcp add ai_quota_meter -- python3 -X utf8 /absolute/path/to/ai-quota-meter/mcp_server/server.py
   ```
   Or on Windows PowerShell, run `../scripts/install_codex_statusline.ps1`.
2. Start a new Codex CLI session, run `/statusline`, choose **Choose a status line provider**, and select **AI Quota Meter**.

## Display preferences

The CLI footer shows quota and local readiness only. Use the desktop widget's 订阅 tab or an MCP Apps host to change the plan display. The detected tier, manual labels and optional local statistics stay out of the footer and model responses. See the [main guide](../README.md) for the refresh and reconnection steps.
