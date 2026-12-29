"""Recheck the radio study without keys, a radio or hardware acceleration."""

import errno
import json
import unittest
from hashlib import sha256
from pathlib import Path

from bench.keep_radio import score
from bench.readback import score as readback

ROOT = Path(__file__).resolve().parents[1] / "bench/results/keep-radio"
RUN = ROOT / "60f21e07"
RECHECK = ROOT / "dfb3f863"


def load(path):
    return json.loads(path.read_bytes())


class CutEvidence(unittest.TestCase):
    def test_all_positions_and_both_sides(self):
        for rev, policy, size, verified, unknown, early in (
            ("f51864f5", "prepare", 3, 21, 5, 4),
            ("a14ef828", "handoff", 3, 25, 1, 0),
            ("a14ef828", "handoff", 4096, 535, 91, 0),
            ("60f21e07", "resume", 3, 25, 1, 0),
            ("60f21e07", "resume", 4096, 580, 46, 0),
            ("dfb3f863", "recheck", 3, 26, 0, 0),
            ("dfb3f863", "recheck", 4096, 626, 0, 0),
        ):
            with self.subTest(rev=rev, size=size):
                trial = load(ROOT / rev / ("cuts.json" if size == 3 else "long.json"))
                self.assertEqual(trial.get("size", 3), size)
                self.assertEqual(
                    score.replay(trial, policy),
                    {"verified": verified, "uncertain": unknown},
                )
                self.assertEqual(
                    sum(not row["handed_to_link"] for row in trial["cuts"]), early
                )
                if policy == "recheck":
                    retried = [r for r in trial["cuts"] if r["handed_to_link"] == 2]
                    self.assertEqual(len(retried), 1 if size == 3 else 46)
                    self.assertTrue(
                        all(r["confirmed_no_attempt"] == 1 for r in retried)
                    )
                    self.assertTrue(all(r["puts"] == 1 for r in trial["cuts"]))

    def test_image_cost(self):
        for manifest, child, trial in (
            (load(ROOT / "f51864f5/build.json"), 44544, 61440),
            (load(ROOT / "a14ef828/build.json"), 40448, 57344),
            (load(RUN / "trial.json")["manifest"], 40448, 57344),
            (load(RECHECK / "trial.json")["manifest"], 40960, 57856),
        ):
            self.assertEqual(manifest["workspace"]["bytes"], child)
            self.assertEqual(manifest["trial"]["bytes"], trial)


class RadioEvidence(unittest.TestCase):
    def check_boot(self, row):
        for key in (
            "trial_consumed",
            "usb_identical_after_start",
            "boot_order_unchanged",
            "internal_identical",
        ):
            self.assertTrue(row[key])
        self.assertEqual((row["returned_slot"], row["returned_sequence"]), (1, 2))
        self.assertEqual(row["internal_write_or_discard_attempts"], 0)
        self.assertEqual(row["internal_read_bytes_while_editing"], 0)


class PairedEvidence(unittest.TestCase):
    def test_trial_identity_and_return(self):
        run = load(ROOT / "3d2c7904/physical.json")
        guest = load(RECHECK / "trial.json")["manifest"]
        image, publication = run["trial"], run["publication"]
        self.assertEqual(run["version"], guest["version"])
        self.assertEqual(image["sha256"], guest["trial"]["sha256"])
        self.assertEqual(image["length"], guest["trial"]["bytes"])
        self.assertEqual(publication["candidate_sha256"], image["sha256"])
        self.assertEqual(publication["done"], publication["total"])
        self.assertEqual(publication["total"], image["length"])
        self.assertEqual(publication["fault"], 0)
        self.assertEqual((publication["target"], publication["incoming"]), (0, 3))
        self.assertEqual((image["slot"], image["sequence"], image["kind"]), (0, 3, 1))
        self.assertTrue(run["boot_next_verified"] and run["restart_acknowledged"])
        boot = run["after"]
        self.assertEqual(boot, run["before"])
        self.assertEqual((boot["slot"], boot["sequence"], boot["kind"]), (1, 2, 2))
        self.assertEqual((boot["seq_a"], boot["kind_a"], boot["selected"]), (0, 0, 0))
        self.assertEqual((boot["seq_b"], boot["kind_b"], boot["fault"]), (2, 2, 0))

    def test_disconnect_then_two_checks_and_a_local_observation(self):
        run = load(ROOT / "3d2c7904/physical.json")
        t = run["controller_seconds"]
        self.assertTrue(run["disconnect_confirmed"])
        self.assertEqual(run["requested_pause_seconds"], 60)
        self.assertGreaterEqual(t["reconnected"] - t["offline_after_publication"], 60)
        events = (
            "connected",
            "offered",
            "selected",
            "checking_folder",
            "offline_after_publication",
            "reconnected",
            "reading",
            "editor_verified",
            "independent_match",
        )
        self.assertEqual(sorted(t, key=t.get), list(events))
        self.assertEqual(
            run["folder"]["entries"],
            [{"name": "positron-00000001.txt", "bytes": 3, "text": "sun"}],
        )
        self.assertEqual(run["predator"]["source"], "owner observation")
        self.assertEqual(run["predator"]["draft"], "sunrise")
        self.assertEqual(run["predator"]["status"], "Earlier revision verified")


class GuestEvidence(RadioEvidence):
    directory = RUN
    recheck = False

    @classmethod
    def setUpClass(cls):
        cls.full = load(cls.directory / "trial.json")
        cls.plain = load(cls.directory / "plain.json")

    def test_screens_and_control(self):
        self.assertEqual(self.full["requested_seconds"], 60)
        self.assertEqual(self.plain["requested_seconds"], 0)
        self.assertEqual(self.full["manifest"], self.plain["manifest"])
        self.assertEqual(
            self.full["resident"]["checker"], self.plain["resident"]["checker"]
        )
        self.assertEqual(self.full["resident"]["checker"]["bytes"], 3384)
        screens = {"changed", "offline", "verified", "partial", "lost", "conflict"}
        if self.recheck:
            screens.add("recovered")
        self.assertEqual({f"{name}.png" for name in screens}, set(self.full["screens"]))
        self.assertEqual(
            {
                p.name: sha256(p.read_bytes()).hexdigest()
                for p in self.directory.glob("*.png")
            },
            self.full["screens"],
        )

    def test_every_boot_and_storage_check(self):
        cases = ("keep", "lost", "conflict", "prefix", "controller")
        for report, names in ((self.full, cases), (self.plain, ("controller",))):
            self.assertCountEqual(
                [(row["case"], row["accelerator"]) for row in report["runs"]],
                [(case, accel) for case in names for accel in ("kvm", "tcg")],
            )
            for row in report["runs"]:
                case = row["case"]
                with self.subTest(case=case, accel=row["accelerator"]):
                    self.check_boot(row)
                    stranded = case == "lost" and not self.recheck
                    if stranded:
                        writes, reads, final = [], [], "uncertain"
                    else:
                        writes, reads = [1], [1, 1] if case == "keep" else [1]
                        final = "different" if case == "conflict" else "verified"
                    self.assertEqual(row["publications"], writes)
                    self.assertEqual(row["reads"], reads)
                    self.assertEqual(row["final"], final)
                    size = 96 if case == "prefix" else 3
                    self.assertEqual(len(row["attempts"]), len(row["reads"]))
                    readback.replay_live(row["attempts"], size)
                    for attempt in row["attempts"]:
                        self.assertTrue(attempt["forwarded"])
                        (read,) = attempt["reads"]
                        self.assertEqual(
                            (read["requested"], read["returned"], read["charged"]),
                            (512, size, 512),
                        )
                    if case == "prefix":
                        self.assertEqual(
                            (row["connections"], row["resume_at"], row["frame_bytes"]),
                            (2, 90, 111),
                        )
                        self.assertEqual(
                            (row["size"], row["reopened_bytes"], row["draft_append"]),
                            (96, 96, "rise"),
                        )
                    elif stranded:
                        self.assertTrue(row["lost_write_page"])
                        self.assertEqual(
                            [r[2:] for r in row["requests"] if r[1] == "R"],
                            [[1, "N"], [2, "N"]],
                        )
                    else:
                        self.assertEqual(
                            row["reopened"], "sin" if case == "conflict" else "sun"
                        )
                        if case == "lost":
                            self.assertTrue(row["lost_write_page"])
                            self.assertEqual(
                                [r[1:] for r in row["requests"][-4:]],
                                [
                                    ["R", 1, "U"],
                                    ["Q", 0, "O"],
                                    ["W", 0, "A"],
                                    ["R", 2, "D"],
                                ],
                            )
                            self.assertIn(
                                [
                                    "sunrise",
                                    "Readback unavailable    /    Result unknown",
                                ],
                                row["observed"],
                            )
                            self.assertEqual(
                                row["observed"][-1],
                                [
                                    "sunrise",
                                    "Earlier revision verified  /  Current edits in RAM",
                                ],
                            )

    def test_lost_receipt_and_worker_change(self):
        for row in self.full["runs"]:
            if row["case"] != "keep":
                continue
            self.assertGreaterEqual(row["offline_seconds"], 60)
            for key in (
                "interrupted_att",
                "replacement_refused",
                "interrupted_before_pull",
                "lost_receipt",
                "refused_suffix",
            ):
                self.assertTrue(row[key])
            self.assertEqual(row["interrupted_reply_bytes"], 16)
            self.assertEqual(row["connections"], 7)
            self.assertEqual(row["workers"][1], row["workers"][0] + 1)
            self.assertEqual(
                [r[1:] for r in row["requests"] if r[1] in ("W", "R")],
                [["W", 0, "A"], ["R", 1, "D"], ["R", 3, "D"]],
            )
            offline = [draft for draft, state in row["observed"] if "unknown" in state]
            self.assertEqual(offline[:4], ["sunr", "sunri", "sunris", "sunrise"])
            self.assertEqual(
                row["observed"][-1],
                ["sunrise", "Earlier revision verified  /  Current edits in RAM"],
            )

    def test_controller_with_and_without_outage(self):
        for report, drops in ((self.plain, 0), (self.full, 1)):
            for row in report["runs"]:
                if row["case"] != "controller":
                    continue
                self.assertTrue(row["boot_next_consumed"])
                self.assertGreater(row["patch_bytes"], 0)
                self.assertEqual(row["connections"], 1 + drops)
                self.assertEqual(
                    row["events"].count("Offline after publication"), drops
                )
                self.assertEqual(row["events"][-1], "verified")
                if self.recheck:
                    self.assertEqual(row["failed_scans"], 14 * drops)
                    self.assertEqual(
                        row["events"].count(
                            "Link interrupted. Checking the trial again."
                        ),
                        14 * drops,
                    )


class RecheckEvidence(GuestEvidence):
    directory = RECHECK
    recheck = True


class CloseEvidence(RadioEvidence):
    def test_confirmed_outage_and_unconfirmed_disconnect(self):
        original = load(RECHECK / "trial.json")
        warning = "Bluetooth disconnect unconfirmed."
        pause = "Pausing requests after publication."
        connected = "Connected to the signed workspace"
        for case in ("controller", "teardown"):
            report = load(ROOT / "fa748f07" / f"{case}.json")
            self.assertEqual(report["requested_seconds"], 60)
            self.assertEqual(report["manifest"], original["manifest"])
            self.assertEqual(
                report["resident"]["checker"], original["resident"]["checker"]
            )
            self.assertCountEqual(
                [row["accelerator"] for row in report["runs"]], ["kvm", "tcg"]
            )
            for row in report["runs"]:
                with self.subTest(case=case, accel=row["accelerator"]):
                    self.check_boot(row)
                    self.assertEqual(row["case"], case)
                    self.assertTrue(row["boot_next_consumed"])
                    self.assertGreater(row["patch_bytes"], 0)
                    self.assertEqual(row["connections"], 2)
                    self.assertEqual(row["publications"], [1])
                    self.assertEqual(row["reads"], [1])
                    self.assertEqual(row["reopened"], "sun")
                    self.assertEqual(row["final"], "verified")
                    (attempt,) = row["attempts"]
                    self.assertTrue(attempt["forwarded"])
                    readback.replay_live(row["attempts"], 3)
                    events = row["events"]
                    self.assertEqual(events.count(connected), 2)
                    if case == "controller":
                        self.assertNotIn(warning, events)
                        self.assertNotIn(pause, events)
                        self.assertEqual(events.count("Offline after publication"), 1)
                        self.assertEqual(
                            events.count("Link interrupted. Checking the trial again."),
                            14,
                        )
                        self.assertEqual(row["failed_scans"], 14)
                        self.assertEqual(events[-1], "verified")
                    else:
                        self.assertNotIn("Offline after publication", events)
                        self.assertEqual(row["failed_scans"], 0)
                        self.assertGreaterEqual(row["seconds_to_retry"], 60)
                        self.assertEqual(
                            events,
                            [
                                connected,
                                "idle",
                                "queued",
                                warning,
                                pause,
                                connected,
                                "reading",
                                "verified",
                                warning,
                            ],
                        )
                        self.assertEqual(
                            row["observed"],
                            [
                                ["sunrise", "Write unverified    /    Edits in RAM"],
                                [
                                    "sunrise",
                                    "Earlier revision verified  /  Current edits in RAM",
                                ],
                            ],
                        )


class ReadErrorEvidence(RadioEvidence):
    def test_f5_with_and_without_the_write_receipt(self):
        directory = ROOT / "1baf8af3"
        screens = {
            name: sha256((directory / name).read_bytes()).hexdigest()
            for name in ("read-error.png", "after-f5.png")
        }
        for name, original, delay in (
            ("connected", "plain", 0),
            ("combined", "trial", 60),
        ):
            report = load(directory / f"{name}.json")
            baseline = load(RECHECK / f"{original}.json")
            self.assertEqual(report["manifest"], baseline["manifest"])
            self.assertEqual(
                report["resident"]["checker"], baseline["resident"]["checker"]
            )
            self.assertEqual(report["requested_seconds"], delay)
            self.assertEqual(report["screens"], screens)
            controls = {
                r["accelerator"]: r
                for r in baseline["runs"]
                if r["case"] == "controller"
            }
            self.assertCountEqual(
                [r["accelerator"] for r in report["runs"]], ["kvm", "tcg"]
            )
            for row in report["runs"]:
                with self.subTest(case=name, accel=row["accelerator"]):
                    self.check_retry(row, controls[row["accelerator"]], delay)

    def check_retry(self, row, control, delay):
        self.check_boot(row)
        self.assertTrue(row["boot_next_consumed"])
        self.assertEqual(row["case"], "read-error")
        for key in ("connections", "failed_scans", "publications", "final", "reopened"):
            self.assertEqual(row[key], control[key])
        expected = control["events"][:-1] + ["uncertain", "reading", "verified"]
        self.assertEqual(row["events"], expected)
        if delay:
            self.assertGreaterEqual(row["seconds_to_first_miss"], delay)
        else:
            self.assertNotIn("seconds_to_first_miss", row)
        self.assertEqual(
            row["observed"],
            [
                ["sunrise", "Readback unavailable    /    Result unknown"],
                ["sunrise", "Earlier revision verified  /  Current edits in RAM"],
            ],
        )
        self.assertEqual(row["reads"], [1, 1])
        readback.replay_live(row["attempts"], 3)
        program = control["attempts"][0]["reads"][0]["sha256"]
        replies = []
        for step in row["attempts"]:
            self.assertEqual(step["source"], "declared")
            (read,) = step["reads"]
            self.assertEqual(read["requested"], 512)
            self.assertEqual(read["sha256"], program)
            replies.append(
                (read["errno"], read["returned"], read["charged"], step["forwarded"])
            )
        self.assertEqual(replies, [(errno.EIO, 0, None, False), (None, 3, 512, True)])
