"""End-to-end verification and open-source privacy/license audit for ai-quota-meter."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_PY = REPO_ROOT / "mcp_server" / "server.py"

FORBIDDEN_PATTERNS = [
    (re.compile(r"E:\\Hermes", re.I), "Hardcoded private Hermes path"),
    (re.compile(r"CV3_S", re.I), "Personal Windows username"),
    (re.compile(r"DSniang1|xiaoke1", re.I), "Non-redistributable artwork reference"),
    (re.compile(r"sk-[A-Za-z0-9]{20,}"), "Potential API key"),
    (re.compile(r"14500|16800"), "Personal subscription amount"),
]


def audit_repo_hygiene() -> None:
    issues: list[str] = []
    for path in REPO_ROOT.rglob("*"):
        if ".git" in path.parts or "__pycache__" in path.parts:
            continue
        if path.is_file():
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
    print("[PASS] Repo hygiene audit: 0 personal paths, 0 secrets, 0 disallowed binaries/images.")


def verify_mcp_stdio() -> None:
    import os
    env = dict(os.environ)
    env["AI_QUOTA_METER_NO_AUTOSTART"] = "1"
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(SERVER_PY)],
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
        assert "ui/initialize" in app_res["text"]
        assert "<script src=" not in app_res["text"].lower()

        # 5. tools/call - open_quota_meter (model-safe)
        r5 = rpc({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "open_quota_meter", "arguments": {}}})
        model_text = r5["result"]["content"][0]["text"]
        structured = r5["result"]["structuredContent"]
        assert "subscriptions" not in structured, "Subscriptions must NOT leak in model-facing tool output"
        assert "portraits" not in structured, "Portraits must NOT leak in model-facing tool output"
        print(f"[PASS] open_quota_meter model-safe output: {model_text}")

        # 6. tools/call - app_refresh_meter (app-only)
        r6 = rpc({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "app_refresh_meter", "arguments": {}}})
        app_payload = r6["result"]["structuredContent"]
        assert "providers" in app_payload and "subscriptions" in app_payload
        print(f"[PASS] app_refresh_meter app-only payload: subscriptions={len(app_payload['subscriptions'])}")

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
        print(f"[PASS] codex statusline UI tree: {sl_res['text']}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


def verify_manifests() -> None:
    ag_plugin = json.loads((REPO_ROOT / "antigravity-plugin" / "plugin.json").read_text("utf-8"))
    assert ag_plugin["name"] == "ai-quota-meter"
    ag_mcp = json.loads((REPO_ROOT / "antigravity-plugin" / "mcp_config.json").read_text("utf-8"))
    assert "ai-quota-meter" in ag_mcp["mcpServers"]

    cdx_plugin = json.loads((REPO_ROOT / "codex-plugin" / ".codex-plugin" / "plugin.json").read_text("utf-8"))
    assert cdx_plugin["name"] == "ai-quota-meter"
    cdx_mcp = json.loads((REPO_ROOT / "codex-plugin" / ".mcp.json").read_text("utf-8"))
    assert "ai_quota_meter" in cdx_mcp["mcpServers"]
    cfg_example = json.loads((REPO_ROOT / "config.example.json").read_text("utf-8"))
    assert cfg_example.get("auto_start_desktop_widget") is False
    assert (REPO_ROOT / "scripts" / "install_windows_startup.ps1").is_file()
    print("[PASS] Antigravity & Codex manifests and autostart config valid.")


if __name__ == "__main__":
    audit_repo_hygiene()
    verify_manifests()
    verify_mcp_stdio()
    print("ALL VERIFICATION CHECKS PASSED.")
