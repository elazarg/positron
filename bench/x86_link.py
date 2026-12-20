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

from bench.x86_peer import exercise
from harness import x86_boot, x86_lan as lan, x86_program as program
from harness.rig.qmp import QmpClient
from harness.x86_operator import OPS, code, parked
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
            result = exercise(*endpoint, key)
            ledger = worker.result(timeout=5)
            if result["history"] != history:
                raise RuntimeError("Controller and relay observations disagree")
            # The relay's own receipts must tell the same story, one per command.
            receipts = [ledger.records.get(n) for n in range(1, len(history))]
            if (len(ledger.records) != len(history)-1 or ledger.open() or not ledger.settled()
                    or [r and r["reply"] for r in receipts] != history[1:]
                    or any(not note.startswith("acknowledgement") for r in receipts for note in r["missing"])):
                raise RuntimeError("Relay receipts are incomplete or disagree with the observations")
        finally:
            stop.set()
    return dict(accel=accel, same_host=True, **result,
                link_ms=round((time.monotonic()-start)*1000, 3))


STATUS = {"READY": "ready", "RETURNED": "returned", "FAULT RECOVERED": "fault", "TIMER PREEMPTED": "preempted",
          "PARKED": "parked", "CODE REJECTED": "rejected", "LOADED": "loaded",
          "DIVIDE ERROR": "divide-error", "INVALID OPCODE": "invalid-opcode"}


def read_screen(ppm, *, pending_program=False):
    """Decode what the operator screen says: identity, value, operation and outcome.

    The result uses the controller's names. `last` and `state` come from the
    operation and status text the gate drew, so a result with the right
    number and the wrong kind of operation is visible. `prompt` is the entry
    label and `exit` is the POWER OFF TO EXIT line of a parked gate.
    With pending_program=True decode the long entry before Enter and
    require a complete load code for this session and sequence.
    This reads the gate's own claim. It is not an independent measurement
    of the fault or the timer interrupt.
    """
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
        return x86_boot.GLYPHS.get(tuple(rows), "?" if any(rows) else " ")

    def text(x, y, scale, color, count):
        return "".join(glyph(x + 6*scale*i, y, scale, bytes.fromhex(color)) for i in range(count)).rstrip()

    white, green, red, cyan, dim = "eff7ff", "60e6ad", "ff836e", "61ddeb", "91aabf"
    session = text(0, 72, 4, white, 8)
    value = text(0, 158, 3, white, 16)
    index = "".join(glyph(width-24*i+4, 72, 4, bytes.fromhex(green)) for i in range(5,0,-1)).lstrip("? ")
    if not re.fullmatch("[A-F0-9]{8}",session) or not index.isdecimal() or not re.fullmatch("[A-F0-9]{16}", value):
        raise ValueError("Session not ready")
    right = width-214
    status = text(right, 132, 2, green, 15) or text(right, 132, 2, red, 15)
    operation = text(right+108, 158, 3, cyan, 5)
    red_status = status in ("CODE REJECTED", "DIVIDE ERROR", "INVALID OPCODE")
    if status not in STATUS or operation.lower() not in OPS or red_status != bool(
            text(right, 132, 2, red, 15)):
        raise ValueError(f"Unreadable status {status!r} or operation {operation!r}")
    result = dict(session=session.lower(), next=int(index), value=int(value,16),
                  last=operation.lower(), state=STATUS[status],
                  prompt=text(0, 210, 2, dim, 13) or None, exit=text(0, 226, 3, green, 17) == "POWER OFF TO EXIT")
    if pending_program:
        digits = "".join(glyph(i%16*12 + (i%16)//4*10, 210 + i//16*16, 2, bytes.fromhex(white))
                         for i in range(8 + 2*program.LIMIT)).rstrip()
        body = program.decode(digits[4:-4])
        if code(result["session"], result["next"], "load " + body) != digits:
            raise ValueError("Incomplete or invalid program entry")
        result["entry"] = body
    return result


def shown(state):
    """What the screen must say for a controller state. The program text is not displayed."""
    return dict(session=state["session"], next=state["next"], value=state["value"], last=state["last"],
                state=state["state"], exit=parked(state),
                prompt=None if parked(state) else
                "RETRY CODE" if state["state"] == "rejected" else "OPERATOR CODE")


def read_display(ppm):
    """Session, NEXT and VALUE only. Use `read_screen` to check what was done."""
    screen = read_screen(ppm)
    return screen["session"], screen["next"], screen["value"]


def keyboard(image, accel, screenshot=None, radio=None):
    with machine(image, accel, keyboard=True, radio=radio) as work:
        path = str(work/"qmp.sock")
        QmpClient.wait_for_socket(path, time.monotonic()+8)
        with QmpClient(path, timeout=4) as monitor:
            def capture():
                monitor.execute("screendump", filename="link.ppm")
                return (work/"link.ppm").read_bytes()

            def wait_for(index, seconds=3, state=None):
                deadline = time.monotonic()+seconds
                while time.monotonic() < deadline:
                    try:
                        current = read_screen(capture())
                        if current["next"] == index and state in (None, current["state"]):
                            return current
                    except ValueError:
                        pass
                    time.sleep(.1)
                raise TimeoutError(f"Failed to observe NEXT {index}" + (f" with {state}" if state else ""))

            def type_code(digits):
                for qcode in [*digits, "ret"]:
                    monitor.execute("send-key", keys=[dict(type="qcode", data=qcode)], **{"hold-time":25})
                    time.sleep(.075)

            first = wait_for(1, 20)
            session = first["session"]
            ticket = code(session, 1, "add 8")
            type_code(["2","backspace",*ticket])
            second = wait_for(2)
            type_code(ticket)
            rejected = wait_for(2, state="rejected")
            type_code(code(session, 2, "spin"))
            third = wait_for(3)
            type_code(code(session, 3, "add 1"))
            fourth = wait_for(4)
            screens = [first, second, rejected, third, fourth]
            observations = [(s["session"], s["next"], s["value"]) for s in screens]
            if observations != [(session,i,v) for i,v in [(1,43),(2,51),(2,51),(3,51),(4,52)]]:
                raise ValueError(f"Unexpected keyboard results {observations}")
            # The numbers alone cannot tell a preempted loop from arithmetic that keeps VALUE.
            status = [(s["last"], s["state"]) for s in screens]
            if status != [("boot","ready"), ("add","returned"), ("add","rejected"), ("spin","preempted"),
                          ("add","returned")]:
                raise ValueError(f"Unexpected operations or outcomes on screen {status}")
            if screenshot:
                with screenshot.open("xb") as output:
                    output.write(capture())
            return dict(accel=accel, standalone=True, radio_files=radio is not None, screen=observations,
                        status=status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accel", choices=["tcg","kvm"], default="tcg")
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--radio", type=Path, help="stage WIFI.UC and WIFI.PNV on a temporary virtual FAT for the keyboard run")
    args = parser.parse_args()
    image = build_x86.verified_image(link=True)
    print(json.dumps(dict(media=x86_media.verify(image), relay=trial(image, args.accel),
                          keyboard=keyboard(image, args.accel, args.screenshot, args.radio)), indent=2))
