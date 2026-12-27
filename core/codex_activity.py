"""Local Codex Desktop metrics. No prompts, titles, response bodies or account data in results."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import time

# Only match top-level usage records. Embedded examples inside a message do not count.
_EVENT = re.compile(
    rb'(?m)^\{"timestamp":"([0-9T:.+\-Z]{16,42})",(?:"ordinal":\d+,)?'
    rb'"type":"event_msg","payload":\{"type":"token_count","info":(\{[^\r\n]{1,12288})\}\}\r?\n'
)
_COMPACT = re.compile(rb'(?m)^\{"timestamp":"[0-9T:.+\-Z]+",(?:"ordinal":\d+,)?"type":"(?:compacted"|event_msg","payload":\{"type":"context_compacted")')
_TOOL_TYPES = ("commandExecution", "mcpToolCall", "webSearch", "imageView", "imageGeneration", "dynamicToolCall")
_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")


def plan_labels(config):
    """These display aliases stay out of provider identities and model-facing tools."""
    labels = config.get("plan_labels") if isinstance(config, dict) else None
    if not isinstance(labels, dict):
        return {}
    return {key: label.strip() for key, label in labels.items()
            if key in ("codex", "gemini") and isinstance(label, str) and len(label) <= 24
            and label.isprintable() and label.strip()}


def _connect(path):
    with_db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.12)
    with_db.execute("PRAGMA query_only=ON")
    return with_db


def _sample(stream, start, end):
    # Jump to a turn's last report by byte offset. The cap avoids rescanning long conversations.
    if not 0 <= start < end:
        return None
    for size in (16384, 131072, 524288):
        offset = max(start, end-size)
        stream.seek(offset)
        chunk = stream.read(end-offset)
        if offset != start:
            chunk = chunk.partition(b"\n")[2]
        compacted = max((m.end() for m in _COMPACT.finditer(chunk)), default=0)
        matches = list(_EVENT.finditer(chunk, compacted))
        if matches:
            match = matches[-1]
            try:
                # Decode only the token info object, never the rate-limit/account fields that follow.
                raw = match.group(2).split(b',"rate_limits":', 1)[0]
                info, _ = json.JSONDecoder().raw_decode(raw.decode("ascii"))
                last, total = info["last_token_usage"], info["total_token_usage"]
                if not all(type(row[k]) is int and 0 <= row[k] < 10**15
                           for row in (total, last) for k in _FIELDS):
                    return None
                date = datetime.fromisoformat(match.group(1).decode("ascii").replace("Z", "+00:00"))
                if not date.tzinfo:
                    return None
                limit = info.get("model_context_window")
                return (int(date.timestamp()), total["output_tokens"], last["input_tokens"],
                        last["cached_input_tokens"], last["total_tokens"],
                        limit if type(limit) is int and 0 < limit < 10**10 else None)
            except (ValueError, KeyError, TypeError, OverflowError, OSError):
                return None
        if compacted or offset == start:
            break
    return None


# Sampling settings may fall back to the request. Only a service report identifies a route.
_MODEL = re.compile(r"gpt-[0-9]{1,2}o?(?:\.[0-9]{1,2})?"
                    r"(?:-(?:astra|sol|codex|spark|mini|pro|nano|chat|latest|max|turbo|preview|[0-9]{2,4})){0,6}")
_ROUTE = re.compile(
    rb'(?m)^\{"timestamp":"([0-9T:.+\-Z]{16,42})",(?:"ordinal":\d+,)?'
    rb'"type":"(token_usage_record|event_msg)","payload":(\{"(?:thread_id":|type":"model_reroute")[^\r\n]{1,4096}\})\}\r?\n'
)
_REPORT = re.compile(r"server reported model (\S+) (?:\(matches requested model\)|while requested model was (\S+))")


def _gpt(value):
    if isinstance(value, str) and len(value) <= 48 and _MODEL.fullmatch(value.lower()):
        return value.lower()
    return None


def _server_route(home, thread, turn, start, until):
    # Read only a bounded diagnostic marker, using the indexed thread and turn window.
    path = home / "logs_2.sqlite"
    if not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1:
        return None
    with closing(_connect(path)) as db:
        marker = "server reported model "
        row = db.execute("""
            SELECT substr(feedback_log_body, instr(feedback_log_body, ?), 176)
            FROM logs WHERE thread_id=? AND ts BETWEEN ? AND ?
            AND target='codex_core::session' AND level IN ('INFO','WARN')
            AND instr(feedback_log_body, ?) > 0
            AND (instr(feedback_log_body, ?) > 0 OR instr(feedback_log_body, ?) > 0)
            ORDER BY ts DESC, ts_nanos DESC LIMIT 1
        """, (marker, thread, int(start), int(until), marker, "turn_id=" + turn + " ",
              "turn_id=" + turn + "}")).fetchone()
    if row and isinstance(row[0], str):
        match = _REPORT.fullmatch(row[0].strip())
        if match:
            return _gpt(match[1]), _gpt(match[2] or match[1])
    return None


def _models(home, stream, first, stop, thread, turn, start, until):
    # A bounded tail plus a turn-scoped log query. Never deserialize messages or nested examples.
    offset = max(first, stop - 131072)
    stream.seek(offset)
    chunk = stream.read(stop-offset)
    if offset > first:
        chunk = chunk.partition(b"\n")[2]
    sampled = report = None
    for match in _ROUTE.finditer(chunk):
        try:
            stamp = datetime.fromisoformat(match[1].decode("ascii").replace("Z", "+00:00"))
            if not stamp.tzinfo or not start-2 <= stamp.timestamp() <= until+2:
                continue
            data = json.loads(match[3])
            if data.get("thread_id", thread) != thread or data.get("turn_id", turn) != turn:
                continue
            if match[2] == b"token_usage_record":
                if data.get("thread_id") == thread and data.get("turn_id") == turn:
                    sampled = _gpt(data.get("model"))
            elif data.get("type") == "model_reroute":
                report = _gpt(data.get("to_model")), _gpt(data.get("from_model"))
        except (ValueError, TypeError, OSError, OverflowError, RecursionError):
            continue
    try:
        logged = _server_route(home, thread, turn, start, until)
        if logged:
            report = logged
    except (sqlite3.Error, OSError, RuntimeError, TypeError):
        pass
    fields = {}
    if sampled:
        fields["sampledModel"] = sampled
    if report and report[0] and (not sampled or report[1] == sampled):
        fields["reportedModel"] = report[0]
    return fields


def _tool_seconds(db, thread, turn, start, duration, active):
    # Concurrent tool calls share wall time. Do not charge the overlapping intervals twice.
    spans = db.execute("""
        SELECT started_at_ms, completed_at_ms FROM thread_items
        WHERE thread_id=? AND turn_id=? AND item_type IN (?,?,?,?,?,?)
        AND started_at_ms IS NOT NULL ORDER BY started_at_ms
    """, (thread, turn, *_TOOL_TYPES))
    lower = start * 1000
    upper = lower + round(duration * 1000)
    cursor = lower
    spent = 0
    for left, right in spans:
        if right is None and not active:
            continue
        right = upper if right is None else min(right, upper)
        spent += max(0, right - max(cursor, left))
        cursor = max(cursor, right)
    return round(spent / 1000, 1)


class Activity:
    """Sample the most recently updated user conversation, never a worker or a child agent."""

    def __init__(self, home=None):
        self.home = Path(home) if home is not None else Path.home() / ".codex"
        self.closed = {}

    def read(self):
        try:
            return self._read()
        except (OSError, ValueError, TypeError, sqlite3.Error, OverflowError, RuntimeError):
            # Missing/new desktop schemas must not disable the quota dashboard.
            self.closed.clear()
            return {}

    def _read(self):
        with closing(_connect(self.home / "state_5.sqlite")) as state:
            row = state.execute("""
                SELECT id,rollout_path FROM threads
                WHERE archived=0 AND thread_source='user' AND originator='Codex Desktop'
                  AND source='vscode' AND agent_path IS NULL AND attached_thread_parent_id IS NULL
                ORDER BY updated_at_ms DESC LIMIT 1
            """).fetchone()
        if row is None:
            return {}
        thread, raw = row
        if not isinstance(thread, str) or not isinstance(raw, str):
            return {}
        if os.name == "nt":
            raw = raw.removeprefix("\\\\?\\")
        path = Path(raw)
        folder = self.home / "sessions"
        if (not path.is_absolute() or not path.is_relative_to(folder) or path.resolve() != path
                or not path.name.startswith("rollout-") or not path.name.endswith("-" + thread + ".jsonl")
                or path.stat().st_nlink != 1):
            return {}

        with closing(_connect(self.home / "thread_history_1.sqlite")) as db, path.open("rb") as stream:
            rows = db.execute("""
                SELECT turn_id,status,started_at,duration_ms,rollout_byte_offset,rollout_end_byte_offset
                FROM thread_turns WHERE thread_id=? ORDER BY rollout_ordinal DESC LIMIT 12
            """, (thread,)).fetchall()
            if not rows:
                return {}
            total_done = db.execute(
                "SELECT count(*) FROM thread_turns WHERE thread_id=? AND status='completed'", (thread,)
            ).fetchone()[0]
            size = os.fstat(stream.fileno()).st_size
            now = time.time()
            previous = None
            keep, series = {}, []
            for idx, (turn, status, start, ms, first, end) in enumerate(reversed(rows)):
                active = status == "inProgress"
                stop = size if active else end
                if not (type(stop) is int and type(first) is int and 0 <= first < stop <= size):
                    previous = None
                    if idx == len(rows)-1:
                        return {}
                    continue
                key = (thread, turn, first, stop)
                sample = self.closed.get(key) if not active else None
                if sample is None:
                    sample = _sample(stream, first, stop)
                duration = now-start if active else ms/1000 if ms else 0
                if sample and not start-2 <= sample[0] <= min(now, start + duration)+3:
                    sample = None
                if not active and sample:
                    keep[key] = sample
                # Count cumulative output only between adjacent, valid snapshots.
                output = None
                if sample and previous and sample[1] >= previous[1]:
                    output = sample[1] - previous[1]
                elif sample and len(rows) < 12 and idx == 0:
                    output = sample[1]
                rate = round(output / duration, 1) if output is not None and duration > 0 else None
                if status == "completed" and duration > 0:
                    series.append((round(duration, 1), rate))
                previous = sample
            self.closed = keep
            if duration < 0 or status not in ("inProgress", "completed", "interrupted", "failed"):
                return {}
            result = dict(active=active, rounds=total_done, duration=round(duration, 1),
                          tools=_tool_seconds(db, thread, turn, start, duration, active), recent=series[-10:])
            result.update(_models(self.home, stream, first, stop, thread, turn, start, min(now, start+duration)))
            if not sample:
                return result
            at, _, inputs, cached, used, limit = sample
            result.update(at=at, rate=rate, output=output)
            if inputs and cached <= inputs:
                result["cache"] = round(cached * 100 / inputs, 1)
            if limit and used <= limit:
                result.update(context=round(used * 100 / limit, 1), used=used, limit=limit)
            return result
