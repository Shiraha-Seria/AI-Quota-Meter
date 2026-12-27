"""Read-only quota and local model collectors for ai-quota-meter.

Security & privacy design:
- Uses ONLY official read-only CLI/local API methods:
  * Antigravity Gemini: `agy usage --json`
  * OpenAI Codex: `codex app-server` JSON-RPC `account/rateLimits/read` (or optional fresh local cache)
  * Local Ollama: `GET /api/tags`
- Never invokes LLM inference, never scrapes browser cookies, never reads API keys.
- Separates model-safe quota percentages from local-only subscription/billing metadata.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from . import __version__
from .config import find_agy_bin, find_codex_bin, load_config
from .codex_activity import Activity
from .token_activity import AccountTokens
from .subscriptions import PROVIDERS, detect_plan, save_plan, subscription_view


SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
QUOTA_ERROR_RE = re.compile(
    r"usage limit|rate limit|quota|exhausted|429|too many requests|out of credits|insufficient|weekly limit",
    re.I,
)


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _clean_child_env() -> dict[str, str]:
    excluded = {"OPENAI_API_KEY", "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "DEEPSEEK_API_KEY"}
    return {k: v for k, v in os.environ.items() if k.upper() not in excluded}


def _parse_iso_timestamp(value: Any) -> float | None:
    if isinstance(value, (int, float)) and 0 < float(value) < 4102444800:
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (ValueError, OSError, OverflowError):
        return None


def _fmt_local_time(ts: float | None) -> str:
    if not ts or ts <= 0:
        return "--"
    try:
        return datetime.fromtimestamp(ts).astimezone().strftime("%m/%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "--"


def _compute_effective(windows: dict[str, dict[str, Any]]) -> float | None:
    vals = [
        float(w["remaining_percent"])
        for w in windows.values()
        if isinstance(w, dict) and isinstance(w.get("remaining_percent"), (int, float))
    ]
    return round(min(vals), 1) if vals else None


def collect_gemini_quota(cfg: dict[str, Any], timeout: int = 15) -> dict[str, Any]:
    result: dict[str, Any] = {
        "provider": "gemini",
        "label": "Gemini (Antigravity)",
        "status": "unavailable",
        "source": "agy usage --json",
        "effective_remaining_percent": None,
        "windows": {},
        "updated_at": _iso_now(),
        "error": None,
    }
    if not cfg.get("enable_cloud_probes", True):
        result["status"] = "paused"
        return result
    agy = find_agy_bin(cfg)
    if not agy:
        result["error"] = "agy_not_found"
        return result
    try:
        proc = subprocess.run(
            [str(agy), "usage", "--json"],
            env=_clean_child_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            creationflags=SUBPROCESS_FLAGS,
        )
        if proc.returncode != 0:
            combined = (proc.stderr + proc.stdout).decode("utf-8", errors="ignore")
            result["status"] = "exhausted" if QUOTA_ERROR_RE.search(combined) else "error"
            result["error"] = "agy_usage_failed"
            return result
        lines = [ln.strip() for ln in proc.stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        payload = json.loads(lines[-1])
        data = payload.get("command", {}).get("data", {})
        groups = data.get("groups", [])
        group = next((g for g in groups if "gemini" in str(g.get("name", "")).lower()), None)
        result["_plan"] = detect_plan("gemini", data, group)
        if not group:
            result["error"] = "gemini_group_missing"
            return result
        windows: dict[str, dict[str, Any]] = {}
        for bucket in group.get("buckets", []):
            if not isinstance(bucket, dict) or bucket.get("disabled"):
                continue
            frac = bucket.get("remaining_fraction")
            if not isinstance(frac, (int, float)) or not (0 <= frac <= 1):
                continue
            win_key = str(bucket.get("window") or "").lower()
            slot = "weekly" if "week" in win_key else "5h" if win_key in ("5h", "five_hour", "5hour") else win_key
            if not slot:
                continue
            pct = round(float(frac) * 100.0, 1)
            reset_ts = _parse_iso_timestamp(bucket.get("reset_time"))
            prev = windows.get(slot)
            if prev is None or pct < prev["remaining_percent"]:
                windows[slot] = {
                    "remaining_percent": pct,
                    "resets_at": bucket.get("reset_time"),
                    "resets_local": _fmt_local_time(reset_ts),
                }
        result["windows"] = windows
        eff = _compute_effective(windows)
        result["effective_remaining_percent"] = eff
        result["status"] = "ok" if eff is not None else "unknown"
        return result
    except subprocess.TimeoutExpired:
        result["error"] = "timeout"
        return result
    except Exception:
        result["error"] = "parse_or_exec_error"
        return result


def _reset_slots(data: dict[str, Any], *, cache: bool = False) -> dict[str, int | None] | None:
    """Keep only the reported count and a provable earliest expiry, never credit records."""
    normalized = cache and "rateLimitResetCredits" not in data
    source = data.get("banked" if normalized else "rateLimitResetCredits")
    if not isinstance(source, dict):
        return None
    count = source.get("count" if normalized else "availableCount")
    if type(count) is not int or not 0 <= count <= 2**53 - 1:
        return None

    slots = {"count": count, "expiresAt": None}
    if not count:
        return slots

    # Positive Unix seconds through year 9999. Reject booleans and millisecond timestamps.
    def valid_expiry(value):
        return type(value) is int and 0 < value <= 253402300799

    if normalized:
        expiry = source.get("expiresAt")
        if valid_expiry(expiry):
            slots["expiresAt"] = expiry
        return slots

    credits = source.get("credits")
    if not isinstance(credits, list) or len(credits) != count:
        return slots
    earliest = None
    for credit in credits:
        if not isinstance(credit, dict) or credit.get("status") != "available" or "expiresAt" not in credit:
            return slots
        expiry = credit["expiresAt"]
        if expiry is None:
            continue
        if not valid_expiry(expiry):
            return slots
        if earliest is None or expiry < earliest:
            earliest = expiry
    slots["expiresAt"] = earliest
    return slots


def _read_codex_from_cache(cache_path: str) -> dict[str, Any] | None:
    if not cache_path:
        return None
    p = Path(cache_path).expanduser()
    try:
        if not p.is_file() or p.stat().st_size > 65536:
            return None
        data = json.loads(p.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("status") != "ok":
        return None
    updated_ts = _parse_iso_timestamp(data.get("updated_at"))
    if not updated_ts or not (0 <= time.time() - updated_ts <= 900):
        return None
    rows = data.get("windows")
    if not isinstance(rows, list) or not rows:
        return None
    windows: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        mins = row.get("window_minutes")
        pct = row.get("remaining_percent")
        if mins not in (10080, 300) or not isinstance(pct, (int, float)) or not (0 <= pct <= 100):
            continue
        slot = "weekly" if mins == 10080 else "5h"
        reset_ts = _parse_iso_timestamp(row.get("resets_at"))
        pct_val = round(float(pct), 1)
        prev = windows.get(slot)
        if prev is None or pct_val < prev["remaining_percent"]:
            windows[slot] = {
                "remaining_percent": pct_val,
                "resets_at": row.get("resets_at") if reset_ts else None,
                "resets_local": _fmt_local_time(reset_ts),
            }
    if not windows:
        return None
    return {
        "provider": "codex",
        "label": "ChatGPT",
        "status": "ok",
        "source": "local_cache",
        "banked": _reset_slots(data, cache=True),
        "_plan": detect_plan("codex", data),
        "effective_remaining_percent": _compute_effective(windows),
        "windows": windows,
        "updated_at": data.get("updated_at"),
        "error": None,
    }


def _read_codex_app_server(codex_bin: Path, timeout: int = 18) -> dict[str, Any]:
    """Query official read-only `codex app-server` `account/rateLimits/read` over stdio."""
    result: dict[str, Any] = {
        "provider": "codex",
        "label": "ChatGPT",
        "status": "unavailable",
        "source": "codex app-server",
        "banked": None,
        "effective_remaining_percent": None,
        "windows": {},
        "updated_at": _iso_now(),
        "error": None,
    }
    proc = subprocess.Popen(
        [str(codex_bin), "app-server", "-c", 'model_provider="openai"'],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_clean_child_env(),
        creationflags=SUBPROCESS_FLAGS,
    )
    done_event = threading.Event()
    target_payload: dict[str, Any] = {}

    def _reader() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == 2:
                target_payload["response"] = msg
                done_event.set()
                break

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    try:
        assert proc.stdin is not None
        init_req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "clientInfo": {"name": "ai-quota-meter", "version": __version__},
                "capabilities": {},
            },
        }
        proc.stdin.write(json.dumps(init_req) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "initialized", "params": {}}) + "\n")
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}}) + "\n"
        )
        proc.stdin.flush()
        if not done_event.wait(timeout):
            result["error"] = "timeout"
            return result
        msg = target_payload.get("response", {})
        if "error" in msg:
            result["error"] = "rpc_error"
            return result
        res = msg.get("result") or {}
        result["banked"] = _reset_slots(res)
        buckets = res.get("rateLimitsByLimitId") or {}
        if not buckets and isinstance(res.get("rateLimits"), dict):
            buckets = {"codex": res["rateLimits"]}
        windows: dict[str, dict[str, Any]] = {}
        result["_plan"] = detect_plan("codex", res.get("rateLimits"), buckets.get("codex"), *buckets.values())
        for bucket in buckets.values():
            if not isinstance(bucket, dict):
                continue
            for field in ("primary", "secondary"):
                win = bucket.get(field)
                if not isinstance(win, dict):
                    continue
                mins = win.get("windowDurationMins") or win.get("window_minutes")
                used = win.get("usedPercent")
                rem = win.get("remainingPercent")
                if rem is None and isinstance(used, (int, float)):
                    rem = max(0.0, min(100.0, 100.0 - float(used)))
                if mins not in (10080, 300) or not isinstance(rem, (int, float)):
                    continue
                slot = "weekly" if mins == 10080 else "5h"
                resets_raw = win.get("resetsAt") or win.get("resets_at")
                reset_ts = _parse_iso_timestamp(resets_raw)
                pct = round(float(rem), 1)
                prev = windows.get(slot)
                if prev is None or pct < prev["remaining_percent"]:
                    windows[slot] = {
                        "remaining_percent": pct,
                        "resets_at": datetime.fromtimestamp(reset_ts, timezone.utc).isoformat() if reset_ts else None,
                        "resets_local": _fmt_local_time(reset_ts),
                    }
        result["windows"] = windows
        eff = _compute_effective(windows)
        result["effective_remaining_percent"] = eff
        result["status"] = "ok" if eff is not None else "unknown"
        return result
    except Exception:
        result["error"] = "exec_error"
        return result
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def collect_codex_quota(cfg: dict[str, Any], timeout: int = 18) -> dict[str, Any]:
    if not cfg.get("enable_cloud_probes", True):
        return {
            "provider": "codex",
            "label": "ChatGPT",
            "status": "paused",
            "source": "disabled",
            "banked": None,
            "effective_remaining_percent": None,
            "windows": {},
            "updated_at": _iso_now(),
            "error": None,
        }
    cached = _read_codex_from_cache(str(cfg.get("codex_cache_path") or ""))
    if cached:
        return cached
    codex_bin = find_codex_bin(cfg)
    if not codex_bin:
        return {
            "provider": "codex",
            "label": "ChatGPT",
            "status": "unavailable",
            "source": "codex app-server",
            "banked": None,
            "effective_remaining_percent": None,
            "windows": {},
            "updated_at": _iso_now(),
            "error": "codex_not_found",
        }
    return _read_codex_app_server(codex_bin, timeout=timeout)


def collect_ollama_status(cfg: dict[str, Any], timeout: float = 2.5) -> dict[str, Any]:
    base = str(cfg.get("ollama_base_url") or "http://127.0.0.1:11434").rstrip("/")
    target = str(cfg.get("ollama_target_model") or "").strip()
    result: dict[str, Any] = {
        "provider": "ollama",
        "label": "Local Ollama",
        "status": "offline",
        "ready": False,
        "model_count": 0,
        "target_model": target or None,
        "target_present": None,
        "models": [],
        "updated_at": _iso_now(),
    }
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"{base}/api/tags", method="GET")
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read(262144).decode("utf-8", errors="replace"))
        models = [m.get("name") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
        result["ready"] = True
        result["status"] = "ready"
        result["model_count"] = len(models)
        result["models"] = models[:8]
        if target:
            result["target_present"] = any(m == target or m.startswith(target + ":") for m in models)
        return result
    except (urllib.error.URLError, OSError, ValueError):
        return result


def collect_local_subscriptions(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Read local-only subscription reference cards (never exposed in model-facing text)."""
    items: list[dict[str, Any]] = []
    configured = cfg.get("subscriptions")
    if isinstance(configured, list):
        for entry in configured:
            if isinstance(entry, dict) and entry.get("name"):
                items.append({
                    "name": str(entry.get("name"))[:48],
                    "provider": str(entry.get("provider") or "other")[:24],
                    "plan": str(entry.get("plan") or "")[:48],
                    "billing_cycle": str(entry.get("billing_cycle") or "")[:16],
                    "start_date": str(entry.get("start_date") or "")[:24],
                    "renew_date": str(entry.get("renew_date") or "")[:24],
                    "billing_currency": str(entry.get("billing_currency") or "")[:8],
                    "billing_amount": entry.get("billing_amount"),
                    "estimate_cny": entry.get("estimate_cny"),
                    "monthly_estimate_cny": entry.get("monthly_estimate_cny"),
                    "note": str(entry.get("note") or "")[:120],
                })

    # Optional bridge for users who already maintain a local budget.json (e.g. Hermes)
    budget_path = str(cfg.get("budget_json_path") or "").strip()
    if budget_path and not items:
        p = Path(budget_path).expanduser()
        try:
            if p.is_file() and p.stat().st_size <= 65536:
                bud = json.loads(p.read_text("utf-8-sig"))
                if isinstance(bud, dict):
                    sub = bud.get("subscription")
                    if isinstance(sub, dict) and sub.get("plan"):
                        items.append({
                            "name": f"ChatGPT · {sub.get('plan')}",
                            "provider": "codex",
                            "plan": str(sub.get("plan")),
                            "billing_cycle": str(sub.get("billing_cycle") or "")[:16],
                            "start_date": "",
                            "renew_date": "",
                            "billing_currency": str(sub.get("billing_currency") or ""),
                            "billing_amount": sub.get("billing_amount"),
                            "estimate_cny": sub.get("monthly_estimate_cny"),
                            "monthly_estimate_cny": sub.get("monthly_estimate_cny"),
                            "note": str(sub.get("estimate_note") or ""),
                        })
                    gem = bud.get("gemini_subscription")
                    if isinstance(gem, dict) and gem.get("plan"):
                        items.append({
                            "name": f"Gemini · {gem.get('plan')}",
                            "provider": "gemini",
                            "plan": str(gem.get("plan")),
                            "billing_cycle": str(gem.get("billing_cycle") or ""),
                            "start_date": str(gem.get("start_date") or ""),
                            "renew_date": str(gem.get("renew_date") or ""),
                            "billing_currency": str(gem.get("billing_currency") or ""),
                            "billing_amount": gem.get("billing_amount"),
                            "estimate_cny": gem.get("annual_estimate_cny"),
                            "monthly_estimate_cny": gem.get("monthly_estimate_cny"),
                            "note": str(gem.get("estimate_note") or ""),
                        })
        except (OSError, ValueError):
            pass
    return items


def load_optional_portraits(cfg: dict[str, Any]) -> dict[str, str]:
    """Optionally encode user-supplied local portraits as data URIs (never shipped in Git)."""
    raw_dir = str(cfg.get("portraits_dir") or "").strip()
    if not raw_dir:
        return {}
    folder = Path(raw_dir).expanduser()
    if not folder.is_dir():
        return {}
    out: dict[str, str] = {}
    for key in ("gemini", "gpt", "qwen", "ollama"):
        for ext, mime in ((".png", "image/png"), (".webp", "image/webp"), (".svg", "image/svg+xml")):
            p = folder / f"{key}{ext}"
            try:
                if p.is_file() and p.stat().st_size <= 512 * 1024:
                    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                    out[key] = f"data:{mime};base64,{b64}"
                    break
            except OSError:
                continue
    return out


class QuotaCache:
    """Thread-safe TTL cache with background refresh so fast UI/statusline polls never block."""

    def __init__(self, explicit_config_path: str | Path | None = None) -> None:
        self.explicit_config_path = explicit_config_path
        self._activity = Activity()
        self.account_tokens = AccountTokens()
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None
        self._fetched_at: float = 0.0
        self._refreshing: bool = False

    def _collect_now(self, *, direct: bool = False) -> dict[str, Any]:
        cfg = load_config(self.explicit_config_path)
        if direct:
            cfg["codex_cache_path"] = ""
        gemini = collect_gemini_quota(cfg)
        codex = collect_codex_quota(cfg)
        ollama = collect_ollama_status(cfg)
        return {
            "schema_version": 1,
            "collected_at": _iso_now(),
            "cloud_enabled": bool(cfg.get("enable_cloud_probes", True)),
            "refresh_interval_seconds": cfg["refresh_interval_seconds"],
            "_detected_plans": {"gemini": gemini.pop("_plan", ""), "codex": codex.pop("_plan", "")},
            "providers": {
                "gemini": gemini,
                "codex": codex,
                "ollama": ollama,
            },
        }

    def get(self, *, force: bool = False, non_blocking: bool = False, direct: bool = False) -> dict[str, Any]:
        cfg = load_config(self.explicit_config_path)
        ttl = float(cfg["cache_ttl_seconds"])
        now = time.monotonic()
        with self._lock:
            has_cache = self._data is not None
            fresh = has_cache and (now - self._fetched_at < ttl) and not force
            if fresh:
                return dict(self._data)
            if non_blocking:
                if not self._refreshing:
                    self._refreshing = True
                    threading.Thread(target=self._bg_refresh, daemon=True).start()
                return dict(self._data or {})

        snapshot = self._collect_now(direct=True) if direct else self._collect_now()
        with self._lock:
            self._data = snapshot
            self._fetched_at = time.monotonic()
            self._refreshing = False
        return dict(snapshot)

    def _bg_refresh(self) -> None:
        try:
            snapshot = self._collect_now()
            with self._lock:
                self._data = snapshot
                self._fetched_at = time.monotonic()
        finally:
            with self._lock:
                self._refreshing = False

    def get_app_activity(self) -> dict[str, Any]:
        """App-only updates never call a provider or return chat identifiers."""
        cfg = load_config(self.explicit_config_path)
        enabled = cfg.get("show_codex_activity") is True
        activity = self._activity.read() if enabled else {}
        if enabled and cfg.get("enable_cloud_probes") is True and self.account_tokens.current:
            activity["tokens"] = self.account_tokens.current
        return {"activity_enabled": enabled, "activity": activity}

    def _app_plans(self, cfg, detected):
        cards = collect_local_subscriptions(cfg)
        view = subscription_view(cfg, cards, detected)
        for card in cards:
            key = card.get("provider")
            label = view["plan_labels"].get(key)
            if label and not card.get("plan"):
                card["name"] = f"{PROVIDERS[key]} · {label}"
                card["plan"] = label
        return {**view, "subscriptions": cards}

    def set_app_plan(self, provider, mode, name="", cycle=""):
        """Apply one explicit preference without a quota request or exposing the config."""
        save_plan(self.explicit_config_path, provider, mode, name, cycle)
        with self._lock:
            detected = (self._data or {}).get("_detected_plans", {})
        return self._app_plans(load_config(self.explicit_config_path), detected)

    def get_app_payload(self, *, force: bool = False, direct: bool = False) -> dict[str, Any]:
        """Only the explicit identify action may bypass an optional file cache."""
        cfg = load_config(self.explicit_config_path)
        snap = self.get(force=force or direct, direct=direct)
        snap.update(self._app_plans(cfg, snap.pop("_detected_plans", {})))
        snap["portraits"] = load_optional_portraits(cfg)
        allowed = (cfg.get("show_codex_activity") is True and cfg.get("enable_cloud_probes") is True
                   and snap.get("cloud_enabled") is True)
        self.account_tokens.refresh(find_codex_bin(cfg) if allowed else None, force=force)
        snap.update(self.get_app_activity())
        return snap

    def get_model_safe_summary(self, *, force: bool = False) -> dict[str, Any]:
        """Sanitized summary safe to expose to an LLM (no billing amounts, paths, or portraits)."""
        snap = self.get(force=force, non_blocking=False)
        snap.pop("_detected_plans", None)
        # Provider dicts are shared with the app cache. Filter copies, never pop in place.
        providers = dict(snap.get("providers", {}))
        if "codex" in providers:
            providers["codex"] = {k: v for k, v in providers["codex"].items() if k != "banked"}
        if "ollama" in providers:
            providers["ollama"] = {k: v for k, v in providers["ollama"].items()
                                   if k not in ("models", "target_model")}
        snap["providers"] = providers
        return snap
