"""Small, replaceable Linux media reflexes for the media-v1 host bridge.

Every sink here takes the same thing — 320x200 bytes of `media-v1` frame, one
palette index per pixel — and none of them is on the machine. Replacing one
changes nothing about Doom, the gate, or the contract.

Colour comes from a `Palette` the caller reads out of its own IWAD (see
`harness/wad.py`). Without one these fall back to treating the index as a grey
level, which is legible but is not what the game looks like: index 176 is pure
red, not 69% grey.
"""

from __future__ import annotations

import fcntl
import mmap
import os
import shutil
import struct
import subprocess
import time
from pathlib import Path

FBIOGET_VSCREENINFO = 0x4600

WIDTH = 320
HEIGHT = 200

#: Where QEMU `virt` puts the start of RAM.
RAM_BASE = 0x8000_0000


class SharedRam:
    """A host view of the machine's RAM, for reflexes that must not be slow.

    Reading a 64,000-byte frame through the gate's 16550 costs about two
    seconds — fine for the operator's slideshow, useless as a display. QEMU can
    back guest memory with a file (`memory-backend-file,share=on`), so a host
    reflex can map it and read the frame ring at memory speed.

    This is the QEMU workshop standing in for a pixel channel, and it is worth
    being exact about what it is and is not. It is *not* a new gate verb or a
    hole in the port: it adds no authority the operator did not already have,
    and Doom cannot tell the difference. It is what a display controller does —
    read the framebuffer out of RAM without asking the CPU. What it is not is
    portable: on the BeagleV-Fire there is no host to map anything, and the
    real pixel channel DOOM.md still calls remaining work is still remaining.

    Available only where the machine was started with a shared backing file.
    """

    def __init__(self, path: Path | str, base: int = RAM_BASE) -> None:
        self.base = base
        self.file = open(path, "r+b")
        self.map = mmap.mmap(self.file.fileno(), 0)

    def read(self, address: int, length: int) -> bytes:
        start = address - self.base
        if start < 0 or start + length > len(self.map):
            raise ValueError(f"0x{address:x}+{length} is outside mapped RAM")
        return self.map[start : start + length]

    def u64(self, address: int) -> int:
        return struct.unpack("<Q", self.read(address, 8))[0]

    def write_u64(self, address: int, value: int) -> None:
        start = address - self.base
        if start < 0 or start + 8 > len(self.map):
            raise ValueError(f"0x{address:x} is outside mapped RAM")
        self.map[start : start + 8] = struct.pack("<Q", value)

    def close(self) -> None:
        try:
            self.map.close()
        finally:
            self.file.close()

    @staticmethod
    def qemu_args(path: Path | str, memory_mb: int, name: str = "positron-ram") -> tuple[str, ...]:
        """The QEMU arguments that make `path` the machine's RAM."""
        return (
            "-object",
            f"memory-backend-file,id={name},size={memory_mb}M,"
            f"mem-path={os.fspath(path)},share=on",
            "-machine",
            f"memory-backend={name}",
        )


class Palette:
    """256 RGB triples, and the lookup tables a sink needs to apply them."""

    def __init__(self, rgb: bytes | None = None) -> None:
        if rgb is None:
            # No IWAD to read: index as grey. Honest, and never wrong-coloured.
            rgb = bytes(value for i in range(256) for value in (i, i, i))
        if len(rgb) != 256 * 3:
            raise ValueError(f"a palette is 768 bytes, not {len(rgb)}")
        self.rgb = bytes(rgb)
        #: `bytes.translate` per channel is the fastest pure-stdlib route from
        #: an indexed frame to planar 8-bit channels.
        self._red = bytes(self.rgb[i * 3] for i in range(256))
        self._green = bytes(self.rgb[i * 3 + 1] for i in range(256))
        self._blue = bytes(self.rgb[i * 3 + 2] for i in range(256))

    def rgb24(self, indexed: bytes) -> bytes:
        """Expand indexed pixels to packed 8-bit RGB, three bytes per pixel."""
        out = bytearray(len(indexed) * 3)
        out[0::3] = indexed.translate(self._red)
        out[1::3] = indexed.translate(self._green)
        out[2::3] = indexed.translate(self._blue)
        return bytes(out)

    def triple(self, index: int) -> tuple[int, int, int]:
        return self.rgb[index * 3], self.rgb[index * 3 + 1], self.rgb[index * 3 + 2]


class WindowSink:
    """Present frames in a desktop window, via an operator-chosen player.

    The player is an ordinary external program fed raw RGB on stdin — `ffplay`
    by default because it is the one most likely to already be installed. It is
    the same arrangement as `SpeakerSink` and `aplay`: the reflex owns the
    device edge, and neither Doom nor the gate learns that a window exists.
    """

    #: `{scale}` is substituted with the requested magnification. The low-delay
    #: flags matter: ffplay's default is to buffer and pace, which turns a live
    #: view into a recording played back late.
    #:
    #: The window title carries a warning because the window is *deaf*: it is a
    #: one-way pixel sink, and ffplay answers the keyboard itself. Its bindings
    #: overlap Doom's badly enough to look like a half-working game — `q` and
    #: ESC quit the player, `p` and space pause it, `s` puts it in frame-step
    #: mode. All of that happens without a byte reaching the machine.
    DEFAULT = (
        "ffplay -hide_banner -loglevel error -fflags nobuffer -flags low_delay "
        "-framedrop -infbuf -sync video "
        "-f rawvideo -pixel_format rgb24 "
        "-video_size {width}x{height} -framerate {rate} -i - "
        "-vf scale={scaled_width}:{scaled_height}:flags=neighbor "
        "-window_title {title} -autoexit"
    )

    #: Spaces would split into separate argv entries, and this has to survive
    #: `.split()`. Underscores are ugly and are read anyway.
    TITLE = "POSITRON_doom_--_TYPE_IN_THE_TERMINAL,_this_window_is_display-only"

    #: ffplay's own bindings, for the message shown when the player exits.
    PLAYER_KEYS = "q and ESC quit it, p and space pause it, s frame-steps it"

    #: Frames a second offered to the player. The machine publishes about
    #: twice this; the surplus is dropped rather than queued.
    RATE = 35

    def __init__(self, command: str | None = None, *, palette: Palette | None = None,
                 scale: int = 3) -> None:
        self.palette = palette or Palette()
        self.dropped = 0
        self._pending = b""
        template = command or self.DEFAULT
        argv = template.format(
            width=WIDTH, height=HEIGHT, rate=self.RATE, title=self.TITLE,
            scaled_width=WIDTH * scale, scaled_height=HEIGHT * scale,
        ).split()
        binary = shutil.which(argv[0])
        if binary is None:
            raise RuntimeError(
                f"--display window needs {argv[0]} on PATH; install it, pass "
                "another player, or use a framebuffer device instead"
            )
        self.process = subprocess.Popen(
            [binary, *argv[1:]],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # The whole point of a *live* display: never block the presentation
        # loop waiting for the player. A blocking pipe made the loop advance
        # one frame per player frame, so the window fell steadily further
        # behind and the game appeared to respond only to keys pressed
        # seconds earlier. media-v1 says it in as many words — a stalled
        # consumer may drop media, it may not stop the producer.
        self._fd = self.process.stdin.fileno()
        os.set_blocking(self._fd, False)

    @property
    def closed(self) -> bool:
        return self.process.poll() is not None

    def write(self, pixels: bytes) -> None:
        """Show this frame if the player is ready, otherwise drop it."""
        if self.process.stdin is None or self.closed:
            return
        if self._pending:
            # A frame is half-written. Finish it or the stream desynchronises
            # and every later frame is torn; only then consider a new one.
            if not self._drain():
                self.dropped += 1
                return
        self._pending = self.palette.rgb24(pixels[: WIDTH * HEIGHT])
        self._drain()

    def flush(self, timeout: float = 1.0) -> bool:
        """Wait, briefly and boundedly, for a half-written frame to go out.

        `write` never waits, so a frame can be left partly sent when the
        machine stops publishing. Only used where waiting is correct: closing
        down, and tests.
        """
        deadline = time.monotonic() + timeout
        while self._pending and time.monotonic() < deadline:
            if self._drain():
                return True
            time.sleep(0.005)
        return not self._pending

    def _drain(self) -> bool:
        """Push what the pipe will take. True once the frame is fully gone."""
        while self._pending:
            try:
                written = os.write(self._fd, self._pending)
            except BlockingIOError:
                return False
            except (BrokenPipeError, OSError):
                # The operator closed the window. That ends the presentation,
                # not the world: the machine keeps running, Ctrl-] still works.
                self._pending = b""
                return True
            self._pending = self._pending[written:]
        return True

    def close(self) -> None:
        # Finish the frame in flight so the player is not fed a torn one.
        self.flush(0.5)
        if self.process.stdin is not None and not self.process.stdin.closed:
            try:
                self.process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)


class TerminalSink:
    """Draw the frame in the terminal itself, in colour.

    The windowed sinks put the picture in one window and read the keys from
    another, so whichever one the operator watches is the one they are not
    typing into. ffplay compounds it by answering `q`, `p` and `s` itself. This
    sink has no such split: the terminal shows the game and takes the keys.

    Each character cell is two pixels: `▀` with a foreground colour for the
    upper pixel and a background colour for the lower one.
    """

    UPPER_HALF = "▀"

    def __init__(self, palette: Palette | None = None, *, output_fd: int = 1,
                 colour: bool | None = None, status_rows: int = 0) -> None:
        self.palette = palette or Palette()
        self.output_fd = output_fd
        #: Lines kept below the picture. Anything printed to the terminal by
        #: someone else is erased by the next repaint, so text that should
        #: persist has to be redrawn as part of the frame.
        self.status_rows = status_rows
        self.status: list[str] = []
        self.dropped = 0
        self.closed = False
        if colour is None:
            colour = self.supports_truecolour()
        self.colour = colour
        self.columns, self.rows = self._size()

    @staticmethod
    def supports_truecolour() -> bool:
        if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
            return True
        return os.environ.get("TERM", "").endswith(("-truecolor", "-direct"))

    def _size(self) -> tuple[int, int]:
        try:
            size = os.get_terminal_size(self.output_fd)
        except OSError:
            return 80, 24
        # One row short: writing the bottom-right cell scrolls some terminals.
        return max(16, size.columns), max(8, size.lines - 1 - self.status_rows)

    def write(self, pixels: bytes) -> None:
        if len(pixels) < WIDTH * HEIGHT:
            return
        self.columns, self.rows = self._size()
        # Two pixels per cell vertically, so the picture is `rows * 2` tall.
        out = [self.UPPER_HALF and "\x1b[H"]
        xs = [x * WIDTH // self.columns for x in range(self.columns)]
        last_pair = None
        for row in range(self.rows):
            top = (row * 2) * HEIGHT // (self.rows * 2)
            bottom = (row * 2 + 1) * HEIGHT // (self.rows * 2)
            top_row = pixels[top * WIDTH : (top + 1) * WIDTH]
            bottom_row = pixels[bottom * WIDTH : (bottom + 1) * WIDTH]
            for x in xs:
                upper, lower = top_row[x], bottom_row[x]
                if not self.colour:
                    ramp = " .:-=+*#%@"
                    out.append(ramp[((upper + lower) // 2) * len(ramp) // 256])
                    continue
                if (upper, lower) != last_pair:
                    # Repeating identical colour codes is most of the payload
                    # in flat areas; skipping them roughly halves the output.
                    ur, ug, ub = self.palette.triple(upper)
                    lr, lg, lb = self.palette.triple(lower)
                    out.append(f"\x1b[38;2;{ur};{ug};{ub}m\x1b[48;2;{lr};{lg};{lb}m")
                    last_pair = (upper, lower)
                out.append(self.UPPER_HALF)
            out.append("\x1b[K")
            if row != self.rows - 1:
                out.append("\r\n")
            last_pair = None
        out.append("\x1b[0m")
        for line in self.status[-self.status_rows:] if self.status_rows else []:
            out.append("\r\n" + line[: self.columns] + "\x1b[K")
        try:
            os.write(self.output_fd, "".join(out).encode())
        except (BrokenPipeError, OSError):
            self.dropped += 1

    def say(self, line: str) -> None:
        """Add a line to the status area, to be redrawn with the next frame."""
        self.status.append(line)
        del self.status[: max(0, len(self.status) - 64)]

    def close(self) -> None:
        self.closed = True
        try:
            os.write(self.output_fd, b"\x1b[0m\x1b[2J\x1b[H")
        except (BrokenPipeError, OSError):
            pass


class FramebufferSink:
    """Present 320x200 indexed frames on a Linux fbdev framebuffer."""

    def __init__(self, path: str, *, palette: Palette | None = None) -> None:
        self.palette = palette or Palette()
        self.path = Path(path)
        self.fd = os.open(self.path, os.O_RDWR)
        info = bytearray(160)
        fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, info, True)
        self.xres, self.yres, _xvirt, _yvirt, self.bits = struct.unpack_from("<5I", info)
        self.red_offset, self.red_len = struct.unpack_from("<II", info, 32)
        self.green_offset, self.green_len = struct.unpack_from("<II", info, 40)
        self.blue_offset, self.blue_len = struct.unpack_from("<II", info, 48)
        self.line_length = self.xres * max(1, self.bits // 8)
        if self.bits not in (16, 32) or self.xres < 320 or self.yres < 200:
            self.close()
            raise RuntimeError(
                f"{path}: unsupported framebuffer {self.xres}x{self.yres}x{self.bits}; "
                "need at least 320x200 at 16 or 32 bpp"
            )

    @staticmethod
    def _fit(value: int, length: int) -> int:
        """An 8-bit channel in a field of `length` bits, however wide it is."""
        if length <= 0:
            return 0
        return value << (length - 8) if length >= 8 else value >> (8 - length)

    def _encode(self, index: int) -> int:
        """One palette index as this framebuffer's native pixel."""
        red, green, blue = self.palette.triple(index)
        return (
            (self._fit(red, self.red_len) << self.red_offset)
            | (self._fit(green, self.green_len) << self.green_offset)
            | (self._fit(blue, self.blue_len) << self.blue_offset)
        )

    def write(self, pixels: bytes) -> None:
        if len(pixels) < WIDTH * HEIGHT:
            return
        # 256 entries, not 320x200 of them: the conversion is per colour, and
        # the nearest-neighbour scale below only ever picks among these.
        native = [self._encode(index) for index in range(256)]
        cell = max(1, self.bits // 8)
        code = "<H" if self.bits == 16 else "<I"
        scale_x = self.xres / WIDTH
        scale_y = self.yres / HEIGHT
        columns = [min(WIDTH - 1, int(x / scale_x)) for x in range(self.xres)]
        for y in range(self.yres):
            sy = min(HEIGHT - 1, int(y / scale_y))
            source = pixels[sy * WIDTH : (sy + 1) * WIDTH]
            row = bytearray(self.line_length)
            for x, sx in enumerate(columns):
                struct.pack_into(code, row, x * cell, native[source[sx]])
            os.pwrite(self.fd, row, y * self.line_length)

    def close(self) -> None:
        if getattr(self, "fd", None) is not None:
            os.close(self.fd)
            self.fd = None


class SpeakerSink:
    """Stream media-v1 PCM to an operator-selected ALSA aplay device."""

    def __init__(self, device: str = "default") -> None:
        binary = shutil.which("aplay")
        if binary is None:
            raise RuntimeError("--speaker requires ALSA aplay")
        self.process = subprocess.Popen(
            [binary, "-q", "-D", device, "-t", "raw", "-f", "S16_LE", "-c", "2", "-r", "44100"],
            stdin=subprocess.PIPE,
        )

    def write(self, pcm: bytes) -> None:
        if self.process.stdin is not None and self.process.poll() is None:
            try:
                self.process.stdin.write(pcm)
                self.process.stdin.flush()
            except (BrokenPipeError, OSError):
                pass

    def close(self) -> None:
        if self.process.stdin is not None:
            self.process.stdin.close()
        self.process.terminate()
        self.process.wait(timeout=2)
