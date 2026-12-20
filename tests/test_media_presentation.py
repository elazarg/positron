"""The host side of media: palettes, sinks, and the mapped frame ring.

None of this is on the machine, and that is the point — every piece here is a
replaceable display reflex. What the tests protect is the seam: the frame
carries palette *indices*, so a reflex that forgets the palette shows a
grey game and one that reads the wrong offset shows nothing at all. Both
happened.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

from harness.physical_media import (
    HEIGHT, RAM_BASE, WIDTH, Palette, SharedRam, TerminalSink, WindowSink,
)
from harness.wad import ENTRY, HEADER, PALETTE_BYTES, WadError, lump, playpal


def build_wad(lumps: dict[str, bytes], magic: bytes = b"IWAD") -> bytes:
    """The smallest real WAD: header, payloads, then the directory."""
    body = bytearray()
    entries = []
    offset = HEADER.size
    for name, payload in lumps.items():
        entries.append((offset + len(body), len(payload), name.encode("ascii")))
        body.extend(payload)
    directory = b"".join(
        ENTRY.pack(pos, size, name) for pos, size, name in entries
    )
    return HEADER.pack(magic, len(entries), HEADER.size + len(body)) + bytes(body) + directory


class WadReaderTests(unittest.TestCase):
    def _wad(self, data: bytes) -> Path:
        handle = tempfile.NamedTemporaryFile(suffix=".wad", delete=False)
        handle.write(data)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return Path(handle.name)

    def test_reads_a_named_lump(self) -> None:
        path = self._wad(build_wad({"PLAYPAL": b"\x01\x02\x03", "OTHER": b"zz"}))
        self.assertEqual(lump(path, "PLAYPAL"), b"\x01\x02\x03")
        self.assertEqual(lump(path, "OTHER"), b"zz")

    def test_lump_names_are_case_insensitive(self) -> None:
        path = self._wad(build_wad({"PLAYPAL": b"abc"}))
        self.assertEqual(lump(path, "playpal"), b"abc")

    def test_a_pwad_is_also_readable(self) -> None:
        path = self._wad(build_wad({"PLAYPAL": b"abc"}, magic=b"PWAD"))
        self.assertEqual(lump(path, "PLAYPAL"), b"abc")

    def test_something_that_is_not_a_wad_says_so(self) -> None:
        path = self._wad(b"not a wad at all, just bytes")
        with self.assertRaises(WadError):
            lump(path, "PLAYPAL")

    def test_a_missing_lump_is_an_error_not_an_empty_palette(self) -> None:
        path = self._wad(build_wad({"OTHER": b"zz"}))
        with self.assertRaises(WadError):
            playpal(path)

    def test_playpal_returns_one_768_byte_palette(self) -> None:
        palettes = bytes(range(256)) * 3 * 2  # two palettes' worth
        path = self._wad(build_wad({"PLAYPAL": palettes}))
        self.assertEqual(len(playpal(path)), PALETTE_BYTES)
        self.assertEqual(len(playpal(path, 1)), PALETTE_BYTES)
        with self.assertRaises(WadError):
            playpal(path, 2)

    def test_a_truncated_directory_is_refused(self) -> None:
        good = build_wad({"PLAYPAL": b"abc"})
        path = self._wad(good[:-4])
        with self.assertRaises(WadError):
            lump(path, "PLAYPAL")


class PaletteTests(unittest.TestCase):
    def test_no_palette_means_grey_not_a_guess(self) -> None:
        """A wrong palette looks like a working display showing another game."""
        rgb = Palette().rgb24(bytes([0, 128, 255]))
        self.assertEqual(rgb, bytes([0, 0, 0, 128, 128, 128, 255, 255, 255]))

    def test_indices_become_their_colours(self) -> None:
        table = bytearray(768)
        table[176 * 3 : 176 * 3 + 3] = b"\xff\x00\x00"   # Doom's pure red
        table[4 * 3 : 4 * 3 + 3] = b"\xff\xff\xff"
        palette = Palette(bytes(table))
        self.assertEqual(palette.rgb24(bytes([176])), b"\xff\x00\x00")
        self.assertEqual(palette.triple(4), (255, 255, 255))

    def test_a_frame_expands_to_three_bytes_a_pixel(self) -> None:
        frame = bytes(i & 0xFF for i in range(WIDTH * HEIGHT))
        self.assertEqual(len(Palette().rgb24(frame)), WIDTH * HEIGHT * 3)

    def test_a_palette_is_768_bytes_or_it_is_not_a_palette(self) -> None:
        with self.assertRaises(ValueError):
            Palette(b"\x00" * 767)


class SharedRamTests(unittest.TestCase):
    """The mapped frame ring, against a file standing in for guest RAM."""

    def _ram(self, size: int = 1 << 16) -> SharedRam:
        handle = tempfile.NamedTemporaryFile(suffix=".bin", delete=False)
        handle.write(b"\0" * size)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        ram = SharedRam(handle.name, base=RAM_BASE)
        self.addCleanup(ram.close)
        return ram

    def test_addresses_are_guest_physical(self) -> None:
        ram = self._ram()
        ram.write_u64(RAM_BASE + 40, 4402)
        self.assertEqual(ram.u64(RAM_BASE + 40), 4402)
        self.assertEqual(ram.read(RAM_BASE + 40, 8), struct.pack("<Q", 4402))

    def test_reads_outside_the_mapping_are_refused(self) -> None:
        ram = self._ram(4096)
        for call in (
            lambda: ram.read(RAM_BASE - 1, 8),
            lambda: ram.read(RAM_BASE + 4092, 8),
            lambda: ram.u64(RAM_BASE + 0x1000_0000),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_writes_outside_the_mapping_are_refused(self) -> None:
        ram = self._ram(4096)
        with self.assertRaises(ValueError):
            ram.write_u64(RAM_BASE + 4096, 1)

    def test_the_qemu_arguments_share_the_backing_file(self) -> None:
        args = SharedRam.qemu_args("/tmp/ram.bin", 1024)
        joined = " ".join(args)
        self.assertIn("memory-backend-file", joined)
        self.assertIn("share=on", joined, "without share=on the host sees nothing")
        self.assertIn("size=1024M", joined)
        self.assertIn("mem-path=/tmp/ram.bin", joined)
        self.assertIn("-machine", args)


class WindowSinkTests(unittest.TestCase):
    """A display that blocks is worse than one that drops.

    `media` says a stalled consumer may drop media but may not stop the
    producer. Write to a blocking pipe instead and a player slower than the
    machine stalls the whole presentation loop — including the keystrokes it
    reads — so the game appears to respond only to keys pressed seconds earlier.
    """

    def _sink(self, player: str) -> WindowSink:
        sink = WindowSink(player, palette=Palette(), scale=1)
        self.addCleanup(sink.close)
        return sink

    def test_a_player_that_never_reads_does_not_block_the_loop(self) -> None:
        # `sleep` ignores stdin entirely: the pipe fills and stays full.
        sink = self._sink("sleep 30")
        frame = bytes(WIDTH * HEIGHT)
        started = time.monotonic()
        for _ in range(20):
            sink.write(frame)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 2.0, "the sink blocked on a stalled player")
        self.assertGreater(sink.dropped, 0, "frames should be dropped, not queued")

    def test_a_player_that_reads_gets_whole_frames(self) -> None:
        sink = self._sink("cat")
        sink.write(bytes(WIDTH * HEIGHT))
        # `cat` drains, so the frame goes out whole rather than torn.
        self.assertTrue(sink.flush(2.0), "a frame was left partly written")
        self.assertEqual(sink.dropped, 0)

    def test_a_missing_player_says_so_instead_of_failing_later(self) -> None:
        with self.assertRaises(RuntimeError) as caught:
            WindowSink("definitely-not-a-real-player-binary")
        self.assertIn("--display window", str(caught.exception))

    def test_the_default_player_asks_for_low_latency(self) -> None:
        """Buffering turns a live view into a recording played back late."""
        for flag in ("nobuffer", "low_delay", "framedrop"):
            self.assertIn(flag, WindowSink.DEFAULT)

    def test_the_window_title_warns_that_the_window_is_deaf(self) -> None:
        """ffplay answers q/ESC/p/s itself; the game never sees them."""
        self.assertIn("TERMINAL", WindowSink.TITLE)
        self.assertNotIn(" ", WindowSink.TITLE, "a space would split the argv")
        argv = WindowSink.DEFAULT.format(
            width=WIDTH, height=HEIGHT, rate=WindowSink.RATE,
            title=WindowSink.TITLE, scaled_width=1, scaled_height=1,
        ).split()
        self.assertIn(WindowSink.TITLE, argv)


class TerminalSinkTests(unittest.TestCase):
    """The display with no seam: the terminal shows it and takes the keys.

    Every windowed sink splits the picture from the keyboard, and whichever one
    the operator looks at is the one they are not typing into. This one cannot
    have that bug.
    """

    def _sink(self, **kw) -> tuple[TerminalSink, int]:
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        sink = TerminalSink(output_fd=write_fd, **kw)
        self.addCleanup(lambda: os.close(write_fd))
        return sink, read_fd

    def _frame(self, index: int) -> bytes:
        return bytes([index]) * (WIDTH * HEIGHT)

    def test_a_pixel_becomes_its_palette_colour(self) -> None:
        table = bytearray(768)
        table[7 * 3 : 7 * 3 + 3] = b"\x11\x22\x33"
        sink, read_fd = self._sink(palette=Palette(bytes(table)), colour=True)
        sink.write(self._frame(7))
        drawn = os.read(read_fd, 1 << 20).decode()
        self.assertIn("\x1b[38;2;17;34;51m", drawn, "foreground is not the palette colour")
        self.assertIn("\x1b[48;2;17;34;51m", drawn, "background is not the palette colour")
        self.assertIn(TerminalSink.UPPER_HALF, drawn)

    def test_two_pixels_share_a_cell(self) -> None:
        """Half-blocks are what buy the vertical resolution."""
        sink, read_fd = self._sink(colour=True)
        pixels = bytearray(WIDTH * HEIGHT)
        for y in range(HEIGHT):
            for x in range(WIDTH):
                pixels[y * WIDTH + x] = 255 if y % 2 else 0
        sink.write(bytes(pixels))
        drawn = os.read(read_fd, 1 << 20).decode()
        self.assertIn("\x1b[38;2;", drawn)
        self.assertIn("\x1b[48;2;", drawn)

    def test_without_truecolour_it_still_draws(self) -> None:
        sink, read_fd = self._sink(colour=False)
        sink.write(self._frame(200))
        drawn = os.read(read_fd, 1 << 20).decode()
        self.assertNotIn("\x1b[38;2;", drawn, "no colour was asked for")
        self.assertTrue(drawn.strip(), "nothing was drawn at all")

    def test_a_short_frame_is_ignored_rather_than_torn(self) -> None:
        sink, read_fd = self._sink(colour=True)
        sink.write(b"\x00" * 10)
        os.set_blocking(read_fd, False)
        with self.assertRaises(BlockingIOError):
            os.read(read_fd, 4096)

    def test_it_resets_the_terminal_on_the_way_out(self) -> None:
        sink, read_fd = self._sink(colour=True)
        sink.close()
        self.assertIn("\x1b[0m", os.read(read_fd, 4096).decode())
        self.assertTrue(sink.closed)

    def test_truecolour_is_detected_from_the_environment(self) -> None:
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}, clear=True):
            self.assertTrue(TerminalSink.supports_truecolour())
        with mock.patch.dict(os.environ, {"TERM": "xterm"}, clear=True):
            self.assertFalse(TerminalSink.supports_truecolour())


class FrameRingLayoutTests(unittest.TestCase):
    """The offsets three separate implementations have to agree on.

    A document nobody reads cannot be wrong in a way that fails, so a payload
    offset of 64 in `protocols/media.md` against 128 in the producer, the
    `media-sink` recipe and the host reflex costs nothing until a fourth
    implementation trusts the document. This test is what reads it.

    The producer's side is `workloads/doom/port/positron_world.h`, which is
    POSITRON's own MIT header rather than fetched engine source — so this runs
    on a clean clone, with no Doom toolchain and nothing downloaded.
    """

    CONFIG = Path(__file__).resolve().parents[1] / "workloads" / "doom" / "port" / "positron_world.h"
    SPEC = Path(__file__).resolve().parents[1] / "protocols" / "media.md"
    SINK = Path(__file__).resolve().parents[1] / "build" / "recipes" / "media-sink.elf"
    GATE = Path(__file__).resolve().parents[1] / "build" / "gate" / "gate.elf"

    def documented(self, name):
        spec = self.SPEC.read_text(encoding="utf-8").split(f"## {name} ring")[1].split("## ")[0]
        fields = re.findall(r"^\| (\d+) \| 8 \| `([0-9A-Fa-f_x]+)` \|", spec, re.MULTILINE)
        self.assertEqual([int(offset) for offset, _ in fields], list(range(0, 64, 8)))
        return struct.pack("<8Q", *(int(value, 0) for _, value in fields))

    def test_documented_headers_are_the_launcher_bytes(self):
        from harness.worlds import interactive

        self.assertEqual(self.documented("Frame"), interactive.FRAME_HEADER)
        self.assertEqual(self.documented("Audio"), interactive.AUDIO_HEADER)

    def test_the_producer_and_the_spec_agree_on_the_offsets(self) -> None:
        config = self.CONFIG.read_text(encoding="utf-8")
        for macro, offset in (
            ("fb_dimensions_addr", 64),
            ("term_dimensions_addr", 68),
            ("fb_channels_addr", 24),
            ("fb_sequence_addr", 40),
            ("fb_consumer_addr", 48),
            ("framebuffer_start_addr", 128),
        ):
            self.assertIn(f"{macro} (fb_render_addr + {offset})", config)
        spec = self.SPEC.read_text(encoding="utf-8")
        for offset in ("| 40 |", "| 48 |", "| 128 |"):
            self.assertIn(offset, spec, f"media.md does not document offset {offset}")

    def test_the_recipe_acknowledges_at_the_documented_offset(self) -> None:
        recipe = Path(__file__).resolve().parents[1] / "recipes" / "media-sink" / "src"
        sources = list(recipe.glob("*.rs")) if recipe.is_dir() else []
        self.assertTrue(sources, recipe)
        text = "\n".join(path.read_text(encoding="utf-8") for path in sources)
        self.assertIn("+ 40", text)
        self.assertIn("+ 48", text)

    @unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
    @unittest.skipUnless(GATE.is_file() and SINK.is_file() and shutil.which("qemu-system-riscv64"),
                         "requires QEMU and python3 -m tools.build gate media-sink")
    def test_sink_checks_both_headers_after_producer_setup(self):
        from harness.elf import ElfImage
        from harness.protocol.schema import Priv
        from harness.rig.gateport import GatePortConfig, GatePortRig
        from harness.worlds.interactive import AUDIO_RING, FRAME_RING

        image = ElfImage.from_file(str(self.SINK))
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        rig = GatePortRig.launch(GatePortConfig(kernel=str(self.GATE), workdir=work.name))
        self.addCleanup(rig.close)
        for addr, data in image.load_plan():
            rig.poke_chunked(addr, data)
        rig.poke(image.symbols["CONFIG"], struct.pack("<2Q", FRAME_RING, AUDIO_RING))
        stats = image.symbols["STATS"]
        packed = struct.pack("<4H", 320, 200, 40, 16)
        for case, expected in (("valid", (1, 0)), ("packed", (0, 2)), ("short audio", (0, 3))):
            with self.subTest(case=case):
                rig.poke(stats, bytes(40))
                rig.poke(FRAME_RING, self.documented("Frame"))
                rig.poke(AUDIO_RING, self.documented("Audio"))
                rig.poke(FRAME_RING + 64, packed)  # private producer scratch words
                if case == "packed":
                    rig.poke(FRAME_RING + 8, packed[:4])
                if case == "short audio":
                    rig.poke(AUDIO_RING + 32, struct.pack("<Q", 512))
                rig.run(1, image.entry, {"sp": 0x81000000}, Priv.S)
                deadline = time.monotonic() + 5
                while True:
                    result = struct.unpack("<2Q", rig.peek(stats, 16))
                    if any(result) or time.monotonic() >= deadline:
                        break
                    time.sleep(.01)
                rig.park(1)
                self.assertEqual(result, expected)


class DoomArgumentTests(unittest.TestCase):
    """`--iwad "$WAD"` with `WAD` unset is a shell accident, not a bug report.

    argparse's `required=True` only means the flag appeared, so without these
    checks an empty string travels all the way into `InteractiveWorld.launch` and
    comes back as a traceback that never says which path it tried. These check the
    thing the operator actually reads: the message.
    """

    class Refused(Exception):
        """Stands in for `parser.error`, keeping the message instead of exiting."""

    def _parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(add_help=False)

        def refuse(message: str) -> None:
            raise self.Refused(message)

        parser.error = refuse  # type: ignore[method-assign]
        return parser

    def _refusal(self, value: str) -> str:
        from harness.worlds.doom import _check_iwad

        with self.assertRaises(self.Refused) as caught:
            _check_iwad(self._parser(), value)
        return str(caught.exception)

    def test_an_empty_path_says_the_variable_was_unset(self) -> None:
        message = self._refusal("")
        self.assertIn("empty path", message)
        self.assertIn("shell variable", message)

    def test_a_missing_file_names_the_path_it_tried(self) -> None:
        self.assertIn("/nonexistent/freedoom1.wad",
                      self._refusal("/nonexistent/freedoom1.wad"))

    def test_a_directory_is_distinguished_from_a_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("directory", self._refusal(tmp))

    def test_a_real_wad_passes_without_complaint(self) -> None:
        from harness.worlds.doom import _check_iwad

        handle = tempfile.NamedTemporaryFile(suffix=".wad", delete=False)
        handle.write(build_wad({"PLAYPAL": bytes(PALETTE_BYTES)}))
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        _check_iwad(self._parser(), handle.name)   # must not raise


if __name__ == "__main__":
    unittest.main()
