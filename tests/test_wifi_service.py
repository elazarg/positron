"""Check the service protocol without a socket, a device or a real session."""

import ctypes
import json
import platform
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bench import wifi_board as board
from bench import wifi_direct as direct
from bench import wifi_join as join
from bench import wifi_rates
from bench import wifi_service as service
from bench import wifi_service_rates as rates
from bench.operator import dashboard, progress
from harness import x86_touch as touch
from tools import build_x86, touch_observer

RESULTS = Path(__file__).parents[1] / "bench/results/x86-touch"


class Station:
    """Move the exact application bytes between the C queues and the Python peer."""

    def __init__(self, directory, *, handbook=None, library=None, drop_first=False):
        binary = directory / "station.so"
        version = (
            join.LIBRARY_VERSION
            if library is not None
            else 73
            if handbook is not None
            else 72
        )
        subprocess.run(
            [
                "cc",
                "-O2",
                "-shared",
                "-fPIC",
                f"-DPOS_VERSION={version}",
                "-I",
                build_x86.SOURCE,
                Path(__file__).with_name("native") / "wifi_service_peer.c",
                "-o",
                binary,
            ],
            check=True,
        )
        self.lib = ctypes.CDLL(str(binary))
        for name, result, inputs in (
            ("peer_setup", None, [ctypes.c_char_p] * 4),
            (
                "peer_request",
                ctypes.c_int,
                [ctypes.c_int, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint],
            ),
            ("peer_send", ctypes.c_int, [ctypes.c_void_p]),
            ("peer_exhaust_read", None, []),
            ("peer_reply", None, [ctypes.c_char_p, ctypes.c_uint]),
            ("peer_wait", None, [ctypes.c_uint]),
            ("peer_cancel", None, [ctypes.c_int]),
            ("peer_restored", ctypes.c_int, []),
        ):
            fn = getattr(self.lib, name)
            fn.argtypes, fn.restype = inputs, result
        self.record = {}
        self.echo = direct.Echo(
            "12345678 " + "01" * 32,
            self.record,
            self,
            handbook=handbook,
            library=library,
            drop_first=drop_first,
        )
        self.echo.owner = bytes.fromhex("020000112233")
        self.station = bytes.fromhex("020000445566")
        self.lib.peer_setup(
            self.echo.name, self.echo.owner, self.station, self.echo.key
        )
        self.lib.peer_wait(1)
        self.out = ctypes.create_string_buffer(1100)
        self.commands = []

    def sendto(self, reply, peer):
        if peer[4] != self.station:
            raise ValueError("Wrong destination")
        self.lib.peer_reply(reply, len(reply))
        return len(reply)

    def recvfrom(self, size):
        peer = (direct.GROUP, direct.LOCAL_TYPE, 0, 1, self.station)
        return self.out.raw[: self.size], peer

    async def request(self, op=0, offset=0, data=b""):
        buf = ctypes.create_string_buffer(data, 128)
        n = self.lib.peer_request(op == 12, offset, buf, len(data) if op else 128)
        if n < 0:
            raise ValueError("Station rejected the request")
        if op:
            self.commands.append((op, offset, data))
            self.drain()
        return SimpleNamespace(data=buf.raw[:n])

    def drain(self):
        for _ in range(64 * 28 + 1):
            self.size = self.lib.peer_send(self.out)
            if not self.size:
                return
            self.echo.answer("8")
        raise ValueError("Station failed to yield")

    async def wait(self, seconds):
        self.lib.peer_wait(int(seconds * 1000))
        self.drain()


@unittest.skipUnless(
    platform.machine() == "x86_64" and shutil.which("cc"), "needs x86-64 cc"
)
class Exchange(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.op = Station(Path(directory.name))

    async def test_input_command_with_native_station_and_peer(self):
        op, row = self.op, {}
        with (
            patch.object(direct, "ours", return_value=True),
            patch.object(direct, "station_authorized", return_value=True),
            patch.object(service.render, "keyboard", return_value="dashboard"),
            patch.object(
                service.render, "status", return_value={"performance": 0, "windows": 0}
            ),
            patch.object(service, "command", side_effect=["input", 0]),
            patch.object(service, "console_ready", return_value=False),
            patch.object(
                progress,
                "deliver",
                side_effect=lambda op, data, **kw: {"wifi_card": kw["wifi"]},
            ),
            patch("builtins.print"),
        ):
            await service.exercise(op, (72, "test"), True, True, row)
        self.assertTrue(service.passed(row))
        self.assertEqual(op.commands, [(12, 32768, struct.pack("<H", 64))] * 10)
        rates.match(row, op.record["flows"][0], op.record["transfers"])
        self.assertEqual(op.record["flows"][0]["verified"], 640)
        # This fixture completes every batch in one call. It offers no
        # opportunities to take concurrent readings or count local input.
        (window,) = row["input_checks"]
        self.assertEqual(window["activity"]["intervals"], 0)
        self.assertEqual(window["end"]["wifi_card"]["evidence"], "NO PAIRED READINGS")

    async def test_real_operator_station_and_echo(self):
        op, row = self.op, {}
        with (
            patch.object(direct, "ours", return_value=True),
            patch.object(direct, "station_authorized", return_value=True) as approved,
            patch.object(
                service.render, "status", side_effect=[{"windows": 0}, {"windows": 23}]
            ),
            patch.object(service.asyncio, "sleep", op.wait),
            patch("builtins.print"),
        ):
            await service.exercise(op, (72, "test"), False, False, row)
        self.assertEqual(
            op.commands, [(12, 32768, struct.pack("<H", n)) for n in (1, 64, 1)]
        )
        self.assertEqual(approved.call_count, 66)
        self.assertEqual(
            op.record["flows"], [{"resident": True, "started": 66, "verified": 66}]
        )
        self.assertTrue(
            all(r["verified"] and r["receipts"] for r in op.record["transfers"])
        )
        self.assertEqual(row["service"]["tx"], 4 + 22 * 66)
        self.assertGreater(row["service"]["consumed"], 4 * 512)
        self.assertTrue(service.passed(row))
        rates.match(row, op.record["flows"][0], op.record["transfers"])
        self.assertEqual(rates.summarize([row])["objects"], 66)
        with (
            patch.dict(op.record["transfers"][5], {"verified": False}),
            self.assertRaises(ValueError),
        ):
            rates.match(row, op.record["flows"][0], op.record["transfers"])
        for target, field, wrong in (
            (row, "dashboard_windows", 0),
            (row, "rd", 255),
            (row, "posted", 512),
            (row["association"], "acknowledged", 0),
            (row["association"], "interval_ended", 0),
            (row["association"], "tx_at_end", row["tx"]),
            (row["traffic"], "beacons", 0),
            (row["traffic"], "unconfirmed", 1),
            (row["traffic"], "repeated", 1),
            (row["traffic"], "queue_index", 256),
            (row["traffic"], "successes", 3),
            (row["workspace"], "verified", 0),
            (row["workspace"], "pages", 60),
            (row["workspace"], "changed_pages", 60),
            (row["workspace"], "changed_bytes", 60 * 4096),
            (row["batches"][1], "elapsed_us", 1),
            (row["batches"][1], "completed", 64),
            (row["after_idle"], "active_ms", 200),
            (row["service"], "error", 1),
            (row["service"], "cleared", 0),
            (row["service"], "final_phase", 3),
            (row["service"], "rejected", 1),
            (row["service"], "commands", 2),
            (row["service"], "done", 0),
        ):
            with self.subTest(field=field), patch.dict(target, {field: wrong}):
                self.assertFalse(service.passed(row))

    async def test_cancel_once_while_busy(self):
        lib = self.op.lib
        self.assertEqual(lib.peer_request(1, 32768, b"\1\0", 2), 0)
        lib.peer_wait(1)
        lib.peer_cancel(1)
        first = await service.status(self.op)
        self.assertEqual(
            (first["phase"], first["final_phase"], first["error"], first["cleared"]),
            (7, 3, 33, 1),
        )
        lib.peer_cancel(0)
        lib.peer_wait(1)
        self.assertEqual(await service.status(self.op), first)
        with self.assertRaisesRegex(ValueError, "rejected"):
            await self.op.request(12, 32768, b"\1\0")

    async def test_negative_stop_keeps_pages(self):
        self.op.lib.peer_cancel(0)
        status = await service.status(self.op)
        self.assertEqual((status["error"], status["cleared"]), (33, 0))
        self.op.lib.peer_cancel(1)
        self.assertEqual(await service.status(self.op), status)

    async def test_idle_expiry(self):
        await self.op.wait(3600)
        status = await service.status(self.op)
        self.assertEqual(
            (
                status["phase"],
                status["final_phase"],
                status["error"],
                status["cleared"],
            ),
            (7, 1, 32, 1),
        )


class Controller(unittest.IsolatedAsyncioTestCase):
    async def test_service_receiver_check_accepts_every_supported_image(self):
        for receiver in (
            touch_observer.FIRST_SERVICE_SOURCE,
            touch_observer.PRELOAD_SOURCE,
        ):
            self.assertIn(receiver, touch_observer.SERVICE_RECEIVERS)
        for receiver in touch_observer.SERVICE_RECEIVERS:
            op = Mock()
            with patch.object(touch, "identify", return_value=receiver) as identify:
                await service.require_receiver(op)
                identify.assert_awaited_once_with(op)

    def test_station_card_retains_partial_success(self):
        state = {"completed": 1, "commands": 2, "error": 30}
        row = {"stage": 11, "service": state}
        self.assertEqual(
            join.outcome(row, "resident")[:3],
            ("failed", "TX timeout", "1 verified. Offline"),
        )
        for error in (0, 16, 24, 25, 30, 32, 33):
            state.update(completed=4096, error=error)
            verdict, now, evidence, step = join.outcome(row, "resident")
            event = {
                "v": 1,
                "seq": 1,
                "source": "Wi-Fi",
                "state": verdict,
                "now": now,
                "evidence": evidence,
                "next": step,
            }
            self.assertLessEqual(len(progress.encode(event, 0)), 128)
        state.update(completed=0, commands=0, error=0)
        self.assertEqual(join.outcome(row, "resident")[0], "paused")

    async def test_early_refusal(self):
        op = SimpleNamespace(request=AsyncMock())
        previous = touch_observer.FIRST_PRELOAD_SOURCE
        with (
            patch.object(touch, "identify", return_value=previous),
            self.assertRaisesRegex(ValueError, "service receiver"),
        ):
            await service.require_receiver(op)
        with self.assertRaisesRegex(ValueError, "service receiver"):
            await board.trial(op, b"", {"receiver": previous}, companion=True)
        for phase, count, completed in (
            (2, 1, 0),
            (1, 65, 0),
            (1, 0, 0),
            (1, 1, direct.SERVICE_OBJECTS),
        ):
            with self.assertRaises(ValueError):
                await service.batch(op, {"phase": phase, "completed": completed}, count)
        op.request.assert_not_called()

    async def test_no_duplicate_command_after_mismatched_reply(self):
        op = SimpleNamespace(request=AsyncMock())
        before = {"phase": 1, "commands": 0, "completed": 0}
        with (
            patch.object(service, "status", return_value=before | {"requested": 1}),
            self.assertRaisesRegex(ValueError, "Unexpected"),
        ):
            await service.batch(op, before, 1)
        op.request.assert_awaited_once_with(12, 32768, b"\1\0")

    async def test_only_known_companion_can_write(self):
        live = {
            "generation": 72,
            "trial": 2,
            "staged": 0,
            "enabled": 1,
            "digest": "test",
        }
        receiver = touch_observer.PRELOAD_SOURCE
        with (
            patch.object(touch, "identify", return_value=receiver),
            patch.object(touch, "revision", return_value=live),
        ):
            for identity in (None, (71, "test"), (72, "other")):
                with self.assertRaises(ValueError):
                    await dashboard.sample(
                        Mock(), None, receivers=(receiver,), companion=identity
                    )
            for field, value in (("trial", 1), ("enabled", 0), ("staged", 1)):
                with patch.dict(live, {field: value}), self.assertRaises(ValueError):
                    await dashboard.sample(
                        Mock(), 13, receivers=(receiver,), companion=(72, "test")
                    )


class Recovery(unittest.TestCase):
    def test_earlier_attempts_and_reboots(self):
        attempts = json.loads((RESULTS / "wifi-service-attempts.json").read_text())
        first, second = attempts["boots"]
        for boot in (first, second):
            self.assertTrue(
                boot["owner"]["clean"] and boot["owner"]["uplink_continuous"]
            )
            self.assertEqual(boot["erasure"]["status"], 2)
            self.assertTrue(boot["initial_cache"]["whole_verified"])
            self.assertEqual(boot["initial_cache"]["initial_matches"], 47)
            self.assertEqual(boot["runs"][0]["load"]["join"]["tx"], 0)
            self.assertTrue(boot["runs"][1]["load"]["join"]["authorized"])
            self.assertTrue(boot["runs"][-1]["stop_confirmed"])
            self.assertIn("Unverified shutdown", boot["runs"][-1]["unfinished"])
            self.assertTrue(boot["inspection"]["switch"]["translation"])
            self.assertTrue(boot["inspection"]["read_only"])
            self.assertFalse(boot["next_boot"]["switch"]["translation"])
            self.assertEqual(boot["next_boot"]["inspection"]["faults"], 0)
        self.assertEqual(first["inspection"]["inspection"]["root"], 0)
        self.assertEqual(first["runs"][2]["load"]["join"]["lmac"], 0x3063)
        timed_out = first["runs"][3]["load"]["join"]
        self.assertEqual(timed_out["service"]["completed"], 65)
        self.assertEqual(first["owner"]["flows"][0]["verified"], 65)
        self.assertFalse(timed_out["passed"])
        self.assertEqual(second["inspection"]["inspection"]["state"], 4)
        self.assertEqual(second["inspection"]["fault"]["access"], "write")
        self.assertEqual(second["inspection"]["location"]["paging_offset"], 23)


class Physical(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((RESULTS / "wifi-service-physical.json").read_text())
        self.owner = self.record["owner"]
        self.rows = self.record["runs"]

    def test_completed_stations_and_missed_beacons(self):
        stats = wifi_rates.rates(self.record)["resident"]
        short, current = (stats["by_beacon_wait_ms"][key] for key in ("300", "1100"))
        self.assertEqual((short["starts"], short["beacon_timeouts"]), (4, 2))
        self.assertEqual(short["objects"], 66 + 641)
        self.assertEqual(self.rows[0]["load"]["join"]["tx"], 0)
        self.assertTrue(self.rows[1]["load"]["join"]["authorized"])
        self.assertEqual(len(self.record["prototypes"]), 5)
        self.assertEqual((current["starts"], current["beacon_timeouts"]), (3, 0))
        self.assertEqual(current["associations"], 3)
        self.assertEqual(current["objects"], 66 + 641 + 66)
        self.assertEqual(current["bytes_each_way"], 12664832)
        self.assertEqual(len(current["MiB_batches_us"]), 12)
        self.assertEqual(current["active_Mbps"], 4.081)
        self.assertEqual(current["with_idle_Mbps"], 1.319)
        self.assertEqual(current["message_min_us"], 2013)
        self.assertEqual(current["message_median_us"], 3649)
        self.assertEqual(current["message_p95_us"], 30452)
        self.assertEqual(current["message_max_us"], 178494)
        self.assertEqual(stats["objects"], short["objects"] + current["objects"])
        self.assertEqual(stats["bytes_each_way"], stats["objects"] * 16384)
        self.assertLessEqual(stats["message_min_us"], stats["message_median_us"])
        self.assertLessEqual(stats["message_median_us"], stats["message_p95_us"])
        self.assertLessEqual(stats["message_p95_us"], stats["message_max_us"])
        self.assertGreater(stats["active_Mbps"], stats["with_idle_Mbps"])
        self.assertGreater(stats["unconfirmed_tx"], 0)
        for row in self.rows:
            for cycle in (row, row["calibration"]):
                self.assertTrue(cycle["view_selection_and_mouse_preserved"])
                self.assertEqual(cycle["retries"], 0)
            r = row["load"]["join"]
            if row["mode"] != "resident" or not r["passed"]:
                continue
            self.assertEqual(r["live_edit"]["effect"], "applied")
            self.assertEqual(r["live_edit"]["wifi_card"]["state"], "RUNNING")
            self.assertEqual(row["card"]["state"], "PASSED")
            self.assertGreater(r["dashboard_windows"], 20)
            self.assertEqual(r["association"]["interval_ended"], 1)
            self.assertLess(r["association"]["tx_at_end"], r["tx"])
            self.assertGreater(r["service"]["consumed"], 512)
            self.assertGreater(r["tx"], 256)
            if r["interactive"]:
                self.assertEqual(
                    [v["completed"] for v in row["operator_status"]], [0, 641]
                )
                self.assertEqual([b["objects"] for b in r["batches"]], [64] * 10 + [1])
                self.assertGreater(r["service"]["active_ms"], 60000)
        self.assertTrue(self.owner["uplink_after"])
        self.assertEqual(self.record["summary_card"]["effect"], "applied")
        self.assertEqual(
            self.record["summary_card"]["wifi_card"]["evidence"],
            f"{current['objects']} X 16 KIB. OFFLINE",
        )

    def test_no_rates_after_tampering(self):
        row = self.rows[2]
        r = row["load"]["join"]
        for part, field, bad in (
            (row["load"]["build"], "template_header_sha256", "unknown"),
            (row["load"]["paging"], "restored", 0),
            (row["calibration"]["init"]["stop"], "faults", 1),
            (row, "translation_off", False),
            (r, "elapsed_us", 1),
            (r, "closed", 512),
            (r["traffic"], "successes", 0),
            (r["batches"][1], "times_us", []),
            (self.rows[4]["load"]["join"], "tx", 1),
            (self.rows[4]["load"]["join"]["service"], "error", 0),
            (self.rows[5]["load"]["join"]["service"], "done", 1),
            (self.owner["transfers"][-1], "verified", False),
            (self.owner["transfers"][-1], "requests", 20),
            (self.owner["transfers"][-1], "requests", 28),
            (self.owner["flows"][-1], "started", 0),
            (self.owner, "uplink_continuous", False),
            (self.record["erasure"], "status", 1),
            (self.record["reconnected"], "staged", 1),
            (self.record["final_cache"], "matches", 46),
        ):
            with (
                self.subTest(field=field),
                patch.dict(part, {field: bad}),
                self.assertRaises(ValueError),
            ):
                wifi_rates.rates(self.record)


class Guests(unittest.TestCase):
    def test_input_cues_on_screen(self):
        guests = json.loads((RESULTS / "wifi-input-guests.json").read_text())
        self.assertEqual([g["accelerator"] for g in guests], ["kvm", "tcg"])
        for g in guests:
            self.assertEqual(g["receiver"], touch_observer.PRELOAD_SOURCE)
            self.assertEqual(
                g["input_cues_on_map"], ["TAB TWICE + TOUCHPAD", "INPUT DONE"]
            )
            self.assertTrue(g["wifi_edit_confirmed"] and g["restored"])
            self.assertEqual(g["actions"], 2)
            self.assertGreater(g["dashboard_windows"], 0)

    def test_receiver_and_station(self):
        self.check_receiver(
            touch_observer.FIRST_SERVICE_SOURCE,
            "companion-guests.json",
            "wifi-service-guests.json",
        )
        self.check_receiver(
            touch_observer.PRELOAD_SOURCE,
            "companion-station-guests.json",
            "wifi-station-usb-guests.json",
        )

    def check_receiver(self, receiver, companion_record, station_record):
        companions = json.loads((RESULTS / companion_record).read_text())
        guests = json.loads((RESULTS / station_record).read_text())
        self.assertEqual([r["accelerator"] for r in companions], ["kvm", "tcg"])
        self.assertEqual([r["platform"] for r in guests], ["kvm", "tcg"])
        for record, station in zip(companions, guests, strict=True):
            self.assertEqual(record["receiver"], receiver)
            self.assertGreater(record["wait_s"], 20)
            self.assertGreater(record["service_turns"], record["dashboard_windows"])
            self.assertGreater(record["dashboard_windows"], 0)
            self.assertEqual(
                record["stops_verified"], ["explicit", "disconnect", "local_takeover"]
            )
            for flag in (
                "pin_tab_and_local_typing",
                "wifi_edit_confirmed",
                "confirmation_refused",
                "replacement_refused",
                "ordinary_activation_refused",
                "restored",
            ):
                self.assertTrue(record[flag])
            self.assertEqual(station["mode"], "resident")
            build = station["load"]["build"]
            self.assertEqual(
                (build["trial"], build["template_header_sha256"]),
                join.recorded_program("resident"),
            )
            self.assertEqual(build["receiver"], record["receiver"])
            self.assertTrue(station["screen_checked"])
            for cycle in (station, station["calibration"]):
                self.assertTrue(
                    cycle["translation_off"]
                    and cycle["restored"]
                    and cycle["view_selection_and_mouse_preserved"]
                )
                self.assertFalse(cycle["alive"] or cycle["retries"])
