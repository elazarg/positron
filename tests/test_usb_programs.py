"""The USB catalog is a staging optimization. Each trial still has its own digest."""

import json
import platform
import shutil
import subprocess
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from bench import wifi_cache, wifi_join
from bench.wifi_probe import PREDATOR
from tests.git_history import require_revision
from tools import (
    build_x86,
    kloc,
    live_x86,
    touch_media,
    touch_observer,
    touch_receiver,
    touch_startup,
    usb_programs,
    x86_media,
    x86_radio,
)

RECEIVER = touch_observer.PRELOAD_SOURCE


def package(version, body, *, signed=False):
    signature = bytes(live_x86.SIGNATURE) if signed else b""
    return (
        live_x86.HEADER.pack(
            b"POSLIVE1", version, len(body), 0, 0, sha256(body).digest()
        )
        + signature
        + body
    )


class Catalog(unittest.TestCase):
    def setUp(self):
        self.catalog, self.records = usb_programs.pack(
            [
                (package(20, b"fixed"), b""),
                (package(70, b"prefix-slot-tail"), b"slot"),
            ]
        )
        self.enterContext(
            patch.object(usb_programs, "installed", return_value=self.records)
        )

    def test_round_trip(self):
        for version, body, slot in [
            (20, b"fixed", b""),
            (70, b"prefix-1234-tail", b"1234"),
        ]:
            release = package(version, body, signed=True)
            request = usb_programs.compact(release, RECEIVER)
            self.assertEqual(request, release[:312] + slot)
            start, size, pos, width = usb_programs.ENTRY.unpack_from(
                self.catalog, 10 * version
            )
            rebuilt = bytearray(self.catalog[start : start + size])
            rebuilt[pos : pos + width] = request[312:]
            self.assertEqual(rebuilt, body)
        self.assertEqual(
            usb_programs.ENTRY.unpack_from(self.catalog, 10 * 21), (0, 0, 0, 0)
        )

    def test_full_upload_for_old_unknown_or_changed_programs(self):
        release = package(20, b"fixed", signed=True)
        for old in [None, touch_observer.BOOT_SOURCE, touch_observer.PAIRED_SOURCE]:
            self.assertIsNone(usb_programs.compact(release, old))
        for other in (
            release[:312],
            release[:-1] + b"x",
            package(21, b"fixed", signed=True),
            package(20, b"other", signed=True),
            package(70, b"Prefix-1234-tail", signed=True),
        ):
            self.assertIsNone(usb_programs.compact(other, RECEIVER))
        self.records["20"]["position"] = 6
        self.assertIsNone(usb_programs.compact(release, RECEIVER))

    def test_no_ambiguous_or_out_of_range_templates(self):
        item = (package(20, b"data"), b"")
        for items in (
            [item, item],
            [(package(13, b"data"), b"")],
            [(package(20, b"data"), b"a")],
            [(package(20, b"data"), b"absent")],
            [(package(20, b"data")[:-1] + b"x", b"")],
            [(package(20, bytes(201)), bytes(201))],
            [(package(20, bytes(live_x86.BANK + 1)), b"")],
        ):
            with self.assertRaises(ValueError):
                usb_programs.pack(items)


class PreloadedBuild(unittest.TestCase):
    def test_station_extends_the_previous_catalog(self):
        previous = touch_observer.FIRST_SERVICE_SOURCE
        before = json.loads(usb_programs.CATALOGS[previous].read_text())
        now = json.loads(usb_programs.MANIFEST.read_text())
        self.assertEqual(
            now["inputs"], before["inputs"] | {"catalog": now["inputs"]["catalog"]}
        )
        self.assertEqual(before["lines"], now["lines"])
        self.assertEqual(now["programs"].keys() - before["programs"].keys(), {"72"})
        self.assertEqual(
            now["programs"], before["programs"] | {"72": now["programs"]["72"]}
        )
        self.assertEqual(now["programs"]["72"]["width"], len(wifi_join.MARKER))
        self.assertEqual(now["programs"]["72"]["size"] + usb_programs.HEADER, 29496)
        self.assertEqual(
            set(usb_programs.installed()) - set(usb_programs.installed(previous)),
            {"72"},
        )
        self.assertEqual(usb_programs.installed("unknown"), {})
        self.assertEqual(
            set(usb_programs.CATALOGS),
            {touch_observer.FIRST_PRELOAD_SOURCE, *touch_observer.SERVICE_RECEIVERS},
        )
        for receiver, path in usb_programs.CATALOGS.items():
            record = json.loads(path.read_text())
            self.assertEqual(record["receiver"], receiver)
            self.assertEqual(usb_programs.installed(receiver), record["programs"])
            if receiver != touch_observer.DESKTOP_SOURCE:
                self.assertIn(record["efi_sha256"], touch_media.previous_receivers())

    @unittest.skipUnless(
        platform.machine().lower() in ("x86_64", "amd64") and shutil.which("cc"),
        "need x86 compiler",
    )
    def test_native_stage_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "test"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    build_x86.SOURCE,
                    build_x86.ROOT / "tests/native/usb_programs.c",
                    "-o",
                    binary,
                ],
                check=True,
            )
            subprocess.run([binary], check=True)

    @unittest.skipUnless(
        (touch_startup.PRELOAD_OUTPUT / x86_media.PATH).is_file()
        and platform.machine().lower() in ("amd64", "x86_64")
        and shutil.which("cc")
        and shutil.which(build_x86.compiler()),
        "build the dual-laptop EFI with --preload first",
    )
    def test_all_efi_programs_through_the_native_stager(self):
        record = json.loads(usb_programs.MANIFEST.read_text())
        efi = (touch_startup.PRELOAD_OUTPUT / x86_media.PATH).read_bytes()
        self.assertEqual(sha256(efi).hexdigest(), record["efi_sha256"])
        image = x86_radio.checked_input(Path("/lib/firmware"), *PREDATOR)
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            templates = list(usb_programs.templates(tmp, image))
            catalog, index = usb_programs.pack(templates)
            self.assertEqual(index, record["programs"])
            self.assertEqual(sha256(catalog).hexdigest(), record["inputs"]["catalog"])
            self.assertEqual(efi.count(catalog), 1)
            # Feed the checked local catalog to the C receiver. Keep all
            # binary fixtures and the temporary header outside the checkout.
            (tmp / "catalog.inc").write_text(
                f"#define CATALOG_COUNT {max(map(int, index)) + 1}\n"
                f"#define CATALOG_SIZE {len(catalog)}\n"
                "const u8 catalog[]={\n"
                + "".join(
                    ",".join(map(str, catalog[i : i + 32])) + ",\n"
                    for i in range(0, len(catalog), 32)
                )
                + "};\n"
            )
            binary = tmp / "replay"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    build_x86.SOURCE,
                    "-I",
                    tmp,
                    build_x86.ROOT / "tests/native/usb_catalog.c",
                    "-o",
                    binary,
                ],
                check=True,
            )
            header = live_x86.HEADER
            for raw, marker in templates:
                magic, version, size, entry, reserved, _ = header.unpack_from(raw)
                with self.subTest(version=version):
                    body = raw[header.size :]
                    if marker:
                        body = body.replace(marker, bytes(range(1, len(marker) + 1)))
                    h = header.pack(
                        magic, version, size, entry, reserved, sha256(body).digest()
                    )
                    release = h + bytes(live_x86.SIGNATURE) + body
                    request = usb_programs.compact(release, RECEIVER)
                    self.assertEqual(len(request), 312 + len(marker))
                    for desktop in touch_observer.DESKTOP_BUILDS:
                        self.assertEqual(
                            request, usb_programs.compact(release, desktop)
                        )
                    if version == wifi_join.RESIDENT_VERSION:
                        self.assertEqual(len(request), 352)
                        for old in usb_programs.CATALOGS.keys() - {
                            RECEIVER,
                            *touch_observer.DESKTOP_BUILDS,
                        }:
                            self.assertIsNone(usb_programs.compact(release, old))
                    actual = subprocess.check_output([binary], input=request)
                    self.assertEqual(actual, release)

    def test_pinned_overlays_survive_changes_in_the_current_receiver(self):
        require_revision(self, touch_startup.PRELOAD_REV)
        inputs = json.loads(usb_programs.MANIFEST.read_bytes())["inputs"]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            for name in touch_startup.STARTUP:
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes(b"different working receiver")
            with patch.object(build_x86, "SOURCE", source):
                pinned = dict(touch_startup.sources(True))
        self.assertEqual(set(pinned), set(touch_startup.STARTUP))
        for name, data in pinned.items():
            self.assertEqual(inputs[name], sha256(data).hexdigest())

    def test_preload_counts_link_inputs_and_distinct_control_versions(self):
        for rev in (
            touch_receiver.RECEIVER,
            touch_observer.GEN13_REV,
            touch_startup.PRELOAD_REV,
        ):
            require_revision(self, rev)
        counts = touch_startup.line_inventory()
        self.assertEqual(
            counts["total"], json.loads(usb_programs.MANIFEST.read_bytes())["lines"]
        )
        self.assertEqual(set(counts["driver"]), {"touch/control.c"})
        self.assertNotEqual(
            counts["driver"]["touch/control.c"], counts["receiver"]["touch/control.c"]
        )
        self.assertEqual(
            counts["driver"],
            kloc.native_lines(
                [
                    (
                        "touch/control.c",
                        (build_x86.SOURCE / "touch/control.c").read_bytes(),
                    )
                ]
            ),
        )
        self.assertFalse(
            {"boot.h", "ble/seed.h", "touch/pad.h", "touch/ports.S"}
            & counts["runtime"].keys()
        )
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            touch_receiver.source_tree(work)
            touch_startup.configure(work, preload=True)
            self.assertEqual(
                touch_startup.prepared_inventory(work, preload=True), counts
            )
            session = work / "source/touch/session.c"
            session.write_bytes(session.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "configured boot sources"):
                touch_startup.prepared_inventory(work, preload=True)
        with patch.object(
            touch_observer, "driver_sources", return_value={"touch/control.c": b"wrong"}
        ):
            with self.assertRaisesRegex(ValueError, "embedded driver inputs"):
                touch_startup.line_inventory()

    def test_pinned_sources_layouts_and_budget(self):
        record = json.loads(usb_programs.MANIFEST.read_text())
        self.assertLessEqual(record["lines"], kloc.BUDGETS["stage2"])
        self.assertEqual(record["runtime_sha256"], touch_observer.GEN13_SHA)
        self.assertEqual(record["receiver"], RECEIVER)
        inputs = record["inputs"]
        self.assertEqual(build_x86.source_id(inputs), RECEIVER)
        self.assertTrue(set(touch_startup.STARTUP) <= inputs.keys())
        for name in ("layout", "with_pad", "thinkpad"):
            pad = name == "with_pad"
            thinkpad = name == "thinkpad"
            layout = touch_startup.scene(pad, preload=True, thinkpad=thinkpad)
            self.assertEqual(inputs[name], sha256(layout).hexdigest())
            self.assertIn(b"THINKPAD" if thinkpad else b"PREDATOR", layout)
            self.assertNotIn(b"PREDATOR" if thinkpad else b"THINKPAD", layout)
            self.assertIn(b"OFFLINE", layout)
            self.assertIn(b"F2 FOR RECOVERY", layout)
            self.assertEqual(b"TOUCHPAD IDENTIFIED" in layout, pad)
        self.assertEqual(inputs["firmware"], PREDATOR[1])
        self.assertEqual(record["firmware_bytes"], wifi_cache.SIZE)
        self.assertLessEqual(wifi_cache.SIZE, (435 - 64) * 4096)
        programs = record["programs"]
        self.assertEqual(programs, usb_programs.installed())
        self.assertEqual(
            record["catalog_bytes"],
            sum(p["size"] for p in programs.values())
            + (max(map(int, programs)) + 1) * usb_programs.ENTRY.size,
        )
        for p in programs.values():
            self.assertLessEqual(p["position"] + p["width"], p["size"])
            self.assertLessEqual(p["size"], live_x86.BANK)
            self.assertLessEqual(p["width"] + usb_programs.HEADER, 512)


class Rehearsals(unittest.TestCase):
    def test_readback_and_candidate_profiles(self):
        root = usb_programs.MANIFEST.parent
        build = json.loads(usb_programs.MANIFEST.read_text())
        results = json.loads((root / "dashboard-station-usb.json").read_text())
        stick = results["usb"]
        self.assertTrue(stick["read_only"] and stick["provisioning_matched"])
        self.assertEqual(stick["efi_files"], 1)
        self.assertTrue(stick["legacy_files_removed"])
        self.assertEqual(stick["efi_sha256"], build["efi_sha256"])
        previous = json.loads((root / "dashboard-service-usb.json").read_text())
        panels = {
            row["machine"]: row["offline_panel_sha256"] for row in previous["readback"]
        }
        screens = {}
        for key in ("candidate", "readback"):
            rows = results[key]
            expected = {
                (a, m) for a in ("kvm", "tcg") for m in ("Predator", "ThinkPad")
            }
            self.assertEqual(len(rows), len(expected))
            self.assertEqual({(r["accelerator"], r["machine"]) for r in rows}, expected)
            for r in rows:
                predator = r["machine"] == "Predator"
                self.assertEqual(r["receiver"], RECEIVER)
                self.assertEqual(r["efi_sha256"], stick["efi_sha256"])
                self.assertEqual(r["digest"], touch_observer.GEN13_SHA)
                self.assertEqual(
                    (r["generation"], r["trial"], r["staged"], r["retries"]),
                    (13, 0, 0, 0),
                )
                self.assertEqual(r["other_public_key_generation"], 1)
                self.assertEqual(r["height"], 1080 if predator else 1200)
                self.assertIn("OFFLINE", r["offline_wifi_label"])
                self.assertEqual(r["offline_panel_sha256"], panels[r["machine"]])
                station = r["station"]
                self.assertEqual(
                    (station["trial"], station["template_header_sha256"]),
                    wifi_join.program("resident"),
                )
                self.assertEqual(station["staging"], "usb")
                self.assertEqual(
                    (station["bytes"], station["upload_bytes"]), (29496, 352)
                )
                self.assertTrue(station["bad_binding_refused"])
                screens.setdefault(r["machine"], set()).add(r["offline_panel_sha256"])
                for field in (
                    "offline_tab_round_trip",
                    "bluetooth_pairing_on_map",
                    "silent_after_30_seconds",
                    "speaker_on_f2",
                    "wrong_root_refused",
                    "local_takeover_blocked_pairing",
                    "wifi_edit_survived_reconnect",
                ):
                    self.assertTrue(r[field], field)
                for field in (
                    "bad_signature_refused",
                    "bad_length_refused",
                    "overlapping_stage_refused",
                    "bad_binding_refused",
                    "full_upload_agrees",
                ):
                    self.assertTrue(r["controls"][field], field)
                cache = r["cache"]
                self.assertEqual(cache["sha256"], PREDATOR[1])
                self.assertEqual(cache["upload_bytes"], usb_programs.HEADER)
                self.assertEqual(
                    cache["initial_matches"], wifi_cache.PARTS if predator else 0
                )
                self.assertEqual(cache["whole_verified"], predator)
                self.assertFalse(cache["sent"] or cache["nic_access"])
        self.assertTrue(all(len(variants) == 1 for variants in screens.values()))
        self.assertNotEqual(screens["Predator"], screens["ThinkPad"])

    def check_cycle(self, name, mode, receiver, trial, size, lines):
        trials = json.loads(usb_programs.MANIFEST.with_name(name).read_text())
        self.assertEqual([r["platform"] for r in trials], ["kvm", "tcg"])
        for r in trials:
            self.assertEqual(r["mode"], mode)
            self.assertTrue(r["screen_checked"])
            programs = []
            for cycle in (r["calibration"], r):
                self.assertTrue(
                    cycle["restored"]
                    and cycle["translation_off"]
                    and cycle["view_selection_and_mouse_preserved"]
                )
                self.assertFalse(cycle["alive"] or cycle["retries"])
                programs.extend(
                    cycle[k]
                    for k in ("guard", "ring", "load", "init", "shutdown")
                    if k in cycle
                )
            self.assertEqual(
                [p["build"]["trial"] for p in programs],
                [20, 30, 31, 63, 28, 20, 30, trial, 28],
            )
            self.assertTrue(all(p["build"]["receiver"] == receiver for p in programs))
            self.assertEqual(
                r["load"]["build"]["template_header_sha256"], wifi_join.program(mode)[1]
            )
            self.assertEqual(sum(p["bytes"] for p in programs), size)
            self.assertEqual(max(p["build"]["handoff_lines"] for p in programs), lines)
            full = receiver == touch_observer.FIRST_SERVICE_SOURCE
            for p in programs:
                if full and p["build"]["trial"] == trial:
                    self.assertEqual((p["staging"], p["upload_bytes"]), ("full", 29496))
                else:
                    upload = 352 if p["build"]["trial"] == trial else 312
                    self.assertEqual((p["staging"], p["upload_bytes"]), ("usb", upload))
            self.assertEqual(
                sum(p["upload_bytes"] for p in programs), 31992 if full else 2848
            )

    def test_all_nine_uploads_include_both_guards(self):
        self.check_cycle(
            "wifi-preload-guests.json",
            "transfer-window",
            touch_observer.FIRST_PRELOAD_SOURCE,
            70,
            47832,
            5921,
        )
        self.check_cycle(
            "wifi-service-guests.json",
            "resident",
            touch_observer.FIRST_SERVICE_SOURCE,
            72,
            51928,
            6454,
        )
        self.check_cycle(
            "wifi-station-usb-guests.json",
            "resident",
            RECEIVER,
            72,
            51928,
            6454,
        )
