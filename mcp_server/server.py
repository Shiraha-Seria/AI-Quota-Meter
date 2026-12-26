"""Unified zero-dependency stdio MCP server for ai-quota-meter.

Supports both:
1. Antigravity MCP Apps (`ui://ai-quota-meter/app.html`, aux_pane + global entrypoints,
   plus `visibility: ["app"]` app-only local refresh and label tools so subscription details
   never enter the LLM context).
2. Codex CLI custom statusline (`ui://ai-quota-meter/statusline` returning a theme-native
   JSON UI tree with non-blocking cached quota probes).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core import __version__
from core.collectors import QuotaCache
from core.config import load_config


APP_URI = "ui://ai-quota-meter/app.html"
STATUSLINE_URI = "ui://ai-quota-meter/statusline"
DEFAULT_HTML_PATH = Path(__file__).resolve().parent / "ui" / "quota-app.html"


TOOLS = [
    {
        "name": "open_quota_meter",
        "title": "AI Quota Meter",
        "description": (
            "Open the AI Quota Meter dashboard (Gemini / ChatGPT / Local Ollama). "
            "Returns only high-level quota percentages to the model; local subscription references "
            "stay inside the isolated UI via app-only calls."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {
                    "type": "boolean",
                    "description": "Bypass the short TTL cache and probe CLI tools immediately.",
                }
            },
        },
        "_meta": {
            "ui": {"resourceUri": APP_URI},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "模型额度", "hideFloatingComposer": True},
                    {"type": "global", "title": "模型额度"},
                ]
            },
        },
    },
    {
        "name": "app_refresh_meter",
        "title": "Refresh Local Quota Dashboard",
        "description": "App-only local refresh including optional user-local subscription references and custom portraits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "force": {"type": "boolean"},
                "activity_only": {"type": "boolean"},
                "identify": {"type": "boolean"},
            },
        },
        "_meta": {
            "ui": {"visibility": ["app"]},
        },
    },
    {
        "name": "app_set_subscription",
        "title": "Set a local plan label",
        "description": "Change one local display label only, on explicit request from the subscription editor.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["gemini", "codex"]},
                "mode": {"type": "string", "enum": ["auto", "manual"]},
                "name": {"type": "string", "maxLength": 20},
                "cycle": {"type": "string", "enum": ["", "monthly", "annual"]},
            },
            "required": ["provider", "mode"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "codex_statusline",
        "title": "AI Quota Meter",
        "description": "Show live Gemini, Codex, and local Ollama quota/readiness in the Codex CLI footer.",
        "inputSchema": {"type": "object", "properties": {}},
        "_meta": {
            "openai/ui": {
                "entrypoints": [
                    {"type": "statusline", "resourceUri": STATUSLINE_URI},
                ]
            }
        },
    },
]


def _format_pct(val: Any) -> str:
    if isinstance(val, (int, float)):
        return f"{val:g}%"
    return "--"


def _summary_text(snap: dict[str, Any]) -> str:
    p = snap.get("providers", {})
    gem = p.get("gemini", {})
    cdx = p.get("codex", {})
    oll = p.get("ollama", {})
    gem_pct = _format_pct(gem.get("effective_remaining_percent"))
    cdx_pct = _format_pct(cdx.get("effective_remaining_percent"))
    oll_txt = f"ready ({oll.get('model_count', 0)} models)" if oll.get("ready") else "offline"
    return (
        f"AI Quota Meter v{__version__} ({snap.get('collected_at', '')}): "
        f"Gemini={gem_pct} | ChatGPT={cdx_pct} | Ollama={oll_txt}. "
        "Display preferences stay in the local app."
    )


def _badge_color(pct: Any, status: str) -> str:
    if status == "paused":
        return "secondary"
    if not isinstance(pct, (int, float)):
        return "warning"
    if pct <= 10:
        return "danger"
    if pct <= 30:
        return "warning"
    return "success"


def _render_codex_statusline(state: dict[str, Any], cache: QuotaCache) -> dict[str, Any]:
    snap = cache.get(force=False, non_blocking=True)
    providers = snap.get("providers", {})
    gem = providers.get("gemini", {})
    cdx = providers.get("codex", {})
    oll = providers.get("ollama", {})

    thread = state.get("thread") if isinstance(state, dict) else {}
    thread = thread if isinstance(thread, dict) else {}
    model_name = (thread.get("model") or {}).get("display_name") or "Codex"
    if model_name == "GPT":
        model_name = "ChatGPT"
    agent_state = (thread.get("agent") or {}).get("state")

    gem_pct = gem.get("effective_remaining_percent")
    cdx_pct = cdx.get("effective_remaining_percent")
    oll_ready = bool(oll.get("ready"))

    children: list[Any] = [
        {"type": "text", "props": {"color": "status-model"}, "children": [str(model_name)]},
        {
            "type": "badge",
            "props": {"color": _badge_color(gem_pct, str(gem.get("status", "")))},
            "children": [f"Gemini {_format_pct(gem_pct)}"],
        },
        {
            "type": "badge",
            "props": {"color": _badge_color(cdx_pct, str(cdx.get("status", "")))},
            "children": [f"ChatGPT {_format_pct(cdx_pct)}"],
        },
        {
            "type": "badge",
            "props": {"color": "info" if oll_ready else "secondary"},
            "children": ["Ollama …" if not oll else "Ollama ON" if oll_ready else "Ollama OFF"],
        },
    ]
    if agent_state:
        children.append({"type": "italic", "children": [str(agent_state)]})

    return {
        "type": "row",
        "props": {"gap": 1, "rowGap": 0, "wrap": "wrap"},
        "children": children,
    }


def _read_app_html() -> str:
    override = os.environ.get("AI_QUOTA_METER_HTML", "").strip()
    path = Path(override) if override else DEFAULT_HTML_PATH
    return path.read_text("utf-8")


def handle_request(method: str, params: dict[str, Any], cache: QuotaCache) -> dict[str, Any]:
    if method == "initialize":
        client_ver = params.get("protocolVersion") if isinstance(params, dict) else None
        return {
            "protocolVersion": client_ver if isinstance(client_ver, str) and client_ver else "2025-06-18",
            "capabilities": {
                "tools": {},
                "resources": {},
            },
            "serverInfo": {
                "name": "ai-quota-meter",
                "version": __version__,
            },
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        force = bool(args.get("force", False))
        if name == "open_quota_meter":
            snap = cache.get_model_safe_summary(force=force)
            snap["meter_version"] = __version__
            return {
                "content": [{"type": "text", "text": _summary_text(snap)}],
                "structuredContent": snap,
            }
        if name == "app_refresh_meter":
            payload = (cache.get_app_activity() if args.get("activity_only") is True
                       else cache.get_app_payload(force=force, direct=args.get("identify") is True))
            return {
                "content": [{"type": "text", "text": "Refreshed local quota meter state."}],
                "structuredContent": payload,
            }
        if name == "app_set_subscription":
            try:
                if args.keys() - {"provider", "mode", "name", "cycle"}:
                    raise ValueError("参数不支持，未保存")
                payload = cache.set_app_plan(args.get("provider"), args.get("mode"),
                                             args.get("name", ""), args.get("cycle", ""))
            except (ValueError, OSError, RuntimeError):
                return {"isError": True, "content": [{"type": "text", "text": "未保存。请检查套餐名称和本机配置权限。"}]}
            return {"content": [{"type": "text", "text": "Updated local display settings."}],
                    "structuredContent": payload}
        if name == "codex_statusline":
            return {
                "content": [{"type": "text", "text": f"Statusline resource is {STATUSLINE_URI}."}],
            }
        raise ValueError(f"Unknown tool: {name}")
    if method == "resources/list":
        return {
            "resources": [
                {
                    "name": "AI Quota Meter App",
                    "uri": APP_URI,
                    "mimeType": "text/html;profile=mcp-app",
                    "_meta": {"ui": {"prefersBorder": False}},
                },
                {
                    "name": "Codex Quota Statusline",
                    "uri": STATUSLINE_URI,
                    "mimeType": "application/json",
                },
            ]
        }
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        uri = params.get("uri")
        if uri == APP_URI:
            return {
                "contents": [
                    {
                        "uri": APP_URI,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": _read_app_html(),
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            }
        if uri == STATUSLINE_URI:
            meta = params.get("_meta") if isinstance(params, dict) else {}
            state = meta.get("com.openai/codex-statusline-state", {}) if isinstance(meta, dict) else {}
            tree = _render_codex_statusline(state, cache)
            return {
                "contents": [
                    {
                        "uri": STATUSLINE_URI,
                        "mimeType": "application/json",
                        "text": json.dumps(tree, ensure_ascii=False),
                    }
                ]
            }
        raise ValueError(f"Unknown resource URI: {uri}")
    raise KeyError(method)


def _ensure_desktop_widget_started(config_path: str | None = None) -> bool:
    """Optionally auto-start the singleton desktop widget when an interactive MCP host connects."""
    if os.environ.get("AI_QUOTA_METER_NO_AUTOSTART", "").strip() in ("1", "true", "yes"):
        return False
    cfg = load_config(config_path)
    if not cfg.get("auto_start_desktop_widget", False):
        return False
    widget = ROOT_DIR / "desktop-widget" / "meter_widget.pyw"
    if not widget.is_file():
        return False
    try:
        if sys.platform == "win32":
            import ctypes
            session_id = ctypes.c_uint(0)
            if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session_id)) and session_id.value == 0:
                return False
            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = ctypes.c_void_p
            if user32.FindWindowW(None, "AI Quota Meter"):
                return False
            py_exe = Path(sys.executable).with_name("pythonw.exe")
            if not py_exe.is_file():
                py_exe = Path(sys.executable)
            cmd = [str(py_exe), "-X", "utf8", str(widget)]
            if config_path:
                cmd.extend(["--config", str(config_path)])
            # Note: use CREATE_NEW_PROCESS_GROUP only (do NOT combine DETACHED_PROCESS | CREATE_NO_WINDOW).
            subprocess.Popen(
                cmd,
                cwd=str(widget.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            return True
        if not os.environ.get("DISPLAY") and sys.platform != "darwin":
            return False
        cmd = [sys.executable, "-X", "utf8", str(widget)]
        if config_path:
            cmd.extend(["--config", str(config_path)])
        subprocess.Popen(
            cmd,
            cwd=str(widget.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        return True
    except Exception:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="ai-quota-meter unified stdio MCP server")
    parser.add_argument("--config", default=None, help="Optional path to local config.json")
    args = parser.parse_args()
    _ensure_desktop_widget_started(args.config)
    cache = QuotaCache(explicit_config_path=args.config)

    for raw_line in sys.stdin.buffer:
        if not raw_line.strip():
            continue
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": None}
        try:
            req = json.loads(raw_line.decode("utf-8"))
            if not isinstance(req, dict) or not isinstance(req.get("method"), str):
                reply["error"] = {"code": -32600, "message": "Invalid Request"}
            elif "id" not in req:
                # Notification (e.g. notifications/initialized) -> no response
                continue
            else:
                reply["id"] = req["id"]
                params = req.get("params")
                if params is None:
                    params = {}
                if not isinstance(params, dict):
                    raise ValueError("params must be an object")
                reply["result"] = handle_request(req["method"], params, cache)
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "Parse error"}
        except KeyError as exc:
            reply["error"] = {"code": -32601, "message": f"Method not found: {exc}"}
        except (TypeError, ValueError, AttributeError) as exc:
            reply["error"] = {"code": -32602, "message": f"Invalid params: {exc}"}
        except Exception as exc:
            reply["error"] = {"code": -32603, "message": f"Internal error: {type(exc).__name__}"}

        sys.stdout.buffer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
