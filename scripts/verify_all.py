"""End-to-end verification and open-source privacy/license audit for ai-quota-meter."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_PY = REPO_ROOT / "mcp_server" / "server.py"

FORBIDDEN_PATTERNS = [
    (re.compile(r"[A-Z]:[\\/]+(?:Users|Documents and Settings)[\\/]+[^\\/\s<>$%]+", re.I), "Personal profile path"),
    (re.compile(r"\b(?:sk-|ghp_|github_pat_)[A-Za-z0-9_-]{20,}"), "Potential API key or access token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "Private key"),
    (re.compile(r"https?://[^/\s:@]+:[^/\s]+@"), "Credentials in URL"),
]


def audit_repo_hygiene() -> None:
    issues: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if ".git" in path.parts or "__pycache__" in path.parts:
            continue
        if path.is_file():
            if path.name in ("config.json", ".env", "auth.json") or path.name.endswith(".local.json"):
                issues.append("Local configuration in the distribution folder")
                continue
            if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".exe", ".dll", ".sqlite", ".sqlite3"):
                issues.append(f"Disallowed binary/image in repo: {path.relative_to(REPO_ROOT)}")
                continue
            if path.name == "verify_all.py":
                continue
            try:
                text = path.read_text("utf-8")
            except UnicodeDecodeError:
                continue
            for regex, label in FORBIDDEN_PATTERNS:
                if regex.search(text):
                    issues.append(f"{label} found in {path.relative_to(REPO_ROOT)}")
    if issues:
        raise AssertionError("Repo hygiene audit failed:\n- " + "\n- ".join(issues))
    print("[PASS] No flagged credentials, local configuration or disallowed binaries in the distribution.")


def verify_mcp_stdio(workspace: Path) -> None:
    import os
    env = dict(os.environ)
    cfg = workspace / "settings.json"
    # An unsupported scheme fails inside urllib without even a loopback connection.
    original = {"enable_cloud_probes": False, "show_codex_activity": False,
                "ollama_base_url": "offline://fixture", "auto_start_desktop_widget": False}
    cfg.write_text(json.dumps(original), encoding="utf-8")
    for key in ("OLLAMA_HOST", "AI_QUOTA_METER_HTML", "AI_QUOTA_METER_AUTO_START_WIDGET"):
        env.pop(key, None)
    env.update(AI_QUOTA_METER_NO_AUTOSTART="1", AI_QUOTA_METER_CONFIG=str(cfg),
               AI_QUOTA_METER_LOCAL_ONLY="1", CODEX_HOME=str(workspace))
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", "-X", "utf8", str(SERVER_PY)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert proc.stdin and proc.stdout

    def rpc(req: dict) -> dict:
        proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, "MCP server closed stdout unexpectedly"
        return json.loads(line)

    try:
        # 1. initialize
        r1 = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        assert r1["result"]["serverInfo"]["name"] == "ai-quota-meter"
        version = r1["result"]["serverInfo"]["version"]
        assert version == "1.2.0"
        assert "tools" in r1["result"]["capabilities"]
        assert "resources" in r1["result"]["capabilities"]
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
        proc.stdin.flush()

        # 2. ping
        r2 = rpc({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}})
        assert r2["result"] == {}

        # 3. tools/list
        r3 = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
        tools = {t["name"]: t for t in r3["result"]["tools"]}
        assert "open_quota_meter" in tools
        assert "app_refresh_meter" in tools
        assert "codex_statusline" in tools
        edit = tools["app_set_subscription"]
        assert edit["_meta"]["ui"]["visibility"] == ["app"]
        assert edit["inputSchema"]["additionalProperties"] is False
        assert tools["app_refresh_meter"]["_meta"]["ui"]["visibility"] == ["app"]
        ag_eps = tools["open_quota_meter"]["_meta"]["com.google.antigravity/ui"]["entrypoints"]
        assert {e["type"] for e in ag_eps} == {"aux_pane", "global"}
        cdx_eps = tools["codex_statusline"]["_meta"]["openai/ui"]["entrypoints"]
        assert cdx_eps[0]["type"] == "statusline"

        # 4. resources/read - Antigravity MCP App HTML
        r4 = rpc({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://ai-quota-meter/app.html"}})
        app_res = r4["result"]["contents"][0]
        assert app_res["mimeType"] == "text/html;profile=mcp-app"
        assert len(app_res["text"].encode("utf-8")) < 10 * 1024 * 1024
        assert all(text in app_res["text"] for text in ("ui/initialize", "app_set_subscription", "identifyPlans",
                                                       "resetSlots", f"version: '{version}'"))
        assert "<script src=" not in app_res["text"].lower()

        # 5. tools/call - open_quota_meter (model-safe)
        r5 = rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "open_quota_meter", "arguments": {}}})
        model_text = r5["result"]["content"][0]["text"]
        structured = r5["result"]["structuredContent"]
        assert "subscriptions" not in structured, "Subscriptions must NOT leak in model-facing tool output"
        assert "portraits" not in structured, "Portraits must NOT leak in model-facing tool output"
        assert structured["meter_version"] == version and "ChatGPT=" in model_text
        assert "banked" not in structured["providers"]["codex"]
        assert not structured["cloud_enabled"]
        print("[PASS] Version, quota fields and app-only tool visibility verified.")

        # 6. tools/call - app_refresh_meter (app-only)
        r6 = rpc({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "app_refresh_meter", "arguments": {}}})
        app_payload = r6["result"]["structuredContent"]
        assert "providers" in app_payload and "subscriptions" in app_payload
        codex = app_payload["providers"]["codex"]
        assert codex["status"] == "paused" and codex["banked"] is None
        assert app_payload["plan_sources"] == {"gemini":"unknown", "codex":"unknown"}
        assert json.loads(cfg.read_bytes()) == original

        # Only this fixture can be edited. The second public response must still be private.
        def call(index, tool, **args):
            return rpc({"jsonrpc":"2.0", "id":index, "method":"tools/call",
                        "params":{"name":tool, "arguments":args}})["result"]

        call(8, "app_set_subscription", provider="codex", mode="manual", name="TEST_PRIVATE", cycle="annual")
        saved = json.loads(cfg.read_bytes())
        assert saved == {**original, "plan_labels":{"codex":"TEST_PRIVATE（年）"}}
        visible = call(9, "open_quota_meter")
        for field in ("TEST_PRIVATE", "plan_labels", "plan_choices", "plan_sources", "automatic_plans",
                      "subscriptions", "activity", "portraits", "_detected_plans", "target_model"):
            assert field not in str(visible), field
        assert call(10, "app_set_subscription", mode="manual", provider="gemini", path="other")["isError"]
        assert json.loads(cfg.read_bytes()) == saved
        call(11, "app_set_subscription", mode="auto", provider="codex")
        assert json.loads(cfg.read_bytes()) == original
        print("[PASS] Isolated save, rejected extra fields, privacy and reset verified.")

        # 7. resources/read - Codex statusline JSON UI tree
        r7 = rpc({
            "jsonrpc": "2.0",
            "id": 7,
            "method": "resources/read",
            "params": {
                "uri": "ui://ai-quota-meter/statusline",
                "_meta": {
                    "com.openai/codex-statusline-state": {
                        "app": {"ui_extensions_version": 1},
                        "thread": {"model": {"display_name": "GPT"}, "agent": {"state": "idle"}},
                    }
                },
            },
        })
        sl_res = r7["result"]["contents"][0]
        assert sl_res["mimeType"] == "application/json"
        tree = json.loads(sl_res["text"])
        assert tree["type"] == "row" and isinstance(tree["children"], list)
        assert "ChatGPT" in sl_res["text"] and "TEST_PRIVATE" not in sl_res["text"]
        print("[PASS] Codex statusline UI tree verified.")
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def verify_manifests() -> None:
    ag_plugin = json.loads((REPO_ROOT / "antigravity-plugin" / "plugin.json").read_text("utf-8"))
    assert ag_plugin["name"] == "ai-quota-meter" and ag_plugin["version"] == "1.2.0"
    ag_mcp = json.loads((REPO_ROOT / "antigravity-plugin" / "mcp_config.json").read_text("utf-8"))
    assert "ai-quota-meter" in ag_mcp["mcpServers"]

    cdx_plugin = json.loads((REPO_ROOT / "codex-plugin" / ".codex-plugin" / "plugin.json").read_text("utf-8"))
    assert cdx_plugin["name"] == "ai-quota-meter" and cdx_plugin["version"] == ag_plugin["version"]
    cdx_mcp = json.loads((REPO_ROOT / "codex-plugin" / ".mcp.json").read_text("utf-8"))
    assert "ai_quota_meter" in cdx_mcp["mcpServers"]
    cfg_example = json.loads((REPO_ROOT / "config.example.json").read_text("utf-8"))
    assert cfg_example.get("auto_start_desktop_widget") is False
    assert (REPO_ROOT / "scripts" / "install_windows_startup.ps1").is_file()
    print("[PASS] Antigravity & Codex manifests and autostart config valid.")


if __name__ == "__main__":
    audit_repo_hygiene()
    verify_manifests()
    with tempfile.TemporaryDirectory() as workspace:
        verify_mcp_stdio(Path(workspace))
    print("ALL VERIFICATION CHECKS PASSED.")
