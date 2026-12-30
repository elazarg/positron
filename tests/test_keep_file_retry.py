"""Reconstruct both the failed save and the one authorized after recovery."""

import unittest
from dataclasses import asdict

from bench.keep_file import build, reader
from bench.keep_media import witness
from tests.test_keep_file_active import RESULTS, Common, digest
from tools import x86_media
from tools.boot_cycle import build as slots

REFUSED = ("lost", "file", "bank", "raw")
RECOVERED = ("initial", "error", "postread", "late", "twice", "clean", "during")
ERROR = "error injected, not applied"


class Recheck(Common, unittest.TestCase):
    folder = RESULTS.parent / "85fa087a"

    def test_recover_the_same_snapshot_or_stop_before_sync(self):
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in self.runs],
            [(a, c) for a in ("kvm", "tcg") for c in (*REFUSED, *RECOVERED)],
        )
        for row in self.runs:
            case, failed = row["case"], row["failed"]
            old = row["first"]["live"] if "first" in row else row["original"]
            applied = case in ("late", "postread")
            self.assertTrue(failed["stopped"] and failed["retry_offered"])
            self.assertEqual(failed["raw_before"], build.SIZE)
            self.assertEqual(failed["raw_readback"], 0)
            self.assertEqual(failed["before"], old)
            self.assertNotEqual(failed["live"], old)
            self.assertEqual(
                failed["sync"],
                {"late": "applied, answered 3 s late", "postread": "ok"}.get(
                    case, ERROR
                ),
            )
            prior = failed["live"] if applied else old
            self.assertEqual(failed["before_reply"], prior)
            self.assertEqual(len(row["attempts"]), 2 if case == "twice" else 1)
            for i, a in enumerate(row["attempts"]):
                again = case == "twice" and not i
                stopped = case in REFUSED
                ok = not (again or stopped)
                self.assertEqual(a["before"], prior)
                self.assertEqual(a["mounted_note"], build.SIZE)
                self.assertEqual(
                    a["mounted_bank"] == slots.FILE_SIZE, case not in ("lost", "file")
                )
                self.assertEqual(a["fault_in_read"], case in ("file", "bank", "raw"))
                direct = not stopped or case == "raw"
                self.assertEqual(a["raw_before"], build.SIZE if direct else 0)
                self.assertEqual(
                    a["sync"], [] if stopped else [ERROR if again else "ok"]
                )
                self.assertEqual(a["usb_write_bytes"], 0)
                self.assertEqual(a["confirmed"], ok)
                self.assertEqual(a["retry_offered"], again)
                self.assertEqual(a["raw_readback"], build.SIZE if ok else 0)
                self.assertEqual(a["firmware_readback"], a["raw_readback"])
                self.assertEqual(a["firmware_bank"], slots.FILE_SIZE if ok else 0)
                if ok:
                    prior = failed["live"]
                self.assertEqual(a["before_reply"], None if stopped else prior)
                self.assertEqual(a["durable"], prior)
            self.assertEqual(row["lost_before_retry"], 9728 if case == "lost" else 0)
            self.assertEqual(
                row["lost_bytes"], 9728 if case in ("file", "bank", "raw") else 0
            )
            if "later" in row:
                self.assertEqual(row["later"]["before"], prior)
                self.assertNotEqual(row["later"]["live"], prior)
                prior = row["later"]["live"]
            self.assertEqual(row["durable"], prior)

    def test_every_data_write_follows_f3_or_f4(self):
        start = (self.report["update_offset"] + slots.FILE_SIZE) // 512
        for row in self.runs:
            case, writer = row["case"], row["writer"]
            note = build.empty(self.identity, self.binding)
            attempt = row["attempts"][-1]
            current = {"initial": ("sunrise", 7), "clean": ("sunrise", 3)}.get(
                case, ("sun rise", 4)
            )
            self.assertEqual((attempt["draft"], attempt["cursor"]), current)
            self.assertEqual("first" in row, case != "initial")
            self.assertEqual(
                "later" in row, case in RECOVERED and case not in ("clean", "during")
            )
            saves = [row[k] for k in ("first", "failed", "later") if k in row]
            written = 0
            for generation, save in enumerate(saves, 1):
                first = generation == 1
                self.assertEqual(save["key"], "f3" if first else "f4")
                if save is not row["failed"]:
                    self.assertEqual(save["sync"], "ok")
                    self.assertEqual(save["before_reply"], save["live"])
                    self.assertFalse(save["retry_offered"])
                text, cursor = ("sun", 3) if first else ("sunrise", 3)
                if save is row.get("later"):
                    text, cursor = current
                slot = 64 if generation % 2 else 96
                data = witness.record(
                    note, slot, writer, text, cursor, generation=generation
                )
                note = witness.put(note, slot, data)
                if first:
                    note = witness.put(note, 128, witness.record(note, 128, writer))
                self.assertEqual(save["file"], digest(note))
                self.assertEqual(
                    save["saved"],
                    asdict(reader.recover(note, self.identity, self.binding)),
                )
                blocks = []
                for op, at, length in save["writes"]:
                    self.assertEqual(op, "write")
                    written += length * 512
                    blocks.extend(range(at, at + length))
                self.assertEqual(
                    [b - start for b in blocks if b != x86_media.ROOT_LBA],
                    [
                        s + i
                        for s in ([64, 128] if first else [slot])
                        for i in range(17)
                    ],
                )
            self.assertEqual(written, row["usb_write_bytes"])

    def test_only_the_requested_draft_reopens(self):
        for row in self.runs:
            case, cold = row["case"], row["cold"]
            saved = row["first"] if case in REFUSED else row.get("later", row["failed"])
            self.assertEqual(row["file_durable"], saved["file"])
            self.assertEqual(row["file_durable"], cold["file_opened"])
            self.assertEqual(cold["opened"], saved["saved"])
            self.assertEqual(cold["original"], row["durable"])
            self.assertEqual(cold["durable"], row["durable"])
            self.assertNotEqual(row["writer"], cold["boot"])
            self.assertEqual(cold["usb_write_bytes"], 0)
            self.assertEqual(cold["accelerator"], row["accelerator"])
            for vm in row, cold:
                self.assertEqual(vm["internal_reads_during_editing"], 0)
                self.assertEqual(vm["bank"], self.meta["bank"])
            if case == "during":
                self.assertEqual(row["attempts"][-1]["draft"], "sun rise")
                self.assertEqual(cold["opened"]["checkpoint"]["draft"], "sunrise")
