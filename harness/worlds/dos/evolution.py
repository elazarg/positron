"""Exchange decisions at cooperative program boundaries in a live DOS session."""
import argparse
from collections import deque
import json
from pathlib import Path
import struct
import time

from harness.worlds.decisions import Interface, Sample, Failure, build, evaluate
from harness.worlds.optimization import Decisions
from .assist import packet, write_atomic
from .tracking import digest

HISTORY = 16


def read_port(folder):
    try:
        return json.loads((folder / "port.json").read_text())
    except FileNotFoundError:
        return None


def submit(folder, observed, action, spec, prediction, *, seconds=None):
    current = read_port(folder)
    if not observed or not current or current["token"] != observed["token"]:
        raise ValueError("Decision interface or generation changed")
    if not isinstance(prediction, str) or not prediction.strip() or len(prediction) > 512:
        raise ValueError("Supply a short prediction")
    if action == "try" and not current["trial"]:
        build(Interface.parse(current["schema"]), spec)
    elif action not in ("keep", "revert") or not current["trial"] or spec is not None:
        raise ValueError("Use try for a new candidate, keep or revert during its trial")
    if seconds is not None and (action != "try" or type(seconds) is not int or not 1 <= seconds <= 86400):
        raise ValueError("A timed trial needs 1–86400 seconds")
    data = json.dumps(dict(action=action, spec=spec, prediction=prediction, seconds=seconds)).encode()
    if len(data) > 16384:
        raise ValueError("Decision exceeds 16 KiB")
    write_atomic(folder / current["token"], data, exclusive=True)


def decode(data):
    if len(data) != 512 or data[:4] != b"PX1J":
        raise ValueError("Expected a program call")
    seq, generation, previous, allowed = struct.unpack_from("<IIHH", data, 4)
    schema = data[48:256].split(b"\0", 1)[0].decode("ascii")
    interface = Interface.parse(schema)
    if not allowed & 1 or allowed >> len(interface.actions):
        raise ValueError("Invalid action mask")
    values = struct.unpack_from(f"<{len(interface.inputs)}h", data, 16)
    return schema, interface, Sample(seq, values, allowed), (generation, previous)


class Port:
    """One launch, one schema, one outstanding action. DOS owns advancing the state."""

    def __init__(self, track, workshop, schema, interface, optimize=False):
        self.optimize = optimize
        self.engine = None
        self.reused = 0
        self.track, self.workshop = track, workshop
        self.schema, self.interface = schema, interface
        self.identity = {k: track.active[k] for k in ("request", "launch", "revision")}
        self.folder = track.folder
        self.saved = track.drive / ".decisions" / digest(
            (self.identity["revision"] + "\0" + schema).encode())
        self.samples = deque(maxlen=HISTORY)
        self.generation = self.version = 0
        self.calls = self.evaluations = self.max_us = 0
        self.confirmed = self.changed = 0
        self.last = None
        self.program = self.spec = self.trial = None
        self.note("interface opened", schema=schema)
        if self.saved.exists():
            try:
                saved = json.loads(self.saved.read_text())
                program = build(interface, saved["spec"])
                if program.digest != saved["digest"]:
                    raise ValueError("Saved rule digest changed")
                self.activate(program, saved["spec"])
                self.note("rule restored")
            except (ValueError, KeyError, TypeError, OSError) as exc:
                self.note("rule rejected", reason=str(exc))

    @property
    def token(self):
        return f'change-{self.identity["launch"]}-{self.version}'

    def state(self):
        return dict(**self.identity, generation=self.generation,
                    rule=self.program.digest if self.program else "local",
                    calls=self.calls, confirmed=self.confirmed, changed=self.changed)

    def note(self, event, **extra):
        self.track.note(event=event, **self.state(), **extra)

    def publish(self):
        state = dict(**self.state(), schema=self.schema, token=self.token, spec=self.spec,
                     trial=self.trial is not None, deadline=self.trial[2] if self.trial else None,
                     samples=[s.describe(self.interface) for s in self.samples])
        write_atomic(self.folder / "port.json", json.dumps(state).encode())

    def activate(self, program, spec):
        self.generation += 1
        self.program, self.spec = program, spec
        self.engine = None
        if self.optimize and isinstance(spec, list):
            self.engine = Decisions(self.workshop, self.interface, spec, self.report, self.track.session)
        self.confirmed = self.changed = 0
        self.first_change = None

    def report(self, state):
        self.track.log.note("Live optimization", source="controller",
                            state=dict(**state, launch=self.identity["launch"], generation=self.generation))

    def witness(self):
        """Keep the independent evidence available at promotion, including bad news."""
        try:
            report = json.loads((self.track.session / "watch.json").read_text())
            if (all(report[k] == v for k, v in self.identity.items())
                    and report["observed"] >= self.first_change and not report.get("ended")):
                return report
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def fallback(self, reason):
        self.version += 1
        self.note("rule withdrawn", reason=reason)
        program, spec = self.trial[:2] if self.trial else (None, None)
        if not self.trial and self.program:
            # A kept rule failed on a new input. Do not retry it on restart.
            try:
                self.saved.unlink(missing_ok=True)
            except OSError as error:
                self.note("rule removal failed", reason=str(error))
        self.trial = None
        self.activate(program, spec)
        self.note("rule resumed")

    def invoke(self, program, sample):
        start = time.monotonic_ns()
        engine = self.engine if program is self.program else None
        if engine:
            before = engine.native
        try:
            if engine:
                return engine(sample)
            return evaluate(self.workshop, program, sample)
        finally:
            if program:
                count = engine.native - before if engine else 1
                self.evaluations += count
                self.reused += int(not count)
                self.max_us = max(self.max_us, (time.monotonic_ns() - start) // 1000)

    def command(self, item):
        action, prediction = item["action"], item["prediction"]
        if action == "try" and not self.trial:
            candidate = build(self.interface, item["spec"])
            if self.program and self.program.digest == candidate.digest:
                raise ValueError("Candidate is already active")
            # Probe three actual inputs before allowing a live result. No
            # response from these calls is sent to the game.
            history = list(self.samples)[-3:]
            for sample in history:
                self.invoke(candidate, sample)
            seconds = item.get("seconds")
            deadline = None if seconds is None else time.monotonic() + seconds
            self.trial = self.program, self.spec, deadline
            self.activate(candidate, item["spec"])
            self.note("rule trial", prediction=prediction, spec=self.spec, probes=len(history), seconds=seconds)
        elif action == "keep" and self.trial:
            if not self.changed:
                raise ValueError("No nonlocal decision acknowledged yet")
            self.saved.parent.mkdir(mode=0o700, exist_ok=True)
            write_atomic(self.saved, json.dumps(dict(digest=self.program.digest, spec=self.spec)).encode())
            self.trial = None
            self.note("rule kept", prediction=prediction, witness=self.witness())
        elif action == "revert" and self.trial:
            self.fallback(prediction)
        else:
            raise ValueError("Stale rule action")

    def step(self, sample, receipt):
        if self.last:
            seq, generation, choice = self.last
            if sample.seq != ((seq + 1) & 0xffffffff) or receipt != (generation, choice):
                self.note("receipt mismatch", seq=sample.seq)
                self.last = None
                self.trial = None
                self.version += 1
                self.activate(None, None)
                self.samples.clear()
                self.note("rule resumed")
                self.publish()
                return packet(b"P")
            self.confirmed += 1
            if choice:
                self.changed += 1
                if self.changed == 1:
                    self.first_change = time.time()
                    self.note("decision acknowledged", seq=seq, action=self.interface.actions[choice],
                              before=self.samples[-1].describe(self.interface), after=sample.describe(self.interface))
        self.samples.append(sample)
        self.calls += 1
        if self.trial and self.trial[2] is not None and time.monotonic() >= self.trial[2]:
            self.fallback("Trial expired")
        path = self.folder / self.token
        queued = path.is_file()
        if queued:
            self.version += 1
            try:
                item = json.loads(path.read_text())
                self.command(item)
            except (ValueError, TypeError, KeyError, OSError) as exc:
                self.note("rule rejected", reason=str(exc))

        while True:
            try:
                choice = self.invoke(self.program, sample)
                break
            except Failure as error:
                # A failed trial can resume a previous rule, which itself
                # must still pass the current mask. Local is always legal.
                self.fallback(str(error))
        self.last = sample.seq, self.generation, choice
        self.publish()
        if queued:
            path.unlink(missing_ok=True)
        return packet(b"J", struct.pack("<IIH", *self.last))

    def close(self):
        self.note("interface closed", evaluations=self.evaluations, reused=self.reused, max_us=self.max_us,
                  unkept=self.trial is not None)
        (self.folder / "port.json").unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("action", choices=["show", "try", "keep", "revert"])
    parser.add_argument("token", nargs="?")
    parser.add_argument("spec", nargs="?", help="JSON rules or RV64 program")
    parser.add_argument("--expect")
    parser.add_argument("--seconds", type=int, help="Optional time limit for try, in seconds")
    args = parser.parse_args()
    folder = args.session / ".live"
    try:
        port = read_port(folder)
        if not port:
            raise ValueError("No active decision interface")
        if args.action == "show":
            print(json.dumps(port, indent=2))
        else:
            if port["token"] != args.token:
                raise ValueError("Use the current token from show")
            submit(folder, port, args.action, json.loads(args.spec) if args.spec else None,
                   args.expect, seconds=args.seconds)
            print("Queued for the next call. Check interventions.jsonl for the outcome.")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
