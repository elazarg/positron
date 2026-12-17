"""The stock displays share a vocabulary without changing the operator."""

import unittest
from dataclasses import asdict
from unittest.mock import Mock, patch

from harness.dashboard import server
from harness.monitor import COLORS
from harness.monitor.workspace import report
from harness.workspace import Offer, Snapshot, Workspace
from harness.worlds import tab


def luminance(color):
    def linear(channel):
        value = channel / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = map(linear, bytes.fromhex(COLORS[color][1:]))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class Monitor(unittest.TestCase):
    def test_same_browser_mark_and_styles(self):
        with patch.object(tab, "runtime", return_value={}):
            assets = tab.assets()
        for name in ("monitor.css", "positron.svg"):
            self.assertEqual(assets[name], server.MONITOR[name][1])
        for page in (assets["index.html"], (server.STATIC / "index.html").read_bytes()):
            self.assertIn(b"monitor.css", page)
            self.assertIn(b"px-brand", page)

    def test_status_text_contrast_on_both_dark_surfaces(self):
        for background in ("navy", "panel"):
            for role in ("info", "confirmed", "attention", "fault", "text", "sub"):
                ratio = (luminance(role) + 0.05) / (luminance(background) + 0.05)
                self.assertGreaterEqual(ratio, 4.5, (role, background))

    def test_waiting_view_cannot_read_the_worker_store(self):
        reading = report(1, workspace=None, names={}, activity="Saving…")
        self.assertEqual(reading.tone, "info")
        self.assertEqual(reading.evidence, "1 byte in the editor")

    def test_preview_is_local_and_uncertainty_overrides_old_success(self):
        w = Workspace()
        self.addCleanup(w.close)
        store = Mock()
        store.probe.return_value = Offer(3, 1024, 4, "Local")
        names = {"disk": "Disk"}
        w.attach("disk", store)
        verified = report(3, workspace=w, names=names, verified="Folder · r2")
        self.assertEqual(verified.now, "Verified · Folder · r2")
        self.assertEqual(verified.next, "Disk")
        w.pending = Snapshot("disk", 4, b"private text")
        waiting = report(3, workspace=w, names=names, verified="Folder · r2")
        self.assertEqual(waiting.now, "Save unverified")
        self.assertEqual(waiting.next, "Check save")
        self.assertIn("Disk · revision 4", waiting.evidence)
        self.assertNotIn("private text", str(asdict(waiting)))
        store.probe.assert_called_once_with()
        store.put.assert_not_called()
