"""Aggregate an account/usage/read result without retaining activity details."""
import contextlib
from datetime import date, timedelta
import json
import os
import subprocess
import threading
import time


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _sunday(day):
    return day - timedelta(days=day.isoweekday() % 7)


def _daily_totals(buckets, today):
    if not isinstance(buckets, list):
        return {}

    # The current (possibly partial) week is week 52.
    first = _sunday(today) - timedelta(weeks=51)
    daily = {}
    for bucket in buckets:
        if not isinstance(bucket, dict):
            continue
        raw = bucket.get("startDate")
        tokens = _count(bucket.get("tokens"))
        if not isinstance(raw, str) or tokens is None:
            continue
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            continue
        if day.isoformat() == raw and first <= day <= today:
            daily[day] = daily.get(day, 0) + tokens
    return daily


def token_totals(result, today=None, *, calendar=False):
    """Show the latest reported day and its week, with a window anchored to today."""
    if not isinstance(result, dict):
        return None
    summary = result.get("summary")
    lifetime = _count(summary.get("lifetimeTokens")) if isinstance(summary, dict) else None
    today = today or date.today()
    daily = _daily_totals(result.get("dailyUsageBuckets"), today)
    if not daily:
        if lifetime is None:
            return None
        return dict(date=None, weekStart=None, day=None, week=None, cumulative=None, lifetime=lifetime)

    latest = max(daily)
    start = _sunday(latest)
    # Keep exact sums until output so an overflowing day still counts toward its week.
    totals = {
        "date": latest.isoformat(),
        "weekStart": start.isoformat(),
        "day": _count(daily[latest]),
        "week": _count(sum(n for day, n in daily.items() if day >= start)),
        "cumulative": _count(sum(daily.values())),
        "lifetime": lifetime,
    }
    if calendar:
        first = _sunday(today) - timedelta(weeks=51)
        # Preserve missing cells and genuine zeros separately, without account or model metadata.
        totals["calendar"] = dict(first=first.isoformat(), days=[
            _count(daily.get(first + timedelta(days=i))) for i in range(52 * 7)
        ])
    return totals


def _account_usage(binary, timeout=8):
    """Read the signed-in account's summary only. No sign-in changes or model turns."""
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
            "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "APPDATA",
            "PROGRAMDATA", "CODEX_HOME", "SSL_CERT_FILE", "SSL_CERT_DIR", "CODEX_CA_CERTIFICATE",
            "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "ALL_PROXY"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env["RUST_LOG"] = "error"
    params = {"clientInfo": {"name": "ai-quota-meter", "version": "1.2.0"}, "capabilities": {}}
    calls = [{"id": 1, "method": "initialize", "params": params},
             {"method": "initialized"},
             {"id": 2, "method": "account/usage/read", "params": {}}]
    cmd = [str(binary), "app-server", "-c", 'model_provider="openai"']
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    ready = threading.Event()
    totals = None

    def receive():
        nonlocal totals
        try:
            while line := proc.stdout.readline(1_000_001):
                if len(line) > 1_000_000:
                    return
                msg = json.loads(line)
                if isinstance(msg, dict) and msg.get("id") == 2:
                    totals = token_totals(msg.get("result"), calendar=True) if "error" not in msg else None
                    return
        except (ValueError, OSError, RecursionError):
            return
        finally:
            ready.set()

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    try:
        for call in calls:
            proc.stdin.write((json.dumps(dict(call, jsonrpc="2.0")) + "\n").encode())
        proc.stdin.flush()
        return totals if ready.wait(timeout) else None
    finally:
        with contextlib.suppress(OSError):
            proc.stdin.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        reader.join(timeout=1)
        proc.stdout.close()


class AccountTokens:
    """One small, memory-only summary per display process. No account reads on widget polls."""

    def __init__(self):
        self.current = None
        self.due = 0
        self.lock = threading.Lock()

    def refresh(self, binary, *, force=False):
        with self.lock:
            if not binary:
                self.current = None
                self.due = 0
            elif force or time.monotonic() >= self.due:
                try:
                    self.current = _account_usage(binary)
                except (OSError, ValueError, subprocess.SubprocessError):
                    self.current = None
                self.due = time.monotonic() + (900 if self.current else 300)
            return self.current


def token_text(data):
    """Compact strings shared by the two desktop layouts."""
    def compact(n):
        if n is None:
            return "—"
        for size, unit in ((10**12, "T"), (10**9, "B"), (10**6, "M"), (1000, "K")):
            if n >= size:
                return f"{n/size:.2f}".rstrip("0").rstrip(".") + unit
        return str(n)

    if not data:
        return "Token · 未报告"
    stamp = (data.get("date") or "")[5:].replace("-", "/")
    parts = [f"Token {stamp}", "日 " + compact(data.get("day")), "周 " + compact(data.get("week")),
             "累计52周 " + compact(data.get("cumulative"))]
    if data.get("cumulative") is None and data.get("lifetime") is not None:
        parts[-1] = "总计 " + compact(data["lifetime"])
    return " · ".join(parts)


def route_text(activity):
    reported = activity.get("reportedModel")
    sampled = activity.get("sampledModel")
    if reported:
        return f"{sampled} → {reported}" if sampled and sampled != reported else reported
    return "未报告" + (f" · 采样 {sampled}" if sampled else "")


def draw_token_trend(canvas, totals, left, bottom, color, dim):
    """Last 28 days, with breaks for days the account has not reported."""
    days = ((totals or {}).get("calendar") or {}).get("days")
    if not days:
        return False
    stop = next((i + 1 for i in range(len(days) - 1, -1, -1) if days[i] is not None), 0)
    if not stop:
        return False
    recent = days[max(0, stop - 28):stop]
    peak = max(n or 0 for n in recent) or 1
    canvas.create_line(left, bottom, left+243, bottom, fill=dim)
    prev = None
    for index, value in enumerate(recent):
        if value is None:
            prev = None
            continue
        x = left + (28 - len(recent) + index) * 9
        y = bottom - round(17 * value / peak)
        if prev:
            canvas.create_line(*prev, x, y, fill=color, width=2, capstyle="round")
        r = 2.4 if index == len(recent)-1 else 1.3
        canvas.create_oval(x-r, y-r, x+r, y+r, fill=color, outline="")
        prev = x, y
    return True
