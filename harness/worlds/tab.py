"""Serve a browser workspace on loopback. Only static files cross this boundary."""

import argparse
import base64
import hashlib
import io
import sys
import tarfile
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

from harness.monitor import web_assets

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "worlds/tab"
ARCHIVE = "pyodide-0.27.7.tgz"
URL = f"https://registry.npmjs.org/pyodide/-/{ARCHIVE}"
SHA512 = "RUSVJlhQdfWfgO9hVHCiXoG+nVZQRS5D9FzgpLJ/VcgGBLSAKoPL8kTiOikxbHQm1kRISeWUBdulEgO26qpSRA=="
RUNTIME = (
    "pyodide.js",
    "pyodide.asm.js",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
    "pyodide-lock.json",
)
TYPES = {
    ".svg": "image/svg+xml",
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".py": "text/plain; charset=utf-8",
    ".wasm": "application/wasm",
    ".zip": "application/zip",
    ".json": "application/json",
}


def runtime(cache):
    path = cache / ARCHIVE
    download = not path.exists()
    if download:
        print(f"Fetching {ARCHIVE} for the first launch…", file=sys.stderr)
        with urlopen(URL, timeout=60) as source:
            data = source.read()
    else:
        data = path.read_bytes()
    if hashlib.sha512(data).digest() != base64.b64decode(SHA512):
        raise ValueError(f"Wrong Pyodide digest. Remove {path} and retry.")
    if download:
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            temp = Path(folder) / ARCHIVE
            temp.write_bytes(data)
            temp.replace(path)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
        return {name: package.extractfile("package/" + name).read() for name in RUNTIME}


def assets():
    files = runtime(ROOT / "build/cache")
    for name in ("index.html", "app.css", "app.js", "storage.py", "runtime.js"):
        files[name] = (SITE / name).read_bytes()
    for name in ("workspace.py", "ganglion.py", "keep.py", "counts.py"):
        files[name] = (ROOT / "harness" / name).read_bytes()
    files["report.py"] = (ROOT / "harness/monitor/workspace.py").read_bytes()
    files.update({name: data for name, (_, data) in web_assets().items()})
    return files


def server(files, port):
    class Static(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            name = "index.html" if self.path == "/" else self.path[1:]
            if name not in files:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", TYPES[Path(name).suffix])
            self.send_header("Content-Length", str(len(files[name])))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(files[name])

    return ThreadingHTTPServer(("127.0.0.1", port), Static)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, default=8788, help="Keep the same port to reopen notes"
    )
    parser.add_argument("--open", action="store_true", help="Open the default browser")
    args = parser.parse_args(argv)
    try:
        with server(assets(), args.port) as http:
            url = f"http://127.0.0.1:{http.server_port}/"
            print(f"POSITRON workspace at {url}", flush=True)
            if args.open:
                webbrowser.open(url)
            http.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, OverflowError) as exc:
        print(f"Couldn't serve the workspace. {exc}", file=sys.stderr)
        return 1
    return 0
