"""Reconstruct the observed file and check the evidence at each USB sync."""

import json
import unittest
from hashlib import sha256
from pathlib import Path

from bench.keep_file import build, reader
from bench.keep_file.active import build as active
from bench.keep_file.local import build as local
from bench.keep_file.power import build as power
from bench.keep_media import witness
from tools import kloc, portable, x86_media
from tools.boot_cycle import build as slots

RESULTS = Path(__file__).resolve().parents[1] / "bench/results/keep-file/2c145677"
CASES = (
    "cut",
    "typing",
    "before",
    "after",
    "error",
    "late",
    "postread",
    "bank",
    "file",
)


def digest(data):
    return sha256(data).hexdigest()


class Common:
    folder = RESULTS

    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((cls.folder / "trial.json").read_bytes())
        cls.runs = cls.report["runs"]
        cls.meta = cls.report["build"]
        cls.identity = bytes.fromhex(cls.meta["editor"]["volume_id"])
        cls.binding = bytes.fromhex(cls.report["binding"])

    def test_resident_callback_belongs_only_to_the_new_entry(self):
        for files in (
            portable.inputs(),
            build.sources(self.identity),
            power.owner(),
            local.sources(b"entry", b"editor", bytes(range(32))),
        ):
            self.assertFalse(any(n.startswith(active.PREFIX) for n in files))
        boot, editor = self.meta, self.meta["editor"]
        for app in boot, editor, boot["startup"]:
            self.assertTrue(0 < app["lines"] <= kloc.BUDGETS["stage1"])
        self.assertEqual(boot["sources"]["startup_image"], boot["startup"]["sha256"])
        self.assertEqual(boot["sources"]["notebook_image"], editor["sha256"])
        self.assertIn(active.PREFIX + "remount.c", boot["sources"])
        self.assertIn(active.PREFIX + "storage.c", editor["sources"])
        self.assertNotIn(power.PREFIX + "usb.h", editor["sources"])
        self.assertNotIn("bench/keep_file/file.c", boot["sources"])

    def check_boot_order(self, vm):
        order = vm["selection"]
        self.assertIsNone(order["next"])
        self.assertEqual(order["order"][0], order["usb"])

    def test_internal_disk_and_other_boot_choices(self):
        controls = self.report["controls"]
        cases = ("enter", "changed", "late", "notebook", "timeout", "pending")
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in controls],
            [(a, c) for a in ("kvm", "tcg") for c in cases],
        )
        cold = [r["cold"] for r in self.runs if "cold" in r]
        for vm in self.runs + cold + controls:
            self.assertTrue(vm["internal_identical"])
            self.assertEqual(vm["internal_write_or_discard_attempts"], 0)
            if "selection" in vm:
                self.check_boot_order(vm)
        for r in controls:
            if r["case"] == "pending":
                self.assertEqual(r["consumed"], r["final"])
                self.assertFalse(r["trial_pending"])
            else:
                self.assertEqual(r["usb_write_bytes"], 0)
            if r["case"] in ("timeout", "pending"):
                self.assertEqual((r["returned_slot"], r["returned_sequence"]), (1, 2))
            else:
                self.assertTrue(r["portable_map"])


class Recorded(Common, unittest.TestCase):
    def test_cut_outcome_and_new_boot(self):
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in self.runs],
            [(a, c) for a in ("kvm", "tcg") for c in CASES],
        )
        self.assertEqual(len({r["original"] for r in self.runs}), 1)
        labels = []
        for r in self.runs:
            case = r["case"]
            first, second, cold = r["first"], r["second"], r["cold"]
            labels.extend([r["writer"], cold["boot"]])
            self.assertEqual(first["before"], r["original"])
            self.assertNotEqual(first["live"], r["original"])
            self.assertEqual(first["before_reply"], first["live"])
            self.assertEqual(second["before"], first["live"])
            self.assertNotEqual(second["live"], first["live"])
            lost = case in ("before", "error")
            kept = first if lost else second
            self.assertEqual(r["lost_bytes"], 9728 if lost else 0)
            self.assertEqual(r["durable"], second["before_reply"])
            self.assertEqual(r["durable"], kept["live"])
            self.assertEqual(r["file_durable"], kept["file"])
            self.assertEqual(r["survived"], kept["saved"])
            self.assertEqual(cold["original"], r["durable"])
            self.assertEqual(cold["file_opened"], r["file_durable"])
            self.assertEqual(cold["opened"], r["survived"])
            self.assertEqual(cold["accelerator"], r["accelerator"])
            self.assertEqual(cold["before_selection_writes"], 0)
            self.assertEqual(cold["lost_bytes"], 0)
            if case in ("cut", "typing"):
                self.assertEqual(r["still_typing"], "sun rise")
                self.assertEqual(cold["third"]["before"], cold["original"])
                self.assertEqual(cold["third"]["before_reply"], cold["durable"])
                self.assertEqual(cold["third"]["live"], cold["durable"])
                if case == "cut":
                    self.assertTrue(cold["portable_map"])
                else:
                    self.assertEqual(cold["guest_event"]["reason"], "guest-shutdown")
            else:
                self.assertNotIn("third", cold)
                self.assertEqual(cold["usb_write_bytes"], 0)
                self.assertEqual(cold["original"], cold["durable"])
                self.assertEqual(cold["file_opened"], cold["file_durable"])
                if case in ("before", "after"):
                    self.assertIsNone(r["still_typing"])
                else:
                    self.assertEqual(r["still_typing"], "sunrisexd")
        self.assertEqual(len(set(labels)), len(labels))

    def test_bytes_from_the_keys_and_writer_alone(self):
        for r in self.runs:
            note = build.empty(self.identity, self.binding)
            cold = r["cold"]
            for i, save in enumerate((r["first"], r["second"], cold.get("third"))):
                if save is None:
                    break
                slot, text, cursor = [
                    (64, "sun", 3),
                    (96, "sunrise", 3),
                    (64, "sun rise", 4),
                ][i]
                label = cold["boot"] if i == 2 else r["writer"]
                body = witness.record(note, slot, label, text, cursor, generation=i + 1)
                note = witness.put(note, slot, body)
                if i == 0:
                    note = witness.put(note, 128, witness.record(note, 128, label))
                self.assertEqual(save["file"], digest(note))
                self.assertEqual(save["key"], "f4" if i else "f3")
                actual = reader.recover(note, self.identity, self.binding)
                self.assertTrue(actual.complete)
                self.assertEqual(
                    actual.checkpoint, reader.Record(i + 1, label, "sun", text, cursor)
                )
                self.assertEqual(save["saved"]["checkpoint"], vars(actual.checkpoint))
                if i == 2:
                    self.assertEqual(cold["file_durable"], digest(note))

    def test_sync_boundaries_and_writes(self):
        start = (self.report["update_offset"] + slots.FILE_SIZE) // 512
        outcomes = {
            "before": "held before applying",
            "after": "applied, answer withheld",
            "error": "error injected, not applied",
            "late": "applied, answered 3 s late",
        }
        for r in self.runs:
            cold = r["cold"]
            for vm, saves in (
                (r, [r["first"], r["second"]]),
                (cold, [cold["third"]] if "third" in cold else []),
            ):
                self.assertEqual(vm["bank"], self.meta["bank"])
                self.assertEqual(vm["internal_reads_during_editing"], 0)
                written = 0
                for save in saves:
                    case = save["case"]
                    self.assertEqual(save["sync"], outcomes.get(case, "ok"))
                    self.assertEqual(
                        save["reply_ok"], case not in ("error", "before", "after")
                    )
                    self.assertEqual(
                        save["stopped"],
                        case in ("error", "late", "postread", "bank", "file"),
                    )
                    self.assertEqual(save["raw_before"], build.SIZE)
                    checked = case not in (*outcomes, "postread")
                    self.assertEqual(save["raw_readback"], build.SIZE if checked else 0)
                    self.assertEqual(
                        save["firmware_bank"], slots.FILE_SIZE if checked else 0
                    )
                    self.assertEqual(save["firmware_fault"], case in ("bank", "file"))
                    if case == "bank":
                        self.assertLess(save["firmware_readback"], build.SIZE)
                    else:
                        self.assertEqual(
                            save["firmware_readback"], save["raw_readback"]
                        )
                    locations = []
                    for op, block, count in save["writes"]:
                        self.assertEqual(op, "write")
                        written += 512 * count
                        locations.extend(range(block, block + count))
                    regions = {"initial": [64, 128], "resume": [64]}.get(case, [96])
                    self.assertEqual(
                        [b - start for b in locations if b != x86_media.ROOT_LBA],
                        [b + i for b in regions for i in range(17)],
                    )
                self.assertEqual(written, vm["usb_write_bytes"])


class WithKeyboardTurns(Recorded):
    folder = RESULTS.parent / "e01270a7" / "cuts"


class WithRetry(Recorded):
    folder = RESULTS.parent / "85fa087a" / "cuts"

    def test_retry_only_after_the_initial_raw_comparison(self):
        for r in self.runs:
            self.assertFalse(r["first"]["retry_offered"])
            self.assertEqual(
                r["second"]["retry_offered"],
                r["case"] in ("error", "late", "postread"),
            )
