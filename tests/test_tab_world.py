"""Exercise browser storage policy and the static host without Chrome or a download."""

import json
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from harness.worlds import tab
from worlds.tab.storage import PREFIX, BrowserWorkspace


class Area:
    def __init__(self):
        self.rows = {}
        self.limit = None
        self.lost = False

    @property
    def length(self):
        return len(self.rows)

    def key(self, index):
        return list(self.rows)[index]

    def getItem(self, key):
        return self.rows.get(key)

    def setItem(self, key, value):
        if self.limit is not None and len(value) > self.limit:
            raise OSError("out of space")
        self.rows[key] = value
        if self.lost and key.endswith("00000001"):
            raise OSError("lost reply")

    def removeItem(self, key):
        del self.rows[key]


BROWSER, SESSION = "Browser storage", "Tab storage"


class Tab(unittest.TestCase):
    def setUp(self):
        self.local = Area()
        self.session = Area()
        self.app = BrowserWorkspace(
            SimpleNamespace(localStorage=self.local, sessionStorage=self.session)
        )

    def dispatch(self, action, name="", text=""):
        result = json.loads(self.app.dispatch(action, name, text))
        return result | json.loads(self.app.preview(len(text.encode())))

    def test_local_and_session_keep_independent_histories(self):
        self.local.rows["other"] = ""
        text = "notes\n\nשָׁלוֹם 🌱\n"
        self.assertIsNone(json.loads(self.app.preview(0))["plan"]["target"])
        self.dispatch("attach", BROWSER)
        self.dispatch("save", BROWSER, text)
        self.assertEqual(
            self.dispatch("save", BROWSER, text)["snapshot"]["revision"], 1
        )
        self.assertEqual(self.dispatch("attach", SESSION)["plan"]["target"], SESSION)
        self.dispatch("save", SESSION, "second")
        self.assertEqual(self.dispatch("detach", SESSION)["plan"]["target"], BROWSER)
        self.assertEqual(self.dispatch("open", BROWSER)["snapshot"]["text"], text)
        self.assertEqual(self.local.rows, {"other": "", PREFIX + "00000001": text})
        self.assertEqual(self.session.rows, {PREFIX + "00000001": "second"})

    def test_read_only_storage_keeps_reads_and_requires_destination_review(self):
        self.dispatch("attach", SESSION)
        self.dispatch("attach", BROWSER)
        self.dispatch("save", BROWSER, "first")
        self.local.limit = 0
        reply = self.dispatch("save", BROWSER, "next")
        self.assertIn("Destination changed", reply["error"])
        self.assertEqual(reply["plan"]["target"], SESSION)
        self.assertEqual(self.session.rows, {})
        self.assertEqual(self.dispatch("open", BROWSER)["snapshot"]["text"], "first")

    def test_quota_rejected_after_a_small_probe(self):
        self.local.limit = 4
        self.dispatch("attach", BROWSER)
        self.assertTrue(self.dispatch("save", BROWSER, "longer")["pending"])
        self.assertTrue(self.dispatch("detach", BROWSER)["error"])
        self.assertFalse(self.dispatch("check")["pending"])
        self.assertEqual(self.local.rows, {})

    def test_lost_confirmation_verified_by_rereading_exact_slot(self):
        self.local.lost = True
        self.dispatch("attach", BROWSER)
        self.assertTrue(self.dispatch("save", BROWSER, "first")["pending"])
        self.local.rows[PREFIX + "00000002"] = "second"
        self.assertEqual(self.dispatch("check")["snapshot"]["text"], "first")

    def test_queued_copy_stays_with_chosen_area_and_frozen_text(self):
        self.dispatch("attach", BROWSER)
        self.dispatch("attach", SESSION)
        self.local.limit = 0
        reply = self.dispatch("keep", BROWSER, "first")
        self.assertEqual(reply["queued"], BROWSER)
        self.assertFalse(reply["pending"])
        self.assertTrue(self.dispatch("detach", BROWSER)["error"])
        self.assertFalse(self.dispatch("detach", SESSION)["error"])
        self.assertFalse(self.dispatch("attach", SESSION)["error"])
        for action in ("keep", "save", "open"):
            self.assertTrue(self.dispatch(action, SESSION, "newer")["error"])
        self.local.limit = None
        result = self.dispatch("resume", text="newer")
        self.assertEqual(result["snapshot"]["text"], "first")
        self.assertIsNone(result["queued"])
        self.assertEqual(self.session.rows, {})
        self.assertTrue(self.dispatch("resume")["error"])

    def test_cancel_before_and_after_dispatch(self):
        self.dispatch("attach", SESSION)
        self.session.limit = 0
        self.dispatch("keep", SESSION, "first")
        self.assertIsNone(self.dispatch("cancel")["queued"])
        self.assertEqual(self.session.rows, {})
        self.session.limit = None
        self.session.lost = True
        self.assertTrue(self.dispatch("keep", SESSION, "second")["pending"])
        stopped = self.dispatch("cancel")
        self.assertIsNone(stopped["queued"])
        self.assertTrue(stopped["pending"])
        self.assertEqual(self.dispatch("check")["snapshot"]["text"], "second")
        self.assertEqual(self.session.rows, {PREFIX + "00000001": "second"})

    def test_quota_refusal_after_probe_ends_without_writing_another_copy(self):
        self.dispatch("attach", SESSION)
        self.session.limit = 4
        queued = self.dispatch("keep", SESSION, "too large")
        self.assertTrue(queued["pending"])
        done = self.dispatch("resume")
        self.assertIn("No revision", done["message"])
        self.assertIsNone(done["queued"])
        self.assertFalse(done["pending"])
        self.assertEqual(self.session.rows, {})

    def test_report_stays_in_the_chosen_area_until_it_has_room(self):
        self.dispatch("attach", BROWSER)
        self.dispatch("attach", SESSION)
        self.local.limit = 0
        reply = self.dispatch("keep-counts", BROWSER, "水")
        self.assertTrue(reply["counting"])
        self.assertEqual(reply["queued"], BROWSER)
        self.assertIn("space", reply["reason"])
        self.assertTrue(self.dispatch("keep", SESSION, "later")["error"])
        self.local.limit = None
        result = self.dispatch("resume", text="later")
        self.assertEqual(result["snapshot"]["text"], "1 character\n1 line\n")
        self.assertTrue(result["snapshot"]["counts"])
        self.assertFalse(result["counting"])
        self.assertEqual(self.session.rows, {})

    def test_cancel_and_check_after_lost_report_reply(self):
        self.dispatch("attach", SESSION)
        self.session.limit = 0
        self.dispatch("keep-counts", SESSION, "abc")
        self.assertFalse(self.dispatch("cancel")["counting"])
        self.assertEqual(self.session.rows, {})
        self.session.limit = None
        self.session.lost = True
        self.assertTrue(self.dispatch("keep-counts", SESSION, "next")["pending"])
        stopped = self.dispatch("cancel")
        self.assertTrue(stopped["counting"])
        self.assertEqual(stopped["report"]["next"], "Check report")
        result = self.dispatch("check")
        self.assertTrue(result["snapshot"]["counts"])
        self.assertEqual(
            self.session.rows, {PREFIX + "00000001": "4 characters\n1 line\n"}
        )

    def test_earlier_revision_and_report_are_editable_text(self):
        self.dispatch("attach", BROWSER)
        self.dispatch("save", BROWSER, "old")
        self.dispatch("keep-counts", BROWSER, "new")
        latest = self.dispatch("open", BROWSER)["snapshot"]
        self.assertFalse(latest["counts"])
        self.assertEqual(latest["text"], "3 characters\n1 line\n")
        old = json.loads(self.app.dispatch("open", BROWSER, "", 1))
        self.assertEqual(old["snapshot"]["text"], "old")
        for number in [0, 3]:
            invalid = json.loads(self.app.dispatch("open", BROWSER, "", number))
            self.assertTrue(invalid["error"])

    def test_host_serves_only_named_files(self):
        with tab.server({"index.html": b"site", "file.wasm": b"wasm"}, 0) as http:
            thread = Thread(target=http.serve_forever, args=(0.01,))
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", http.server_port, timeout=3)
                self.addCleanup(conn.close)
                for method, path, code in (
                    ("GET", "/", 200),
                    ("GET", "/file.wasm", 200),
                    ("GET", "/../README.md", 404),
                    ("POST", "/", 501),
                ):
                    conn.request(method, path)
                    response = conn.getresponse()
                    self.assertEqual(response.status, code)
                    if path == "/file.wasm":
                        self.assertEqual(
                            response.getheader("Content-Type"), "application/wasm"
                        )
                    response.read()
            finally:
                http.shutdown()
                thread.join()

    def test_bad_runtime_never_used_or_cached(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(tab, "urlopen") as fetch,
        ):
            path = Path(root) / tab.ARCHIVE
            fetch.return_value.__enter__.return_value.read.return_value = b"wrong"
            with self.assertRaisesRegex(ValueError, "digest"):
                tab.runtime(path.parent)
            self.assertFalse(path.exists())
            path.write_bytes(b"bad cache")
            with self.assertRaisesRegex(ValueError, "digest"):
                tab.runtime(path.parent)
            fetch.assert_called_once()
