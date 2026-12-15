"""Bind screen measurements to a DOS program at its ordinary BIOS input polls."""
from collections import deque
import json
import struct
import time

from harness.worlds.decisions import Interface, Sample
from .assist import packet, write_atomic
from .evolution import Port

SCHEMA = "alignment:delta player target step:local lower higher"
# Four opaque BIOS arrows, twice each, in different orders.
PROBES = (1, 2, 3, 4, 4, 3, 2, 1)


class Measurement:
    """Possible 16-bit locations consistent with every observed coordinate."""
    def __init__(self):
        self.candidates = None
        self.seen = set()

    def observe(self, data, x):
        if type(x) is not int or not 0 <= x < 320:
            raise ValueError("Expected a horizontal screen coordinate")
        match = x.to_bytes(2, "little")
        candidates = set()
        index = data.find(match)
        while index != -1:
            candidates.add(index)
            index = data.find(match, index+1)
        self.seen.add(x)
        if self.candidates is None:
            self.candidates = candidates
        else:
            self.candidates &= candidates

    @property
    def offset(self):
        if len(self.seen) >= 2 and len(self.candidates) == 1:
            return next(iter(self.candidates))


def controls(trials):
    effects = {}
    for item in trials:
        effects.setdefault(item["key"], []).append(item["after"]-item["before"])
    if set(effects) != set(PROBES) or any(len(v) != 2 or v[0] != v[1] for v in effects.values()):
        raise ValueError("Inconsistent input effects")
    moving = sorted((v[0], k) for k, v in effects.items() if v[0])
    if len(moving) != 2 or moving[0][0] != -moving[1][0]:
        raise ValueError("Expected one pair of opposite movements")
    return moving[0][1], moving[1][1], moving[1][0]


class Probe:
    def __init__(self, trial):
        self.trial = trial
        self.track = trial.track
        self.size = self.track.active["size"]
        self.identity = {k: self.track.active[k] for k in ("request", "launch", "revision")}
        self.path = trial.folder / "probe.json"
        self.frame = bytearray()
        self.narrow = 0
        self.header = self.site = None
        self.polls = self.repeats = self.previous = 0
        self.player, self.target = Measurement(), Measurement()
        self.tests = []
        self.recent = deque(maxlen=4)
        self.agree = self.differ = self.streak = 0
        self.checked = 0
        self.wait = 0
        self.sent = self.outstanding = 0
        self.phase = "search"
        self.publish()

    def note(self, event, **extra):
        self.track.note(event=event, **self.identity, polls=self.polls, site=self.site, **extra)

    def publish(self, **extra):
        state = dict(**self.identity, phase=self.phase, polls=self.polls, site=self.site,
                     tests=self.tests, **extra)
        write_atomic(self.path, json.dumps(state).encode())

    def close(self):
        self.note("discovery ended", phase=self.phase, matches=self.agree, disagreements=self.differ,
                  narrow=self.narrow)
        self.path.unlink(missing_ok=True)

    def receive(self, data):
        """Reassemble bounded pieces. A partial image cannot elicit an input."""
        if len(data) != 512 or self.phase == "stopped":
            return packet(b"P")
        seq, site, ack, offset, length = struct.unpack_from("<5H", data, 4)
        slim = data[3:4] == b"G"
        try:
            if slim:
                if self.phase != "bound":
                    raise ValueError("Coordinates sent before discovery")
                self.narrow += 1
                key = self.poll(seq, site, ack, (offset, length))
            else:
                if self.phase == "bound":
                    raise ValueError("Expected two coordinates after discovery")
                if offset == 0:
                    self.frame.clear()
                    self.header = seq, site, ack
                if (self.header != (seq, site, ack) or offset != len(self.frame)
                        or length != min(496, self.size-offset) or length <= 0):
                    raise ValueError("Incomplete or mixed program snapshot")
                self.frame.extend(data[16:16+length])
                if len(self.frame) < self.size:
                    return None
                self.header = None
                key = self.poll(seq, site, ack)
                self.frame.clear()
        except ValueError as exc:
            self.frame.clear()
            self.phase = "stopped"
            if self.trial.port:
                self.trial.port.close()
                self.trial.port = None
            self.note("discovery stopped", reason=str(exc))
            self.publish(reason=str(exc))
            return packet(b"P")
        self.outstanding = key
        body = struct.pack("<HH", seq, key)
        if self.phase == "bound" and not slim:
            body += struct.pack("<HH", self.player.offset+256, self.target.offset+256)
        return packet(b"O", body)

    def screen(self):
        try:
            state = json.loads((self.track.session/"watch.json").read_text())
        except FileNotFoundError:
            return None
        if (not all(state.get(k) == v for k, v in self.identity.items()) or state.get("ended")
                or time.time() - state["observed"] > .3 or state["result"]["status"] != "observing"):
            return None
        return state

    def poll(self, seq, site, ack, coordinates=None):
        start = site - 256
        if coordinates is None and (start < 0 or self.frame[start:start+2] != b"\xcd\x16"):
            raise ValueError("Missing BIOS call at the reported site")
        if seq != ((self.previous+1) & 0xffff) or ack != self.outstanding:
            raise ValueError("Input sequence or consumption mismatch")
        self.previous = seq
        self.polls += 1
        if self.phase == "search":
            self.repeats = self.repeats + 1 if self.site == site else 1
            self.site = site
            if self.polls > 60:
                raise ValueError("Could not find a repeatable poll site")
            if self.repeats < 4:
                return 0
            self.phase = "measure"
            self.note("poll located")
            self.publish()
        if site != self.site:
            raise ValueError("Input site changed")
        if self.phase == "bound":
            return self.guide(ack, *coordinates)
        report = self.screen()
        if self.polls > 600:
            raise ValueError("Could not bind both coordinates")
        if report is None or self.polls < self.wait or report["observed"] <= self.sent + .08:
            return 0
        frame = report["result"]
        if frame.get("target") is None or frame.get("player") is None:
            return 0
        if type(frame.get("center")) is not int or not -320 < frame["center"] < 320:
            raise ValueError("Expected a visual center adjustment")
        if self.phase == "measure":
            self.player.observe(self.frame, frame["player"])
            self.target.observe(self.frame, frame["target"])
            if self.sent:
                item = dict(before=self.before, after=frame["player"], key=PROBES[len(self.tests)])
                self.tests.append(item)
                self.note("input measured", **item,
                          player_matches=len(self.player.candidates), target_matches=len(self.target.candidates))
            if len(self.tests) < len(PROBES):
                self.before = frame["player"]
                self.wait = self.polls + 4
                self.sent = time.time()
                self.publish()
                return PROBES[len(self.tests)]
            self.lower, self.higher, self.step = controls(self.tests)
            if self.player.offset is None:
                raise ValueError("No unique controlled coordinate")
            self.center = frame["center"]
            self.phase = "ready"
            self.note("controls learned", lower=self.lower, higher=self.higher, step=self.step)
            self.publish(step=self.step)
        if self.target.offset is None:
            # A stationary goal cannot identify a variable. Wait for its first move.
            if frame["target"] not in self.target.seen:
                self.target.observe(self.frame, frame["target"])
            if self.target.offset is None:
                return 0
        if abs(self.target.offset - self.player.offset) < 2:
            raise ValueError("Overlapping coordinates")
        self.phase = "bound"
        self.last_report = time.monotonic()
        binding = dict(player=self.player.offset+256, target=self.target.offset+256, center=self.center,
                       lower=self.lower, higher=self.higher, step=self.step)
        self.note("state located", **binding)
        self.trial.port = Port(self.track, self.trial.workshop, SCHEMA, Interface.parse(SCHEMA), self.trial.optimize)
        self.publish(**binding)
        x, target = (struct.unpack_from("<H", self.frame, m.offset)[0] for m in (self.player, self.target))
        return self.guide(0, x, target)

    def guide(self, ack, x, target):
        # Only the discovered program state supplies the control signal.
        if x >= 320 or target >= 320:
            raise ValueError("Coordinates outside the measured display")
        # Check independent observations against a short history for display lag.
        # A missing ball is normal behind occlusions. Sustained disagreement is not.
        self.recent.append((x, target))
        report = self.screen()
        if report and report["samples"] > self.checked:
            self.checked = report["samples"]
            self.last_report = time.monotonic()
            r = report["result"]
            if r.get("target") is not None and r.get("player") is not None:
                if (r["player"], r["target"]) in self.recent:
                    self.agree += 1
                    self.streak = 0
                else:
                    self.differ += 1
                    self.streak += 1
                if self.streak >= 4:
                    raise ValueError("State no longer predicts the displayed coordinates")
        if time.monotonic() - self.last_report > 1:
            raise ValueError("Lost the independent display observer")
        port = self.trial.port
        sample = Sample(self.polls, (target-x-self.center, x, target, self.step), 7)
        keys = (0, self.lower, self.higher)
        receipt = port.last[1] if port.last else 0, keys.index(ack)
        reply = port.step(sample, receipt)
        if reply[2:3] != b"J":
            raise ValueError("Decision receipt mismatch")
        return keys[port.last[2]]
