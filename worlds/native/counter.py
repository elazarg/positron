#!/usr/bin/env python3
"""Example text-stats/1 service. Runs independently of POSITRON and the gate."""

import struct
import sys


def serve(source, sink):
    sink.write(b"text-stats/1 4096 Python example\n")
    sink.flush()
    for expected in range(1, 2**32):
        header = source.read(8)
        if not header:
            return
        seq, size = struct.unpack("<II", header)
        if seq != expected or size > 4096:
            raise ValueError("Invalid request")
        data = source.read(size)
        if len(data) != size:
            raise ValueError("Short read")
        text = data.decode()
        lines = text.split("\n")
        count = len(lines) - (lines[-1] == "")
        sink.write(f"{seq} {size} {len(text)} {count}\n".encode())
        sink.flush()


if __name__ == "__main__":
    serve(sys.stdin.buffer, sys.stdout.buffer)
