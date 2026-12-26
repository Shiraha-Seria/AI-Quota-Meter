"""Synthetic plan data only. Do not use the real profile or call provider CLIs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import __version__
from core.collectors import QuotaCache, collect_gemini_quota, _read_codex_from_cache
from core.subscriptions import detect_plan, reference_label, save_plan, subscription_view
from mcp_server.server import STATUSLINE_URI, TOOLS, handle_request


class Plans(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.home = Path(workspace.name)
        self.config = self.home / "prefs.json"
        self.original = {"enable_cloud_probes": False, "show_codex_activity": False,
                         "refresh_interval_seconds": 150, "extra": {"preserve": [1, "show-me-only-in-ui"]}}
        self.config.write_text(json.dumps(self.original), encoding="utf-8")
        self.cache = QuotaCache(self.config)
        self.cache._data = {"providers": {"codex": {}, "gemini": {}, "ollama": {}},
                            "_detected_plans": {"codex": "Plus", "gemini": ""}}
        self.cache._fetched_at = time.monotonic()

    def rpc(self, tool, **args):
        return handle_request("tools/call", {"name": tool, "arguments": args}, self.cache)

    def save(self, **args):
        return self.rpc("app_set_subscription", **args)

    def test_detect_only_reported_fields(self):
        self.assertEqual(detect_plan("codex", {"planType": "pro"}), "Pro")
        self.assertEqual(detect_plan("codex", {"plan_type": "prolite"}), "Pro Lite")
        self.assertEqual(detect_plan("gemini", {"subscription": {"name": "Google AI Ultra",
                                                                  "billingCycle": "annual"}}), "Ultra（年）")
        self.assertEqual(detect_plan("gemini", {"tier": "AI_CUSTOMER_429"}), "")
        self.assertEqual(detect_plan("codex", {"planType": "future-plan"}), "")
        for obj in (None, {}, {"name": "Gemini Pro", "description": "Ultra trial", "primary": {"usedPercent": 1}},
                    {"tier": {"id": "account-private"}}, {"plan": ["plus"]}):
            self.assertEqual(detect_plan("gemini", obj), "")

    def test_gemini_payload(self):
        bucket = dict(window="5h", remaining_fraction=.5)
        cfg = {"enable_cloud_probes": True}
        for tier, label in [(None, ""), ("Google AI Pro", "Pro")]:
            data = dict(groups=[dict(name="Gemini 4 Pro", buckets=[bucket])], plan=tier)
            raw = json.dumps({"command": {"data": data}}).encode()
            proc = subprocess.CompletedProcess([], 0, raw, b"")
            with patch("core.collectors.find_agy_bin", return_value="fixture"), \
                    patch("core.collectors.subprocess.run", return_value=proc):
                result = collect_gemini_quota(cfg)
            self.assertEqual(result["_plan"], label)
            self.assertEqual(result["effective_remaining_percent"], 50)

    def test_cache_preserves_expiry_and_recognizes_optional_plan(self):
        cfg = self.home / "cache.json"
        data = dict(status="ok", plan_type="plus", updated_at=time.time(),
                    windows=[dict(window_minutes=300, remaining_percent=55)])
        cfg.write_text(json.dumps(data))
        self.assertEqual(_read_codex_from_cache(str(cfg))["_plan"], "Plus")
        data["updated_at"] -= 1000
        cfg.write_text(json.dumps(data))
        self.assertIsNone(_read_codex_from_cache(str(cfg)))

    def test_missing_cycle_stays_missing(self):
        self.assertEqual(reference_label({"plan": "Free"}), "Free")
        self.assertEqual(reference_label({"plan": "Ultra", "billing_cycle": "other"}), "Ultra")
        self.assertEqual(reference_label({"plan": "Pro（月）", "billing_cycle": "monthly"}), "Pro（月）")
        self.assertEqual(reference_label({"plan": "年费 Plus"}), "Plus（年）")

    def test_different_plan_does_not_inherit_annual_period(self):
        cards = [{"provider": "codex", "plan": "Plus", "billing_cycle": "annual"}]
        same = subscription_view({}, cards, {"codex": "Plus"})
        self.assertEqual(same["plan_labels"]["codex"], "Plus（年）")
        changed = subscription_view({}, cards, {"codex": "Free"})
        self.assertEqual(changed["plan_labels"]["codex"], "Free")
        self.assertEqual(changed["plan_sources"]["gemini"], "unknown")
        self.assertNotIn("gemini", changed["plan_labels"])

    def test_save_and_reset_keep_other_settings(self):
        with patch.object(self.cache, "_collect_now", side_effect=AssertionError("unexpected query")):
            initial = self.rpc("app_refresh_meter")["structuredContent"]
            self.assertEqual(initial["plan_sources"]["codex"], "provider")
            first = self.save(provider="codex", mode="manual", name="Studio 2x", cycle="monthly")
            self.assertEqual(first["structuredContent"]["plan_labels"]["codex"], "Studio 2x（月）")
            self.save(provider="gemini", mode="manual", name="Ultra", cycle="annual")
            second = self.save(provider="codex", mode="auto")["structuredContent"]
            self.assertEqual(second["plan_labels"], {"codex": "Plus", "gemini": "Ultra（年）"})
            self.assertEqual(second["plan_sources"], {"codex": "provider", "gemini": "manual"})
            self.assertEqual(json.loads(self.config.read_bytes()),
                             {**self.original, "plan_labels": {"gemini": "Ultra（年）"}})
            self.save(provider="gemini", mode="auto")
            self.assertEqual(json.loads(self.config.read_bytes()), self.original)

    def test_missing_user_config_created_only_on_save(self):
        f = self.home / "new" / "config.json"
        with patch.dict(os.environ, {"AI_QUOTA_METER_CONFIG": str(f)}):
            save_plan(None, "gemini", "auto")
            self.assertFalse(f.exists())
            save_plan(None, "gemini", "manual", "试用", "")
            self.assertEqual(json.loads(f.read_bytes()), {"plan_labels": {"gemini":"试用"}})

    def test_invalid_and_extra_parameters_cannot_modify_config(self):
        old = self.config.read_bytes()
        standard = dict(provider="codex", mode="manual", name="Plus", cycle="monthly")
        for change in [dict(provider="other"), dict(provider=[]), dict(cycle="week"),
                       dict(mode="auto"), dict(name=""), dict(name="x"*21), dict(name=True),
                       dict(name="<bad>"), dict(name="a\nb"), dict(path="another.json"),
                       dict(enable_cloud_probes=True), dict(mode="malformed")]:
            result = self.save(**{**standard,**change})
            self.assertTrue(result["isError"])
            self.assertNotIn(str(self.home), str(result))
            self.assertEqual(self.config.read_bytes(), old)

    def test_unreadable_files_and_failed_replacement(self):
        for contents in [b"{no", b'{"plan_labels":[]}', b"[]", b"\xff\xfe"]:
            self.config.write_bytes(contents)
            self.assertTrue(self.save(provider="gemini", mode="manual", name="Pro")["isError"])
            self.assertEqual(self.config.read_bytes(), contents)
        self.config.write_text("{}")
        with patch.object(Path, "replace", side_effect=PermissionError):
            self.assertTrue(self.save(provider="gemini", mode="manual", name="Pro")["isError"])
        self.assertEqual(self.config.read_text(), "{}")
        self.assertEqual(list(self.home.iterdir()), [self.config])

    def test_private_labels_absent_from_model_and_statusline(self):
        before = self.config.read_bytes()
        full = self.rpc("app_refresh_meter")["structuredContent"]
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(full["automatic_plans"]["codex"], "Plus")
        self.save(provider="codex", mode="manual", name="SYNTHETIC_LABEL")
        public = self.rpc("open_quota_meter")
        self.assertEqual(public["structuredContent"]["meter_version"], __version__)
        status = handle_request("resources/read", {"uri":STATUSLINE_URI}, self.cache)
        for marker in ["SYNTHETIC_LABEL", "Plus", "_plan", "plan_sources", "plan_labels",
                       "automatic_plans", "show-me-only-in-ui", str(self.home)]:
            self.assertNotIn(marker, str([public,status]))
        self.assertEqual({t["name"] for t in TOOLS if t["_meta"].get("ui", {}).get("visibility")==["app"]}, {"app_set_subscription","app_refresh_meter"})

    def test_ollama_names_stay_in_app_even_after_summary(self):
        self.cache._data["providers"]["ollama"] = {"models":["local-example"], "ready": True,
                                                   "target_model":"private-target", "model_count":1}
        public = self.rpc("open_quota_meter")["structuredContent"]
        self.assertEqual(public["providers"]["ollama"], {"model_count":1, "ready":True})
        app = self.rpc("app_refresh_meter")["structuredContent"]
        self.assertEqual(app["providers"]["ollama"]["target_model"], "private-target")

    def test_statusline_first_response_does_not_wait_for_provider(self):
        self.cache._data = None
        started, release, done = threading.Event(), threading.Event(), threading.Event()
        calls = []

        def blocked():
            calls.append(1)
            started.set()
            release.wait(3)
            done.set()
            return {"providers":{}}

        self.cache._collect_now = blocked
        try:
            first = handle_request("resources/read", {"uri":STATUSLINE_URI}, self.cache)
            self.assertTrue(started.wait(1))
            self.assertFalse(done.is_set())
            self.assertIn("Ollama …", str(first))
            handle_request("resources/read", {"uri":STATUSLINE_URI}, self.cache)
            self.assertEqual(calls, [1])
        finally:
            release.set()
            self.assertTrue(done.wait(1))

    def test_paused_direct_identification_never_runs_cloud(self):
        with patch("core.collectors.find_codex_bin", side_effect=AssertionError("codex")), \
                patch("core.collectors.find_agy_bin", side_effect=AssertionError("agy")), \
                patch("core.collectors.collect_ollama_status", return_value={"ready":False}):
            direct = self.rpc("app_refresh_meter", identify=True)["structuredContent"]
            self.assertEqual(direct["plan_sources"], {"codex":"unknown", "gemini":"unknown"})
            self.assertFalse(direct["cloud_enabled"])

    def test_provider_hints_stripped_even_after_forced_refresh(self):
        with patch("core.collectors.collect_codex_quota", return_value={"_plan":"Plus"}), \
                patch("core.collectors.collect_gemini_quota", return_value={"_plan":"Ultra"}), \
                patch("core.collectors.collect_ollama_status", return_value={"ready":False}):
            public = self.rpc("open_quota_meter", force=True)
            self.assertNotIn("Plus", str(public))
            self.assertNotIn("Ultra", str(public))
            private = self.rpc("app_refresh_meter")["structuredContent"]
            self.assertEqual(private["plan_labels"], {"codex":"Plus","gemini":"Ultra"})


if __name__ == "__main__":
    unittest.main()
