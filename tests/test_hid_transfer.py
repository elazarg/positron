"""Tests of the report-format experiments. No input from the host's devices."""

import json
import os
import shutil
import struct
import tempfile
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from bench.hid import binding, corpus, diversity, models, synthetic, transfer, usb
from bench.hid import firmware as fw

DATA = transfer.DATA
SEEDS = (137, 269, 419, 593, 20261221, 20261222, 20261223, 20261224)


def evidence(seed):
    return json.loads((DATA / f"synthetic-{seed}.json").read_bytes())


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (DATA / "fields.jsonl").read_bytes()
        cls.examples = transfer.load(cls.raw)
        (cls.target,) = (r for r in cls.examples if r.device == corpus.PREDATOR)

    def test_recorded_predictions_and_negatives_replay(self):
        replay = transfer.evaluate(self.raw)
        self.assertEqual(
            json.loads(json.dumps(replay)),
            json.loads((DATA / "transfer.json").read_bytes()),
        )
        self.assertEqual(
            replay["devices"], {"pad": 13, "screen": 89, "mouse": 6, "game": 3}
        )
        self.assertEqual(
            replay["one_source"]["to_predator"][corpus.THINKPAD], [28, 0, 0]
        )
        self.assertEqual(replay["swapped_tip_confidence"], [18, 10, 0])
        self.assertEqual(replay["folds"]["prefix"]["pads"]["exact"], 0)

    def test_scramble_all_target_labels_before_prediction(self):
        donors = transfer.fold(self.examples, self.target, {"pad"}, lambda r: r.size)
        self.assertTrue(all(r.size < self.target.size for r in donors))
        empty = replace(
            self.target, device="?", number=99, domain="?", labels=(0,) * 28
        )
        result = transfer.trial(donors, empty)
        self.assertEqual(result["predictions"], self.target.labels)
        self.assertEqual(result["counts"], [0, 28, 0])

    def test_remove_every_report_of_an_excluded_source(self):
        other = replace(self.target, device="twin", number=7)
        secondary = replace(
            other, number=2, size=80, signals=other.signals[:1], labels=other.labels[:1]
        )
        examples = [
            self.target,
            other,
            secondary,
            replace(secondary, device="survivor"),
        ]
        self.assertEqual(
            transfer.fold(examples, self.target, {"pad"}, lambda r: r.layout),
            examples[-1:],
        )

    def test_repetition_cannot_outvote_disagreement(self):
        changed = replace(self.target, labels=(99, *self.target.labels[1:]))
        result = transfer.trial([self.target] * 99 + [changed], self.target)
        self.assertIsNone(result["predictions"][0])

    def test_corpus_literals_only_and_reject_corrupt_fields(self):
        data = b"""
raise RuntimeError("should never run")
class TestOne:
    def example(self):
        use(rdesc="01 02")
class Mouse:
    report_descriptor = [0x03, 4]
"""
        self.assertEqual(
            list(corpus.examples(data)),
            [("TestOne", b"\x01\x02"), ("Mouse", b"\x03\x04")],
        )
        for fields in (
            [[7, 1, 0, 1, 0, 0]],
            [[8, 9, 0, 1, 0, 0]],
            [[8, 1, 3, 1, 0, 0]],
            [[8, 1, 0, 1, 0, 4]] * 2,
        ):
            with self.assertRaises(ValueError):
                transfer.load(json.dumps(["fixture", "pad", 3, 2, fields]))
        with self.assertRaises(ValueError):
            transfer.load(self.raw + self.raw)


class SensorTests(unittest.TestCase):
    def test_no_five_contact_example_in_synthetic_training(self):
        pads = [models.generated("pad", i, 137) for i in range(1024)]
        donors = diversity.expand(pads, budget=sum(len(r.labels) for r in pads))
        self.assertEqual(len(donors), 630)
        self.assertEqual(sum(len(r.labels) for r in donors), 8190)
        self.assertEqual({r.labels.count(fw.X) for r in donors}, {1, 2, 3})
        with self.assertRaises(ValueError):
            diversity.repeat(pads[0], 5)
        with self.assertRaises(ValueError):
            diversity.repeat(models.generated("stick", 0, 137), 2)

    def test_layout_split_and_identical_program_under_different_stimuli(self):
        known = [
            r
            for r in transfer.load((DATA / "fields.jsonl").read_bytes())
            if r.domain == "pad"
        ]
        cases = synthetic.banks(137, 32, known)
        train = {r.layout for f in models.TRAIN for r in cases[f]}
        self.assertTrue(
            train.isdisjoint(
                r.layout for f in ("known", *models.CHALLENGES) for r in cases[f]
            )
        )
        first, second = (cases[f][0] for f in models.SWITCH)
        self.assertEqual(
            fw.image([first], debounce=True), fw.image([second], debounce=True)
        )
        self.assertNotEqual(fw.image([first], debounce=True), fw.image([first]))
        self.assertNotEqual(
            list(models.samples(first, 137)), list(models.samples(second, 137))
        )
        with self.assertRaises(ValueError):
            synthetic.banks(137, 32, cases["stick"])
        with self.assertRaises(ValueError):
            synthetic.banks(137, 0, known)

    def test_no_complete_binding_with_ambiguous_or_absent_evidence(self):
        x, y, b = (11, 0, 0, 0), (0, 11, 0, 0), (0, 0, 8, 0)
        train = binding.fit([((x, y, b), models.ROLES)])
        for learner in (binding.peak, binding.rule, train):
            self.assertEqual(binding.bind(learner, [b, x, y]), (1, 2, 0))
            for evidence in ([x, y], [x, y, b, b], [x, x, b]):
                self.assertIsNone(binding.bind(learner, evidence))
        self.assertIsNone(binding.fit([((x, x), (fw.X, fw.Y))])(x))
        self.assertIsNone(train((5, 5, 0, 0)))
        self.assertIsNone(binding.peak((5, 5, 0, 0)))
        self.assertIsNone(binding.peak((0, 0, 0, 11)))

    def test_only_48_calibration_frames_are_admissible(self):
        for length in (synthetic.HISTORY - 1, synthetic.SERIES):
            with self.assertRaises(ValueError):
                tuple(models.observations([(8, 8)], bytes(length)))
        # Differences at cue boundaries alone carry no evidence.
        raw = b"".join(
            bytes([i // models.BLOCK]) * fw.STRIDE for i in range(models.CALIBRATE)
        )
        self.assertEqual(list(models.observations([(8, 8)], raw)), [(0, 0, 0, 0)])

    def test_code_geometry_and_program_limits(self):
        r = models.generated("pad", 0, 1)
        for invalid in (
            replace(r, number=0),
            replace(r, size=65),
            replace(r, size=1),
            replace(r, labels=(999,) + r.labels[1:]),
            replace(r, signals=((8, 1, 0, 2, 0),) + r.signals[1:]),
        ):
            with self.assertRaises(ValueError):
                fw.compile_loop(invalid)
        for invalid_batch in ([], [r] * (fw.BATCH + 1)):
            with self.assertRaises(ValueError):
                fw.image(invalid_batch)

    def test_oracle_checks_padding_and_negative_delta(self):
        r = models.generated("mouse", 0, 137)
        values = [0] * 32
        values[29] = -1
        raw = fw.INPUT.pack(*values) * fw.FRAMES
        frame = models.expected(r, 0, values)
        start, width = r.layout[r.labels.index(fw.X)]
        self.assertEqual(
            (int.from_bytes(frame, "little") >> start) & ((1 << width) - 1),
            (1 << width) - 1,
        )
        packet = frame * fw.FRAMES
        models.check(r, raw, packet)
        for bad in (
            packet[:-1],
            packet[:-1] + b"\x01",
            packet[:101] + b"\xff" + packet[102:],
        ):
            with self.assertRaises(ValueError):
                models.check(r, raw, bad)

    def test_full_evidence_and_fresh_comparison(self):
        total = 0
        checks = json.loads((DATA / "checks.json").read_bytes())["runs"]
        self.assertEqual(tuple(r["seed"] for r in checks), SEEDS)
        for seed in SEEDS:
            result = evidence(seed)
            total += result["reports"]
            digest = sha256((DATA / f"synthetic-{seed}.json").read_bytes()).hexdigest()
            self.assertEqual(digest, checks[SEEDS.index(seed)]["score_sha256"])
            static = result["layout_transfer"]
            self.assertEqual(static["single"]["predator"], [24, 0, 4])
            self.assertEqual(static["matched_labels"]["predator"], [28, 0, 0])
            self.assertEqual(static["single"]["exact"], 4)
            for label in ("matched_labels", "multiple", "fixed_template"):
                self.assertEqual(static[label]["exact"], 11)
            self.assertEqual(
                result["fields_sha256"],
                sha256((DATA / "fields.jsonl").read_bytes()).hexdigest(),
            )
            banks = result["banks"]
            self.assertEqual(
                banks["rapid"]["batches"][0]["device.bin"],
                banks["held"]["batches"][0]["device.bin"],
            )
            for method in ("mouse-1024", "stick-1024", "pad-1024", "pooled", "peak"):
                s = result["scores"][method]
                self.assertEqual(s["known"]["prediction"], [3, 4, 27])
                self.assertEqual(s["known"]["absent"], 1)
                self.assertEqual(s["known"]["false_binding"], 0)
                self.assertEqual(s["known"]["future_exact"], 12)
                self.assertEqual(
                    s["packed"]["future_exact"], 1023 if seed == 20261222 else 1024
                )
                self.assertEqual(s["packed"]["wrong"], 0)
                for case in ("silent", "twin", "rapid"):
                    self.assertEqual(s[case]["unknown"], 64)
                self.assertEqual(s["crossed"]["wrong"], 64)
                self.assertEqual(s["crossed"]["future_exact"], 0)
                self.assertEqual(s["held"]["future_exact"], 64)
        self.assertEqual(total, 2267648)


class IndependentMouseTests(unittest.TestCase):
    def test_replay_and_change_one_unseen_packet(self):
        for a in ("kvm", "tcg"):
            raw = (DATA / f"usb-{a}.json").read_bytes()
            doc = json.loads(raw)
            self.assertEqual(doc["accelerator"], a)
            trial = usb.load(raw)
            score = usb.grade(trial, binding.peak)
            self.assertEqual(score, evidence(137)["independent_mouse"]["peak"][a])
            self.assertEqual(score["offsets"], [8, 16, 0])
            self.assertEqual(score["future_matches"], 16)
            doc["reports"][-1] = "01000000"
            changed = usb.load(json.dumps(doc).encode())
            self.assertEqual(changed[1], trial[1])
            self.assertEqual(usb.grade(changed, binding.peak)["future_matches"], 15)
            doc["events"][0][0] *= -1
            with self.assertRaises(ValueError):
                usb.load(json.dumps(doc).encode())

    def test_interrupt_completions_only(self):
        data = bytearray(24 + 16 + 68)
        data[:4] = bytes.fromhex("d4c3b2a1")
        struct.pack_into("<I", data, 20, 220)
        struct.pack_into("<II", data, 32, 68, 68)
        data[48:51] = b"C\x01\x81"
        struct.pack_into("<iII", data, 68, 0, 4, 68)
        self.assertEqual(list(usb.responses(data)), [bytes(4)])
        for bad in (data[:18], data[:-1], data + b"\0"):
            with self.assertRaises(ValueError):
                list(usb.responses(bad))
        data[48] = ord("S")
        self.assertFalse(list(usb.responses(data)))


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(
    os.name == "posix" and shutil.which("qemu-system-riscv32"), "requires RV32 QEMU"
)
class MachineCodeTests(unittest.TestCase):
    def test_reproduce_full_seed_including_ambiguous_axis(self):
        self.assertEqual(
            json.loads(json.dumps(synthetic.run(seed=20261222))), evidence(20261222)
        )

    def test_raw_export_matches_hashes_and_preserves_prior_files(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "devices"
            run = synthetic.run(count=8, export=out)
            for group, v in run["banks"].items():
                folder = out / (group + "-0")
                for name, digest in v["batches"][0].items():
                    self.assertEqual(
                        sha256((folder / name).read_bytes()).hexdigest(), digest
                    )
                self.assertEqual(
                    (folder / "reports.bin").stat().st_size,
                    v["devices"] * synthetic.SERIES,
                )
            with self.assertRaises(FileExistsError):
                synthetic.run(count=8, export=out)
