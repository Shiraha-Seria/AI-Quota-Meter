---
name: quota-meter
description: Open or refresh the read-only AI Quota Meter MCP App panel to inspect Gemini (Antigravity), Codex (GPT), and local Ollama readiness without sending local billing or subscription amounts to the model.
---

# AI Quota Meter Skill

Use the `open_quota_meter` MCP tool from the `ai-quota-meter` server whenever the user asks to check or open the live multi-model quota panel (Gemini weekly/5h quota, Codex weekly/5h quota, and local Ollama availability).

## Privacy Rules
- `open_quota_meter` returns only high-level remaining percentages and reset times in model context.
- Local subscription dates, currencies, prices, and optional local portraits are loaded exclusively inside the sandboxed UI via the app-only `app_refresh_meter` tool (`visibility: ["app"]`).
- Never invoke LLM inference just to check quotas; all probes use official read-only CLI/local endpoints (`agy usage --json`, `codex app-server` `account/rateLimits/read`, and `GET /api/tags`).
