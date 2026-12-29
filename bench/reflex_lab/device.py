"""Independent, synthetic report adapter. Hidden wake rules stay here."""

import subprocess
from hashlib import sha256
from pathlib import Path

from bench.hid import pad

# Enter successive power states at these idle ticks. Each transition replaces
# the wake countdown. None of these timings is a hardware observation.
PROFILES = {
    "immediate": {0: 0},
    "sleep": {0: 1, 6: 6},
    "stages": {0: 0, 3: 2, 8: 4, 12: 7},
    "reversal": {0: 1, 3: 5, 8: 2, 13: 7},
    "timeout": {0: 1, 9: 12},
    "broken": {0: 2, 5: 5},
    "drift": {0: 1, 6: 6},
    "unstable": {0: 1, 6: 6},
    "spot": {0: 1, 6: 3},
    "boundaries": {0: 1, 6: 3},
    "notch": {0: 1, 6: 3},
}

# Replace the controller immediately before an external timing check.
CHANGES = {
    "spot": [{0: 1, 6: 7}],
    "boundaries": [{0: 1, 6: 7}],
    "notch": [{0: 1, 6: 3, 11: 7, 12: 3}],
    "drift": [{0: 1, 4: 4, 12: 7}],
    "unstable": [{0: 1, 4: 4, 12: 7}, {0: 1, 7: 5}],
}


class Controller:
    def __init__(self, states):
        self.states = states
        self.pending = None

    def interrupt(self, idle):
        if self.pending is not None or not 0 <= idle < 16:
            raise ValueError("Overlapping report or invalid idle interval")
        for tick in range(idle + 1):
            if tick in self.states:
                self.pending = self.states[tick]

    def wait(self, ticks):
        if self.pending is None or not 0 <= ticks < 8:
            raise ValueError("Unexpected timer")
        for _ in range(ticks):
            if self.pending:
                self.pending -= 1
        return not self.pending

    def transfer(self, packet, fault):
        if self.pending != 0:
            raise ValueError("Read before ready")
        self.pending = None
        # Actual bytes received and the length claimed by the report can
        # disagree. Even a failed operation may leave a plausible old buffer.
        status, size = 1, len(packet)
        frame = bytearray(packet)
        if fault == "error":
            status = 2
        elif fault == "short":
            size = 7
        elif fault == "reset":
            frame[:2] = b"\0\0"
        elif fault == "extended":
            frame[1] = 2
        elif fault == "other":
            frame[2] = 1
        elif fault == "mixed":
            status, size, frame[2] = 0, 0, 255
        elif fault is not None:
            raise ValueError(fault)
        return bytes([status, size]) + frame


def sample(states, gap, tick):
    # Each status experiment starts after a completed transfer. Discard
    # this instance before issuing another query, even when still pending.
    device = Controller(states)
    device.interrupt(gap)
    return device.wait(tick)


def controls(states):
    """Count independent status queries, with the same boundary requirement."""
    results = {}
    for method in ("linear", "binary", "previous"):
        schedule = []
        count = 0
        for gap in range(16):
            lo, hi = 0, 8
            while lo < hi:
                if method == "binary":
                    age = (lo + hi) // 2
                elif method == "previous" and schedule:
                    age = min(hi - 1, max(lo, schedule[-1]))
                else:
                    age = lo
                count += 1
                if sample(states, gap, age):
                    hi = age
                else:
                    lo = age + 1
            if lo == 8:
                schedule = None
                break
            schedule.append(lo)
        results[method] = count
        if method == "linear":
            reference = schedule
        elif schedule != reference:
            raise ValueError("Direct calibration disagrees")
    return reference, results


def frames(layout):
    """A stroke, lift, tap, second stroke and button, then six bad transfers."""
    _, script, _ = pad.transcript(layout)
    reports = [
        data[: int.from_bytes(data[:2], "little")] for out, data in script if not out
    ]
    for packet in reports:
        yield packet, None
    for fault in ("error", "short", "reset", "extended", "other", "mixed"):
        yield reports[0], fault
    # This has valid framing but violates the class driver's one-contact
    # restriction. Its cancellation belongs to the next layer.
    yield pad.packet(layout, 200, 120, count=2), None


def capture(layout, states, gap, tick, fault=None):
    """Expose one reply header after timing calibration. No layout names."""
    controller = Controller(states)
    controller.interrupt(gap)
    if not controller.wait(tick):
        raise ValueError("Calibration transfer before ready")
    # Use a contact outside the scored gestures.
    return controller.transfer(pad.packet(layout, 72, 130), fault)[:5]


def consumer(folder, layout):
    """Compile the existing class driver unchanged, outside the gate."""
    out = folder / layout
    out.mkdir()
    (out / "packets.h").write_bytes(pad.header(layout))
    exe = out / "consume"
    subprocess.run(
        [
            "cc",
            "-O2",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            out,
            "-I",
            pad.HERE,
            Path(__file__).with_name("consume.c"),
            pad.CORE / "pad.c",
            pad.CORE / "layout.c",
            "-o",
            exe,
        ],
        check=True,
    )
    return exe


def consume(exe, packets):
    data = subprocess.check_output([exe], input=packets)
    return [list(map(int, line.split())) for line in data.splitlines()]


def expected_events(layout):
    events = [[0, 0, 0, 0] for _ in range(10)]
    events[1] = [-170 if layout == "packed" else -169, -190, 0, 0]
    events[4] = [0, 0, 0, 1]
    events[6] = [-219 if layout == "predator" else -220, 0, 0, 0]
    events[8] = [0, 0, 1, 0]
    return events


def receipt(exe, frames, forwarded):
    """The consumer needs all eleven packets and checks final cancellation."""
    row = {
        "forwarded_sha256": sha256(forwarded).hexdigest(),
        "intact": forwarded == b"".join(frames),
    }
    if row["intact"]:
        events = consume(exe, forwarded)
        if events != expected_events("thinkpad"):
            raise ValueError("Unexpected class events")
        row["events"] = events
    return row
