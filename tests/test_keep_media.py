"""Recheck the USB checkpoint owner, transport and archived power cuts offline."""

import json
import platform
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from bench.keep_media import build, witness
from tools import kloc

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "bench/results/keep-media"


class Native(unittest.TestCase):
    def compile_test(self, name, extra):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "test"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-Iworlds/portable",
                    "-Igate/x86/portable",
                    f"tests/native/{name}.c",
                    *extra,
                    "-o",
                    exe,
                ],
                cwd=ROOT,
                check=True,
            )
            subprocess.run([exe], check=True, timeout=10)

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_every_sector_boundary_and_invalid_records(self):
        self.compile_test(
            "keep_media", ["worlds/portable/keep.c", "gate/x86/portable/checksum.c"]
        )

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    def test_wrong_owner_replaced_header_and_failed_commands(self):
        self.compile_test("keep_media_usb", ["gate/x86/portable/bus.c"])

    @unittest.skipUnless(shutil.which("cc"), "C compiler")
    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64"), "x86-64 CPUID"
    )
    def test_edit_during_storage_and_repaint_before_next_save(self):
        self.compile_test(
            "keep_media_ui",
            [
                "worlds/portable/keep.c",
                "worlds/portable/desktop.c",
                "gate/x86/portable/bus.c",
                "bench/keep_media/worker/worker.c",
            ],
        )

    def test_build_budget_and_live_kit_separation(self):
        for direct in (True, False):
            sources = build.sources(bytes(range(16)), direct)
            lines = sum(kloc.native_lines(sources.items()).values())
            self.assertLessEqual(lines, kloc.BUDGETS["stage1"])
            self.assertIn("worlds/portable/keep.c", sources)
            self.assertIn("worlds/portable/desktop.c", sources)
            self.assertNotIn("gate/x86/portable/discover.c", sources)
            self.assertIn("gate/x86/portable/media.c", sources)
            self.assertIn("pins.c", sources)
            self.assertEqual("bench/keep_media/firmware.c" in sources, not direct)
            self.assertEqual("bench/keep_media/device.c" in sources, direct)
            self.assertEqual("bench/keep_media/transport.h" in sources, direct)
        self.assertFalse(
            any(n.startswith("bench/keep_media/") for n in build.portable.inputs())
        )
        with self.assertRaises(ValueError):
            build.sources(bytes(16))


class Evidence(unittest.TestCase):
    def test_draft_and_cursor_across_display_modes(self):
        modes = [
            ((1280, 800), (640, 400), 2, "sunrise", 3, [64, 128, 96]),
            ((1920, 1080), (640, 360), 3, "sun rise", 4, [64]),
            ((1920, 1200), (640, 400), 3, "sun rises", 9, [96]),
            ((1024, 768), (960, 600), 1, "sun rises", 9, []),
        ]
        for accel in ("kvm", "tcg"):
            path = RESULTS / "023594f8" / f"{accel}.json"
            trial = json.loads(path.read_bytes())
            self.assertEqual(trial["accelerator"], accel)
            self.assertLessEqual(trial["build"]["lines"], kloc.BUDGETS["stage1"])
            header = b"USBNOTE1" + bytes.fromhex(trial["build"]["volume_id"])
            volume = header.ljust(build.VOLUME, b"\0")
            writer, draft, cursor, seq = None, "", 0, 1
            self.assertEqual(len({b["opened"]["boot"] for b in trial["boots"]}), 4)
            for row, (pixels, canvas, scale, text, pos, slots) in zip(
                trial["boots"], modes, strict=True
            ):
                opened = row["opened"]
                self.assertEqual(row["case"], f"{pixels[0]}x{pixels[1]}")
                self.assertEqual(
                    (opened["pixels"], opened["canvas"], opened["scale"]),
                    (list(pixels), list(canvas), scale),
                )
                self.assertEqual(
                    (opened["origin"], opened["draft"], opened["cursor"]),
                    (writer, draft, cursor),
                )
                self.assertEqual(
                    (row["draft"], row["cursor"], row["count"]), (text, pos, len(text))
                )
                self.assertEqual(
                    row["shutdown"],
                    {"event": "SHUTDOWN", "guest": True, "reason": "guest-shutdown"},
                )
                writes = []
                for slot in slots:
                    writer = opened["boot"]
                    writes.extend([["write", slot, 16], ["write", slot + 16, 1]])
                    if slot == witness.REVISION:
                        data = witness.record(volume, slot, writer)
                    else:
                        draft, cursor = ("sun", 3) if seq == 1 else (text, pos)
                        data = witness.record(
                            volume, slot, writer, draft, cursor, generation=seq
                        )
                        seq += 1
                    volume = witness.put(volume, slot, data)
                self.assertEqual([op for op in row["io"] if op[0] == "write"], writes)
                self.assertEqual((row["writes"], row["cache_lost"]), (len(writes), 0))
                self.assertEqual(sha256(volume).hexdigest(), row["disk_sha256"])

    def test_reconnection_compares_history_before_accepting_another_save(self):
        folder = RESULTS / "63885ba7"
        expected_reads = [0, 64, 0, 96, 0, 128]
        reads = [["read", s, 17 if s else 1] for s in expected_reads]
        marker = reads[0]
        sync = ["flush", 0, 0]
        rejected = {"marker": 1, "revision": 6, "different": 4, "unreadable": 4}
        for accel in ("kvm", "tcg"):
            for prefix in ("before", "after"):
                old = prefix == "before"
                trial = json.loads((folder / f"{prefix}-{accel}.json").read_bytes())
                self.assertEqual(
                    (trial["accelerator"], trial["control"], trial["i8042"]),
                    (accel, old, False),
                )
                self.assertLessEqual(trial["build"]["lines"], kloc.BUDGETS["stage1"])
                cases = ["read", "flush", "prefix"]
                if not old:
                    cases.extend(rejected)
                    cases.append("twice")
                self.assertEqual(len(trial["boots"]), 2 * len(cases))
                header = b"USBNOTE1" + bytes.fromhex(trial["build"]["volume_id"])
                volume = header.ljust(build.VOLUME, b"\0")
                for i, name in enumerate(cases):
                    start, cold = trial["boots"][2 * i : 2 * i + 2]
                    self.assertEqual(
                        (start["case"], cold["case"]), (name, name + "-restart")
                    )
                    writer = start["writer"]
                    self.assertNotEqual(writer, cold["reader"])
                    advanced = name in ("flush", "different", "twice")
                    if name == "twice":
                        self.assertEqual(start["first_probe"], expected_reads)
                        self.assertEqual(start["unsaved_checks"], 2)
                    self.assertEqual(
                        (start["draft"], start["cursor"]), ("sun xyrise", 6)
                    )
                    self.assertEqual(start["probe"], [] if old else expected_reads)
                    writes = [r[1] for r in start["io"] if r[0] == "write"]
                    attempted = (
                        [64, 80] if advanced else [64] if name == "prefix" else []
                    )
                    resumed = [] if old else [96, 112] if advanced else [64, 80]
                    self.assertEqual(start["resumed_writes"], resumed)
                    self.assertEqual(cold["io"], [marker, *reads])
                    self.assertEqual(start["writes"], len(writes))
                    self.assertEqual(
                        writes, [64, 80, 128, 144, 96, 112, *attempted, *resumed]
                    )
                    self.assertEqual(
                        cold["writes"] + cold["cache_lost"] + start["cache_lost"], 0
                    )
                    delayed = [op for op in start["io"] if len(op) > 3]
                    fault = (
                        ["flush", 0, 0]
                        if advanced
                        else ["write", 64, 16]
                        if name == "prefix"
                        else ["read", 64, 17]
                    )
                    seconds = 0.8 if name == "prefix" else 1.1
                    expected = [[*fault, f"applied, answered {seconds} s late"]]
                    if not old:
                        last = [*reads[-1], "applied, answered 0.55 s late"]
                        expected.append(last)
                        # Independently match the F5 check, F4 journal check,
                        # synchronized write and readback against the raw log.
                        suffix = [
                            *reads[:-1],
                            last,
                            *reads[:4],
                            marker,
                            sync,
                            ["write", resumed[0], 16],
                            sync,
                            marker,
                            ["write", resumed[1], 1],
                            sync,
                            marker,
                            ["read", resumed[0], 17],
                        ]
                        self.assertEqual(start["io"][-len(suffix) :], suffix)
                    self.assertEqual(delayed, expected)

                    disk = witness.put(
                        volume, 64, witness.record(volume, 64, writer, "sun", 3)
                    )
                    disk = witness.put(disk, 128, witness.record(disk, 128, writer))
                    disk = witness.put(
                        disk,
                        96,
                        witness.record(disk, 96, writer, "sunrise", 3, generation=2),
                    )
                    if attempted:
                        data = witness.record(
                            disk, 64, writer, "sun rise", 4, generation=3
                        )
                        disk = witness.put(disk, 64, data if advanced else data[:8192])
                    self.assertEqual(start["retained"], sha256(disk).hexdigest())
                    if name in rejected:
                        other = disk
                        if name == "marker":
                            other = bytearray(disk)
                            other[8] ^= 1
                        if name == "revision":
                            other = witness.put(
                                disk, 128, witness.record(disk, 128, writer, text="sky")
                            )
                        if name == "different":
                            data = witness.record(
                                disk, 64, writer, "sun rise", 3, generation=3
                            )
                            other = witness.put(disk, 64, data)
                        self.assertEqual(
                            start["rejected"],
                            {
                                "writes": 0,
                                "sectors": expected_reads[: rejected[name]],
                                "last_read": "error injected, not applied"
                                if name == "unreadable"
                                else "ok",
                                "disk_sha256": sha256(other).hexdigest(),
                            },
                        )
                    else:
                        self.assertIsNone(start["rejected"])
                    text, cursor = ("sun rise", 4) if advanced else ("sunrise", 3)
                    if not old:
                        text, cursor = "sun xyrise", 6
                        data = witness.record(
                            disk,
                            resumed[0],
                            writer,
                            text,
                            cursor,
                            generation=4 if advanced else 3,
                        )
                        disk = witness.put(disk, resumed[0], data)
                    self.assertEqual(
                        (cold["recovered"], cold["cursor"], cold["confirmed"]),
                        (text, cursor, "sun"),
                    )
                    self.assertEqual(start["disk_sha256"], sha256(disk).hexdigest())
                    self.assertEqual(start["disk_sha256"], cold["disk_sha256"])

    def test_typing_and_the_snapshot_at_confirmation(self):
        folder = RESULTS / "88aa6ec3"
        keys = "abcdefghijklmnopqrstuvwxyz012345"
        cases = {
            "fast": ([], 0, (32, 32)),
            "first": (["read"] * 8, 0.55, (13, 12)),
            "later": (["read"] * 8, 0.55, (13, 13)),
            "write": (["flush", "write", "flush", "write", "flush"], 0.55, (21, 21)),
            "within": (["read"], 0.8, (32, 32)),
            "overdue": (["read"], 1.1, (31, 31)),
            "late-sync": (["flush"], 1.1, (31, 31)),
            "unplug": (["read"], 0.8, (30, 30)),
        }
        for accel in ("kvm", "tcg"):
            for prefix in ("before", "after"):
                trial = json.loads((folder / f"{prefix}-{accel}.json").read_bytes())
                old = prefix == "before"
                self.assertEqual((trial["accelerator"], trial["control"]), (accel, old))
                self.assertEqual(
                    (trial["keys"], trial["period_ms"], trial["i8042"]),
                    (keys, 125, False),
                )
                self.assertEqual(len(trial["boots"]), len(cases) * 2)
                self.assertLessEqual(trial["build"]["lines"], kloc.BUDGETS["stage1"])
                header = b"USBNOTE1" + bytes.fromhex(trial["build"]["volume_id"])
                for i, name in enumerate(cases):
                    operations, delay, before = cases[name]
                    start, cold = trial["boots"][i * 2 : i * 2 + 2]
                    self.assertEqual(
                        (start["case"], cold["case"]), (name, name + "-restart")
                    )
                    times = start["key_ms"]
                    self.assertEqual(len(times), len(keys))
                    self.assertTrue(all(a < b for a, b in pairwise(times)))
                    draft = "sun" if name == "first" else "sunrise"
                    self.assertTrue(start["draft"].startswith(draft))
                    self.assertTrue(start["draft"].endswith("-"))
                    typed = start["draft"][len(draft) : -1]
                    self.assertEqual(typed, "".join(k for k in keys if k in typed))
                    expected = before[0 if accel == "kvm" else 1] if old else len(keys)
                    self.assertEqual(len(typed), expected)
                    if name in ("first", "later", "write"):
                        self.assertTrue(start["waiting"])
                        if old:
                            self.assertEqual(start["halfway"], draft)
                        else:
                            self.assertTrue(
                                (draft + keys[:16]).startswith(start["halfway"])
                            )
                            self.assertGreater(len(start["halfway"]), len(draft))
                    delayed = [op for op in start["io"] if len(op) == 4]
                    self.assertEqual(
                        [(op[0], op[-1]) for op in delayed],
                        [
                            (op, f"applied, answered {delay} s late")
                            for op in operations
                        ],
                    )
                    stopped = name == "unplug" or (
                        not old and name in ("overdue", "late-sync")
                    )
                    self.assertEqual(start["removed"], name == "unplug")
                    self.assertEqual(
                        start["status"],
                        "Storage stopped    /    Edits in RAM"
                        if stopped
                        else witness.EARLIER,
                    )
                    saved = (
                        "sun"
                        if name in ("first", "unplug")
                        or (name == "overdue" and not old)
                        else "sunrise"
                    )
                    self.assertEqual(
                        (cold["recovered"], cold["cursor"], cold["confirmed"]),
                        (saved, len(saved), "sun"),
                    )
                    writer = start["writer"]
                    self.assertNotEqual(writer, cold["reader"])
                    self.assertEqual(start["cache_lost"] + cold["cache_lost"], 0)
                    self.assertEqual(
                        (start["writes"], cold["writes"]),
                        (4 if saved == "sun" else 6, 0),
                    )
                    disk = header.ljust(build.VOLUME, b"\0")
                    disk = witness.put(
                        disk, 64, witness.record(disk, 64, writer, "sun", 3)
                    )
                    disk = witness.put(disk, 128, witness.record(disk, 128, writer))
                    if saved == "sunrise":
                        data = witness.record(disk, 96, writer, saved, 7, generation=2)
                        disk = witness.put(disk, 96, data)
                    self.assertEqual(sha256(disk).hexdigest(), start["disk_sha256"])
                    self.assertEqual(cold["disk_sha256"], start["disk_sha256"])

    def test_input_survives_storage_removal(self):
        for accel in ("kvm", "tcg"):
            trial = json.loads((RESULTS / "4ed5bec5" / f"{accel}.json").read_bytes())
            self.assertEqual(trial["accelerator"], accel)
            self.assertFalse(trial["devices"]["i8042"])
            self.assertEqual(
                trial["devices"]["ports"], ["boot", "workspace", "usb-kbd", "usb-mouse"]
            )
            self.assertEqual(len(trial["boots"]), 6)
            build_info = trial["build"]
            for image in (build_info, build_info["mouse"]):
                self.assertLessEqual(image["lines"], kloc.BUDGETS["stage1"])
            volume = (b"USBNOTE1" + bytes.fromhex(build_info["volume_id"])).ljust(
                build.VOLUME, b"\0"
            )
            for i, (name, delayed, writes) in enumerate(
                (
                    ("read", ["read", 64, 17], 6),
                    ("prefix", ["write", 64, 16], 7),
                    ("tail", ["write", 80, 1], 8),
                )
            ):
                live, cold = trial["boots"][i * 2 : i * 2 + 2]
                self.assertEqual(
                    (live["case"], cold["case"]), (name, name + "-restart")
                )
                self.assertEqual((live["writes"], cold["writes"]), (writes, 0))
                self.assertEqual(
                    live["io"][-2], [*delayed, "applied, answered 0.8 s late"]
                )
                self.assertEqual(live["io"][-1], ["flush", 0, 0])
                stop = live["unplug"]
                self.assertEqual(
                    (stop["event"], stop["device"]), ("DEVICE_DELETED", "workspace")
                )
                self.assertLess(stop["key_ms"], stop["request_ms"])
                self.assertLess(stop["request_ms"], stop["delay_ms"])
                self.assertLessEqual(stop["deleted_ms"], stop["edit_seen_ms"])
                self.assertEqual(
                    (live["draft"], live["mouse_counts"]), ("sun xyzrise", [7, 11])
                )
                text = "sun rise" if name == "tail" else "sunrise"
                self.assertEqual(
                    (cold["recovered"], cold["confirmed"], cold["mouse_counts"]),
                    (text, "sun", [len(text)]),
                )
                self.assertTrue(cold["shutdown"]["guest"])
                self.assertEqual(cold["shutdown"]["reason"], "guest-shutdown")
                writer = live["writer"]
                self.assertNotEqual(writer, cold["reader"])
                disk = witness.put(
                    volume, 64, witness.record(volume, 64, writer, "sun", 3)
                )
                disk = witness.put(
                    disk,
                    96,
                    witness.record(volume, 96, writer, "sunrise", 3, generation=2),
                )
                disk = witness.put(disk, 128, witness.record(volume, 128, writer))
                if name != "read":
                    third = witness.record(
                        volume, 64, writer, "sun rise", 4, generation=3
                    )
                    disk = witness.put(
                        disk, 64, third if name == "tail" else third[:8192]
                    )
                self.assertEqual(sha256(disk).hexdigest(), live["disk_sha256"])
                self.assertEqual(live["disk_sha256"], cold["disk_sha256"])

    def test_guest_power_requests_and_last_storage_checks(self):
        header = ["read", 0, 1]
        final_reads = [
            item for slot in (64, 96, 128) for item in (header, ["read", slot, 17])
        ]
        sync = ["flush", 0, 0]
        for accel in ("kvm", "tcg"):
            path = RESULTS / "fe81d9ce" / f"{accel}.json"
            trial = json.loads(path.read_bytes())
            self.assertEqual(trial["accelerator"], accel)
            self.assertLessEqual(trial["build"]["lines"], kloc.BUDGETS["stage1"])
            live, cold = trial["boots"]
            self.assertEqual(len({live["writer"], live["second"], cold["reader"]}), 3)
            self.assertEqual(
                live["events"],
                [
                    {"event": "RESET", "guest": True, "reason": "guest-reset"},
                    {"event": "SHUTDOWN", "guest": True, "reason": "guest-shutdown"},
                ],
            )
            self.assertEqual(
                (live["dirty_operations"], live["cancel_operations"]), (0, 0)
            )
            self.assertEqual((live["cache_lost"], cold["cache_lost"]), (0, 0))
            self.assertEqual((live["writes"], cold["writes"]), (8, 0))
            ops = live["io"]
            failed = [i for i, op in enumerate(ops) if len(op) > 3]
            self.assertEqual(len(failed), 2)
            for i, request in zip(failed, [final_reads[-1], sync], strict=True):
                self.assertEqual(ops[i], [*request, "error injected, not applied"])
                self.assertEqual(ops[i + 1 : i + 9], [*final_reads, header, sync])
            self.assertEqual(cold["io"], [header, *final_reads, header])
            self.assertEqual(
                (cold["recovered"], cold["cursor"], cold["confirmed"]),
                ("sun rise", 4, "sun"),
            )
            disk = (b"USBNOTE1" + bytes.fromhex(trial["build"]["volume_id"])).ljust(
                build.VOLUME, b"\0"
            )
            for sector, owner, text, cursor, seq in (
                (64, live["second"], "sun rise", 4, 3),
                (96, live["writer"], "sunrise", 3, 2),
                (128, live["writer"], "", 0, 1),
            ):
                data = witness.record(disk, sector, owner, text, cursor, generation=seq)
                disk = witness.put(disk, sector, data)
            self.assertEqual(sha256(disk).hexdigest(), live["disk_sha256"])
            self.assertEqual(live["disk_sha256"], cold["before_change"])
            changed = bytearray(disk)
            changed[8] ^= 1
            self.assertEqual(sha256(changed).hexdigest(), cold["disk_sha256"])
            self.assertEqual(cold["after_change"], "sun xrise")

    def test_failed_checkpoint_readback(self):
        folder = RESULTS / "beb74cf3"
        for accel in ("kvm", "tcg"):
            for control in (True, False):
                prefix = "before" if control else "after"
                trial = json.loads((folder / f"{prefix}-{accel}.json").read_bytes())
                self.assertEqual(
                    (trial["accelerator"], trial["control"]), (accel, control)
                )
                blank = b"USBNOTE1" + bytes.fromhex(trial["build"]["volume_id"])
                blank = blank.ljust(build.VOLUME, b"\0")
                first, first_boot, later, later_boot = trial["boots"]
                for fault, start, end, draft in (
                    (64, first, first_boot, "sunrise"),
                    (96, later, later_boot, "sunrisex"),
                ):
                    self.assertEqual(start["draft"], draft)
                    errors = [op for op in start["io"] if len(op) == 4]
                    self.assertEqual(
                        errors, [["read", fault, 17, "error injected, not applied"]]
                    )
                    self.assertEqual(
                        start["f5_sectors"], [] if control else [0, 64, 0, 96]
                    )
                    writer = start["writer"]
                    self.assertNotEqual(writer, end["reader"])
                    self.assertFalse(any(op[0] != "read" for op in end["io"]))
                    self.assertEqual(start["cache_lost"] + end["cache_lost"], 0)
                    records = [(64, "sun", 1)]
                    if fault == 96 or not control:
                        records.extend([(96, "sunrise", 2), (128, "", 1)])
                    if fault == 96 and not control:
                        records.append((64, draft, 3))
                    expected = blank
                    for slot, text, seq in records:
                        data = witness.record(
                            blank, slot, writer, text, len(text), generation=seq
                        )
                        expected = witness.put(expected, slot, data)
                    self.assertEqual(start["writes"], 2 * len(records))
                    self.assertEqual(start["flushes"], 3 * len(records))
                    self.assertEqual(start["disk_sha256"], sha256(expected).hexdigest())
                    self.assertEqual(end["disk_sha256"], start["disk_sha256"])
                    self.assertEqual(
                        end["recovered"],
                        ("sun" if fault == 64 else "sunrise") if control else draft,
                    )
                    self.assertEqual(
                        end["status"],
                        witness.MISSING
                        if control and fault == 64
                        else witness.RECOVERED,
                    )

    def rows(self):
        for accel in ("kvm", "tcg"):
            trial = json.loads((RESULTS / f"{accel}.json").read_bytes())
            self.assertEqual(trial["accelerator"], accel)
            for name in ("direct", "firmware"):
                data = trial[name]
                rows = {r["case"]: r for r in data["boots"]}
                self.assertEqual(len(rows), len(data["boots"]))
                self.assertLessEqual(data["build"]["lines"], kloc.BUDGETS["stage1"])
                self.assertEqual(len(rows), 24 if name == "direct" else 4)
                for row in rows.values():
                    writes = [op[1:3] for op in row["io"] if op[0] == "write"]
                    self.assertEqual(row["writes"], len(writes))
                    for sector, size in writes:
                        self.assertIn(
                            (sector, size),
                            {
                                (64, 16),
                                (80, 1),
                                (96, 16),
                                (112, 1),
                                (128, 16),
                                (144, 1),
                            },
                        )
                    if row["case"].endswith("-restart"):
                        self.assertFalse(writes)
                    self.assertEqual(
                        row["flushes"], sum(op[0] == "flush" for op in row["io"])
                    )
                volume = b"USBNOTE1" + bytes.fromhex(data["build"]["volume_id"])
                yield name, rows, volume.ljust(build.VOLUME, b"\0"), trial["offline"]

    def test_whole_volume_and_controls(self):
        for name, rows, blank, offline in self.rows():
            self.assertEqual(len(offline["checked"]), 6)
            self.assertEqual(offline["edits_hid_counts"], 5)
            self.assertTrue(offline["caret_kept_count"])
            for cache in (
                ["writeback"] if name == "direct" else ["writeback", "writethrough"]
            ):
                trial = f"{name}-{cache}"
                start, end = rows[trial], rows[trial + "-restart"]
                self.assertNotEqual(start["writer"], end["reader"])
                self.assertEqual(start["writes"], 6)
                self.assertEqual(start["disk_sha256"], end["disk_sha256"])
                self.assertEqual(
                    [r["method"] for r in start["counts"]], ["full", "extended"]
                )
                self.assertEqual([r["characters"] for r in start["counts"]], [3, 7])
                self.assertFalse(any(r["media_operations"] for r in start["counts"]))
                disk = blank
                if trial == "firmware-writeback":
                    self.assertEqual(
                        (start["flushes"], start["cache_lost"]), (0, 26112)
                    )
                    self.assertEqual((end["recovered"], end["confirmed"]), ("", ""))
                else:
                    self.assertEqual(
                        (start["flushes"], start["cache_lost"]),
                        (9 if name == "direct" else 6, 0),
                    )
                    self.assertEqual(
                        (end["recovered"], end["confirmed"]), ("sunrise", "sun")
                    )
                    self.assertEqual(
                        end["counts"],
                        [{"method": "full", "characters": 7, "media_operations": 0}],
                    )
                    for sector, text, cursor, sequence in (
                        (64, "sun", 3, 1),
                        (96, "sunrise", 3, 2),
                        (128, "", 0, 1),
                    ):
                        record = witness.record(
                            blank,
                            sector,
                            start["writer"],
                            text,
                            cursor,
                            generation=sequence,
                        )
                        disk = witness.put(disk, sector, record)
                self.assertEqual(start["disk_sha256"], sha256(disk).hexdigest())
                if name == "direct":
                    repair = rows["fallback"]
                    self.assertEqual((repair["writes"], repair["flushes"]), (2, 3))
                    data = witness.record(
                        blank, 64, repair["writer"], "sun rise", 4, generation=3
                    )
                    repaired = witness.put(disk, 64, data)
                    self.assertEqual(
                        repair["disk_sha256"], sha256(repaired).hexdigest()
                    )
                    new = rows["repair-restart"]
                    self.assertEqual(new["disk_sha256"], repair["disk_sha256"])
                    self.assertEqual(
                        (new["recovered"], new["confirmed"]), ("sun rise", "sun")
                    )

    def test_cut_position_and_recovery(self):
        for name, rows, blank, _ in self.rows():
            if name != "direct":
                continue
            for label, op, index, status in (
                ("journal", "flush", 2, witness.INVALID),
                ("missing", "write", 2, witness.MISSING),
                ("partial", "flush", 5, witness.PARTIAL),
                ("lost-receipt", "flush", 5, witness.SURVIVED),
                ("lost-read", "read", 15, witness.SURVIVED),
            ):
                start = rows[label]
                end = rows[label + "-restart"]
                self.assertEqual(
                    (start["held"]["event"], start["held"]["index"]), (op, index)
                )
                self.assertEqual(start["io"][-1][-1], start["held"]["result"])
                self.assertEqual(start["disk_sha256"], end["disk_sha256"])
                self.assertEqual(end["status"], status)
                self.assertNotEqual(start["writer"], end["reader"])
                log = witness.record(blank, 64, start["writer"], "sun", 3)
                disk = witness.put(blank, 64, log[:8192] if label == "journal" else log)
                if label not in ("missing", "journal"):
                    stored = witness.record(blank, 128, start["writer"])
                    disk = witness.put(
                        disk, 128, stored[:8192] if label == "partial" else stored
                    )
                self.assertEqual(sha256(disk).hexdigest(), start["disk_sha256"])
            self.assertEqual(rows["read-error"]["writes"], 4)
            self.assertEqual(
                rows["read-error"]["io"][-3:],
                [
                    ["read", 128, 17, "error injected, not applied"],
                    ["read", 0, 1],
                    ["read", 128, 17],
                ],
            )
            self.assertEqual(rows["flush-error"]["cache_lost"], 512)
            self.assertEqual(rows["flush-error-restart"]["status"], witness.PARTIAL)
            self.assertEqual(rows["conflict"]["status"], witness.CONFLICT)
            for label in (
                "conflict",
                "changed-after-selection",
                "replacement",
                "fixed",
                "wrong-port",
            ):
                self.assertEqual(rows[label]["writes"], 0)
            self.assertTrue(all(step[1] == 0 for step in rows["replacement"]["io"]))
