"""Offline Codex reset-credit fixtures. No provider binaries, profiles or network."""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.collectors import QuotaCache, _read_codex_from_cache, collect_codex_quota
from mcp_server.server import STATUSLINE_URI, handle_request

NOW = 1800000000
PRIVATE = "FIXTURE_PRIVATE_823"
MAX_COUNT = 2**53 - 1
WINDOW = {"primary": {"windowDurationMins": 300, "usedPercent": 15}}


def credit(expiry):
    return {"status": "available", "expiresAt": expiry, "id": PRIVATE}


class ResetSlots(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "snapshot.json"
        self.cfg = self.path.with_name("settings.json")
        self.cfg.write_text(json.dumps({"codex_cache_path": str(self.path)}), encoding="utf-8")
        env = patch.dict(os.environ, dict(HOME=folder.name, USERPROFILE=folder.name, CODEX_HOME=folder.name,
                                          LOCALAPPDATA=folder.name, AI_QUOTA_METER_CONFIG=str(self.cfg)), clear=True)
        env.start()
        self.addCleanup(env.stop)

    def cached(self, **fields):
        data = dict(status="ok", updated_at=time.time(), windows=[dict(window_minutes=300, remaining_percent=85)])
        data.update(fields)
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return _read_codex_from_cache(str(self.path))

    def direct(self, result):
        response = {"id": 2, "result": result}
        with patch("core.collectors.find_codex_bin", return_value=Path("fixture")), \
                patch("core.collectors.subprocess.Popen") as launch:
            proc = launch.return_value
            proc.stdin = io.StringIO()
            proc.stdout = io.StringIO('{"id":1}\n' + json.dumps(response) + "\n")
            row = collect_codex_quota({}, timeout=2)
        launch.assert_called_once()
        messages = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        self.assertEqual([m["method"] for m in messages], ["initialize", "initialized", "account/rateLimits/read"])
        self.assertEqual(messages[-1]["params"], {})
        self.assertNotIn(PRIVATE, str(row))
        self.assertNotIn("credits", str(row))
        return row

    def test_direct_uses_result_only_and_keeps_quota(self):
        official = dict(availableCount=3, credits=[credit(NOW+60), credit(None), credit(NOW+10)])
        row = self.direct(dict(rateLimitsByLimitId={"codex": WINDOW}, rateLimitResetCredits=official,
                               accountId=PRIVATE, banked={"count": 42}))
        self.assertEqual(row["banked"], {"count": 3, "expiresAt": NOW+10})
        self.assertEqual(row["effective_remaining_percent"], 85)
        other = self.direct(dict(rateLimits=dict(WINDOW, rateLimitResetCredits=official), banked={"count": 1}))
        self.assertIsNone(other["banked"])
        self.assertEqual(other["effective_remaining_percent"], 85)
        only = self.direct({"rateLimitResetCredits": {"availableCount": 8}})
        self.assertEqual(only["banked"], {"count": 8, "expiresAt": None})
        self.assertIsNone(only["effective_remaining_percent"])

    def test_count_is_not_inferred_or_coerced(self):
        for value in (None, [], {}, {"credits": [credit(NOW)]}):
            self.assertIsNone(self.cached(rateLimitResetCredits=value)["banked"])
        for count in (None, False, True, -1, 1.0, 1.5, "2", MAX_COUNT+1, {}, []):
            with self.subTest(count=count):
                self.assertIsNone(self.cached(rateLimitResetCredits=dict(availableCount=count))["banked"])
                self.assertIsNone(self.cached(banked=dict(count=count))["banked"])
        for count in (0, 1, MAX_COUNT):
            expected = {"count": count, "expiresAt": None}
            self.assertEqual(self.cached(rateLimitResetCredits=dict(availableCount=count))["banked"], expected)
            self.assertEqual(self.cached(banked=dict(count=count))["banked"], expected)
        self.assertEqual(self.cached(banked=dict(count=0, expiresAt=NOW))["banked"], {"count": 0, "expiresAt": None})

    def test_expiry_requires_complete_available_entries(self):
        first = credit(NOW+5)
        for entries in (None, [], {}, [first], [first]*3, [first, None], [first, {}],
                        [first, {"status": "available"}], [first, {"expiresAt": NOW}],
                        [first, dict(first, status="used")], [first, dict(first, status="expired")],
                        [credit(None), credit(None)]):
            with self.subTest(entries=entries):
                row = self.cached(rateLimitResetCredits=dict(availableCount=2, credits=entries))
                self.assertEqual(row["banked"], {"count": 2, "expiresAt": None})
        for invalid in (True, 0, -1, "1800000000", 1.5, NOW*1000, {}, []):
            with self.subTest(invalid=invalid):
                row = self.cached(rateLimitResetCredits=dict(availableCount=2, credits=[first, credit(invalid)]))
                self.assertEqual(row["banked"], {"count": 2, "expiresAt": None})
                self.assertEqual(self.cached(banked=dict(count=1, expiresAt=invalid))["banked"],
                                 {"count": 1, "expiresAt": None})

    def test_cache_precedence_age_and_sanitization(self):
        normalized = dict(count=4, expiresAt=NOW+5, id=PRIVATE, credits=[credit(NOW)])
        official = dict(availableCount=2, credits=[credit(None), credit(NOW-1)])
        row = self.cached(banked=normalized, rateLimitResetCredits=official, accountId=PRIVATE)
        self.assertEqual(row["banked"], {"count": 2, "expiresAt": NOW-1})
        self.assertNotIn(PRIVATE, str(row))
        self.assertIsNone(self.cached(banked=normalized, rateLimitResetCredits={})["banked"])
        self.assertIsNone(self.cached(banked=normalized, updated_at=time.time()-901))
        self.assertIsNone(self.cached(banked=normalized, updated_at=time.time()+3600))
        self.assertIsNone(self.cached(banked=normalized, windows=[]))
        self.assertIsNone(self.cached()["banked"])

    def test_public_snapshot_and_app_only_boundary(self):
        expected = {"count": 314159, "expiresAt": NOW+5}
        # Malformed cache fields must not smuggle a credit record into quota windows.
        window = dict(window_minutes=300, remaining_percent=85, resets_at=credit(NOW))
        self.cached(banked=dict(expected, id=PRIVATE, credits=[credit(None)]), windows=[window])
        cache = QuotaCache(self.cfg)
        with patch("core.collectors.find_codex_bin", side_effect=AssertionError("unexpected Codex call")), \
                patch("core.collectors.collect_gemini_quota", return_value={}), \
                patch("core.collectors.collect_ollama_status", return_value={}):
            snap = cache.get()
            self.assertNotIn("banked", snap)
            self.assertEqual(snap["providers"]["codex"]["banked"], expected)
            self.assertIsNone(snap["providers"]["codex"]["windows"]["5h"]["resets_at"])
            self.assertNotIn(PRIVATE, str(snap))
            model = handle_request("tools/call", {"name": "open_quota_meter"}, cache)
            footer = handle_request("resources/read", {"uri": STATUSLINE_URI}, cache)
            for key in ("banked", "expiresAt", "314159", str(NOW+5), PRIVATE):
                self.assertNotIn(key, str([model, footer]))
            app = handle_request("tools/call", {"name": "app_refresh_meter"}, cache)["structuredContent"]
            self.assertEqual(app["providers"]["codex"]["banked"], expected)
            self.assertNotIn(PRIVATE, str(app))
            self.cached()
            self.assertIsNone(cache.get(force=True)["providers"]["codex"]["banked"])

    def test_paused_and_missing_binary(self):
        self.cached(banked={"count": 1})
        with patch("core.collectors.find_codex_bin", return_value=None) as lookup:
            paused = collect_codex_quota(dict(enable_cloud_probes=False, codex_cache_path=str(self.path)))
            lookup.assert_not_called()
            self.assertIsNone(paused["banked"])
            self.assertIsNone(collect_codex_quota({})["banked"])

    def test_desktop_reading_changes_without_probing(self):
        try:
            text = runpy.run_path(str(ROOT / "desktop-widget" / "meter_widget.pyw"))["_reset_text"]
        except ModuleNotFoundError as exc:
            if exc.name in ("tkinter", "_tkinter"):
                self.skipTest("Tkinter unavailable")
            raise
        info = {"updated_at": NOW}
        data = {"providers": {"codex": info}}
        self.assertEqual(text(data, NOW), "未报告")
        info["banked"] = {"count": 0, "expiresAt": None}
        self.assertEqual(text(data, NOW), "0 次")
        info["banked"] = {"count": 2, "expiresAt": NOW+1}
        self.assertIn("最早", text(data, NOW))
        self.assertIn("已到期", text(data, NOW+1))
        self.assertNotIn("2 次", text(data, NOW+1))
        info["updated_at"] = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
        info["banked"]["expiresAt"] = None
        self.assertEqual(text(data, NOW+240), "2 次")
        self.assertIn("过旧", text(data, NOW+241))
        for interval, lifetime in ((30, 150), (300, 360), (1200, 900)):
            data["refresh_interval_seconds"] = interval
            self.assertEqual(text(data, NOW+lifetime), "2 次")
            self.assertIn("过旧", text(data, NOW+lifetime+1))
        info["status"] = "paused"
        self.assertEqual(text(data, NOW+900), "已暂停")


if __name__ == "__main__":
    unittest.main()
