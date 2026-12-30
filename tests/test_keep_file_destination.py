"""A one-time USB choice and the next boot are separate observations."""

import json
import struct
import unittest
from dataclasses import asdict

from bench.boot_cycle import stall
from bench.keep_file import build, reader
from bench.keep_media import witness
from tests import test_keep_file_active as active
from tests import test_keep_file_restart as restart
from tools.boot_cycle import build as slots

RESULTS = active.RESULTS.parent / "bee208de"


class Ordinary(restart.Restart):
    folder = RESULTS / "ordinary"


class Before(active.Common, unittest.TestCase):
    folder = RESULTS / "before"
    control = True

    def check_boot_order(self, vm):
        if "seed" not in vm:
            return super().check_boot_order(vm)
        self.assertEqual(vm["seed"], {"order": [225], "usb": 225, "next": 225})
        order = [3, 225, 2, 0, 1, 4]
        self.assertEqual(vm["selection"], {"order": order, "usb": 2, "next": None})
        options = vm["initial_options"]
        self.assertEqual(vm["final_options"], options)
        self.assertEqual(set(options), {"BootOrder"} | {f"Boot{i:04X}" for i in order})
        self.assertEqual(
            options["BootOrder"], active.digest(struct.pack("<6H", *order))
        )

    def test_first_choice_and_observed_entry(self):
        self.assertEqual(self.report["control"], self.control)
        self.assertCountEqual([row["accelerator"] for row in self.runs], ["kvm", "tcg"])
        self.assertEqual(
            "bench/keep_file/active/route.h" in self.meta["sources"], not self.control
        )
        self.assertNotIn(
            "bench/keep_file/active/route.h", self.meta["editor"]["sources"]
        )
        for row in self.runs:
            self.assertEqual(row["initial_reads"], 55808)
            power = row["power"]
            self.assertEqual(power["internal_read_bytes"], row["initial_reads"])
            if self.control:
                self.assertEqual(row["marker"].encode(), stall.SIGNAL)
                self.assertGreater(row["internal_read_bytes"], row["initial_reads"])
                self.assertNotIn("after_r", row)
                event, key = "RESET", "r"
            else:
                self.assertEqual(row["marker"], "")
                self.assertEqual(row["internal_read_bytes"], row["initial_reads"])
                self.assertEqual(
                    row["after_r"],
                    {"characters": 7, "method": "full", "media_operations": 0},
                )
                event, key = "SHUTDOWN", "p"
            self.assertEqual(power["key"], key)
            self.assertEqual(
                power["event"],
                {"event": event, "reason": "guest-" + event.lower(), "guest": True},
            )

    def test_same_checkpoint_survives_either_boot_choice(self):
        for row in self.runs:
            first, second = row["first"], row["second"]
            self.assertEqual(first["before"], row["original"])
            self.assertEqual(first["live"], first["before_reply"])
            self.assertEqual(second["before"], first["live"])
            self.assertEqual(second["live"], second["before_reply"])
            self.assertEqual(second["live"], row["durable"])
            self.assertEqual(row["usb_write_bytes"], 29184)
            self.assertEqual(row["bank"], self.meta["bank"])
            power = row["power"]
            self.assertEqual(power["before_reply"], row["durable"])
            self.assertEqual(power["usb_write_bytes"], row["usb_write_bytes"])
            self.assertEqual(power["lost_bytes"], 0)
            self.assertEqual(set(power["syncs"]), {"ok"})
            self.assertEqual(power["firmware_bank"], slots.FILE_SIZE)
            for key in ("raw_before", "raw_readback", "firmware_readback"):
                self.assertEqual(power[key], build.SIZE)
            note = build.empty(self.identity, self.binding)
            writer = row["writer"]
            note = witness.put(note, 64, witness.record(note, 64, writer, "sun", 3))
            note = witness.put(note, 128, witness.record(note, 128, writer))
            self.assertEqual(first["file"], active.digest(note))
            note = witness.put(
                note, 96, witness.record(note, 96, writer, "sunrise", 3, generation=2)
            )
            self.assertEqual(second["file"], active.digest(note))
            saved = reader.recover(note, self.identity, self.binding)
            self.assertTrue(saved.complete)
            cold = row["cold"]
            self.assertNotEqual(cold["boot"], writer)
            self.assertEqual(cold["opened"], asdict(saved))
            self.assertEqual(cold["original"], row["durable"])
            self.assertEqual(cold["durable"], row["durable"])
            self.assertEqual(cold["usb_write_bytes"], 0)


class After(Before):
    folder = RESULTS / "after"
    control = False

    def test_control_and_revision_use_the_same_inert_disk_and_firmware(self):
        old = json.loads((Before.folder / "trial.json").read_bytes())
        for key in ("qemu", "ovmf"):
            self.assertEqual(self.report[key], old[key])
        # The larger boot file moves the following files by five sectors.
        growth = self.meta["bytes"] - old["build"]["bytes"]
        self.assertEqual(growth, 5 * 512)
        self.assertEqual(self.report["update_offset"], old["update_offset"] + growth)
        by_mode = {row["accelerator"]: row for row in old["runs"]}
        for row in self.runs:
            before = by_mode[row["accelerator"]]
            for key in ("loader", "internal", "seed", "initial_options", "selection"):
                self.assertEqual(row[key], before[key])


class Window(unittest.TestCase):
    def test_each_pair_of_demo_options(self):
        cases = (
            ("kvm", "once", True, False),
            ("tcg", "both", True, True),
            ("kvm", "refusal", False, True),
            ("tcg", "ordinary", False, False),
        )
        for cpu, mode, once, refuse in cases:
            with self.subTest(cpu=cpu, mode=mode):
                path = RESULTS / "window" / cpu / mode / "trial.json"
                data = json.loads(path.read_bytes())
                self.assertEqual(data["input"], "XTest on Xvfb")
                self.assertEqual(data["accelerator"], cpu)
                self.assertEqual(data["viewport"], [1280, 720])
                self.assertEqual(data["usb_once"], once)
                self.assertEqual(data["refuse_once"], refuse)
                self.assertTrue(data["internal_identical"])
                self.assertEqual(data["initial_order"], data["final_order"])
                order = data["initial_order"]
                self.assertIsNone(order["next"])
                self.assertEqual(order["usb"] == order["order"][0], not once)
                self.assertEqual(data["first_stats"], [0, 55808])
                self.assertEqual(data["saved_stats"], [29184, 55808])
                self.assertNotEqual(data["original"], data["saved"])
                self.assertEqual(data["saved"], data["durable"])
                if refuse:
                    self.assertEqual(data["retry_write_bytes"], 0)
                    self.assertEqual(data["syncs"][0], "error injected, not applied")
                self.assertEqual(set(data["syncs"][int(refuse) :]), {"ok"})
                if once:
                    self.assertNotIn("reset", data)
                    self.assertEqual(data["after_r_operations"], 0)
                    self.assertEqual(data["after_r_stats"], data["saved_stats"])
                    self.assertEqual(data["initial_options"], data["final_options"])
                    self.assertEqual(data["marker"], "")
                else:
                    self.assertEqual(data["reset"]["reason"], "guest-reset")
                    self.assertNotEqual(data["reopened"], data["boot"])
                    self.assertEqual(data["reopened_stats"], [29184, 111616])
                self.assertEqual(data["exit_status"], 0)
