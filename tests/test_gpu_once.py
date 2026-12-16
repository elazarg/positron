"""Check the literal probe and fail-closed readback without opening a render node."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bench import ble_gpu, gpu_once as gpu

RESULTS = Path(__file__).resolve().parents[1] / "bench/results/gpu-once"


class ProbeTests(unittest.TestCase):
    def test_fixed_command_and_known_immediates_only(self):
        for word in (b"POSI", gpu.CYAN):
            self.assertEqual(struct.unpack("<III4sII", gpu.packet(word)),
                             (0x20 << 23 | 2, 0x200800, 0, word, 0x0a << 23, 0))
        for invalid in (b"", bytes(4), b"POSIEXTRA", bytearray(gpu.CYAN)):
            with self.assertRaises(RuntimeError):
                gpu.packet(invalid)

    def test_both_guards_and_the_entire_word_must_match(self):
        for pixel in (b"POSI", gpu.CYAN):
            page = bytearray(4096)
            self.assertEqual(gpu.disposition(page, pixel), "unchanged")
            page[2048:2052] = pixel
            self.assertEqual(gpu.disposition(page, pixel), "applied")
            for index in (0, 2047, 2048, 2051, 2052, 4095):
                damaged = page.copy()
                damaged[index] ^= 1
                self.assertEqual(gpu.disposition(damaged, pixel), "unknown")
            self.assertEqual(gpu.disposition(page[:-1], pixel), "unknown")

    def test_pause_and_sequence_are_required(self):
        state = dict(next=1, pc=321, staged=0, size=3156, state="yielded")
        info = dict(trial_pending=False, program_sha256=ble_gpu.PROGRAM)
        ble_gpu.paused(SimpleNamespace(**state), info, 1, ble_gpu.TERMINAL)
        for change in (dict(next=2), dict(pc=320), dict(staged=1), dict(state="waiting")):
            with self.assertRaises(RuntimeError):
                ble_gpu.paused(SimpleNamespace(**(state | change)), info, 1, ble_gpu.TERMINAL)
        for change in (dict(trial_pending=True), dict(program_sha256="other")):
            with self.assertRaises(RuntimeError):
                ble_gpu.paused(SimpleNamespace(**state), info | change, 1, ble_gpu.TERMINAL)

    def test_device_mismatch_stops_before_allocation(self):
        with patch.object(gpu, "host"), patch.object(gpu, "device", side_effect=RuntimeError), \
             patch.object(gpu.os, "open", return_value=101), patch.object(gpu.os, "close") as close, \
             patch.object(gpu, "buffer") as buffer:
            with self.assertRaises(RuntimeError):
                gpu.trial(False)
            buffer.assert_not_called()
            close.assert_called_once_with(101)

    def test_archived_runs_match_literal_programs(self):
        first = json.loads((RESULTS / "first.json").read_text())
        self.assertEqual(bytes.fromhex(first["cpu_hex"]), gpu.CPU)
        self.assertEqual(bytes.fromhex(first["gpu_hex"]), gpu.GPU)
        self.assertEqual([(r["cut"], r["readback"]) for r in first["trials"]],
                         [("before", "unchanged"), ("after", "applied")])
        bridge = json.loads((RESULTS / "kvm-thinkpad.json").read_text())
        dry = json.loads((RESULTS / "tcg.json").read_text())
        self.assertEqual(dry["simulated"], bridge["simulated"])
        self.assertEqual(bridge["simulated"]["vm_faults"], [0, 1])
        self.assertEqual(bridge["simulated"]["trial_results"], ["fault", "aborted"])
        self.assertEqual(bytes.fromhex(bridge["gpu_hex"]), gpu.packet(gpu.CYAN))
        self.assertEqual(bridge["thinkpad"]["readback"], "applied")
        self.assertNotIn("thinkpad", dry)

    def test_physical_bridge_result(self):
        first = json.loads((RESULTS / "predator-attempt.json").read_text())
        self.assertFalse(first["gpu_dispatched"])
        run = json.loads((RESULTS / "physical.json").read_text())
        guest = run["predator"]
        self.assertEqual(guest["final_next"] - guest["initial_next"], 7)
        self.assertEqual(guest["prior_sha256"], ble_gpu.PROGRAM)
        self.assertEqual(guest["vm_faults"], [0, 1])
        self.assertTrue(guest["scratch_restored"] and guest["still_paused"])
        self.assertEqual(gpu.packet(bytes.fromhex(guest["pixel_le"])).hex(), run["gpu_hex"])
        self.assertEqual(run["thinkpad"]["readback"], "applied")
