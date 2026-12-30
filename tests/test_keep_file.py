"""Offline checks for the signed EFI notebook and its independent reader."""

import json
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from bench.keep_file import build, reader
from bench.keep_media import witness
from tools import kloc, portable, x86_media
from tools.boot_cycle import build as slots

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench/results/keep-file"
ID = bytes(range(16))
BINDING = bytes(range(32))
WRITER = "0102030405060708"


class Adapter(unittest.TestCase):
    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_selector_path_marker_and_write_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "adapter"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-O2",
                    "-Iworlds/portable",
                    "-Igate/x86/portable",
                    "-Igate/x86",
                    "tests/native/keep_file.c",
                    "gate/x86/portable/bus.c",
                    "-o",
                    binary,
                ],
                check=True,
                cwd=ROOT,
            )
            subprocess.run([binary], check=True, timeout=10)

    def test_signed_study_has_no_other_storage_driver(self):
        files = build.sources(ID)
        self.assertLessEqual(
            sum(kloc.native_lines(files.items()).values()), kloc.BUDGETS["stage1"]
        )
        self.assertIn("bench/keep_media/journal.c", files)
        self.assertIn("bench/keep_file/file.c", files)
        self.assertIn("tools/boot_cycle/path.h", files)
        for name in (
            "gate/x86/portable/media.c",
            "gate/x86/portable/discover.c",
            "bench/keep_media/device.c",
            "bench/keep_media/firmware.c",
            "bench/keep_media/finish.h",
            "bench/keep_media/transport.h",
        ):
            self.assertNotIn(name, files)
        self.assertFalse(
            any(p.startswith("bench/keep_file") for p in portable.inputs())
        )
        with self.assertRaises(ValueError):
            build.sources(bytes(16))


class ColdReader(unittest.TestCase):
    def setUp(self):
        self.empty = build.empty(ID, BINDING)
        self.record = witness.record(self.empty, witness.FIRST, WRITER, "sun", 3)
        self.one = witness.put(self.empty, witness.FIRST, self.record)
        self.saved = witness.put(
            self.one,
            witness.REVISION,
            witness.record(self.empty, witness.REVISION, WRITER),
        )

    def read(self, data):
        return reader.recover(data, ID, BINDING)

    def test_markers_size_and_reserved_bytes(self):
        self.assertEqual(self.read(self.empty), reader.Recovery(None, "empty"))
        for data in (
            self.empty[1:],
            self.empty + b"\0",
            build.empty(ID[::-1], BINDING),
            build.empty(ID, BINDING[::-1]),
        ):
            with self.assertRaises(ValueError):
                self.read(data)
        for offset in (
            0,
            8,
            24,
            56,
            512,
            witness.FIRST * 512 - 1,
            len(self.empty) - 512,
            len(self.empty) - 1,
        ):
            data = bytearray(self.empty)
            data[offset] ^= 1
            with self.assertRaises(ValueError):
                self.read(data)
        for identity, binding in (
            (b"", BINDING),
            (ID, bytes(32)),
            (bytes(16), BINDING),
        ):
            with self.assertRaises(ValueError):
                build.empty(identity, binding)

    def test_confirmed_text_needs_an_independent_revision(self):
        self.assertEqual(self.read(self.one).revision, "missing")
        conflict = witness.record(self.empty, witness.REVISION, WRITER, text="moon")
        self.assertEqual(
            self.read(witness.put(self.one, witness.REVISION, conflict)).revision,
            "conflict",
        )
        self.assertEqual(
            self.read(witness.put(self.one, witness.REVISION, self.record)).revision,
            "damaged",
        )
        complete = self.read(self.saved)
        self.assertTrue(complete.complete)
        self.assertEqual(complete.checkpoint, reader.Record(1, WRITER, "sun", "sun", 3))

    def test_interrupted_checkpoint_and_changed_history(self):
        second = witness.record(
            self.empty, witness.SECOND, WRITER, "sunrise", 3, generation=2
        )
        for cut in range(1, 17):
            recovered = self.read(
                witness.put(self.saved, witness.SECOND, second[: cut * 512])
            )
            self.assertEqual(recovered.checkpoint.generation, 1)
            self.assertTrue(recovered.fallback)
            self.assertFalse(recovered.complete)
        final = witness.put(self.saved, witness.SECOND, second)
        self.assertEqual(self.read(final).checkpoint.draft, "sunrise")
        fallback = self.read(witness.put(final, witness.FIRST, bytes(witness.LENGTH)))
        self.assertEqual((fallback.checkpoint.generation, fallback.fallback), (2, True))
        for seq, text in ((4, "sun"), (2, "moon")):
            other = witness.record(
                self.empty,
                witness.SECOND,
                WRITER,
                "sunrise",
                3,
                generation=seq,
                text=text,
            )
            with self.assertRaises(ValueError):
                self.read(witness.put(self.saved, witness.SECOND, other))

    def test_valid_digest_is_insufficient(self):
        # Recompute the digest so each rejection exercises a field check.
        for index, value in (
            (0, 255),
            (16, 96),
            (20, 2),
            (24, 2),
            (28, 0),
            (32, 1),
            (36, 4),
            (48, 9),
            (51, 42),
            (4144, 127),
            (4147, 1),
            (-1, 1),
        ):
            data = bytearray(self.record[:-32])
            data[index] = value
            damaged = bytes(data) + sha256(data).digest()
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.read(witness.put(self.empty, witness.FIRST, damaged))


def first_save(file, writer):
    for s, text, pos, seq in (
        (64, "sun", 3, 1),
        (128, "", 0, 1),
        (96, "sunrise", 3, 2),
    ):
        data = witness.record(file, s, writer, text, pos, generation=seq)
        file = witness.put(file, s, data)
    return file


class Evidence(unittest.TestCase):
    def test_two_cache_policies_and_the_next_boot(self):
        report = json.loads((RESULTS / "ebc21767" / "trial.json").read_bytes())
        self.assertLessEqual(report["build"]["lines"], kloc.BUDGETS["stage1"])
        identity = bytes.fromhex(report["build"]["volume_id"])
        binding = bytes.fromhex(report["binding"])
        blank = build.empty(identity, binding)
        at = report["update_offset"] // 512
        start = at + slots.FILE_SIZE // 512
        self.assertEqual(len(report["runs"]), 4)
        self.assertEqual(len({r["cut"]["original"] for r in report["runs"]}), 1)
        seen = set()
        for run in report["runs"]:
            cut, cold = run["cut"], run["next_boot"]
            cache = cut["cache"]
            seen.add((run["accelerator"], cache))
            lost = cache == "writeback"
            self.assertEqual(cut["trial_pending"], lost)
            self.assertEqual(cut["durable"], cut["original" if lost else "readback"])
            self.assertEqual(cut["durable"], cold["original"])
            self.assertEqual(
                (cold["replayed"], cold["initial_dashboard"], cold["staged_again"]),
                (lost, not lost, not lost),
            )
            self.assertNotEqual(cold["boot"], cut["writer"])
            for phase in (cut, cold):
                self.assertTrue(phase["internal_identical"])
                self.assertEqual(phase["internal_write_or_discard_attempts"], 0)
                self.assertEqual(phase["editor_internal_reads"], 0)
            self.assertEqual(
                (
                    cold["returned_slot"],
                    cold["returned_sequence"],
                    cold["exit_writes"],
                    cold["trial_pending"],
                ),
                (1, 2, 0, False),
            )
            blocks = []
            for key, expected in (
                ("selector_io", [at + 1]),
                ("editor_io", [s + i for s in (64, 128, 96) for i in range(17)]),
            ):
                ops = cut[key]
                writes = [op for op in ops if op[0] == "write"]
                self.assertEqual(len(ops), len(writes) * (1 if lost else 2))
                if not lost:
                    self.assertEqual(ops[1::2], [["flush", 0, 0]] * len(writes))
                addresses = [s + i for _, s, n in writes for i in range(n)]
                blocks.extend(addresses)
                self.assertEqual(
                    [
                        s if key == "selector_io" else s - start
                        for s in addresses
                        if s != x86_media.ROOT_LBA
                    ],
                    expected,
                )
            self.assertEqual(cut["lost_bytes"], 512 * len(blocks) if lost else 0)
            self.assertEqual(cut["usb_write_bytes"], len(blocks) * 512)
            file = first_save(blank, cut["writer"])
            self.assertEqual(sha256(file).hexdigest(), cut["file_readback"])
            if lost:
                file = blank
            self.assertEqual(sha256(file).hexdigest(), cut["file_durable"])
            self.assertEqual(
                asdict(reader.recover(file, identity, binding)), cut["cold_file"]
            )
            if lost:
                self.assertEqual(
                    (cold["recovered"], cold["cursor"], cold["editor_write_bytes"]),
                    ("", 0, 0),
                )
            else:
                self.assertEqual((cold["recovered"], cold["cursor"]), ("sunrise", 3))
                file = witness.put(
                    file,
                    64,
                    witness.record(file, 64, cold["boot"], "sun rise", 4, generation=3),
                )
            self.assertEqual(sha256(file).hexdigest(), cold["file_final"])
            self.assertEqual(
                asdict(reader.recover(file, identity, binding)), cold["saved"]
            )
        self.assertEqual(
            seen,
            {(a, c) for a in ("kvm", "tcg") for c in ("writeback", "writethrough")},
        )

    def test_read_only_controls(self):
        report = json.loads((RESULTS / "ebc21767" / "trial.json").read_bytes())
        cases = (
            "missing",
            "short",
            "identity",
            "selector",
            "footer",
            "reserved",
            "revision",
            "torn",
        )
        seen = []
        for row in report["controls"]:
            seen.append((row["accelerator"], row["case"]))
            self.assertTrue(row["typed"].endswith("xy"))
            self.assertEqual(row["opened"], row["final"])
            self.assertEqual(
                (row["returned_slot"], row["returned_sequence"], row["trial_pending"]),
                (1, 2, False),
            )
            self.assertTrue(row["internal_identical"])
            for key in (
                "editor_write_bytes",
                "editor_internal_reads",
                "internal_write_or_discard_attempts",
                "exit_writes",
            ):
                self.assertEqual(row[key], 0)
        self.assertCountEqual(seen, [(a, c) for a in ("kvm", "tcg") for c in cases])

    def test_sync_from_the_confirmed_dashboard(self):
        from bench.keep_file import flush

        report = json.loads((RESULTS / "06474412" / "trial.json").read_bytes())
        identity = bytes.fromhex(report["build"]["volume_id"])
        binding = bytes.fromhex(report["binding"])
        blank = build.empty(identity, binding)
        cases = {
            "ordinary": (None, []),
            "sync": ([0, 1, 1, 1, 1], ["ok"]),
            "error": ([17, 1, 0, 0, 1], ["error injected, not applied"]),
            "pending": ([39, 0, 0, 0, 1], []),
        }
        seen = []
        for row in report["runs"]:
            case = row["case"]
            seen.append((row["accelerator"], case))
            result, effects = cases[case]
            self.assertTrue(row["internal_identical"] and row["order_unchanged"])
            for key in (
                "service_writes",
                "service_internal_reads",
                "internal_write_or_discard_attempts",
            ):
                self.assertEqual(row[key], 0)
            self.assertEqual(row["flush_replies"], effects)
            if result is None:
                self.assertIsNone(row["dashboard"])
                self.assertIsNone(row["result"])
            else:
                meta = row["dashboard"]
                self.assertEqual(meta["header_sha256"], flush.HEADER)
                self.assertEqual(
                    (meta["receiver"], meta["trial"]),
                    (flush.release.TARGET, flush.VERSION),
                )
                self.assertEqual([row["result"][k] for k in flush.FIELDS], result)
            initial = row["prior_io"]
            self.assertTrue(all(op[0] == "write" for op in initial))
            self.assertEqual(sum(op[2] * 512 for op in initial), row["usb_write_bytes"])
            self.assertEqual(row["usb_write_bytes"], 0 if case == "pending" else 30208)
            saved = case == "sync"
            self.assertEqual(row["lost_bytes"], 0 if saved else row["usb_write_bytes"])
            self.assertEqual(row["lost_writes"], 0 if saved else len(initial))
            self.assertEqual(row["durable"], row["live" if saved else "original"])
            self.assertEqual(row["a_nonempty"], not saved)
            file = blank
            if saved:
                restart = row["restart"]
                self.assertEqual(restart["original"], row["durable"])
                self.assertTrue(restart["dashboard"] and restart["internal_identical"])
                self.assertEqual(
                    (
                        restart["usb_write_bytes"],
                        restart["internal_write_or_discard_attempts"],
                    ),
                    (0, 0),
                )
                file = first_save(blank, row["writer"])
            self.assertEqual(row["final_file"], sha256(file).hexdigest())
            self.assertEqual(
                row["cold"], asdict(reader.recover(file, identity, binding))
            )
        self.assertCountEqual(seen, [(a, c) for a in ("kvm", "tcg") for c in cases])

    def test_sync_rejects_other_receivers_before_building(self):
        from bench.keep_file import flush

        for target, gen in ((flush.release.TARGET, 12), ("unknown", 13)):
            with self.assertRaisesRegex(ValueError, "v0.13.4"):
                flush.template({"receiver": target, "generation": gen})
