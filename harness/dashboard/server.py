"""Loopback HTTP server. Only the six built-in Exchange controls cross into the console."""
from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from harness.monitor import web_assets

from .data import ROOT, active_socket, description, discover, profile, read_batch

STATIC = Path(__file__).with_name("static")
ASSETS = {"index.html": "text/html", "app.js": "text/javascript", "style.css": "text/css"}
MONITOR = web_assets()
ACTIONS = ("plan", "watch", "auto", "replace", "tune", "reclaim")


class Dashboard:
    def __init__(self, root=ROOT, read_only=False):
        self.root, self.read_only = root, read_only
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.paths = {}
        self.child = None
        self.owned = None

    def sessions(self):
        paths = discover(self.root)
        self.paths = paths
        items = []
        for key, path in paths.items():
            try:
                items.append(description(key, path))
            except OSError:
                continue
        if self.child and self.child.poll() is not None:
            self.owned = None
        return dict(sessions=sorted(items, key=lambda item: item["mtime"], reverse=True),
                    token=self.token, owned=self.owned, readonly=self.read_only)

    def trace(self, key, offset):
        path = self.paths[key]
        if path.is_symlink() or path.resolve() != path.absolute():
            raise ValueError("The recording path changed")
        return dict(**read_batch(path, profile(key, path), offset), session=description(key, path))

    def launch(self, kind):
        from bench.exchange import GATE, IMAGE, SEARCH, LANES
        if kind not in ("mixed", "tangled"):
            raise ValueError("Unknown workload")
        if self.child and self.child.poll() is None:
            raise ValueError("Stop the running dashboard demo first")
        if not all(p.exists() for p in (GATE, IMAGE, SEARCH, LANES)):
            raise ValueError("Build the demo first with ./positron build gate exchange exchange-planner exchange-lanes")
        key = "run/demo-" + secrets.token_hex(4)
        run = self.root / key
        if run.exists() or run.is_symlink():
            raise ValueError("That demo directory already exists. Start a new demo.")
        args = [sys.executable, "-m", "bench.exchange", "--live", "--workdir", key]
        if kind == "tangled":
            args.append("--tangled")
        self.child = subprocess.Popen(args, cwd=self.root, stdin=subprocess.PIPE,
                                      stdout=subprocess.DEVNULL, start_new_session=True)
        self.owned = key
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.child.poll() is not None:
                break
            if (run / "history.json").exists():
                self.sessions()
                return dict(id=key)
            time.sleep(.05)
        self.stop()
        raise ValueError("The demo did not start. Check QEMU and the server log.")

    def stop(self):
        child = self.child
        if child:
            if child.poll() is None:
                child.stdin.close()  # EOF lets the controller drain, verify and close QEMU.
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    import signal
                    os.killpg(child.pid, signal.SIGTERM)
                    child.wait(timeout=5)
            else:
                child.stdin.close()
        self.child, self.owned = None, None
        return dict(stopped=True)

    def command(self, key, action):
        if action not in ACTIONS:
            raise ValueError("Unknown controller action")
        path = self.paths[key]
        if path.resolve() != path.absolute():
            raise ValueError("The recording path changed")
        sock = active_socket(key, path)
        if not sock:
            raise ValueError("This session no longer accepts commands")
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
            client.settimeout(25)
            client.connect(str(sock))
            client.sendall(action.encode())
            result = client.recv(65536).decode()
        if not result:
            raise ValueError("The controller disconnected")
        return dict(reply=result)

    def post(self, path, request):
        if self.read_only:
            raise ValueError("This dashboard is read-only")
        if not self.lock.acquire(blocking=False):
            raise ValueError("Another command is still running")
        try:
            if path == "/api/start":
                return self.launch(request.get("kind"))
            key = request.get("id")
            if path == "/api/stop" and key and key == self.owned:
                return self.stop()
            if path == "/api/command":
                return self.command(key, request.get("action"))
            raise ValueError("Cannot perform that action for this session")
        finally:
            self.lock.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (ConnectionResetError, BrokenPipeError):
            pass

    def handle_api(self, post):
        app = self.server.app
        port = self.server.server_port
        host = self.headers.get("Host")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.reply({"error": "Local access only"}, HTTPStatus.FORBIDDEN)
        url = urlsplit(self.path)
        try:
            if post:
                if (self.headers.get("Origin") != "http://" + host or
                        self.headers.get("X-Positron") != app.token or app.read_only):
                    return self.reply({"error": "Command refused"}, HTTPStatus.FORBIDDEN)
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 2048:
                    raise ValueError("Invalid command size")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("Expected a command")
                return self.reply(app.post(url.path, data))
            if url.path == "/api/sessions":
                return self.reply(app.sessions())
            if url.path == "/api/trace":
                query = parse_qs(url.query)
                return self.reply(app.trace(query["id"][0], int(query.get("offset", ["0"])[0])))
            asset = "index.html" if url.path == "/" else url.path[1:]
            if asset in MONITOR:
                mime, data = MONITOR[asset]
                return self.reply(data, mime=mime)
            if asset in ASSETS:
                return self.reply((STATIC / asset).read_bytes(), mime=ASSETS[asset])
            return self.reply({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (ValueError, KeyError, OSError, TypeError) as error:
            return self.reply({"error": str(error)}, HTTPStatus.BAD_REQUEST)

    def do_GET(self):
        self.handle_api(False)

    def do_POST(self):
        self.handle_api(True)


def serve(args):
    app = Dashboard(read_only=args.read_only)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as http:
        http.app = app
        url = f"http://127.0.0.1:{http.server_port}/"
        print(f"POSITRON dashboard at {url}", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with app.lock:
                app.stop()
    return 0
