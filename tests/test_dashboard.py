"""Dashboard discovery, transcript decoding and the loopback control boundary."""
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from bench.exchange import GATE, IMAGE, LANES, SEARCH
from harness.dashboard.data import ROOT, discover, payload, read_batch
from harness.dashboard.server import Dashboard, Handler


class RecordingTests(unittest.TestCase):
    def test_a_lost_reply_and_a_known_refusal_get_different_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "transcript.jsonl"
            errors = ("gate_range", "unknown_nak_299", "timeout", "rig-closed", "exception")
            with p.open("w") as stream:
                for i, error in enumerate(errors):
                    row = dict(name="poke", dir="cmd", args={}, t_wall=i, seq=i, ok=False,
                               error=error, outcome="refused")
                    stream.write(json.dumps(row) + "\n")
            rows = read_batch(p, "gate")["rows"]
            self.assertEqual([row["outcome"] for row in rows], ["refused"] * 2 + ["unknown"] * 3)

    def test_discovery_and_byte_cursor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "run/demo/machine"
            folder.mkdir(parents=True)
            p = folder / "transcript.jsonl"
            row = dict(name="note", dir="note", args={"text": "first"}, t_wall=1, seq=0)
            first = json.dumps(row).encode() + b"\n"
            p.write_bytes(first + b"{")
            (root / "run/link").symlink_to(folder)
            (root / "transcript.jsonl").write_text("outside")
            self.assertEqual(discover(root), {"run/demo": p})
            b = read_batch(p, "gate")
            self.assertEqual(b["offset"], len(first))
            self.assertFalse(b["more"])
            self.assertEqual(len(b["rows"]), 1)
            row.update(seq=1, args={"pc": 2**64-1})
            with p.open("a") as stream:
                stream.write('oops}\n' + json.dumps(row) + '\n')
            b = read_batch(p, "gate", b["offset"])
            self.assertEqual(len(b["warnings"]), 1)
            self.assertEqual(b["rows"][0]["args"]["pc"], "0xffffffffffffffff")
            self.assertFalse(b["reset"])
            self.assertTrue(read_batch(p, "gate", 10**7)["reset"])

    def test_blob_contents_and_names_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "transcript.jsonl"
            folder = p.with_name(p.name + ".blobs")
            folder.mkdir()
            digest = hashlib.sha256(b"good").hexdigest()
            item = folder / (digest + ".bin")
            obj = {"len": 4, "blob": "sha256:" + digest}
            item.write_bytes(b"good")
            self.assertEqual(payload(p, obj), b"good")
            item.write_bytes(b"oops")
            self.assertFalse(payload(p, obj))
            self.assertFalse(payload(p, {"len": 4, "blob": "../../other"}))

    def test_machine_and_exchange_evidence(self):
        p = ROOT / "bench/results/m2-exit/positron/transcript.jsonl"
        b = read_batch(p, "gate")
        self.assertTrue(any("virtio,mmio" in device["compatible"] for device in b["hardware"]["devices"]))
        with p.open("rb") as stream:
            for _ in range(2):
                stream.readline()
            tail = read_batch(p, "gate", stream.tell())
        self.assertEqual(tail["hardware"], b["hardware"])
        self.assertTrue(any(r.get("virtio", {}).get("device") == 1 for r in b["rows"]))
        self.assertTrue(any(r.get("vector") == "plic:8" for r in b["rows"]))
        p = ROOT / "bench/results/exchange-v0/adapt/machine/transcript.jsonl"
        b = read_batch(p, "exchange")
        samples = [r["sample"] for r in b["rows"] if "sample" in r]
        self.assertEqual(samples[-1]["verified"], 106569)
        self.assertEqual(samples[-1]["error"], 0)
        self.assertTrue(any(r["name"] == "trap" and r["args"]["cause"] == 7 for r in b["rows"]))


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Dashboard(Path(tmp.name))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.app = self.app
        worker = threading.Thread(target=self.server.serve_forever, args=(.02,))
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.http = HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(self.http.close)

    def request(self, path, body=None, **headers):
        self.http.request("POST" if body else "GET", path, body, headers)
        response = self.http.getresponse()
        return response.status, response.read()

    def test_only_selected_files_are_readable(self):
        self.assertEqual(self.request("/")[0], 200)
        self.assertEqual(self.request("/../server.py")[0], 404)
        status, body = self.request("/api/sessions")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["sessions"], [])
        self.assertEqual(self.request("/api/trace?id=../../other")[0], 400)
        self.assertEqual(self.request("/api/sessions", Host="outside.test")[0], 403)

    def test_local_origin_token_and_fixed_verbs(self):
        headers = {"Origin": f"http://127.0.0.1:{self.server.server_port}",
                   "X-Positron": self.app.token}
        path, body = "/api/command", '{"id":"run/demo","action":"watch"}'
        self.assertEqual(self.request(path, body)[0], 403)
        self.assertEqual(self.request(path, body, **{**headers, "Origin": "http://outside.test"})[0], 403)
        self.assertEqual(self.request(path, body.replace("watch", "install file"), **headers)[0], 400)
        self.assertEqual(self.request("/api/stop", body, **headers)[0], 400)
        with patch.object(self.app, "command", return_value={"reply": "ok"}) as proxy:
            self.assertEqual(self.request(path, body, **headers)[0], 200)
            self.app.read_only = True
            self.assertEqual(self.request(path, body, **headers)[0], 403)
            proxy.assert_called_once_with("run/demo", "watch")


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(all(p.exists() for p in (GATE, IMAGE, SEARCH, LANES))
                     and shutil.which("qemu-system-riscv64"), "build exchange images and install QEMU")
class DashboardBootTests(unittest.TestCase):
    def test_live_demo_is_controllable_and_drains_on_close(self):
        app = Dashboard()
        try:
            key = app.post("/api/start", {"kind": "mixed"})["id"]
            self.addCleanup(shutil.rmtree, ROOT / key)
            b = app.trace(key, 0)
            self.assertTrue(b["session"]["control"])
            self.assertTrue(b["hardware"]["devices"])
            reply = app.post("/api/command", {"id": key, "action": "plan"})
            self.assertIn("After planning", reply["reply"])
            subprocess.run([str(ROOT / "positron"), "bench", "exchange", "--send", key, "say",
                            "Testing controller messages"], cwd=ROOT, check=True, capture_output=True, timeout=10)
            tail = app.trace(key, b["offset"])
            self.assertTrue(any(r["args"].get("message") for r in tail["rows"]))
            self.assertTrue(any(r["args"].get("source") == "operator" and
                                r["args"]["text"] == "Testing controller messages" for r in tail["rows"]))
            app.post("/api/stop", {"id": key})
            self.assertFalse(app.trace(key, 0)["session"]["control"])
            self.assertEqual(json.loads((ROOT / key / "final.json").read_text())["error"], 0)
        finally:
            app.stop()
