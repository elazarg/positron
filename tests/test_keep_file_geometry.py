"""The measured FAT dimensions, a bounded disk, and what actually survived."""

import json
import struct
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from bench.boot_cycle import media
from bench.keep_file import build, reader
from bench.keep_file.geometry import layout
from bench.keep_file.trial import audit, digest, first_save
from bench.keep_media import witness
from harness.devices.faultdisk import DiskError
from tools import kloc
from tools import x86_media as fat
from tools.boot_cycle import build as slots

RESULTS = Path(__file__).resolve().parents[1] / "bench/results"
FOLDER = RESULTS / "keep-file/0bea203f"


class Layout(unittest.TestCase):
    def test_measured_dimensions_and_generated_files(self):
        bank = b"b" * slots.FILE_SIZE
        note = build.empty(bytes(range(16)), bytes(range(32)))
        loader = b"x" * (layout.CLUSTER + 1)
        old, _ = media.image(loader, b"rescue", b"public", bank, notebook=note)
        raw, at = layout.expand(old)
        probe = json.loads(
            (RESULTS / "x86-touch/boot-cycle-physical.json").read_bytes()
        )
        actual = probe["usb_probe"]["readings"]
        geometry = layout.dimensions(raw)
        for name in (
            "disk_blocks",
            "first",
            "partition_blocks",
            "bytes_per_sector",
            "sectors_per_cluster",
            "fats",
            "hidden",
            "sectors",
            "root",
        ):
            self.assertEqual(geometry[name], actual[name], name)
        self.assertEqual(
            geometry, json.loads((FOLDER / "trial.json").read_bytes())["geometry"]
        )
        self.assertEqual(len(raw), fat.IMAGE_BYTES)
        self.assertEqual(raw[440:444], bytes.fromhex("41eb2f04"))
        self.assertEqual(raw[layout.offset(6) : layout.offset(6) + len(loader)], loader)
        self.assertEqual(raw[at : at + len(bank)], bank)
        start = at + len(bank)
        self.assertEqual(raw[start : start + len(note)], note)
        base = fat.ESP_FIRST * 512
        self.assertEqual(raw[base : base + 1536], raw[base + 3072 : base + 4608])
        first = base + layout.RESERVED * 512
        size = layout.FAT_SECTORS * 512
        self.assertEqual(first + size * 2, layout.ROOT)
        self.assertEqual(raw[first : first + size], raw[first + size : layout.ROOT])
        cluster, n = struct.unpack_from("<HI", raw, layout.ENTRY + 26)
        self.assertEqual((n, layout.offset(cluster)), (len(note), start))
        self.assertEqual(
            struct.unpack_from("<5I", raw, first + 4 * cluster),
            (cluster + 1, cluster + 2, cluster + 3, fat.EOC, 0),
        )
        self.assertEqual(
            struct.unpack_from("<II", raw, base + 512 + 488),
            (layout.CLUSTERS - (cluster + 2), cluster + 4),
        )
        # Only this entry's timestamps may differ.
        changed = bytearray(raw)
        changed[layout.ENTRY + 22] ^= 1
        self.assertTrue(audit(raw, changed, start, note, entry=layout.ENTRY))
        changed[layout.ENTRY - 32 + 22] ^= 1
        with self.assertRaisesRegex(ValueError, "Unexpected USB change"):
            audit(raw, changed, start, note, entry=layout.ENTRY)
        with self.assertRaisesRegex(ValueError, "small QEMU"):
            layout.expand(raw)

    def test_virtual_tail_never_expands_the_backing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "disk"
            path.write_bytes(b"a" * 1024)
            disk = layout.LargeDisk(path)
            try:
                self.assertEqual(disk.size, 61504880640)
                disk.write(512, b"b" * 512)
                self.assertEqual(disk.read(512, 1024), b"b" * 512 + bytes(512))
                self.assertEqual(disk.read(disk.size - 512, 512), bytes(512))
                with self.assertRaises(DiskError):
                    disk.read(disk.size - 511, 512)
                with self.assertRaises(DiskError):
                    disk.write(1023, b"xx")
                self.assertEqual(disk.refused, 1)
                self.assertEqual(disk.lose_cache()["bytes"], 512)
                self.assertEqual(path.read_bytes(), b"a" * 1024)
            finally:
                disk.close()


class Evidence(unittest.TestCase):
    folder = FOLDER
    more_cases = ()

    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((cls.folder / "trial.json").read_bytes())
        cls.build = cls.report["build"]
        cls.identity = bytes.fromhex(cls.build["editor"]["volume_id"])
        cls.binding = bytes.fromhex(cls.report["binding"])
        cls.runs = cls.report["runs"]
        cls.controls = cls.report["controls"]

    def test_profiles_and_boot_devices(self):
        other = self.report["small"]
        for key in ("editor", "bank", "startup"):
            self.assertEqual(self.build[key], other[key])
        self.assertNotEqual(self.build["sha256"], other["sha256"])
        self.assertEqual(
            set(self.build["sources"]) - set(other["sources"]),
            {
                "bench/keep_file/geometry/chooser.c",
                "bench/keep_file/geometry/remount.c",
            },
        )
        for part in (self.build, other, self.build["editor"]):
            self.assertTrue(0 < part["lines"] <= kloc.BUDGETS["stage1"])
        for rows, cases in (
            (self.runs, ("cut", "before", "after", "once")),
            (
                self.controls,
                (
                    "sector",
                    "cluster",
                    "large-on-small",
                    "small-on-large",
                    *self.more_cases,
                ),
            ),
        ):
            self.assertCountEqual(
                [(r["accelerator"], r["case"]) for r in rows],
                [(a, c) for a in ("kvm", "tcg") for c in cases],
            )
        for vm in self.runs + self.controls + [r["cold"] for r in self.runs]:
            self.assertTrue(vm["internal_identical"])
            self.assertEqual(vm["internal_write_or_discard_attempts"], 0)
            order = vm["selection"]
            self.assertIsNone(order["next"])
            self.assertEqual(
                order["order"][0] == order["usb"], vm.get("case") != "once"
            )
        for row in self.controls:
            self.assertEqual(row["usb_write_bytes"], 0)
            if row["case"] in ("small-on-large", "large-on-small"):
                self.assertTrue(row["portable_map"])
                self.assertEqual(
                    row["disk_bytes"],
                    layout.SIZE if row["case"] == "small-on-large" else fat.IMAGE_BYTES,
                )

    def test_saved_bytes_and_opened_cursor(self):
        start = (self.report["update_offset"] + slots.FILE_SIZE) // 512
        self.assertEqual(start % layout.SPC, 0)
        for row in self.runs:
            first, second, cold = row["first"], row["second"], row["cold"]
            for visit in row["visits"]:
                self.assertEqual(visit["advertised"], layout.SIZE)
                self.assertEqual(visit["prefix"], fat.IMAGE_BYTES)
                self.assertEqual(visit["tail_writes"], 0)
            self.assertEqual(len(row["visits"]), 2)
            self.assertEqual(row["accelerator"], cold["accelerator"])
            self.assertEqual(row["bank"], self.build["bank"])
            self.assertEqual(row["bank"], cold["bank"])
            self.assertEqual(row["usb_write_bytes"], 29184)
            self.assertEqual(cold["before_selection_writes"], 0)
            self.assertEqual(row["original"], first["before"])
            self.assertEqual(first["live"], first["before_reply"])
            self.assertEqual(first["live"], second["before"])
            self.assertNotEqual(first["live"], second["live"])
            self.assertEqual(second["before_reply"], row["durable"])
            self.assertEqual(row["durable"], cold["original"])
            self.assertNotEqual(row["writer"], cold["boot"])
            case = row["case"]
            survive = first if case == "before" else second
            self.assertEqual(cold["original"], survive["live"])
            self.assertEqual(cold["opened"], survive["saved"])
            self.assertEqual(cold["file_opened"], survive["file"])
            self.assertEqual(row.get("lost_bytes", 0), 9728 if case == "before" else 0)
            self.assertEqual(
                second["sync"],
                {
                    "before": "held before applying",
                    "after": "applied, answer withheld",
                }.get(case, "ok"),
            )
            self.assertEqual(cold["usb_write_bytes"], 9728 if case == "cut" else 0)
            if case == "once":
                self.assertEqual(row["marker"], "")
                self.assertEqual(row["after_r"]["characters"], 7)
                self.assertEqual(row["initial_reads"], row["internal_read_bytes"])
                self.assertEqual(row["initial_options"], row["final_options"])
                self.assertEqual(row["power"]["event"]["event"], "SHUTDOWN")
            note = build.empty(self.identity, self.binding)
            saves = [(first, 64, "sun", 3), (second, 96, "sunrise", 3)]
            if case == "cut":
                saves.append((cold["third"], 64, "sun rise", 4))
            for i, (save, slot, text, cursor) in enumerate(saves):
                writer = row["writer"] if i < 2 else cold["boot"]
                note = witness.put(
                    note,
                    slot,
                    witness.record(note, slot, writer, text, cursor, generation=i + 1),
                )
                if not i:
                    note = witness.put(note, 128, witness.record(note, 128, writer))
                recovered = reader.recover(note, self.identity, self.binding)
                self.assertTrue(recovered.complete)
                self.assertEqual(save["saved"], asdict(recovered))
                self.assertEqual(save["file"], digest(note))
                ok = i != 1 or case not in ("before", "after")
                self.assertEqual(save["reply_ok"], ok)
                self.assertEqual(save["raw_before"], build.SIZE)
                self.assertEqual(save["raw_readback"], build.SIZE if ok else 0)
                self.assertEqual(save["firmware_readback"], save["raw_readback"])
                self.assertEqual(save["firmware_bank"], slots.FILE_SIZE if ok else 0)
                expected = []
                regions = [64, 128] if not i else [slot]
                for loc in regions:
                    for delta, count in [(0, 16), (16, 1)]:
                        expected.extend(
                            [
                                ["write", layout.ROOT // 512, 1],
                                ["write", start + loc + delta, count],
                            ]
                        )
                self.assertEqual(save["writes"], expected)

    def test_loss_of_one_sector_and_the_shared_cluster_are_different(self):
        sources = {row["accelerator"]: row for row in self.runs if row["case"] == "cut"}
        for row in self.controls:
            if row["case"] not in ("sector", "cluster"):
                continue
            run = sources[row["accelerator"]]
            self.assertEqual(row["source"], run["durable"])
            note = first_save(build.empty(self.identity, self.binding), run["writer"])
            cluster = row["case"] == "cluster"
            slot, size = (64, 32768) if cluster else (112, 512)
            self.assertEqual((row["offset"], row["length"]), (slot * 512, size))
            damaged = witness.put(note, slot, bytes(size))
            self.assertEqual(row["file"], digest(damaged))
            revision = reader.decode(damaged[128 * 512 : 145 * 512], 128, self.identity)
            self.assertEqual(revision.confirmed, "sun")
            self.assertEqual(row["revision"], asdict(revision))
            self.assertEqual(row["typed"], row["opened"] + "x")
            self.assertEqual(row["counted"]["media_operations"], 0)
            if cluster:
                self.check_missing(row)
                with self.assertRaisesRegex(ValueError, "No complete checkpoint"):
                    reader.recover(damaged, self.identity, self.binding)
            else:
                self.assertEqual(row["opened"], "sun")
                self.assertEqual(row["state"], witness.SURVIVED)
                self.assertTrue(
                    reader.recover(damaged, self.identity, self.binding).fallback
                )

    def check_missing(self, row):
        self.assertEqual(row["opened"], "")
        self.assertEqual(row["state"], witness.INVALID)


class RevisionOnly(Evidence):
    folder = FOLDER.parent / "3e5e8014"
    more_cases = ("digest", "residue")

    def check_missing(self, row):
        self.assertEqual(row["opened"], "sun")
        self.assertEqual(
            row["state"],
            "Draft missing    /    Unverified revision copied to RAM    /    No writes",
        )

    def test_text_has_no_confirmation_and_no_storage_or_power_authority(self):
        sources = {row["accelerator"]: row for row in self.runs if row["case"] == "cut"}
        for r in self.controls:
            case = r["case"]
            if case not in ("sector", "cluster", *self.more_cases):
                continue
            saved = sources[r["accelerator"]]
            self.assertEqual(r["source"], saved["durable"])
            self.assertEqual(r["after_open_operations"], 0)
            self.assertEqual(r["confirmed_banner"], case == "sector")
            self.assertEqual(
                r["power_prompts"],
                [
                    "Need a checked draft and revision    /    Esc  Back to editor",
                    "Unsaved changes    /    Esc  Back to editor",
                ],
            )
            self.assertEqual(r["cursor"], len(r["opened"]))
            self.assertEqual(r["typed"], r["opened"] + "x")
            self.assertEqual(
                r["counted"],
                {
                    "method": "full",
                    "characters": len(r["typed"]),
                    "media_operations": 0,
                },
            )
            self.assertEqual(r["origin"], saved["writer"] if r["opened"] else None)
            self.assertNotEqual(r["boot"], saved["writer"])
            note = first_save(build.empty(self.identity, self.binding), saved["writer"])
            if case == "sector":
                continue
            damaged = bytearray(witness.put(note, 64, bytes(32768)))
            pos = {"residue": 64 * 512, "digest": 145 * 512 - 1}.get(case)
            self.assertEqual(r["flip"], pos)
            if pos is not None:
                damaged[pos] ^= 1
                self.assertEqual(r["state"], witness.INVALID)
                self.assertEqual(r["opened"], "")
            self.assertEqual(r["file"], digest(damaged))
            candidate = reader.lone_revision(damaged, self.identity, self.binding)
            if case == "cluster":
                self.assertEqual(
                    candidate, reader.Record(1, saved["writer"], "sun", "", 0)
                )
            else:
                self.assertIsNone(candidate)

    def test_rejects_ambiguous_or_unbound_text(self):
        writer = "1234567890ABCDEF"
        empty = build.empty(self.identity, self.binding)
        self.assertIsNone(reader.lone_revision(empty, self.identity, self.binding))
        record = witness.record(empty, 128, writer, text="first\nlast")
        data = witness.put(empty, 128, record)
        candidate = reader.lone_revision(data, self.identity, self.binding)
        self.assertEqual(candidate, reader.Record(1, writer, "first\nlast", "", 0))
        self.assertIsNone(reader.lone_revision(data, bytes(range(16)), self.binding))
        self.assertIsNone(reader.lone_revision(data, self.identity, bytes(range(32))))
        for pos in (
            0,
            512,
            64 * 512,
            96 * 512,
            128 * 512,
            145 * 512 - 1,
            len(data) - 1,
        ):
            changed = bytearray(data)
            changed[pos] ^= 1
            self.assertIsNone(
                reader.lone_revision(changed, self.identity, self.binding), pos
            )
