"""Offline smoke and privacy tests. No CLI probes, personal paths or real credentials."""
import gzip
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mobile"))
import serve
from dashboard import Dashboard, VIEWS, balances, dashboard, widget_view
from demo import preview
from jobs import collect, display_name

HOST = "fixture.example.ts.net:8443"
LOGIN = "reader@example.invalid"
AUTH = {"Host": HOST, "Tailscale-User-Login": LOGIN, "X-Forwarded-Proto": "https", "X-Quota-View": "1"}


class Routes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = serve.ThreadingHTTPServer(("127.0.0.1", 0), serve.handler(HOST, LOGIN, preview))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join(timeout=3)
        cls.server.server_close()

    def request(self, path="/api/status", code=200, headers=AUTH, method="GET"):
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)) as client:
            client.request(method, path, headers=headers)
            res = client.getresponse()
            self.assertEqual(res.status, code)
            self.assertIn("no-store", res.getheader("Cache-Control"))
            self.assertIsNone(res.getheader("Access-Control-Allow-Origin"))
            data = res.read()
            if res.getheader("Content-Encoding"):
                data = gzip.decompress(data)
            return data

    def test_private_only(self):
        for key in AUTH:
            self.request(code=403, headers={k: v for k, v in AUTH.items() if k != key})
        for extra in [{"Host": "other.invalid"}, {"Origin": "https://outside.invalid"},
                      {"Tailscale-User-Login": "other@example.invalid"}, {"Sec-Fetch-Site": "cross-site"}]:
            self.request(code=403, headers={**AUTH, **extra})
        self.request(code=400, headers={**AUTH, "X-Quota-Widget": "unknown"})
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"):
            self.request(code=405, method=method)
        for path in ("/api/status?q=1", "/config.json", "/../serve.py", "/private", "/.git/config"):
            self.request(path, 404)
        self.request("/widget.js", 403, headers={"Host": HOST})

    def test_static(self):
        for path in serve.ROUTES:
            self.assertTrue(self.request(path))
        script = self.request("/widget.js")
        self.assertIn(("https://" + HOST).encode(), script)
        self.assertNotIn(b"__ORIGIN__", script)
        self.assertNotIn(LOGIN.encode(), script)
        self.assertEqual(script.count(b"new Request("), 1)
        self.assertNotIn("/widget.js", serve.assets("http://127.0.0.1:1234"))

    def test_installed_widget_without_trend_header(self):
        headers = {**AUTH, "X-Quota-Widget-Version": "2.4", "X-Quota-Launch": "widget"}
        for view in VIEWS:
            with self.subTest(view=view):
                payload = self.request(headers={**headers, "X-Quota-Widget": view})
                self.assertNotIn(b'"calendar"', payload)
                activity = json.loads(payload)["desktop"].get("activity") or {}
                if view.endswith("process"):
                    self.assertFalse(activity)
                elif view == "home":
                    self.assertEqual(len(activity["weekly"]), 20)
                    self.assertFalse({"tokens", "sampledModel", "reportedModel"} & activity.keys())
                else:
                    self.assertEqual(len(activity["tokens"]["trend"]), 20)

        for extra in ({"X-Quota-Widget-Version": "2.3.1"}, {"X-Quota-Trend": "off"}):
            home = self.request(headers={**headers, "X-Quota-Widget": "home", **extra})
            self.assertNotIn(b'"weekly"', home)

    def test_views(self):
        full = self.request(headers={**AUTH, "Accept-Encoding": "gzip"})
        self.assertTrue(json.loads(full)["demo"])
        for view, count in VIEWS.items():
            with self.subTest(view=view):
                body = self.request(headers={**AUTH, "X-Quota-Widget": view, "Accept-Encoding": "gzip"})
                data = json.loads(body)
                self.assertLess(len(body), len(full))
                self.assertLessEqual(len(data["jobs"]["items"]), count)
                self.assertNotIn(b'"key"', body)
                self.assertNotIn(b'"history"', body)
                if not count:
                    self.assertNotIn(b'"name"', body)
                desk = data["desktop"]
                self.assertNotIn(b'"calendar"', body)
                self.assertNotIn("weekly", desk.get("activity") or {})
                chart = json.loads(self.request(headers={**AUTH, "X-Quota-Widget": view, "X-Quota-Trend": "week"}))
                activity = chart["desktop"].get("activity") or {}
                self.assertNotIn("calendar", str(activity))
                if view == "home":
                    self.assertEqual(len(activity["weekly"]), 20)
                    self.assertEqual(max(activity["weekly"]), 100)
                    self.assertFalse({"tokens", "sampledModel", "reportedModel"} & activity.keys())
                elif view.endswith("process"):
                    self.assertFalse(activity)
                else:
                    self.assertEqual(len(activity["tokens"]["trend"]), 20)
                trend = ((desk.get("activity") or {}).get("tokens") or {}).get("trend")
                if view in ("wide-performance", "wide-home", "wide-usage"):
                    self.assertEqual(len(trend), 20)
                    self.assertEqual(max(trend), 100)
                else:
                    self.assertIsNone(trend)
                if view in ("performance", "wide-performance", "wide-home", "usage", "wide-usage"):
                    self.assertEqual(desk["activity"]["tokens"]["week"], 830000)
                    self.assertEqual(desk["activity"]["reportedModel"], "gpt-6.3-astra")
                else:
                    self.assertNotIn("sampledModel", str(data))
                    self.assertNotIn("reportedModel", str(data))
                    self.assertNotIn("tokens", str(data))
                if view in ("process", "performance", "wide-performance"):
                    self.assertNotIn("wallet", desk)
                    self.assertNotIn("banked", desk)
                else:
                    self.assertEqual(desk["banked"]["count"], 2)


def widget_fixture():
    snap = preview()
    private_off = Dashboard(serve.options([])).read()
    return dict(js=serve.assets("https://" + HOST)["/widget.js"][0].decode(), base="https://" + HOST,
                views={v: widget_view(snap, v, chart=not v.endswith("process")) for v in VIEWS},
                withoutPrivate={v: widget_view(private_off, v) for v in VIEWS})


class Sample(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is optional for Scriptable simulation")
    def test_widgets(self):
        run = subprocess.run([shutil.which("node"), str(ROOT / "scripts/test_mobile_widget.cjs")],
                             input=json.dumps(widget_fixture()), capture_output=True, text=True,
                             encoding="utf-8", timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result, {"checks": 95, "combinations": 20})

    def test_tailnet(self):
        status = {"Self": {"UserID": 1, "Online": True, "DNSName": HOST.split(":")[0] + "."},
                  "BackendState": "Running", "CertDomains": [HOST.split(":")[0]],
                  "User": {"1": {"LoginName": LOGIN}}}
        self.assertEqual(serve.identify(status), (HOST, LOGIN))
        for changes in ({"CertDomains": []}, {"BackendState": "Stopped"},
                        {"Self": {**status["Self"], "Tags": ["tag:test"]}}):
            with self.assertRaises(ValueError):
                serve.identify({**status, **changes})
        self.assertFalse(serve.occupied({"TCP": {"443": {}}}))
        for config in ({"Services": {"a": {"TCP": {"8443": {}}}}},
                       {"Foreground": {"b": {"Web": {HOST: {}}}}}, {"AllowFunnel": {HOST: True}}):
            self.assertTrue(serve.occupied(config))

    def test_missing_and_expiry(self):
        now = int(time.time())
        chat = {"updated_at": now, "banked": {"count": 0, "expiresAt": None}, "account": "hidden"}
        snap = {"providers": {"codex": chat, "ollama": {"models": ["hidden"]}}}
        self.assertEqual(dashboard(snap, {}, now)["banked"]["count"], 0)
        chat["banked"] = {"count": 2, "expiresAt": now + 60}
        packed = dashboard(snap, {}, now)
        self.assertEqual(packed["banked"]["count"], 2)
        self.assertNotIn("hidden", json.dumps(packed))
        self.assertEqual(dashboard(snap, {}, now + 61)["banked"], {"status": "stale"})
        self.assertEqual(dashboard(snap, {}, now + 901)["banked"], {"status": "stale"})
        chat.pop("banked")
        self.assertEqual(dashboard(snap, {}, now)["banked"], {"status": "missing"})
        snap["cloud_enabled"] = False
        self.assertEqual(dashboard(snap, {}, now)["banked"], {"status": "paused"})

    def test_private_by_default(self):
        opts = serve.options([])
        self.assertFalse(any((opts.tailscale, opts.tasks, opts.activity, opts.task_names, opts.balances)))
        monitor = Dashboard(opts)
        snapshot = monitor.read()
        self.assertFalse(snapshot["jobs"]["enabled"])
        self.assertEqual(snapshot["jobs"]["items"], [])
        self.assertIsNone(snapshot["desktop"]["wallet"])
        self.assertIsNone(snapshot["desktop"]["activity"])
        self.assertIsNone(monitor.cache._data)
        self.assertIs(monitor.read()["jobs"], snapshot["jobs"])

    def test_task_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = int(time.time())
            self.assertTrue(collect(root)["unavailable"])
            self.assertEqual(list(root.iterdir()), [])
            with closing(sqlite3.connect(root / "state_5.sqlite")) as db:
                db.execute("CREATE TABLE threads(id,name,title,archived,thread_source,originator,source,"
                           "agent_path,attached_thread_parent_id,updated_at_ms)")
                db.execute("INSERT INTO threads VALUES('private-id','示例任务','private-prompt',0,"
                           "'user','Codex Desktop','vscode',NULL,NULL,?)", (now * 1000,))
                db.commit()
            with closing(sqlite3.connect(root / "thread_history_1.sqlite")) as db:
                db.execute("CREATE TABLE thread_turns(thread_id,turn_id,status,started_at,completed_at,rollout_ordinal)")
                db.execute("INSERT INTO thread_turns VALUES('private-id','x','inProgress',?,NULL,1)", (now - 9,))
                db.execute("CREATE TABLE thread_items(thread_id,turn_id,item_type,created_at_ms,started_at_ms,"
                           "completed_at_ms,rollout_ordinal,item_json)")
                db.execute("INSERT INTO thread_items VALUES('private-id','x','fileChange',?,NULL,?,1,'private-raw')",
                           (now * 1000, now * 1000))
                db.commit()
            self.assertNotIn("示例任务", str(collect(root)))
            with closing(sqlite3.connect(root / "thread_history_1.sqlite")) as hist:
                hist.execute("UPDATE thread_turns SET completed_at=?", (now,))
                hist.commit()
                self.assertEqual(collect(root)["counts"], {"ended": 1})
                hist.execute("UPDATE thread_turns SET status='completed'")
                hist.commit()
                self.assertEqual(collect(root)["counts"], {"completed": 1})
                hist.execute("INSERT INTO thread_turns VALUES('private-id','y','inProgress',?,NULL,2)", (now,))
                hist.commit()
                fresh = collect(root)
                self.assertEqual(fresh["counts"], {"running": 1})
                self.assertEqual(fresh["items"][0]["steps"], 0)
                hist.execute("DELETE FROM thread_turns WHERE turn_id='y'")
                hist.execute("UPDATE thread_turns SET status='inProgress',completed_at=NULL")
                hist.commit()
            named = collect(root, names=True)
            self.assertEqual(named["items"][0]["name"], "示例任务")
            self.assertEqual(named["items"][0]["steps"], 1)
            with closing(sqlite3.connect(root / "state_5.sqlite")) as db:
                db.execute("UPDATE threads SET thread_source='agent_created_thread'")
                db.commit()
                self.assertEqual(collect(root, names=True)["items"][0]["name"], "示例任务")
                self.assertNotIn("示例任务", str(collect(root)))
                for field in ("attached_thread_parent_id", "agent_path"):
                    db.execute(f"UPDATE threads SET {field}='child'")
                    db.commit()
                    self.assertEqual(collect(root, names=True)["items"], [])
                    db.execute(f"UPDATE threads SET {field}=NULL")
                db.execute("UPDATE threads SET thread_source='automation'")
                db.commit()
                self.assertEqual(collect(root, names=True)["items"], [])
            self.assertNotIn("private-", str(named))
            self.assertNotIn("dummy", display_name("token=dummy", "hidden"))

    def test_hub_progress_and_name_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "work.sqlite"
            at = datetime.now(timezone.utc).isoformat()
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE tasks(id,state,thread_id,created_at,updated_at,heartbeat,title,goal)")
                db.execute("CREATE TABLE events(seq,task_id,kind,created_at,body)")
                db.execute("INSERT INTO tasks VALUES('private-id','running',NULL,?,?,?,'演示进度','private-goal')",
                           (at, at, at))
                db.execute("INSERT INTO events VALUES(1,'private-id','checkpoint',?,'private-event')", (at,))
                db.commit()
            safe = collect(hub_db=path)
            self.assertFalse(safe["unavailable"])
            self.assertEqual(safe["items"][0]["name"], "后台任务")
            self.assertEqual(safe["items"][0]["checks"], 1)
            shared = collect(hub_db=path, names=True)
            self.assertEqual(shared["items"][0]["name"], "演示进度")
            self.assertNotIn("private-", str(shared))
            self.assertNotIn("演示进度", str(safe))

    def test_sampler_reads_configured_cache(self):
        from unittest.mock import patch
        import os
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"HOME": folder, "USERPROFILE": folder}, clear=True):
            root = Path(folder)
            cache, config = root / "sample.json", root / "config.local.json"
            now = int(time.time())
            cache.write_text(json.dumps(dict(status="ok", updated_at=now, windows=[
                dict(window_minutes=300, remaining_percent=56, resets_at=now+600)],
                banked=dict(count=2, expiresAt=now+3600), email="hidden")), encoding="utf8")
            config.write_text(json.dumps(dict(codex_cache_path=str(cache), ollama_base_url="offline://fixture",
                                              plan_labels={"codex": "Pro（月）"})), encoding="utf8")
            board = Dashboard(serve.options(["--config", str(config)]))
            # No CLI discovery or network in this isolated cache test.
            with patch("core.collectors.find_agy_bin", return_value=None), \
                 patch("core.collectors.find_codex_bin", side_effect=AssertionError("unexpected CLI")):
                thread = threading.Thread(target=board.run, daemon=True)
                thread.start()
                try:
                    timeout = time.monotonic() + 3
                    while not board.latest[0] and time.monotonic() < timeout:
                        time.sleep(.02)
                    first = board.read()
                    board.read()
                finally:
                    board.stop.set()
                    thread.join(timeout=3)
            chat = first["desktop"]["providers"]["chatgpt"]
            self.assertEqual(chat["left"], 56)
            self.assertEqual(chat["plan"], "Pro（月）")
            self.assertEqual(chat["windows"]["five"]["reset"], now + 600)
            self.assertEqual(first["desktop"]["banked"]["count"], 2)
            self.assertNotIn("hidden", str(first))
            self.assertNotIn(str(root), str(first))

    def test_optional_wallet(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "numbers.json"
            p.write_text('{"api_usd":0,"deepseek_cny":7.5,"today_cny":true,"user":"hidden"}', encoding="utf8")
            self.assertEqual(balances(p), dict(api_usd=0, deepseek_cny=7.5, measured=None))
            p.write_text("[]", encoding="utf8")
            self.assertIsNone(balances(p))
            p.write_text("not-json", encoding="utf8")
            self.assertIsNone(balances(p))


if __name__ == "__main__":
    unittest.main()
