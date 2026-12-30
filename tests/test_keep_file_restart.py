"""Check guest power requests, persistent boot choices and the displayed journal."""

import json
import unittest
from dataclasses import asdict

from bench.keep_file import build, reader
from bench.keep_media import witness
from tests import test_keep_file_active as active
from tests import test_keep_file_retry as retry
from tools.boot_cycle import build as slots

RESULTS = active.RESULTS.parent / "00842219"


class Cuts(active.WithRetry):
    folder = RESULTS / "cuts"


class Retry(retry.Recheck):
    folder = RESULTS / "retry"


class Restart(active.Common, unittest.TestCase):
    folder = RESULTS

    def test_only_checked_requests_restart_or_power_off(self):
        failures = ("error", "late", "postread", "bank", "file")
        self.assertCountEqual(
            [(r["accelerator"], r["case"]) for r in self.runs],
            [(a, c) for a in ("kvm", "tcg") for c in ("restart", *failures)],
        )
        for r in self.runs:
            restart = r["case"] == "restart"
            self.assertEqual(len(r["power"]), 3 if restart else 1)
            self.assertEqual(len(r["boots"]), 2 if restart else 0)
            self.assertEqual(r["initial_order"], r["selection"])
            self.assertEqual(r["initial_reads"], r["power"][0]["internal_read_bytes"])
            self.assertEqual(r["bank"], self.meta["bank"])
            self.assertEqual(r["usb_write_bytes"], 38912 if restart else 29184)
            self.assertEqual(r["power"][-1]["before_reply"], r["durable"])
            for i, p in enumerate(r["power"]):
                self.assertEqual(p["fault"], (r["case"], "again", "off")[i])
                self.assertEqual(p["key"], "p" if i == 2 else "r")
                if restart:
                    event = "SHUTDOWN" if i == 2 else "RESET"
                    self.assertEqual(
                        p["event"],
                        {
                            "event": event,
                            "guest": True,
                            "reason": "guest-" + event.lower(),
                        },
                    )
                else:
                    self.assertIsNone(p["event"])
                self.assertEqual(p["lost_bytes"], 0)
                self.assertEqual(p["usb_write_bytes"], 29184 if not i else 38912)
                sync = {"error": retry.ERROR, "late": "applied, answered 3 s late"}.get(
                    r["case"], "ok"
                )
                if i == 2:
                    self.assertEqual(set(p["syncs"]), {"ok"})
                else:
                    self.assertEqual(p["syncs"], [sync])
                self.assertEqual(p["raw_before"], build.SIZE)
                checked = r["case"] not in ("error", "late", "postread")
                self.assertEqual(p["raw_readback"], build.SIZE if checked else 0)
                self.assertEqual(p["firmware_bank"], slots.FILE_SIZE if checked else 0)
                self.assertEqual(p["firmware_fault"], r["case"] in ("bank", "file"))
                if r["case"] == "bank":
                    self.assertLess(p["firmware_readback"], build.SIZE)
                else:
                    self.assertEqual(p["firmware_readback"], p["raw_readback"])

    def test_one_selection_per_boot_and_no_automatic_saves(self):
        for r in self.runs:
            first, second = r["first"], r["second"]
            self.assertEqual(first["before"], r["original"])
            self.assertEqual(first["live"], first["before_reply"])
            self.assertEqual(first["live"], second["before"])
            self.assertNotEqual(second["live"], second["before"])
            self.assertEqual(r["power"][0]["before_reply"], second["live"])
            if r["case"] != "restart":
                self.assertEqual(second["before_reply"], second["live"])
                self.assertEqual(r["durable"], second["live"])
                continue
            self.assertEqual(second["sync"], retry.ERROR)
            self.assertTrue(second["retry_offered"])
            self.assertEqual(second["before_reply"], first["live"])
            self.assertEqual(r["retry"]["before"], first["live"])
            self.assertEqual(r["retry"]["durable"], second["live"])
            self.assertEqual(r["retry"]["usb_write_bytes"], 0)
            self.assertTrue(r["retry"]["confirmed"])
            b, c = r["boots"]
            self.assertEqual(len({r["writer"], b["boot"], c["boot"]}), 3)
            self.assertEqual(b["third"]["before"], second["live"])
            self.assertEqual(b["third"]["live"], c["raw"])
            self.assertEqual(c["raw"], r["durable"])
            self.assertNotIn("third", c)
            for i, boot in enumerate(r["boots"]):
                prev, after = r["power"][i : i + 2]
                self.assertEqual(boot["selection"], r["initial_order"])
                self.assertEqual(boot["usb_write_bytes"], prev["usb_write_bytes"])
                self.assertEqual(
                    boot["internal_read_bytes"], after["internal_read_bytes"]
                )
                self.assertEqual(boot["raw"], prev["before_reply"])
            note = build.empty(self.identity, self.binding)
            for i, (slot, writer, text, cursor, save) in enumerate(
                (
                    (64, r["writer"], "sun", 3, first),
                    (96, r["writer"], "sunrise", 3, second),
                    (64, b["boot"], "sun rise", 4, b["third"]),
                ),
                1,
            ):
                data = witness.record(note, slot, writer, text, cursor, generation=i)
                note = witness.put(note, slot, data)
                if i == 1:
                    note = witness.put(note, 128, witness.record(note, 128, writer))
                self.assertEqual(active.digest(note), save["file"])
                if i >= 2:
                    observed = reader.recover(note, self.identity, self.binding)
                    self.assertTrue(observed.complete)
                    self.assertEqual(asdict(observed), r["boots"][i - 2]["opened"])


class Window(unittest.TestCase):
    def test_graphical_keyboard_session(self):
        for accel in ("kvm", "tcg"):
            for mode in ("ordinary", "refusal"):
                row = json.loads(
                    (RESULTS / "window" / accel / mode / "trial.json").read_bytes()
                )
                self.assertEqual(row["accelerator"], accel)
                self.assertEqual(row["viewport"], [1280, 720])
                self.assertEqual(
                    row["reset"],
                    {"event": "RESET", "reason": "guest-reset", "guest": True},
                )
                self.assertNotEqual(row["boot"], row["reopened"])
                self.assertNotEqual(row["original"], row["saved"])
                self.assertEqual(row["saved"], row["durable"])
                self.assertEqual(row["first_stats"][0], 0)
                self.assertEqual(row["saved_stats"], [29184, row["first_stats"][1]])
                self.assertEqual(row["reopened_stats"][0], 29184)
                self.assertEqual(row["initial_order"], row["final_order"])
                self.assertTrue(row["internal_identical"])
                self.assertEqual(row["refuse_once"], mode == "refusal")
                if mode == "refusal":
                    self.assertEqual(row["retry_write_bytes"], 0)
                    self.assertEqual(row["syncs"][0], retry.ERROR)
                self.assertEqual(set(row["syncs"][int(mode == "refusal") :]), {"ok"})
                self.assertEqual(row["exit_status"], 0)
