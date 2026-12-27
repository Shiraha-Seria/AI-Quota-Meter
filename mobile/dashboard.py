"""Public mobile snapshot. Keep raw application payloads inside the desktop process."""
from __future__ import annotations

import json
import threading
import time

from core.codex_activity import Activity
from core.collectors import QuotaCache, collect_local_subscriptions, _parse_iso_timestamp
from core.config import find_codex_bin, load_config
from core.subscriptions import subscription_view
from jobs import collect

# Single-column views never need the full task list. Extra-large layouts have two columns.
VIEWS = {"home": 2, "usage": 0, "performance": 0, "process": 5,
         "wide-home": 4, "wide-usage": 2, "wide-process": 5, "wide-performance": 4}


def _time(value):
    return int(_parse_iso_timestamp(value) or 0)


def quota(row, name, now):
    sampled = _time(row.get("updated_at"))
    stale = bool(sampled and not 0 <= now - sampled < 900)
    windows = {}
    for src, key in (("weekly", "week"), ("5h", "five")):
        entry = row.get("windows", {}).get(src, {})
        reset = _time(entry.get("resets_at")) or None
        expired = stale or bool(reset and reset <= now)
        windows[key] = dict(left=None if expired else entry.get("remaining_percent"),
                            reset=reset, stale=expired)
    stale = stale or any(item["stale"] for item in windows.values())
    return dict(measured=sampled, plan=name, windows=windows, stale=stale,
                left=None if stale else row.get("effective_remaining_percent"))


def banked(row, paused, now, lifetime):
    measured = _time(row.get("updated_at"))
    value = row.get("banked")
    if paused:
        return {"status": "paused"}
    if not value or not measured:
        return {"status": "missing"}
    expiry = value["expiresAt"]
    if not 0 <= now - measured <= lifetime or (expiry and expiry <= now):
        return {"status": "stale"}
    return dict(status="ok", measured=measured, count=value["count"],
                expiresAt=expiry, validUntil=measured + lifetime)


def balances(path):
    """Read only opt-in exported numbers. No credentials or raw billing payloads."""
    if not path:
        return None
    try:
        if not path.is_file() or path.stat().st_size > 4096:
            return None
        src = json.loads(path.read_text("utf-8-sig"))
        if not isinstance(src, dict):
            return None
        result = {key: round(src[key], 2) for key in
                  ("api_usd", "deepseek_cny", "today_cny", "month_cny")
                  if type(src.get(key)) in (float, int) and abs(src[key]) < 1e12}
        if result:
            result["measured"] = _time(src.get("updated_at")) or None
            return result
    except (ValueError, OSError, OverflowError, RecursionError):
        pass
    return None


def details(sample):
    if not sample:
        return None
    detail = {key: sample.get(key) for key in (
        "sampledModel", "reportedModel", "at", "active", "context", "cache", "rate", "duration", "rounds", "used", "limit", "output", "tools")}
    recent = sample.get("recent", [])
    detail["recent"] = [speed for duration, speed in recent]
    detail["durations"] = [duration for duration, speed in recent]
    return detail


def widget_activity(activity, wide):
    """Build the weekly line locally. Do not send the daily history to widgets."""
    tokens = (activity or {}).get("tokens")
    if not tokens or "calendar" not in tokens:
        return activity
    brief = dict(tokens)
    days = brief.pop("calendar")["days"]
    if wide:
        weeks = []
        for i in range(0, len(days), 7):
            values = [n for n in days[i:i+7] if n is not None]
            weeks.append(sum(values) if values else None)
        while weeks and weeks[-1] is None:
            weeks.pop()
        weeks = weeks[-20:]
        peak = max((n for n in weeks if n is not None), default=0)
        if weeks and peak < 2**53:
            brief["peak"] = peak
            brief["trend"] = [None if n is None else round(n * 100 / (peak or 1)) for n in weeks]
    return dict(activity, tokens=brief)


def widget_view(snapshot, view, *, chart=False):
    """Serialize just the columns visible on this size and tab."""
    jobs, desktop = snapshot["jobs"], snapshot["desktop"]
    active = [it for it in jobs["items"] if it["state"] in
              ("running", "starting", "queued", "pause_requested", "waiting_input", "uncertain")]
    items = [{k: x.get(k) for k in ("name", "source", "state", "phase", "steps", "checks")}
             for x in (active or jobs["items"])[:VIEWS[view]]]
    short = {k: jobs[k] for k in ("at", "counts", "missing", "enabled", "unavailable")}
    out = {k: desktop[k] for k in ("at", "paused", "busy")}
    out["providers"] = {}
    if view not in ("process", "performance", "wide-performance"):
        out.update(providers=desktop["providers"], banked=desktop["banked"], wallet=desktop.get("wallet"))
    if view.endswith("performance"):
        out["activity"] = desktop.get("activity")
    elif view.endswith("usage") and desktop.get("activity"):
        out["activity"] = {k: desktop["activity"].get(k) for k in ("sampledModel", "reportedModel", "tokens")}
    elif view in ("home", "wide-home") and desktop.get("activity"):
        out["activity"] = {k: desktop["activity"].get(k) for k in ("rate", "cache", "context")}
        if view == "wide-home":
            for k in ("sampledModel", "reportedModel", "tokens"):
                out["activity"][k] = desktop["activity"].get(k)
    if out.get("activity"):
        if view == "home" and chart:
            out["activity"]["tokens"] = desktop["activity"].get("tokens")
        brief = widget_activity(out["activity"], chart or view.startswith("wide-"))
        if view == "home":
            # A compact overview only needs relative heights, never counts or the model route.
            line = (brief.pop("tokens", None) or {}).get("trend")
            if line:
                brief["weekly"] = line
        out["activity"] = brief
    return dict(snapshot, jobs=dict(short, items=items), desktop=out)


def dashboard(snap, plans, now):
    obj = snap.get("providers", {})
    chat, gem, local = (obj.get(key, {}) for key in ("codex", "gemini", "ollama"))
    paused = snap.get("cloud_enabled") is False
    # A slower collector must not mark every sample stale just before its next refresh.
    lifetime = min(900, max(150, int(snap.get("refresh_interval_seconds", 180)) + 60))
    providers = dict(chatgpt=quota(chat, plans.get("codex"), now),
                     gemini=quota(gem, plans.get("gemini"), now),
                     ollama=dict(ready=local.get("ready"), measured=_time(local.get("updated_at"))))
    return dict(at=now, paused=paused, providers=providers,
                banked=banked(chat, paused, now, lifetime), busy=False)


class Dashboard:
    """One periodic local collector for all clients. HTTP reads never start a provider CLI."""
    def __init__(self, options):
        self.options = options
        self.cache = QuotaCache(options.config)
        self.activity = Activity(options.codex_home) if options.activity else None
        self.latest = ({}, {})
        self.lock = threading.Lock()
        self.local = None
        self.checked = 0.0
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            try:
                cfg = load_config(self.options.config)
                snap = self.cache.get()
                labels = subscription_view(cfg, collect_local_subscriptions(cfg),
                                           snap.get("_detected_plans", {}))["plan_labels"]
                if self.activity:
                    enabled = cfg.get("enable_cloud_probes") is True and snap.get("cloud_enabled") is True
                    self.cache.account_tokens.refresh(find_codex_bin(cfg) if enabled else None)
                self.latest = (snap, labels)
                delay = cfg["refresh_interval_seconds"]
            except (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
                self.latest = ({}, {})
                delay = 60
            self.stop.wait(delay)

    def read(self):
        opt = self.options
        with self.lock:
            if self.local is None or time.monotonic() - self.checked >= 2:
                jobs = collect(opt.codex_home if opt.tasks else None, opt.hub_db, names=opt.task_names)
                activity = details(self.activity.read()) if self.activity else None
                self.local = (jobs, activity, balances(opt.balances))
                self.checked = time.monotonic()
            jobs, activity, wallet = self.local
        now = int(time.time())
        snap, plans = self.latest
        desktop = dashboard(snap, plans, now)
        if self.activity and not desktop["paused"] and self.cache.account_tokens.current:
            activity = dict(activity or {"recent": [], "durations": []}, tokens=self.cache.account_tokens.current)
        desktop.update(wallet=wallet, activity=activity, busy=bool(activity and activity.get("active")))
        return dict(version=2, now=now, desktop=desktop, jobs=jobs)
