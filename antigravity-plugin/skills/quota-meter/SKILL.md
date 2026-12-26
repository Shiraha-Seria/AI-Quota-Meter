---
name: quota-meter
description: Open or refresh the AI Quota Meter MCP App panel to inspect Gemini (Antigravity), ChatGPT (Codex), and local Ollama readiness without sending local billing or subscription amounts to the model.
---

# AI Quota Meter Skill

Use the `open_quota_meter` MCP tool from the `ai-quota-meter` server whenever the user asks to check or open the live multi-model quota panel (Gemini weekly/5h quota, Codex weekly/5h quota, and local Ollama availability).

## Privacy Rules
- `open_quota_meter` returns only high-level remaining percentages and reset times in model context.
- Local subscription dates, currencies, prices, and optional local portraits are loaded exclusively inside the sandboxed UI via the app-only `app_refresh_meter` tool (`visibility: ["app"]`).
- Never invoke LLM inference just to check quotas; all probes use official read-only CLI/local endpoints (`agy usage --json`, `codex app-server` `account/rateLimits/read`, and `GET /api/tags`).

## Subscription labels

The app shows a reported tier when available. Direct people to the 订阅 tab for 重新识别, 修改 or 恢复自动. Only a user action in the editor may invoke the app-only `app_set_subscription` tool. Never ask for credentials or prices in chat. The model-facing quota tool cannot edit display settings.
