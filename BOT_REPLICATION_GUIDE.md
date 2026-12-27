# Bot One-Click Replication Guide (`ai-quota-meter`)

> **Target audience**: Any AI coding agent (Antigravity, Codex, Cursor, Hermes, etc.) asked by a user to replicate a multi-model quota monitor as an **Antigravity Plugin (MCP App)**, **Codex CLI Statusline / Plugin**, and/or **Standalone Desktop Floating Widget**.
>
> **Strict Exclusion (Artwork / Copyright)**: This guide intentionally excludes all third-party, fan-art, or CC-NC character portraits. Always ship original inline SVG emblems in code/Git, and expose an optional user-local `portraits_dir` config key so users may place their own local PNG/SVG files outside Git.

---

## 1. Architecture Overview (1 Core + 4 Shells)

Never couple quota probing logic into UI code or an orchestration MCP server. Split the system into:

1. **`core/` (Zero-Dependency Python 3.10+ Read-Only Collector + TTL Cache)**
   - Discovers local CLIs via `config.json` -> env vars -> `PATH` -> platform defaults (never hardcode user-specific paths in Git).
   - Strips API keys (`OPENAI_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `DEEPSEEK_API_KEY`) from child subprocess environments.
   - Uses a thread-safe TTL cache (`QuotaCache`) with **non-blocking background refresh** so fast polling (like Codex statusline's 1-second timer) can render while a probe is running without hammering CLIs.
2. **`mcp_server/server.py` (Unified Stdio JSON-RPC 2.0 MCP Server)**
   - One pure-stdlib newline-delimited JSON-RPC server serves **both** Antigravity MCP Apps and Codex CLI Statusline.
   - Enforces a strict **Model vs. App privacy boundary**.
3. **Four presentation shells**
   - **Antigravity Plugin (`antigravity-plugin/`)**: MCP App (`ui://` self-contained HTML) mounted in `aux_pane`, `global`, and inline chat.
   - **Codex Plugin / Statusline (`codex-plugin/`)**: Codex CLI footer returning a structured JSON UI tree.
   - **Desktop Floating Widget (`desktop-widget/meter_widget.pyw`)**: Always-on-top Tkinter window for users who want a system-wide desktop overlay outside any IDE.
   - **Mobile companion (`mobile/`)**. An optional read-only mobile dashboard and Scriptable widget. Run `python -B mobile/serve.py --demo` for synthetic loopback-only data. The desktop plugin does not launch it.

---

## 2. Official Read-Only Data Sources (Zero Token Consumption)

Do **not** invoke LLM completions, scrape browser cookies, or read private auth tokens. Use only official read-only metadata interfaces:

### 2.1 Gemini (Antigravity CLI)
- **Command**: `agy usage --json` (timeout 15s, no stdin).
- **Parse**: Take the last non-empty JSON line -> `command.data.groups` -> find group whose `name` contains `"gemini"` -> iterate `buckets` (skip `disabled == true`):
  - `window`: `"weekly"` or `"5h"`
  - `remaining_fraction`: float in `[0, 1]` -> `round(frac * 100, 1)`
  - `reset_time`: ISO-8601 UTC timestamp
- **Effective remaining %**: `min(weekly_pct, five_hour_pct)`.

### 2.2 ChatGPT (OpenAI Codex CLI)
- **Fast path (optional)**: If user configures a fresh local cache JSON (`<= 900s` old), read `windows` (`window_minutes` in `{10080, 300}`).
- **Direct official read-only path**: Spawn `codex app-server -c model_provider="openai"` over stdio and send three newline-delimited JSON-RPC messages:
  1. `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":"ai-quota-meter","version":"1.2.0"},"capabilities":{}}}`
  2. `{"jsonrpc":"2.0","method":"initialized","params":{}}`
  3. `{"jsonrpc":"2.0","id":2,"method":"account/rateLimits/read","params":{}}`
- **Parse response `id == 2`**: Look in `result.rateLimitsByLimitId` (fallback `result.rateLimits`) -> inspect `primary` and `secondary`:
  - `windowDurationMins`: `10080` (`weekly`) or `300` (`5h`)
  - `remainingPercent` (or `100 - usedPercent`)
  - `resetsAt`: UNIX timestamp or ISO-8601 string
- Always terminate the short-lived `codex app-server` subprocess in a `finally` block.

### 2.3 Local Ollama
- **Endpoint**: `GET http://127.0.0.1:11434/api/tags` with `ProxyHandler({})` (bypass system proxy!) and 2–3s timeout.
- **Parse**: `ready = True`, `model_count = len(data["models"])`, optional check for `ollama_target_model`.

### 2.4 Local-Only Subscription & Budget References (Optional, Never Sent to Models)
- Stored ONLY in the user's private config file (`%LOCALAPPDATA%\ai-quota-meter\config.json` on Windows, `~/.config/ai-quota-meter/config.json` on macOS/Linux), or optionally bridged read-only from an existing local `budget.json`.
- Schema per item:
  ```json
  {
    "name": "Provider · Plan",
    "provider": "gemini | codex | other",
    "plan": "Annual Pro",
    "billing_cycle": "annual | monthly",
    "start_date": "YYYY-MM-DD",
    "renew_date": "YYYY-MM-DD",
    "billing_currency": "USD",
    "billing_amount": 199,
    "estimate_cny": 1400,
    "monthly_estimate_cny": 117,
    "note": "User-provided estimate; actual charge varies with FX."
  }
  ```

---

### 2.5 Subscription display in 1.2.0

Use `core/subscriptions.py` in both the Tk widget and the MCP App. Match explicit provider plan fields against known labels. An unknown plan stays unknown unless a local subscription reference or a manual label is present. A billing cycle needs its own explicit source. Keep manual labels across ordinary refresh and explicit identification. Never infer a tier from a model name or a percentage.

A user can choose or type a plan and select monthly, annual or unspecified. Saving changes one entry in `plan_labels` in the user's JSON file. Reset removes just that entry. Use the same private absolute configuration path in both clients. Disable editing in hosts that cannot isolate app-only tools. The visibility metadata is a UI contract. It does not protect the stdio transport from a local process with access to that transport.

When enabled by the user, `show_codex_activity` adds local numeric activity summaries. `activity_only: true` must not run cloud probes. Keep this feature off by default. Exclude identifiers, messages, plan labels, local model names and all billing data from public results.

## 3. Privacy Boundary (Mandatory)

| Surface / Tool | Visibility | Allowed Data | Forbidden Data |
|---|---|---|---|
| `open_quota_meter` | `model` + `app` | Release version, remaining %, reset timestamps, Ollama ready count | Billing prices, API balances, subscription dates, personal file paths, task bodies, portraits |
| `app_refresh_meter` | `["app"]` ONLY (`_meta.ui.visibility = ["app"]`) | Full local dashboard state + local subscriptions + optional local portrait data URIs | API keys, auth tokens, raw billing HTML |
| `app_set_subscription` | `["app"]` ONLY | On editor confirmation, change the display label for `codex` or `gemini` | Arbitrary file paths, arbitrary configuration writes, billing or login changes |
| `ui://ai-quota-meter/statusline` | Codex TUI host | Compact badges (`Gemini XX%`, `ChatGPT XX%`, `Ollama ON/OFF`) | Billing prices, paths, secrets |

---

## 4. Antigravity Plugin Specification (MCP App)

### 4.1 Discovery Path & Bundle Layout
Install into `~/.gemini/config/plugins/<plugin-dir>/` (Windows: `%USERPROFILE%\.gemini\config\plugins\ai-quota-meter\`):
```text
ai-quota-meter/
├── plugin.json             # name, displayName, version, description, logo, suggestedPrompts
├── mcp_config.json         # uses ${PLUGIN_ROOT} to launch server/mcp_server/server.py
├── assets/logo.svg         # original 128x128 SVG with ~10% margin
├── skills/quota-meter/SKILL.md
└── server/
    ├── core/
    └── mcp_server/
```

### 4.2 Tool Metadata & Entrypoints
- Attach `_meta` to `open_quota_meter`:
  ```json
  {
    "ui": { "resourceUri": "ui://ai-quota-meter/app.html" },
    "com.google.antigravity/ui": {
      "entrypoints": [
        { "type": "aux_pane", "title": "模型额度", "hideFloatingComposer": true },
        { "type": "global", "title": "模型额度" }
      ]
    }
  }
  ```
- Serve `ui://ai-quota-meter/app.html` from `resources/read` with `mimeType: "text/html;profile=mcp-app"` (limit 10 MiB, self-contained HTML, zero external `<script src>` / CDN links so default CSP `default-src 'none'` passes).
- **SEP-1865 Iframe Bridge**:
  - For Node/TS builds, bundle `@modelcontextprotocol/ext-apps` (`App`, `applyDocumentTheme`, `applyHostStyleVariables`) into a single HTML file with Vite (`vite-plugin-singlefile`) or `esbuild --bundle`.
  - For zero-npm builds (used in this repo), implement the exact SEP-1865 JSON-RPC 2.0 `window.parent.postMessage` lifecycle:
    1. Send `ui/initialize` (`protocolVersion: "2026-01-26"`, `appInfo`, `appCapabilities`).
    2. Apply `hostContext.theme` and `hostContext.styles.variables` (`--color-background-*`, `--color-text-*`, `--color-border-*`, `--font-sans`).
    3. Send `ui/notifications/initialized`.
    4. Reply `{}` to host `ping`, handle `ui/notifications/host-context-changed` and `ui/notifications/tool-result`, emit `ui/notifications/size-changed` via `ResizeObserver`.
    5. Call `tools/call` -> `app_refresh_meter` (`visibility: ["app"]`) to load local-only subscriptions and manual/periodic refreshes.

---

## 5. Codex CLI Custom Statusline & Plugin Specification

- Codex plugins use `.codex-plugin/plugin.json` + `.mcp.json` (incompatible manifest with Antigravity, so keep them in sibling folders sharing `mcp_server/server.py`).
- Advertise one statusline tool in `tools/list`:
  ```json
  "_meta": {
    "openai/ui": {
      "entrypoints": [
        { "type": "statusline", "resourceUri": "ui://ai-quota-meter/statusline" }
      ]
    }
  }
  ```
- On `resources/read` for `ui://ai-quota-meter/statusline`:
  - Read `params._meta["com.openai/codex-statusline-state"]`.
  - Return `mimeType: "application/json"` with a Codex UI tree (`row` / `text` / `badge` / `italic`, under 64 KiB JSON & 256 nodes).
  - **Must be non-blocking**: Codex refreshes ~1/sec with a 5s deadline; always return the cached snapshot immediately and refresh CLIs asynchronously on a background thread.

---

## 6. Standalone Desktop Floating Widget & Auto-Start (Optional OS Overlay)

Antigravity MCP Apps live inside the IDE pane and cannot float globally above other OS apps, and Codex Desktop does not currently mount third-party side-pane widgets. When a user wants an always-on-top desktop widget that follows Codex/Antigravity or boots with Windows:
- Reuse `core.collectors.QuotaCache` directly from a lightweight Tkinter window (`root.attributes("-topmost", True)`).
- Keep all CLI probes off the Tk main thread (`threading.Thread` + `queue.SimpleQueue` polled via `root.after`).
- **Singleton lock**: On Windows, acquire `CreateMutexW(None, False, "Local\\AIQuotaMeter.DesktopWidget.v1")` and exit silently if `GetLastError() == 183` (`ERROR_ALREADY_EXISTS`), so simultaneous Windows Startup + Codex MCP + Antigravity MCP launches never spawn duplicate windows.
- **MCP-host auto-start (`auto_start_desktop_widget`)**:
  - Default to `false` in open-source templates; users opt in via their local private `config.json`.
  - Guard against headless/service environments: skip if Windows Session 0 (`ProcessIdToSessionId == 0`) or `AI_QUOTA_METER_NO_AUTOSTART=1`, and skip if `FindWindowW(None, "AI Quota Meter")` already finds the window.
  - **Critical Windows pitfall**: Launch `pythonw.exe` with `stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, close_fds=True` (never inherit the MCP stdio pipe!) and `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP` **only** — do **not** combine `DETACHED_PROCESS | CREATE_NO_WINDOW`, which breaks GUI launch on Windows.
- **Windows Startup shortcut**: Use `scripts/install_windows_startup.ps1` targeting `pythonw.exe` directly (avoiding `.cmd` console flash on login).
- Optional advanced extension (Windows-only): accept one-way numeric IPC via `FindWindowW` + `PostMessageW` (custom window message) to display live call counts without opening any TCP listener port.

---

## 7. Verification Checklist for Any Replicating Bot

Before reporting completion, run an automated check (like `scripts/verify_all.py`) verifying:
1. **Hygiene**: Zero hardcoded user directories, zero API keys, zero non-redistributable PNG/JPG/EXE/DLL binaries inside the Git tree.
2. **Stdio MCP Protocol**: `initialize` -> `notifications/initialized` -> `ping` -> `tools/list` -> `resources/list` -> `resources/read` (both `app.html` and `statusline`) -> `tools/call` (`open_quota_meter` + `app_refresh_meter` + isolated `app_set_subscription` save/reset).
3. **Privacy Assertion**: Confirm `open_quota_meter` `content` & `structuredContent` do NOT contain `subscriptions`, billing amounts, or `portraits`.
4. **Live Host Discovery**:
   - Antigravity: verify plugin directory under `~/.gemini/config/plugins/` appears in `GetAllPlugins`.
   - Codex: verify `[mcp_servers.ai_quota_meter]` is registered cleanly in `~/.codex/config.toml` (with backup) without invoking paid/quota-limited inference.


## 8. Upgrade check

Verify `open_quota_meter.structuredContent.meter_version` in the intended client after reconnecting the server, then in a new session. The expected value in this release is `1.2.0`. Read the HTML resource and test the editor separately. The HTML file can be newer than the resident Python process. Use a disposable local profile for edit tests and keep real login and refresh preferences unchanged. See [README](README.md) for the commands.

## Mobile, task privacy and banked resets

- The official [Codex App Server](https://learn.chatgpt.com/docs/app-server) returns `result.rateLimitResetCredits` with an authoritative `availableCount`. The credits array may be absent or capped. Keep only a valid nonnegative count and the earliest expiry supported by complete available records. Never redeem a reset. The app-only `providers.codex.banked` field is omitted from the model response and CLI statusline.
- `mobile/serve.py` is opt-in. It shares the public collectors and plan preferences. A separate worker runs on the configured interval. Widget requests never start a provider call. Only `--tailscale` requests a foreground HTTPS listener for the same signed-in user. Keep Funnel off. If 8443 is occupied, leave the current service in place.
- Task state, display names, local activity summaries and the optional balance export have separate command-line switches. The default never opens task databases. Only enable names after checking them for personal information. Do not copy private icons, generated scripts, local configs or billing sessions into a release.
- Test with `python -B scripts/test_resets.py` and `python -B scripts/test_mobile.py`. The optional Node.js simulation runs the packaged script. Confirm WidgetKit scheduling separately on a physical device, as described in the [mobile guide](mobile/README.md).

## Account token activity and model provenance

- Keep the official account/usage/read totals in the app-only activity object. Calendar weeks start Sunday. Label the last reported date and distinguish the current 52-week chart window from account lifetime. See the [Codex chart implementation](https://github.com/openai/codex/blob/main/codex-rs/tui/src/analytics/activity_chart.rs).
- A token usage record can reflect [sampling settings](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/mod.rs). Only a matching server diagnostic or explicit reroute can populate the reported model. Unknown stays unknown. Never expose thread or turn identifiers, event text, or raw daily records.
- A desktop activity-only poll cannot initiate a provider request. Respect the cloud switch and mobile activity opt-in. No sign-in, redeem, or inference methods are needed. Run the token and dashboard suites alongside the existing checks.

### Mobile revision 2.4

Keep the original four widget parameters and accept 轮播 for opt-in rotation. Select one view before the request. Advance a single local page digit only after a valid response. Never write amounts or titles to that cache. Web activity uses line charts over a Sunday-aligned 52-week window. All widget responses omit the daily calendar. Compact widgets opt into a trend with `X-Quota-Trend: week`. A compact home view gets up to 20 relative weekly levels without token counts or a model identifier. Keep task views free of account activity. Render a text trend if the native chart cannot be drawn. In the browser, average reported days only, count explicit zeros and hide expired reset countdowns. Leave unreported days blank. Only the app display may see account statistics.

Verify a running conversation, terminal state, page suspension and a new turn with the same name. Exclude attached threads and duplicate Hub work. Preserve periodic refresh after restoring the page, including when a page transition does not set the persisted flag. Use synthetic summaries for UI snapshots.
