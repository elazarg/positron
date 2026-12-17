"""Check the observer's input handling, public rendering and release accounting."""

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

from harness.cockpit import __main__ as cockpit
from harness.cockpit import render, scene, state
from tools import build_x86


class DisplayTests(unittest.TestCase):
    def test_native_drawing_packets_are_bounded_and_do_not_echo_keys(self):
        measured = json.loads(Path("bench/results/x86-touch/panel.json").read_text())[
            "state"
        ]
        c = render.Canvas()
        scene.draw(c, {**measured, "private_key": "DO NOT ECHO"})
        data = b"".join(c.blocks())
        self.assertNotIn(b"DO NOT ECHO", data)
        self.assertIn(b"BELIEF STATE", data)
        self.assertIn(b"06CB:CD41", data)
        self.assertTrue(all(0 < len(block) <= 128 for block in c.blocks()))
        self.assertEqual(data, b"".join(c.commands))
        self.assertLess(len(list(c.blocks())), 60)
        header, raw = render.template({**measured, "private_key": "DO NOT ECHO"})
        self.assertNotIn(b"DO NOT ECHO", raw)
        self.assertEqual(
            struct.unpack("<HHH", header), (len(data), len(c.commands), len(raw))
        )
        self.assertIn(b"NEXT TEST LIFT AND CLICK", raw[len(data) :])
        self.assertLessEqual(len(raw), 5504)

    def test_real_names_are_only_hints_until_the_descriptor_matches(self):
        record = json.loads(
            Path("bench/results/x86-touch/live-initial.json").read_text()
        )
        pad = record["inventory"]
        header = struct.pack("<4s16s16s13I", b"PAD1", b"sample", b"test", *([0] * 13))
        view = state.view(header, record["metadata"], pad)
        self.assertEqual(view["hardware"][-1]["state"], "uncertain")
        self.assertEqual(view["beliefs"][1]["state"], "uncertain")
        self.assertNotIn("session", view)

    @unittest.skipUnless(shutil.which("cc"), "requires a C compiler")
    def test_repeat_motion_and_click(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "pointer"
            subprocess.run(
                [
                    "cc",
                    "-O2",
                    "-I",
                    str(build_x86.SOURCE),
                    "-x",
                    "c",
                    "-",
                    "-o",
                    str(app),
                ],
                check=True,
                input=b"""
#define POS_VERSION 8
#include "touch/observer.c"
#include <assert.h>
static u32 fb[1920*1080];
static struct boot_info mock;
static u8 buttons;
u32 dw_transfer(volatile u32 *unused,u32 *cmd,u32 n,u8 *out) {
    assert(n==64 && cmd[0]==44 && cmd[64]==0x300);
    copy(out,(const u8[]){6,0,2,buttons,6,0},6);
    return 0;
}
int main(void) {
    mock.framebuffer=(u64)fb; mock.stride=1920;mock.format=1;
    screen=&mock;shown=1;pad[4]=80;pad[5]=46;
    for(int i=0;i<100;i++)sample();
    assert(pad[3]==1 && pad[4]==86);
    buttons=1;
    for(int i=0;i<100;i++)sample();
    assert(pad[3]==2 && pad[4]==92 && pad[6]==1 && ink==0x60e6ad);
}
""",
            )
            subprocess.run([app], check=True)


class BootTests(unittest.IsolatedAsyncioTestCase):
    async def test_prepare_only_wakes_the_identified_synaptics_device(self):
        initial = json.loads(
            Path("bench/results/x86-touch/live-initial.json").read_text()
        )
        op = SimpleNamespace(request=AsyncMock())
        device = initial["inventory"]
        with (
            patch.object(
                cockpit.touch_observer,
                "package",
                return_value=(b"driver", {"sha256": "good"}),
            ) as package,
            patch.object(cockpit.touch, "connect", return_value={"digest": "good"}),
            patch.object(
                cockpit.touch, "operate", return_value={"ready": 1, "error": 0}
            ) as action,
            patch.object(cockpit.touch, "sample", return_value={"ready": 1}),
            patch.object(cockpit.asyncio, "sleep"),
        ):

            async def prepare(inventory):
                return await cockpit.prepare(op, None, initial["metadata"], inventory)

            with self.assertRaisesRegex(ValueError, "inventory"):
                await prepare({**device, "names": ["ELAN0504"]})
            package.assert_not_called()
            op.request.return_value = SimpleNamespace(data=bytes(30))
            with self.assertRaisesRegex(ValueError, "product"):
                await prepare(device)
            action.assert_awaited_once_with(op, "probe", [1, 1])
            action.reset_mock()
            op.request.return_value = SimpleNamespace(
                data=bytes(20) + bytes.fromhex("cb0641cd") + bytes(6)
            )
            self.assertEqual(await prepare(device), {"ready": 1})
            self.assertEqual(
                action.await_args_list,
                [
                    call(op, "probe", [1, 1]),
                    call(op, "wake", []),
                    call(op, "reset", []),
                ],
            )

    async def test_skip_newer_or_unfinished_releases(self):
        with (
            patch.object(
                cockpit.touch, "identify", return_value=cockpit.touch_observer.SOURCE
            ),
            patch.object(cockpit.touch, "revision") as revision,
            patch.object(cockpit.touch, "sample") as sample,
        ):
            for case in ({"trial": 1}, {"staged": 128}, {"generation": 9}):
                revision.return_value = {
                    "generation": 6,
                    "trial": 0,
                    "staged": 0,
                    **case,
                }
                with self.assertRaisesRegex(ValueError, "Inspect"):
                    await cockpit.display(None, None, release=(b"", {"generation": 8}))
            sample.assert_not_awaited()

    async def test_incomplete_frame_is_never_reported_as_drawn(self):
        measured = json.loads(Path("bench/results/x86-touch/panel.json").read_text())[
            "state"
        ]
        reply = SimpleNamespace(data=b"VIS8" + bytes(72))
        op = SimpleNamespace(request=AsyncMock(return_value=reply))
        with self.assertRaisesRegex(ValueError, "Incomplete scene"):
            await render.render(op, measured)

    async def test_single_text_request_has_no_drawing_commands(self):
        op = SimpleNamespace(request=AsyncMock())
        data = render.update(next_step="Try the USB mouse")
        self.assertEqual(data, b"NEXT TRY THE USB MOUSE")
        await render.text(op, data)
        op.request.assert_awaited_once_with(12, 9, data)
        with self.assertRaisesRegex(ValueError, "printable"):
            render.update(now="abc\nNEXT injection")
        with self.assertRaisesRegex(ValueError, "128 bytes"):
            await render.text(op, render.update(now="1" * 80, next_step="2" * 80))
        op.request.assert_awaited_once()
