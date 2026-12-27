"""Offline regression tests for the quota dashboard. Uses only generated, disposable records."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.codex_activity import Activity, _sample, plan_labels
from core.collectors import QuotaCache
from mcp_server.server import STATUSLINE_URI, TOOLS, handle_request

THREAD = "test-thread"
SENTINEL = "DO_NOT_FORWARD_833"
START = 1750000000


def line(row):
    return (json.dumps(row, separators=(",", ":")) + "\n").encode()


def report(output, at, used=250, cached=80):
    date = datetime.fromtimestamp(at, timezone.utc).isoformat()
    last = dict(input_tokens=100, cached_input_tokens=cached, output_tokens=4, total_tokens=used)
    info = dict(total_token_usage=dict(last, output_tokens=output),
                last_token_usage=last, model_context_window=1000)
    return line(dict(timestamp=date, ordinal=2, type="event_msg",
                     payload=dict(type="token_count", info=info, rate_limits={"label": SENTINEL})))


def execute(path, sql, *args):
    with closing(sqlite3.connect(path)) as db:
        db.execute(sql, args)
        db.commit()


class Dashboard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state_5.sqlite"
        self.history = self.root / "thread_history_1.sqlite"
        self.path = self.root / "sessions" / f"rollout-test-{THREAD}.jsonl"
        self.path.parent.mkdir()
        execute(self.state, """CREATE TABLE threads(
          id, rollout_path, archived, thread_source, originator, source, agent_path,
          attached_thread_parent_id, updated_at_ms)""")
        execute(self.state, """INSERT INTO threads VALUES(?,?,0,'user','Codex Desktop','vscode',NULL,NULL,1)""",
                THREAD, str(self.path))
        execute(self.history, """CREATE TABLE thread_turns(
          thread_id, turn_id, status, started_at, duration_ms, rollout_ordinal,
          rollout_byte_offset, rollout_end_byte_offset)""")
        execute(self.history, "CREATE TABLE thread_items(thread_id,turn_id,item_type,started_at_ms,completed_at_ms)")
        self.meter = Activity(self.root)
        self.i = 0
        self.add_turn(60)

    def add_turn(self, output, status="completed", at=None, override=None):
        self.i += 1
        start = at or START + self.i * 60
        with self.path.open("ab") as f:
            pos = f.tell()
            f.write(line(dict(type="response_item", text=SENTINEL)))
            if override is not None:
                f.write(override)
            elif output is not None:
                f.write(report(output, start + 1))
            end = f.tell()
        execute(self.history, "INSERT INTO thread_turns VALUES(?,?,?,?,?,?,?,?)",
                THREAD, str(self.i), status, start, 10000, self.i, pos, end)
        return start

    def models(self, *, reported=None, requested="gpt-6.3-astra", wrong=False):
        at = START + (self.i+1)*60 + 1
        stamp = datetime.fromtimestamp(at, timezone.utc).isoformat()
        meta = dict(timestamp=stamp, ordinal=3)
        body = line(dict(**meta, type="token_usage_record",
                         payload=dict(thread_id=THREAD, turn_id=str(self.i+1), model=requested)))
        if reported:
            payload = dict(type="model_reroute", from_model=requested, to_model=reported,
                           turn_id="wrong" if wrong else str(self.i+1))
            body += line(dict(**meta, type="event_msg", payload=payload))
        return self.add_turn(None, override=body+report(77, at))

    def test_sampling_is_not_a_server_route(self):
        self.models()
        row = self.meter.read()
        self.assertEqual(row["sampledModel"], "gpt-6.3-astra")
        self.assertNotIn("reportedModel", row)
        self.assertEqual(row["output"], 17)

    def test_rerouted_event_is_turn_scoped(self):
        self.models(reported="gpt-5.3-codex")
        self.assertEqual(self.meter.read()["reportedModel"], "gpt-5.3-codex")
        self.models(reported="gpt-5.2", wrong=True)
        self.assertNotIn("reportedModel", self.meter.read())
        self.add_turn(100)
        self.assertNotIn("sampledModel", self.meter.read())

    def test_untrusted_models_and_nested_examples(self):
        self.models(reported="gpt-6-not-a-model", requested="gpt-6 private title")
        row = self.meter.read()
        for field in ("reportedModel", "sampledModel"):
            self.assertNotIn(field, row)
        sample = dict(type="model_reroute", from_model="gpt-6.3-astra", to_model="gpt-5.2")
        self.add_turn(None, override=line(dict(type="response_item", payload=sample)))
        self.assertNotIn("reportedModel", self.meter.read())

    def test_reported_log_requires_thread_turn_and_exact_marker(self):
        at = self.models()
        logs = self.root / "logs_2.sqlite"
        execute(logs, "CREATE TABLE logs(thread_id,ts,ts_nanos,target,level,feedback_log_body)")
        def record(n, text, turn="2", target="codex_core::session", thread=THREAD):
            execute(logs, "INSERT INTO logs VALUES(?,?,?,?,?,?)", thread, at+1, n, target, "INFO",
                    "run_sampling_request{turn_id="+turn+" model=gpt-6.3-astra} "+text)
        different = "server reported model gpt-5.2 while requested model was gpt-6.3-astra"
        record(1, different, turn="20")
        record(2, different, target="untrusted_source")
        record(3, different, thread="another")
        record(4, different+" extra")
        self.assertNotIn("reportedModel", self.meter.read())
        record(5, different)
        self.assertEqual(self.meter.read()["reportedModel"], "gpt-5.2")
        record(6, "server reported model gpt-6.3-astra (matches requested model)")
        self.assertEqual(self.meter.read()["reportedModel"], "gpt-6.3-astra")
        record(7, "server reported model gpt-6.3-sol (matches requested model)")
        self.assertNotIn("reportedModel", self.meter.read())
        execute(logs, "DROP TABLE logs")
        self.assertIn("output", self.meter.read())

    def test_wall_time_and_overlapping_tools(self):
        t = self.add_turn(303) * 1000
        for left, right, kind in [(-1000, 1200, "commandExecution"), (200, 2000, "mcpToolCall"),
                                  (3000, 12000, "webSearch"), (2100, 2500, "agentMessage"),
                                  (2100, None, "mcpToolCall")]:
            execute(self.history, "INSERT INTO thread_items VALUES(?,?,?,?,?)",
                    THREAD, "2", kind, t + left, t + right if right else None)
        row = self.meter.read()
        self.assertEqual(row, dict(active=False, rounds=2, duration=10, tools=9,
                                  recent=[(10, 6), (10, 24.3)], at=t//1000+1, output=243, rate=24.3,
                                  cache=80, context=25, used=250, limit=1000))
        self.assertEqual(self.meter.read(), row)

    def test_trend_and_thread_filters(self):
        for i in range(13):
            self.add_turn(100 + i*100)
        for conditions in ((1,"user","Codex Desktop","vscode",None,None),
                           (0,"worker","Codex Desktop","vscode",None,None),
                           (0,"user","Codex Desktop","vscode","child",None),
                           (0,"user","Codex Desktop","vscode",None,"other"),
                           (0,"user","cli","vscode",None,None),
                           (0,"user","Codex Desktop","cli",None,None)):
            execute(self.state, "INSERT INTO threads VALUES('ignore','unused',?,?,?,?,?,?,2)", *conditions)
        row = self.meter.read()
        self.assertEqual(row["rounds"], 14)
        self.assertEqual(row["recent"], [(10, 10)] * 10)
        self.assertLessEqual(len(self.meter.closed), 12)
        self.assertNotIn(SENTINEL, str(row))

    def test_active_then_more_output(self):
        start = self.add_turn(160, "inProgress", int(time.time()) - 5)
        execute(self.history, "INSERT INTO thread_items VALUES(?,?,?, ?,NULL)",
                THREAD, "2", "commandExecution", (start+1)*1000)
        row = self.meter.read()
        self.assertTrue(row["active"])
        self.assertEqual(row["output"], 100)
        self.assertEqual(row["rounds"], 1)
        self.assertAlmostEqual(row["tools"], row["duration"] - 1, delta=.11)
        with self.path.open("ab") as f:
            f.write(report(200, start+2))
        self.assertEqual(self.meter.read()["output"], 140)

    def test_no_gap_bridging_or_negative_rate(self):
        self.add_turn(None)
        self.add_turn(700)
        self.assertIsNone(self.meter.read()["rate"])
        self.add_turn(20)
        self.assertIsNone(self.meter.read()["output"])
        self.add_turn(30)
        self.assertEqual(self.meter.read()["rate"], 1)

    def test_invalid_offsets_and_timestamps(self):
        self.add_turn(200, override=report(200, START))
        self.assertNotIn("at", self.meter.read())
        self.add_turn(220)
        self.assertIsNone(self.meter.read()["rate"])
        execute(self.history, "UPDATE thread_turns SET rollout_end_byte_offset=99999999")
        self.assertEqual(self.meter.read(), {})

    def test_compaction_and_embedded_records(self):
        compact = line(dict(timestamp="2026-01-01T00:00:00Z", type="compacted", payload={}))
        fake = line({"text": report(900, START).decode()})
        for raw in [fake, report(23, START)+compact, report(23, START)[:-3],
                    report(-1, START), report(True, START), report(10, START)+(b"x"*540000)]:
            self.assertIsNone(_sample(io.BytesIO(raw), 0, len(raw)))
        raw = report(23, START)+compact+report(44, START)+(b"z"*24000)
        self.assertEqual(_sample(io.BytesIO(raw), 0, len(raw))[1], 44)

    def test_out_of_range_percentages_hidden(self):
        self.add_turn(200, override=report(200, START+121, used=1001, cached=130))
        row = self.meter.read()
        self.assertTrue(row.get("rate"))
        self.assertNotIn("context", row)
        self.assertNotIn("cache", row)

    def test_paths_and_schema_failure(self):
        outside = self.root / self.path.name
        outside.write_bytes(self.path.read_bytes())
        execute(self.state, "UPDATE threads SET rollout_path=?", str(outside))
        self.assertEqual(self.meter.read(), {})
        execute(self.state, "UPDATE threads SET rollout_path=NULL")
        self.assertEqual(self.meter.read(), {})
        execute(self.state, "DROP TABLE threads")
        self.assertEqual(self.meter.read(), {})
        self.assertEqual(Activity(self.root / "missing").read(), {})

    def test_link_not_followed(self):
        try:
            os.link(self.path, self.root / "link")
        except OSError:
            self.skipTest("Filesystem does not support hard links")
        self.assertEqual(self.meter.read(), {})

    def test_opt_in_and_label_filter(self):
        self.assertEqual(plan_labels({"plan_labels": {"codex":" Sample ", "gemini":"bad\n", "other":"X"}}),
                         {"codex":"Sample"})
        self.assertEqual(plan_labels({"plan_labels":{"codex":False,"gemini":"x"*25}}), {})
        config = self.root / "settings.json"
        config.write_text('{"show_codex_activity":"true"}', encoding="utf8")
        cache = QuotaCache(config)
        cache._activity = self.meter
        self.assertEqual(cache.get_app_activity(), {"activity_enabled":False,"activity":{}})

    def test_only_app_receives_local_fields(self):
        config = self.root / "settings.json"
        cfg = dict(show_codex_activity=True, plan_labels={"codex":"Tier A", "gemini":"Tier B"},
                   subscriptions=[dict(name="Test", provider="codex", note=SENTINEL)])
        config.write_text(json.dumps(cfg), encoding="utf8")
        cache = QuotaCache(config)
        cache._activity = self.meter
        cache._collect_now = lambda: self.fail("Local sampling must not call quota collectors")
        def call(name, **args):
            return handle_request("tools/call", dict(name=name, arguments=args), cache)
        app_tool = next(t for t in TOOLS if t["name"]=="app_refresh_meter")
        self.assertEqual(app_tool["_meta"]["ui"]["visibility"], ["app"])
        sample = call("app_refresh_meter", activity_only=True, force=True)["structuredContent"]
        self.assertEqual(set(sample), {"activity_enabled","activity"})
        self.assertNotIn(SENTINEL, str(sample))
        self.assertEqual(sample["activity"]["output"], 60)
        cache.account_tokens.current = {"day": 123456789, "date": "2026-01-08"}
        local = call("app_refresh_meter", activity_only=True)["structuredContent"]["activity"]
        self.assertEqual(local["tokens"]["day"],123456789)
        self.assertNotIn("123456789", str(call("app_refresh_meter", activity_only=True).get("content")))
        slots = {"count": 7654321, "expiresAt": 2000123456}
        cache._data = {"providers": {"codex": {"banked": slots, "effective_remaining_percent": 70}}}
        cache._fetched_at = time.monotonic()
        full = call("app_refresh_meter")["structuredContent"]
        self.assertEqual(full["subscriptions"][0]["name"], "ChatGPT · Tier A")
        self.assertIn(SENTINEL, str(full["subscriptions"]))
        self.assertEqual(full["plan_labels"], cfg["plan_labels"])
        self.assertEqual(full["providers"]["codex"]["banked"], slots)
        summary = call("open_quota_meter", activity_only=True)
        self.assertEqual(summary["structuredContent"]["providers"]["codex"], {"effective_remaining_percent": 70})
        status = handle_request("resources/read", {"uri": STATUSLINE_URI}, cache)
        self.assertIn("ChatGPT 70%", status["contents"][0]["text"])
        for response in (summary, call("codex_statusline"), status):
            for token in ("123456789","reportedModel","sampledModel",SENTINEL,"Tier A","plan_labels","activity","portraits","test-thread",
                          "banked","expiresAt","7654321","2000123456"):
                self.assertNotIn(token, str(response))
        self.assertEqual(call("app_refresh_meter")["structuredContent"]["providers"]["codex"]["banked"], slots)


if __name__ == "__main__":
    unittest.main()
