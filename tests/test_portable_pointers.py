"""Check the archived pointer comparisons independently of the VM runner."""

import json
import unittest
from hashlib import sha256
from itertools import product

from tools import build_x86, kloc, portable

RESULTS = build_x86.ROOT / "bench/results/portable-boot"
TRIAL = RESULTS / "pointers-v1"


class PointerEvidence(unittest.TestCase):
    trial = TRIAL
    manifest = RESULTS / "v0.13.6/clang21.json"
    tablet = False
    late_binding = ()

    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((cls.trial / "runs.json").read_text())

    def test_inputs(self):
        kit = json.loads(self.manifest.read_text())
        self.assertEqual(self.record["portable"], kit["efi_sha256"])
        self.assertEqual(self.record["image"], kit["media"]["image_sha256"])
        self.assertNotEqual(self.record["without_driver"], self.record["image"])
        fixture = self.record["fixture"]
        self.assertLessEqual(fixture["lines"], kloc.BUDGETS["stage1"])
        self.assertNotEqual(fixture["efi"], self.record["portable"])
        source = build_x86.ROOT / "bench/portable_boot/absolute.c"
        self.assertEqual(fixture["source"], sha256(source.read_bytes()).hexdigest())
        photo = (self.trial / "origin.png").read_bytes()
        self.assertEqual(self.record["origin"], sha256(photo).hexdigest())

    def test_observations(self):
        taps = {"absolute": [1024, 768], "absolute-scaled": [1280, 720]}
        clicked = {"usb-mouse", "hub-mouse", "nec-mouse"}
        quiet = {
            "none",
            "ps2",
            "usb-tablet",
            "virtio-mouse",
            "virtio-tablet",
            "without-driver",
        }
        if self.tablet:
            clicked.add("usb-tablet")
            quiet.remove("usb-tablet")
        rows = self.record["runs"]
        self.assertCountEqual(
            [(r["accelerator"], r["profile"]) for r in rows],
            product(("kvm", "tcg"), taps.keys() | clicked | quiet),
        )
        for r in rows:
            name = r["profile"]
            with self.subTest(profile=name, accelerator=r["accelerator"]):
                self.assertEqual(r["disk_writes_or_discards"], 0)
                self.assertEqual(r["draft"], "sunrise")
                self.assertEqual(r["board"][0], "pc" if name == "nec-mouse" else "q35")
                label = "USB ABSOLUTE" if name == "usb-tablet" else "USB BOOT MOUSE"
                bound = (
                    name in clicked
                    and (r["accelerator"], name) not in self.late_binding
                )
                self.assertEqual(r["initial"], label if bound else "INPUT SERVICE")
                if name in taps:
                    self.assertEqual(r["screen"], taps[name])
                    self.assertEqual(r["same_position"], "PROCESSOR")
                    self.assertEqual(r["zero_release"], "origin without click")
                    self.assertEqual(r["refresh"], "hidden")
                else:
                    self.assertEqual(bool(r["device"]), name != "none")
                    self.assertIs(r["click"], name in clicked)
                    self.assertEqual(
                        r["after"],
                        "INPUT RECEIVED" if name in clicked else "INPUT SERVICE",
                    )


class IndependentEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((RESULTS / "independent-v1/runs.json").read_text())

    def test_same_kit_and_board_across_firmware(self):
        kit = json.loads((RESULTS / "v0.13.6/kit.json").read_text())
        for field in ("version", "kit", "efi_sha256", "files"):
            self.assertEqual(self.record[field], kit[field])
        rows = self.record["graphics"]
        self.assertCountEqual(
            [(r["accelerator"], r["firmware"], r["profile"]) for r in rows],
            product(
                ("kvm", "tcg"), ("OVMF", "U-Boot"), ("none", "usb-mouse", "usb-tablet")
            ),
        )
        for r in rows:
            with self.subTest(row=r):
                self.assertEqual(r["board"], ["pc", "usb-ehci", "VGA"])
                self.assertEqual(r["screen"], [1280, 1024])
                self.assertEqual(r["draft"], "sunrise")
                self.assertEqual(r["disk_writes_or_discards"], 0)
                self.assertEqual(bool(r["device"]), r["profile"] != "none")
                ovmf = r["firmware"] == "OVMF"
                active = ovmf and r["profile"] == "usb-mouse"
                idle = "INPUT SERVICE" if ovmf else "NOT REPORTED"
                self.assertEqual(r["mouse_driver"], "Active" if active else "Available")
                self.assertEqual(r["initial"], "USB BOOT MOUSE" if active else idle)
                self.assertEqual(r["after"], "INPUT RECEIVED" if active else idle)
                self.assertIs(r["click"], active)

    def test_bochs_transcripts_and_firmware_controls(self):
        rows = self.record["text"]
        self.assertCountEqual(
            [(r["medium"], r["control"]) for r in rows],
            product(("usb", "ata"), (False, True)),
        )
        for r in rows:
            usb = r["medium"] == "usb"
            lines = r["console"]
            log = "\n".join(lines)
            self.assertIn("/USB(" if usb else "/Ata(", log)
            self.assertTrue(r["kit_contents_unchanged"])
            self.assertIs(r["boot_disk_unchanged"], usb)
            self.assertEqual(r["NvVars_bytes"], 0 if usb else 10367)
            if r["control"]:
                self.assertIn("failed to load", log)
                self.assertIn("EFI Internal Shell", log)
                self.assertNotIn("POSITRON", log)
                self.assertIsNone(r["draft"])
            else:
                self.assertIn("TEXT CONSOLE", log)
                self.assertIn("Needs graphics", log)
                self.assertIn("PROCESSOR   x86-64", log)
                self.assertEqual(log.count("DEVICE LIST"), 2)
                self.assertEqual(
                    [line for line in lines if line in {"sun", "sunrise"}],
                    ["sun", "sun", "sunrise"],
                )
                self.assertEqual(r["draft"], "sunrise")


class TabletEvidence(unittest.TestCase):
    def test_bochs_graphics(self):
        from bench.portable_boot.tablet import check_gestures

        folder = RESULTS / "tablet-v1"
        board = json.loads((RESULTS / "independent-v1/runs.json").read_text())
        source = build_x86.ROOT / "bench/portable_boot/tablet.c"
        for file in ("first.json", "runs.json"):
            data = json.loads((folder / file).read_text())
            self.assertEqual(data["bochs"], board["bochs_sha256"])
            self.assertEqual(data["ovmf"], board["bochs_ovmf_sha256"])
            self.assertEqual(data["portable"], board["efi_sha256"])
            self.assertEqual(
                data["fixture"]["source"], sha256(source.read_bytes()).hexdigest()
            )
            self.assertLessEqual(data["fixture"]["lines"], kloc.BUDGETS["stage1"])
            self.assertEqual(data["screen"], [800, 600])
            self.assertEqual(
                data["targets"], {"PROCESSOR": [310, 110], "BLUETOOTH": [90, 110]}
            )
            for mode in ("stock", "absolute"):
                row = data[mode]
                self.assertTrue(row["usb_unchanged"])
                self.assertEqual(row["draft"], "sunrise")
                self.assertEqual(row["clicks"], [mode == "absolute"] * 2)
                packets = [bytes.fromhex(p) for p in row["reports"]]
                check_gestures(packets, mode == "absolute")
                with self.assertRaises(ValueError):
                    check_gestures(packets[:-1], mode == "absolute")
                if file == "runs.json":
                    self.assertEqual(row["picture"], mode + ".png")
                    self.assertEqual(
                        row["picture_sha256"],
                        sha256((folder / row["picture"]).read_bytes()).hexdigest(),
                    )
            self.assertEqual(data["absolute"]["after"], "INPUT RECEIVED")
            self.assertEqual(data["absolute"]["drag_to_origin"], "no click")
            self.assertEqual(data["stock"]["initial"], "USB BOOT MOUSE")
            self.assertEqual(
                data["stock"]["after"],
                "USB BOOT MOUSE" if file == "runs.json" else "INPUT RECEIVED",
            )

    def test_tablet_log_boundaries(self):
        from bench.portable_boot.tablet import reports

        header = (
            bytes.fromhex("d4c3b2a102000400") + bytes(12) + (189).to_bytes(4, "little")
        )
        payload = bytes.fromhex("019931771700009931771700")
        body = bytes(10) + b"\x01" + bytes(37) + payload
        sample = header + bytes(8) + len(body).to_bytes(4, "little") * 2 + body
        self.assertEqual(reports(sample, 6), [payload[:6], payload[6:]])
        for malformed in (sample[:-1], sample[:27], sample[1:]):
            with self.assertRaises(ValueError):
                reports(malformed, 6)
        with self.assertRaises(ValueError):
            reports(sample, 5)


class PortableHid137(PointerEvidence):
    folder = RESULTS / "v0.13.7"
    trial = folder / "pointers"
    manifest = folder / "portable.json"
    tablet = True
    late_binding = (("kvm", "hub-mouse"),)

    def test_full_positions_match_fixed_adapter(self):
        from bench.portable_boot.tablet import check_gestures

        path = self.folder / "bochs"
        data = json.loads((path / "runs.json").read_text())
        self.assertEqual(data["portable"], self.record["portable"])
        self.assertNotEqual(data["fixture"]["efi"], data["portable"])
        source = build_x86.ROOT / "bench/portable_boot/tablet.c"
        self.assertEqual(
            data["fixture"]["source"], sha256(source.read_bytes()).hexdigest()
        )
        self.assertEqual(data["stock"]["initial"], "USB ABSOLUTE")
        for mode in ("stock", "absolute"):
            row = data[mode]
            self.assertEqual(row["after"], "INPUT RECEIVED")
            self.assertEqual(row["clicks"], [True, True])
            self.assertEqual(row["drag_to_origin"], "no click")
            self.assertEqual(row["draft"], "sunrise")
            self.assertTrue(row["usb_unchanged"])
            check_gestures([bytes.fromhex(p) for p in row["reports"]], True)
            picture = (path / (mode + ".png")).read_bytes()
            self.assertEqual(row["picture_sha256"], sha256(picture).hexdigest())
        for key in ("reports", "picture_sha256"):
            self.assertEqual(data["stock"][key], data["absolute"][key])

    def test_release_and_rebind(self):
        data = json.loads((self.folder / "replug.json").read_text())
        self.assertEqual(data["image"], self.record["image"])
        self.assertEqual(data["version"], self.folder.name)
        self.assertCountEqual([r["accelerator"] for r in data["runs"]], ("kvm", "tcg"))
        mouse = ("usb-mouse", "USB BOOT MOUSE", "PROCESSOR")
        tablet = ("usb-tablet", "USB ABSOLUTE", "BLUETOOTH")
        for r in data["runs"]:
            self.assertEqual(r["draft"], "sunrise")
            self.assertEqual(r["writes_or_discards"], 0)
            self.assertEqual(
                [(s["device"], s["bound"], s["selected"]) for s in r["steps"]],
                [mouse, tablet, mouse],
            )


class PortableHid138(PortableHid137):
    folder = RESULTS / "v0.13.8"
    trial = folder / "pointers"
    manifest = folder / "portable.json"
    late_binding = ()

    def test_relative_clicks_in_screen_units(self):
        record = json.loads((self.folder / "relative.json").read_text())
        self.assertEqual(record["version"], self.folder.name)
        self.assertEqual(record["assumed_counts_per_mm"], [65536, 65536])
        source = build_x86.ROOT / "bench/portable_boot/relative.c"
        self.assertEqual(
            record["fixture"]["source"], sha256(source.read_bytes()).hexdigest()
        )
        self.assertLessEqual(record["fixture"]["lines"], kloc.BUDGETS["stage1"])
        self.assertEqual([r["accelerator"] for r in record["runs"]], ["kvm", "tcg"])
        for run in record["runs"]:
            self.assertEqual(run["writes_or_discards"], 0)
            steps = run["steps"]
            self.assertEqual(steps[0][1:3], [526, 304])
            for i, motion, selection in (
                (1, (6, 0), "PROCESSOR"),
                (4, (-10, -2), "BLUETOOTH"),
            ):
                start, press, release = steps[i : i + 3]
                self.assertEqual((press[1] - start[1], press[2] - start[2]), motion)
                self.assertTrue(press[3])
                self.assertEqual(press[4], start[4])
                self.assertEqual(release[1:], [*press[1:3], False, selection])


class PortableHid(PortableHid138):
    folder = RESULTS / portable.VERSION
    trial = folder / "pointers"
    manifest = folder / "portable.json"


class InterruptRecovery(unittest.TestCase):
    def test_same_fault_with_both_shipped_drivers(self):
        folder = RESULTS / "v0.13.9"
        source = build_x86.ROOT / "bench/portable_boot/recovery.c"
        for name, version in (("control", "v0.13.8"), ("recovery", "v0.13.9")):
            kit = json.loads((RESULTS / version / "portable.json").read_text())
            record = json.loads((folder / f"{name}.json").read_text())
            self.assertEqual(record["workspace"], folder.name)
            self.assertIs(record["control"], name == "control")
            self.assertEqual(record["driver"], kit["drivers"][portable.MOUSE]["sha256"])
            fixture = record["fixture"]
            self.assertEqual(fixture["source"], sha256(source.read_bytes()).hexdigest())
            self.assertNotEqual(fixture["efi"], kit["efi_sha256"])
            self.assertLessEqual(fixture["lines"], kloc.BUDGETS["stage1"])
            runs = record["runs"]
            self.assertEqual([r["accelerator"] for r in runs], ["kvm", "tcg"])
            for run in runs:
                self.assertEqual(run["writes_or_discards"], 0)
                self.assertEqual(run["draft"], "sunrise")
                steps = run["steps"]
                self.assertEqual(
                    steps[1:3],
                    [
                        ["f6", 328, True, "Ready offline"],
                        ["f7", 328, False, "Ready offline"],
                    ],
                )
                if name == "control":
                    self.assertEqual(run["status"], ["Active"])
                    self.assertEqual(
                        steps[3:],
                        [
                            ["f6+2", 328, False, "PROCESSOR"],
                            ["f12+1", None, False, "BLUETOOTH"],
                        ],
                    )
                else:
                    self.assertEqual(run["status"], ["Active", "Available", "Active"])
                    self.assertEqual(
                        steps[3:],
                        [
                            ["f6", 336, False, "Ready offline"],
                            ["f8", 344, False, "Ready offline"],
                            ["f6", 352, True, "Ready offline"],
                            ["f8", 360, False, "PROCESSOR"],
                            ["f6", 368, True, "PROCESSOR"],
                            ["f9", 368, False, "PROCESSOR"],
                            ["f8", 376, False, "PROCESSOR"],
                            ["f12", 88, False, "PROCESSOR"],
                            ["f6", 96, True, "PROCESSOR"],
                            ["f8", 104, False, "BLUETOOTH"],
                        ],
                    )


class RelativeTransfer(unittest.TestCase):
    def test_one_fixture_across_encodings_and_displays(self):
        folder = RESULTS / "v0.13.8"
        record = json.loads((folder / "motion.json").read_text())
        source = build_x86.ROOT / "bench/portable_boot/motion.c"
        self.assertEqual(record["version"], folder.name)
        self.assertEqual(
            record["fixture"]["source"], sha256(source.read_bytes()).hexdigest()
        )
        self.assertLessEqual(record["fixture"]["lines"], kloc.BUDGETS["stage1"])
        layouts = {(1024, 768): (960, 600), (1600, 1200): (800, 600)}
        self.assertCountEqual(
            [(r["accelerator"], tuple(r["display"])) for r in record["runs"]],
            product(("kvm", "tcg"), layouts),
        )
        for run in record["runs"]:
            w, h = layouts[tuple(run["display"])]
            x, y = w // 2 - 13 * 8, h // 2 - 21 * 8
            self.assertEqual(run["writes_or_discards"], 0)
            self.assertEqual(
                run["strokes"],
                [[key, x, y, "PROCESSOR"] for key in range(5, 9)]
                + [[9, 0, 0, "Ready offline"], [10, x, 0, "Ready offline"]],
            )
            # Historical rendering defect at the final pixel of this build.
            self.assertEqual(run["edge"]["corner_pixels_changed"], 0)
            self.assertEqual(run["edge"]["return_position"], [w - 81, h - 81])
