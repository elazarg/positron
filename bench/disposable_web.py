"""Probe a Linux Assemblium binary against disposable copies of POSITRON pages."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

ROOT = Path(__file__).resolve().parent.parent
ENGINE = Path("/engine")
SITE = Path("/site")


def fixtures(folder):
    from harness.worlds import tab

    for name, data in tab.assets().items():
        (folder / name).write_bytes(data)
    page = (ROOT / "gate/x86/operator.html").read_text()
    (folder / "operator.html").write_text(page)
    (folder / "filled.html").write_text(
        page.replace('id="session"', 'id="session" value="12345678"')
    )
    (folder / "features.html").write_text("""
<p id="out">pending</p>
<script>
document.getElementById("out").textContent =
  typeof navigator.locks+" "+typeof WebAssembly+" "+typeof fetch;
</script>""")
    (folder / "loader.html").write_text("""
<p id="out">pending</p>
<script src="pyodide.js"></script><script src="runtime.js"></script>
<script>
loadWorkspace().then(function(runtime) {
  document.getElementById("out").textContent="Python: "+runtime.runPython("2+3");
}).catch(function(e) {document.getElementById("out").textContent=String(e);});
</script>""")
    for name, conversion in {
        "radix": "var n=parseInt(s,16);",
        "manual": """var n=0;
for(var i=0;i<8;i++){n=n*16+"0123456789ABCDEF".indexOf(s[i]);}""",
    }.items():
        (folder / (name + ".html")).write_text(
            """
<input id="session" value="12345678"><input id="seq" value="1">
<input id="value" value="8"><p id="out">pending</p>
<script>
var s=document.getElementById("session").value;
"""
            + conversion
            + """
var word=2000+Number(document.getElementById("value").value);
var check=(n+Number(document.getElementById("seq").value)*7919+word*3571)%10000;
document.getElementById("out").textContent=word+" "+check;
</script>"""
        )


def probe():
    requests = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    result = {
        "bytes": ENGINE.stat().st_size,
        "sha256": hashlib.sha256(ENGINE.read_bytes()).hexdigest(),
        "version": subprocess.check_output([ENGINE, "--version"], text=True).strip(),
    }
    for name in (
        "operator",
        "filled",
        "features",
        "radix",
        "manual",
        "workspace",
        "loader",
    ):
        args = [str(ENGINE), "--headless"]
        if name == "operator":
            args += ["--screenshot", "/tmp/operator.png"]
        else:
            args += ["--text"]
        if name in ("workspace", "loader", "features"):
            args += [
                "--wait-network-idle",
                "1000",
                origin + ("/" if name == "workspace" else "/" + name + ".html"),
            ]
        else:
            args += ["file:///site/" + name + ".html"]
        profile = "/tmp/" + name
        args[1:1] = ["--data-dir", profile]
        requests.clear()
        start = time.monotonic()
        run = subprocess.run(
            ["/usr/bin/time", "-o", "/tmp/rss", "-f", "%M", *args],
            capture_output=True,
            timeout=20,
            check=True,
        )
        record = {
            "elapsed_ms": round((time.monotonic() - start) * 1000, 2),
            "peak_rss_kib": int(Path("/tmp/rss").read_text()),
            "requests": requests.copy(),
        }
        if name == "operator":
            png = Path("/tmp/operator.png").read_bytes()
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Missing PNG")
            record["png_bytes"] = len(png)
        else:
            record["text"] = " ".join(run.stdout.decode().split())[:500]
        # A warm disk cache hides the socket calls on the second pass.
        args[2] = profile + "-trace"
        requests.clear()
        subprocess.run(
            ["strace", "-qq", "-f", "-o", "/tmp/calls", *args],
            capture_output=True,
            timeout=20,
            check=True,
        )
        record["trace_requests"] = requests.copy()
        calls = Path("/tmp/calls").read_text()
        record["syscalls"] = sorted(
            set(re.findall(r"^\d+\s+(\w+)\(", calls, re.MULTILINE))
        )
        if not record["syscalls"]:
            raise ValueError("No system calls captured")
        if name in ("filled", "radix", "manual"):
            expected = f"2008 {(0x12345678 + 7919 + 2008 * 3571) % 10000:04d}"
            record["expected"] = expected
            record["matches"] = expected in record["text"]
        result[name] = record
    print(json.dumps(result, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        fixtures(Path(folder))
        subprocess.run(
            [
                "bwrap",
                "--unshare-all",
                "--die-with-parent",
                "--clearenv",
                "--setenv",
                "PATH",
                "/usr/bin",
                "--setenv",
                "LANG",
                "C.UTF-8",
                "--ro-bind",
                "/usr",
                "/usr",
                "--symlink",
                "usr/lib",
                "/lib",
                "--symlink",
                "usr/lib64",
                "/lib64",
                "--dev",
                "/dev",
                "--tmpfs",
                "/tmp",
                "--ro-bind",
                args.binary.resolve(),
                ENGINE,
                "--ro-bind",
                folder,
                SITE,
                "--ro-bind",
                Path(__file__).resolve(),
                "/probe.py",
                "--chdir",
                SITE,
                "python3",
                "/probe.py",
                "--inside",
            ],
            timeout=90,
            check=True,
        )


if __name__ == "__main__":
    if sys.argv[1:] == ["--inside"]:
        probe()
    else:
        main()
