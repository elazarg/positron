"""Small, replaceable Linux media reflexes for the media-v1 host bridge."""

from __future__ import annotations

import fcntl
import os
import shutil
import struct
import subprocess
from pathlib import Path

FBIOGET_VSCREENINFO = 0x4600


class FramebufferSink:
    """Present 320x200 indexed frames on a Linux fbdev framebuffer."""

    def __init__(self, path: str) -> None:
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

    def write(self, pixels: bytes) -> None:
        if len(pixels) < 320 * 200:
            return
        scale_x = self.xres / 320
        scale_y = self.yres / 200
        for y in range(self.yres):
            sy = min(199, int(y / scale_y))
            row = bytearray(self.line_length)
            for x in range(self.xres):
                sx = min(319, int(x / scale_x))
                value = pixels[sy * 320 + sx]
                if self.bits == 16:
                    pixel = ((value >> 3) << self.red_offset) | ((value >> 2) << self.green_offset) | ((value >> 3) << self.blue_offset)
                    struct.pack_into("<H", row, x * 2, pixel)
                else:
                    pixel = (value << self.red_offset) | (value << self.green_offset) | (value << self.blue_offset)
                    struct.pack_into("<I", row, x * 4, pixel)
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
