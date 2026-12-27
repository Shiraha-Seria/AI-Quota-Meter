"""Optional mobile dashboard. Binds IPv4 loopback only and makes no permanent Serve changes."""
from __future__ import annotations

import argparse
import gzip
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from dashboard import Dashboard, VIEWS, widget_view
from demo import preview

PORT = 8443
ROUTES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/app.css": ("app.css", "text/css"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
}
HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def identify(status):
    me = status.get("Self") or {}
    dns = (me.get("DNSName") or "").lower().rstrip(".")
    user = status.get("User", {}).get(str(me.get("UserID"))) or {}
    login = user.get("LoginName")
    if (status.get("BackendState") != "Running" or not me.get("Online") or me.get("Tags")
            or dns not in (status.get("CertDomains") or [])
            or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net", dns)
            or not isinstance(login, str) or not login.isascii() or not login.strip()):
        raise ValueError("Connect an untagged personal node and enable HTTPS on the tailnet.")
    return dns + ":" + str(PORT), login


def occupied(config):
    suffix = ":" + str(PORT)
    return (str(PORT) in (config.get("TCP") or {})
            or any(k.endswith(suffix) for section in ("Web", "AllowFunnel")
                   for k in (config.get(section) or {}))
            or any(occupied(v) for section in ("Services", "Foreground")
                   for v in (config.get(section) or {}).values()))


def command(cli, *args):
    p = subprocess.run([cli, *args], check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    return json.loads(p.stdout or b"{}")


def assets(origin):
    folder = HERE / "static"
    pages = {route: ((folder / name).read_bytes(), mime) for route, (name, mime) in ROUTES.items()}
    if origin.startswith("https://"):
        js = (folder / "widget.js").read_text("utf-8")
        js = js.replace('"__ORIGIN__"', json.dumps(origin))
        pages["/widget.js"] = (js.encode("utf-8"), "text/javascript")
    return pages


def handler(host, login, read):
    origin = ("https://" if login else "http://") + host
    pages = assets(origin)

    class Mobile(BaseHTTPRequestHandler):
        server_version = "Quota"
        sys_version = ""
        timeout = 8

        def log_message(self, *args):
            # Never persist client addresses, URLs, headers, task names or billing data.
            pass

        def reply(self, code, data=b"", mime="text/plain"):
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            for name, value in HEADERS.items():
                self.send_header(name, value)
            if len(data) > 480 and "gzip" in [x.strip() for x in self.headers.get("Accept-Encoding", "").split(",")]:
                data = gzip.compress(data, compresslevel=3)
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def allowed(self):
            h = self.headers
            if self.client_address[0] != "127.0.0.1" or h.get_all("Host") != [host]:
                return False
            if h.get_all("Origin", [origin]) != [origin]:
                return False
            if login is not None:
                users = h.get_all("Tailscale-User-Login", [])
                if len(users) != 1 or not users[0].isascii() or not hmac.compare_digest(users[0], login):
                    return False
                if h.get_all("X-Forwarded-Proto") != ["https"]:
                    return False
            return True

        def do_GET(self):
            if not self.allowed():
                return self.reply(403)
            if self.path in pages:
                return self.reply(200, *pages[self.path])
            if self.path != "/api/status":
                return self.reply(404)
            if (self.headers.get_all("X-Quota-View") != ["1"]
                    or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
                return self.reply(403)
            views = self.headers.get_all("X-Quota-Widget", [])
            if views and (len(views) != 1 or views[0] not in VIEWS):
                return self.reply(400)
            try:
                snap = read()
                if views:
                    # Installed 2.4 scripts may send only the headers from the first assignment.
                    trend = self.headers.get("X-Quota-Trend")
                    chart = trend == "week" or (trend is None and self.headers.get("X-Quota-Widget-Version") == "2.4")
                    snap = widget_view(snap, views[0], chart=chart)
                data = json.dumps(snap, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            except (OSError, ValueError, TypeError, KeyError, OverflowError):
                return self.reply(503)
            return self.reply(200, data, "application/json")

        def reject(self):
            self.reply(405)

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = reject

    return Mobile


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Synthetic sample. No account, config or task reads.")
    parser.add_argument("--tailscale", action="store_true", help="Opt in to same-user tailnet HTTPS on port 8443.")
    parser.add_argument("--config", type=Path, help="Local AI Quota Meter JSON config.")
    parser.add_argument("--tasks", action="store_true", help="Share Codex Desktop progress counts and states.")
    parser.add_argument("--hub-db", type=Path, help="Also read a compatible local Task Hub SQLite file.")
    parser.add_argument("--codex-home", type=Path, default=Path.home() / ".codex")
    parser.add_argument("--task-names", action="store_true", help="Opt in to showing real task labels.")
    parser.add_argument("--activity", action="store_true", help="Share aggregate Codex performance figures.")
    parser.add_argument("--balances", type=Path, help="Optional local numbers-only JSON export.")
    args = parser.parse_args(argv)
    if args.demo and any((args.tasks, args.hub_db, args.activity, args.balances, args.config, args.task_names)):
        parser.error("Do not combine the demo with real data options.")
    if args.task_names and not (args.tasks or args.hub_db):
        parser.error("--task-names requires --tasks or --hub-db.")
    for src in (args.hub_db, args.config, args.balances):
        if src and not src.is_file():
            parser.error("A requested file does not exist.")
    return args


def main(argv=None):
    args = options(argv)
    login = process = None
    if args.tailscale:
        cli = shutil.which("tailscale")
        if not cli:
            raise ValueError("Install and connect Tailscale first.")
        host, login = identify(command(cli, "status", "--json"))
        if occupied(command(cli, "serve", "status", "--json")):
            raise ValueError("Private port 8443 is already reserved. Existing services left untouched.")
    source = None if args.demo else Dashboard(args)
    with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as httpd:
        local = "127.0.0.1:" + str(httpd.server_port)
        if not login:
            host = local
        httpd.RequestHandlerClass = handler(host, login, source.read if source else preview)
        httpd.timeout = 0.5
        try:
            if login:
                # Foreground Serve exits with this helper. Never use --bg, reset or Funnel.
                process = subprocess.Popen([cli, "serve", "--https=" + str(PORT), "http://" + local],
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL)
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
                else:
                    raise ValueError("Private Serve did not start. Check HTTPS and Serve permissions.")
            if source:
                threading.Thread(target=source.run, daemon=True).start()
            print(("https://" if login else "http://") + host + "/", flush=True)
            while not process or process.poll() is None:
                httpd.handle_request()
            raise ValueError("Private Serve stopped.")
        finally:
            if source:
                source.stop.set()
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc) if type(exc) is ValueError else "Unable to start the private dashboard.")
