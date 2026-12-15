"""Exercise the operator link through a loopback relay and a port-free keyboard."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import secrets
import threading
import time

from harness import x86_boot, x86_lan as lan
from harness.rig.qmp import QmpClient
from harness.x86_operator import code, expected, request, transact
from harness.x86_relay import machine, serve
from tools import build_x86, x86_media


def trial(image, accel, *, bundle=None, bind="127.0.0.1"):
    key = secrets.token_bytes(32)
    history = []
    stop = threading.Event()
    with machine(image, accel, bundle=bundle) as gate, lan.listen(bind, 0) as listener, ThreadPoolExecutor(1) as pool:
        endpoint = listener.getsockname()
        start = time.monotonic()
        history.append(gate.state)
        worker = pool.submit(serve, listener, key, gate, history.append, stop)
        try:
            with lan.connect(*endpoint, key, 4) as ch:
                state = ch.recv()
                for text in ("set 530", "fault", "add 11", "spin", "xor 37"):
                    state = transact(ch, state, text)
                # Drop the client before receiving the next result.
                pending = request(state, "add 7")
                ch.send(pending)
            with lan.connect(*endpoint, key, 4) as ch:
                observed = ch.recv()
                if observed != expected(state, "add 7"):
                    raise RuntimeError("Missing or duplicate work after reconnect")
                ch.send(pending)
                try:
                    ch.recv()
                except ConnectionError:
                    pass
                else:
                    raise RuntimeError("Old decision was accepted")
            with lan.connect(*endpoint, key, 4) as ch:
                if ch.recv() != observed:
                    raise RuntimeError("Replay changed the gate")
                # A simple feedback controller chooses its next addition using readback.
                final = transact(ch, observed, f"add {900-observed['value']}")
                if final["value"] != 900:
                    raise RuntimeError("Failed to converge")
                transact(ch, final, "park")
            worker.result(timeout=5)
        finally:
            stop.set()
    return dict(accel=accel, same_host=True, connections=3, interrupted="add 7",
                stale_rejected=True, target=900, history=history,
                link_ms=round((time.monotonic()-start)*1000, 3))


def read_display(ppm):
    header = re.match(rb"P6\n(\d+) (\d+)\n255\n", ppm)
    if not header:
        raise ValueError("Unexpected framebuffer")
    w, h = map(int, header.groups())
    data = memoryview(ppm)[header.end():]
    k = min(w//512, h//360)
    if k < 1 or len(data) != 3*w*h:
        raise ValueError("Invalid frame size")
    width = min(w//k - 32, 656)
    x0, y0 = (w-width*k)//2, (h-min(h//k-32,416)*k)//2

    def glyph(x, y, scale, color):
        rows = []
        for r in range(7):
            row = 0
            for c in range(5):
                i = ((y0 + k*(y+scale*r))*w + x0 + k*(x+scale*c))*3
                row = (row << 1) | (data[i:i+3] == color)
            rows.append(row)
        return x86_boot.GLYPHS.get(tuple(rows), "?")

    white, green = bytes.fromhex("eff7ff"), bytes.fromhex("60e6ad")
    session = "".join(glyph(i*24,72,4,white) for i in range(8))
    value = "".join(glyph(i*18,158,3,white) for i in range(16))
    index = "".join(glyph(width-24*i+4,72,4,green) for i in range(5,0,-1)).lstrip("?")
    if not re.fullmatch("[A-F0-9]{8}",session) or not index.isdecimal():
        raise ValueError("Session not ready")
    return session.lower(), int(index), int(value,16)


def keyboard(image, accel, screenshot=None, radio=None):
    with machine(image, accel, keyboard=True, radio=radio) as work:
        path = str(work/"qmp.sock")
        QmpClient.wait_for_socket(path, time.monotonic()+8)
        with QmpClient(path, timeout=4) as monitor:
            def capture():
                monitor.execute("screendump", filename="link.ppm")
                return (work/"link.ppm").read_bytes()

            def wait_for(index, seconds=3):
                deadline = time.monotonic()+seconds
                while time.monotonic() < deadline:
                    try:
                        current = read_display(capture())
                        if current[1] == index:
                            return current
                    except ValueError:
                        pass
                    time.sleep(.1)
                raise TimeoutError(f"Failed to observe NEXT {index}")

            def type_code(digits):
                for qcode in [*digits, "ret"]:
                    monitor.execute("send-key", keys=[dict(type="qcode", data=qcode)], **{"hold-time":25})
                    time.sleep(.075)

            first = wait_for(1, 20)
            session = first[0]
            ticket = code(session, 1, "add 8")
            type_code(["2","backspace",*ticket])
            second = wait_for(2)
            type_code(ticket)
            time.sleep(.3)
            rejected = read_display(capture())
            type_code(code(session, 2, "spin"))
            third = wait_for(3)
            type_code(code(session, 3, "add 1"))
            fourth = wait_for(4)
            observations = [first, second, rejected, third, fourth]
            if observations != [(session,i,v) for i,v in [(1,43),(2,51),(2,51),(3,51),(4,52)]]:
                raise ValueError(f"Unexpected keyboard results {observations}")
            if screenshot:
                with screenshot.open("xb") as output:
                    output.write(capture())
            return dict(accel=accel, standalone=True, radio_files=radio is not None, screen=observations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["tcg","kvm"], default="tcg")
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--radio", type=Path, help="stage WIFI.UC and WIFI.PNV on a temporary virtual FAT for the keyboard run")
    args = parser.parse_args()
    image = build_x86.verified_image(link=True)
    print(json.dumps(dict(media=x86_media.verify(image), relay=trial(image, args.accel),
                          keyboard=keyboard(image, args.accel, args.screenshot, args.radio)), indent=2))
