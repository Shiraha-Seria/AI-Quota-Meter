"""Read display names and progress metadata only. Never select prompts, bodies or item JSON."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import hashlib
import secrets
import re
from pathlib import Path
import sqlite3
import time

_SALT = secrets.token_bytes(16)
TOOL_TYPES = {
    "fileChange": "edit", "commandExecution": "command", "mcpToolCall": "tool",
    "dynamicToolCall": "tool", "webSearch": "search", "imageView": "tool",
    "subAgentActivity": "parallel", "collabAgentToolCall": "parallel",
}
PHASES = {**TOOL_TYPES, "userMessage": "start", "agentMessage": "message",
          "contextCompaction": "context"}
HUB_PHASES = {"checkpoint": "checkpoint", "command_started": "command",
              "thread_ready": "start", "worker_started": "start", "item_completed": "step",
              "question": "waiting_input", "pause_requested": "pause_requested"}
ENDED = {"completed", "ended", "failed", "interrupted", "cancelled", "canceled"}


def connect(path):
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=.12)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA temp_store=MEMORY")
    return db


def stamp(value):
    if not value:
        return None
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return int(at.timestamp()) if at.tzinfo else None


def alias(prefix, key):
    # Session-local key for folding rows in the web UI. Never export the source ID.
    return prefix + hashlib.blake2s(key.encode(), key=_SALT, digest_size=8).hexdigest()


# Do not fall back to threads.title. Desktop stores the first message there.
_PRIVATE = re.compile(r"(?i)(?:\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{8,}|(?:bearer|password|api[_ -]?key|token|secret|密码|密钥)\s*[:= ]\s*\S+|https?://[^\s]+[?@#]\S+|[a-z]:[\\/]|\\\\[^\\]+\\|/(?:users|home)/)")
_BAD_CODE = re.compile(r"(?i)^(?:[CH][\s·-]?)?(?:[0-9a-f]{6}|[0-9a-f]{8}(?:-?[0-9a-f]{4}){3}-?[0-9a-f]{12}|t_[a-f0-9]{8,64})$")
def display_name(raw, default):
    if not isinstance(raw,str) or not raw.strip() or _BAD_CODE.fullmatch(raw.strip()):
        return default
    label = " ".join(re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", raw).split())
    if _PRIVATE.search(label):
        return "已隐藏敏感标题"
    return label[:320] + ("…" if len(label)>320 else "") if label else default


def hub_tasks(path, now, names):
    items, linked = [], set()
    with closing(connect(path)) as db:
        # Only the dedicated task title is a user-facing label.
        label = "title" if names else "NULL"
        rows = db.execute(f"""
            SELECT id,state,thread_id,created_at,updated_at,heartbeat,{label} FROM tasks
            WHERE state IN ('starting','running','pause_requested','waiting_input','queued','paused')
               OR (state IN ('completed','failed','cancelled','canceled','interrupted')
                   AND CAST(strftime('%s',updated_at) AS INTEGER)>=?)
            ORDER BY updated_at DESC LIMIT 80
        """, (now - 3600,)).fetchall()
        for ident, state, thread, created, updated, beat, title in rows:
            if thread:
                linked.add(thread)
            started = db.execute("""
                SELECT created_at FROM events WHERE task_id=? AND kind='worker_started'
                ORDER BY seq DESC LIMIT 1
            """, (ident,)).fetchone()
            last = db.execute("""
                SELECT kind,created_at FROM events WHERE task_id=? ORDER BY seq DESC LIMIT 1
            """, (ident,)).fetchone()
            done, points, latest = db.execute("""
                SELECT count(*) FILTER(WHERE kind='item_completed'),
                       count(*) FILTER(WHERE kind='checkpoint'),
                       max(created_at) FILTER(WHERE kind='checkpoint')
                FROM events WHERE task_id=?
            """, (ident,)).fetchone()
            heartbeat = stamp(beat)
            stage = HUB_PHASES.get(last[0], "work") if last else "start"
            if state in ("starting", "running", "pause_requested"):
                if not -5 <= now - (heartbeat or stamp(updated)) <= 30:
                    state = "uncertain"
            changed = stamp(last[1]) if last else stamp(updated)
            history = []
            if state not in ENDED and state != "paused":
                recent = db.execute("""
                    SELECT kind,created_at FROM events WHERE task_id=? ORDER BY seq DESC LIMIT 8
                """, (ident,))
                history = [dict(phase=HUB_PHASES[k], at=stamp(t)) for k,t in recent if k in HUB_PHASES][:5]
            items.append(dict(key=alias("H", ident), name=display_name(title,"后台任务"), source="hub", state=state, phase=stage, history=history,
                              started=stamp(started[0] if started else created),
                              last=changed, steps=done, checks=points, checkpoint=stamp(latest),
                              heartbeat=heartbeat, ended=stamp(updated) if state in ENDED else None))
    return items, linked


def desktop_turns(folder, now, linked, names):
    items = []
    with closing(connect(folder / "thread_history_1.sqlite")) as db:
        location = (folder / "state_5.sqlite").absolute().as_uri() + "?mode=ro"
        db.execute("ATTACH DATABASE ? AS desktop", (location,))
        # Pick only the latest turn per non-archived, top-level user conversation.
        label = "name" if names else "NULL"
        threads = db.execute(f"""
            SELECT id,{label} FROM desktop.threads
            WHERE archived=0 AND thread_source IN ('user','agent_created_thread') AND originator='Codex Desktop'
              AND source='vscode' AND agent_path IS NULL AND attached_thread_parent_id IS NULL
              AND updated_at_ms>=?
            ORDER BY updated_at_ms DESC LIMIT 80
        """, ((now - 86400) * 1000,)).fetchall()
        for thread, name in threads:
            if thread in linked:
                continue
            row = db.execute("""
                SELECT turn_id,status,started_at,completed_at FROM thread_turns
                WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 1
            """, (thread,)).fetchone()
            if not row:
                continue
            turn, state, start, end = row
            # A recorded finish wins over a lagging status. It does not establish success.
            if state == "inProgress" and end and start <= end <= now + 5:
                state = "ended"
            if state not in ENDED and state != "inProgress":
                continue
            if state in ENDED and (not end or now - end > 3600):
                continue
            last = db.execute("""
                SELECT item_type, created_at_ms, started_at_ms, completed_at_ms FROM thread_items
                WHERE thread_id=? AND turn_id=? ORDER BY rollout_ordinal DESC LIMIT 1
            """, (thread, turn)).fetchone()
            phase = PHASES.get(last[0], "work") if last else "start"
            touched = max(start, max([x or 0 for x in last[1:]]) // 1000 if last else 0)
            if state == "inProgress":
                if now - touched > 7200:
                    continue
                state = "running" if -5 <= now - touched <= 120 else "uncertain"
                if last and last[0] in TOOL_TYPES and last[3]:
                    phase = "step"
            steps = sum(count for kind, count in db.execute("""
                SELECT item_type,count(*) FROM thread_items
                WHERE thread_id=? AND turn_id=? AND completed_at_ms IS NOT NULL GROUP BY item_type
            """, (thread, turn)) if kind in TOOL_TYPES)
            history = []
            if state not in ENDED:
                recent = db.execute("""
                    SELECT item_type,completed_at_ms FROM thread_items
                    WHERE thread_id=? AND turn_id=? AND completed_at_ms IS NOT NULL
                    ORDER BY rollout_ordinal DESC LIMIT 48
                """, (thread, turn))
                history = [dict(phase=TOOL_TYPES[k], at=at//1000) for k,at in recent if k in TOOL_TYPES][:5]
            items.append(dict(key=alias("C", thread), name=display_name(name,"Codex 对话"), source="codex", state=state, phase=phase, history=history,
                              started=start, last=end or touched, steps=steps, ended=end))
    return items


def collect(codex_home=None, hub_db=None, *, names=False):
    now = int(time.time())
    missing, items, linked = [], [], set()
    errors = (OSError, sqlite3.Error, TypeError, ValueError, AttributeError, OverflowError)
    if hub_db:
        try:
            items, linked = hub_tasks(hub_db, now, names)
        except errors:
            missing.append("hub")
    if codex_home:
        try:
            items += desktop_turns(codex_home, now, linked, names)
        except errors:
            missing.append("codex")
    priority = ["waiting_input", "running", "starting", "pause_requested", "queued", "uncertain",
                "failed", "interrupted", "completed", "ended", "cancelled", "canceled", "paused"]
    items.sort(key=lambda x: (priority.index(x["state"]), -(x["last"] or 0)))
    return dict(at=now, enabled=bool(codex_home or hub_db), missing=missing,
                counts=dict(Counter(x["state"] for x in items)), items=items[:30],
                truncated=len(items) > 30, unavailable=bool(missing) and len(missing) == bool(codex_home) + bool(hub_db))
