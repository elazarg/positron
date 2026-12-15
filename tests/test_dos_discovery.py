"""The learner must work with relocated state and permuted input semantics."""
import json
import struct
import time
import unittest
from unittest.mock import Mock, patch

from bench.operator.discover import tracking_rule
from harness.worlds.dos.assist import Trial, packet
from harness.worlds.dos.discovery import Measurement, Probe, PROBES, controls
from harness.worlds.dos.evolution import read_port, submit
from harness.worlds.dos.tracking import digest
from harness.worlds.unix.workshop import Reply
from tests.test_dos import scratch


class Measurements(unittest.TestCase):
    def test_constant_and_aliased_values_are_inconclusive(self):
        value = Measurement()
        value.observe(b'\x11\x00\x11\x00', 17)
        self.assertIsNone(value.offset)
        value.observe(b'\x21\x00\x21\x00', 33)
        self.assertIsNone(value.offset)
        value.observe(b'\x21\x00\x23\x00', 35)
        self.assertEqual(value.offset, 2)

    def test_noisy_or_asymmetric_probes_are_rejected(self):
        for effects in ((0, 0, 0, 0), (-1, 0, 2, 0), (1, -1, 2, -2)):
            with self.assertRaises(ValueError):
                controls([dict(before=10, after=10+effects[k-1], key=k) for k in PROBES])
        with self.assertRaises(ValueError):
            controls([dict(before=0, after=i, key=k) for i, k in enumerate(PROBES)])


class Replay(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(scratch())
        self.live = self.root/".live"
        self.live.mkdir()
        self.trial = Trial(self.live, Mock(), self.root, workshop=Mock())
        self.identity = dict(request=4, launch=9, revision="e"*64)
        self.trial.track.active = dict(**self.identity, size=790)
        self.probe = Probe(self.trial)
        self.frame = bytearray(790)
        self.frame[36:38] = self.frame[81:83] = b"\xcd\x16"
        self.frame[120:126] = b"SECRET"
        self.x, self.target, self.seq, self.ack = 70, 102, 0, 0
        self.now = self.enterContext(patch("harness.worlds.dos.discovery.time.time"))
        self.now.return_value = 120.0

    def piece(self, offset, site=337):
        part = self.frame[offset:offset+496]
        header = struct.pack("<4s5H", b"PX1O", self.seq, site, self.ack, offset, len(part))
        return (header+b"\0\0"+part).ljust(512, b"\0")

    def poll(self, site=337, screen=None, dupe=False):
        self.seq += 1
        self.now.return_value += .06
        struct.pack_into("<H", self.frame, 495, self.x)  # unaligned, straddles two packets
        struct.pack_into("<H", self.frame, 639, self.target)
        if dupe:
            struct.pack_into("<H", self.frame, 280, self.x)
        result = dict(status="observing", player=self.x, target=self.target, center=0)
        report = dict(**self.identity, result=screen or result, observed=time.time(), samples=self.seq)
        (self.root/"watch.json").write_text(json.dumps(report))
        if self.probe.phase == "bound":
            self.assertFalse(self.probe.frame)
            data = struct.pack("<4s5H", b"PX1G", self.seq, site, self.ack, self.x, self.target)
            reply = self.probe.receive(data.ljust(512, b"\0"))
        else:
            self.assertIsNone(self.probe.receive(self.piece(0, site)))
            reply = self.probe.receive(self.piece(496, site))
        self.ack = struct.unpack_from("<H", reply, 8)[0]
        return reply

    def calibrate(self, dupe=False):
        for _ in range(36):
            self.poll(dupe=dupe)
            # Deliberately assign horizontal movement to the other pair.
            self.x += {1: -11, 3: 11}.get(self.ack, 0)
            self.target = self.x+32
        return read_port(self.live)

    def test_learns_different_controls_and_drives_from_state_under_occlusion(self):
        port = self.calibrate()
        state = json.loads(self.probe.path.read_text())
        self.assertEqual((state["lower"], state["higher"], state["step"]), (1, 3, 11))
        self.assertEqual((state["player"], state["target"]), (751, 895))
        self.assertEqual(port["samples"][0]["values"]["delta"], 32)
        submit(self.live, port, "try", tracking_rule(11), "Follow movement")
        self.trial.workshop.run.return_value = Reply(2)
        self.target = 192
        self.poll(screen=dict(status="observing", player=70, target=None))
        self.assertEqual(self.ack, 3)
        self.assertEqual(self.trial.workshop.run.call_args.args[1], [4, 122, 70, 192, 11])
        self.x += 11
        self.poll()
        self.assertEqual(read_port(self.live)["changed"], 1)
        self.assertNotIn("SECRET", self.trial.track.receipts.read_text())

    def test_waits_for_target_variation(self):
        for _ in range(36):
            self.poll()
            self.x += {1: -11, 3: 11}.get(self.ack, 0)
        self.assertEqual(self.probe.phase, "ready")
        self.assertIsNone(read_port(self.live))
        self.target = 210
        self.poll()
        self.assertEqual(self.probe.phase, "bound")

    def test_multiple_copies_do_not_select_arbitrary_offset(self):
        self.assertIsNone(self.calibrate(dupe=True))
        self.assertEqual(self.probe.phase, "stopped")

    def test_later_site_change_releases_program(self):
        self.calibrate()
        self.assertEqual(self.poll(site=292), packet(b"P"))
        self.assertIsNone(read_port(self.live))

    def test_reject_missing_or_mixed_fragments(self):
        self.assertEqual(self.probe.receive(self.piece(496)), packet(b"P"))
        self.probe = Probe(self.trial)
        self.assertIsNone(self.probe.receive(self.piece(0)))
        self.seq += 1
        self.assertEqual(self.probe.receive(self.piece(496)), packet(b"P"))
        self.assertEqual(self.probe.polls, 0)

    def test_ignores_stale_or_unrelated_screen(self):
        for changed in ({"launch": 1}, {"revision": "different"}, {"observed": 110}, {"ended": 120}):
            info = dict(**self.identity, observed=120, result=dict(status="observing"))
            (self.root/"watch.json").write_text(json.dumps({**info, **changed}))
            self.assertIsNone(self.probe.screen())

    def test_persistent_disagreement_stops_control(self):
        self.calibrate()
        for _ in range(4):
            self.poll(screen=dict(status="observing", player=17, target=22))
        self.assertEqual(self.probe.phase, "stopped")
        self.assertIsNone(read_port(self.live))

    def test_bad_site_and_unconsumed_action_stop_probing(self):
        self.assertEqual(self.poll(site=400), packet(b"P"))
        self.assertEqual(self.probe.phase, "stopped")
        self.seq = 0
        self.probe = Probe(self.trial)
        for _ in range(4):
            self.poll()
        self.assertEqual(self.ack, PROBES[0])
        self.ack = 0
        self.assertEqual(self.poll(), packet(b"P"))
        self.assertEqual(self.probe.phase, "stopped")


class Consent(unittest.TestCase):
    def test_discovery_requires_matching_com_and_digest(self):
        binary = b"\xcd\x16" + bytes(32)
        revision = digest(binary)
        for suffix, allowed in (("COM", False), ("EXE", True), ("COM", True)):
            with self.subTest(suffix=suffix, allowed=allowed), scratch() as tmp:
                live = tmp/".live"
                live.mkdir()
                trial = Trial(live, Mock(), tmp, workshop=Mock(), discover=[revision] if allowed else [])
                trial.track.programs["C:\\A."+suffix] = dict(size=len(binary), revision=revision)
                trial.track.start = lambda: setattr(trial.track, "worker", Mock())
                trial.message((b"PX1LC".ljust(70,b"\0")+b"A."+suffix.encode()).ljust(512,b"\0"))
                self.assertEqual(trial.receive(), packet(b"H"))
                trial.message(b"PX1B"+struct.pack("<H", len(binary))+binary)
                trial.message(b"PX1Z")
                self.assertEqual(trial.receive()[2:3], b"K" if suffix == "COM" and allowed else b"P")
