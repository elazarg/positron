"""Rehearse two computers on one host: a keyboard world on the x86 gate that outlives its worker and relay.

One trial is one virtual machine. A keeper hosts it. An independent client
presses keys on its keyboard and samples its display. A relay process types
on its keyboard for a worker process, which stands in for the second
computer and computes what each key does. This supervisor starts and stops
those processes and writes down when. It never reads the display itself:
the verdict comes from `bench.x86_world_score` over the client's log.

    ./positron bench x86-world --out run/x86-world            # every scenario, TCG
    ./positron bench x86-world --accel kvm --repeat 3 --out run/x86-world-kvm
    ./positron bench x86-world --only relay --out run/one
    ./positron bench x86-world --rescore bench/results/x86-world/tcg    # no QEMU: score the archive again

Each scenario names the term it is scored on and the verdict it should get.
Four are controls. Two inject a worker fault and must fail: a successor
that repeats a command, and one that sends a command nobody asked for. One
replaces a worker that held nothing and must score unknown. One withholds
the relay's journal from the scorer and must score unknown.

This is one host standing in for two computers. See the report for what
that leaves untested.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

from bench import x86_world_score as score
from bench.x86_world_client import COVERAGE
from harness import x86_host, x86_lan as lan
from harness.x86_console import ScreenGate
from harness.x86_relay import Journal
from tools import build_x86, x86_media

ROOT = Path(__file__).resolve().parents[1]
ADVISER_DELAY = 1.5     # seconds the stand-in adviser takes, so a new key is visibly slower than a known one
THINK = 1.5             # seconds a worker holds a key in the replacement scenarios, the window it is killed in
OUTAGE = 4.0            # seconds a disconnect lasts


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Session:
    """One machine, one client, and the relays and workers a scenario starts and stops."""

    def __init__(self, image, accel, out, scratch):
        self.accel, self.out, self.scratch = accel, Path(out), Path(scratch)
        self.out.mkdir(parents=True)
        self.vm = self.scratch / "vm"
        self.key = self.scratch / "key"
        lan.make_key(self.key)
        self.port = free_port()
        self.processes = {}     # name -> (role, Popen)
        self.events = (self.out / "events.jsonl").open("w")
        self.generation = 0
        self.record = x86_host.start(image, self.vm, accel, lifetime=600)
        self.event("spawn", role="vm", name="vm", pid=self.record["qemu"], accel=accel)
        self.client = subprocess.Popen(
            [sys.executable, "-m", "bench.x86_world_client", str(self.vm), "--log", str(self.out / "client.jsonl")],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self._line(self.client, 30)
        self.event("spawn", role="client", name="client", pid=self.client.pid)

    def event(self, kind, **fields):
        record = dict(type=kind, t=time.monotonic(), **fields)
        self.events.write(json.dumps(record) + "\n")
        self.events.flush()
        return record

    @staticmethod
    def _line(process, seconds):
        """One line of a child's standard output, or an error naming the child."""
        import select
        ready, _, _ = select.select([process.stdout], [], [], seconds)
        line = process.stdout.readline() if ready else ""
        if not line:
            raise RuntimeError(f"{process.args[2]} did not answer within {seconds} s")
        return json.loads(line)

    def ask(self, command, seconds=60):
        self.client.stdin.write(command + "\n")
        self.client.stdin.flush()
        return self._line(self.client, seconds)

    def relay(self, name):
        with (self.out / f"{name}.stderr").open("w") as errors:
            process = subprocess.Popen(
                [sys.executable, "-m", "harness.x86_console", str(self.vm), "--journal", str(self.out / "relay.jsonl"),
                 "--key", str(self.key), "--port", str(self.port), "--name", name],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, stderr=errors)
        self.event("spawn", role="relay", name=name, pid=process.pid)
        self.processes[name] = ("relay", process)
        ready = self._line(process, 40)
        self.event("ready", role="relay", name=name, found=ready["attach"]["found"],
                   resolved=ready["attach"]["resolved"])
        return ready

    def worker(self, name, *, knows="0123456789", adviser=False, think=0.0, fault=None):
        self.generation += 1
        command = [sys.executable, "-m", "harness.x86_worker", "--port", str(self.port), "--key", str(self.key),
                   "--journal", str(self.out / "worker.jsonl"), "--name", name, "--generation", str(self.generation),
                   "--knows", knows, "--think", str(think), "--patience", "60"]
        if adviser:
            command += ["--adviser", f"{sys.executable} -m harness.x86_worker --advise --delay {ADVISER_DELAY}"]
        if fault:
            command += ["--fault", fault]
        with (self.out / f"{name}.stderr").open("w") as errors:
            process = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=errors)
        self.event("spawn", role="worker", name=name, pid=process.pid, generation=self.generation)
        self.processes[name] = ("worker", process)

    def signal(self, name, which):
        """Send KILL, STOP or CONT to a process this session started, and record when it had happened."""
        role, process = self.processes[name]
        if process.poll() is None:
            process.send_signal(getattr(signal, "SIG" + which))
            if which == "KILL":
                process.wait()
        return self.event("signal", role=role, name=name, signal=which, pid=process.pid)

    def journal(self, name, found, seconds=30):
        """Wait until a journal holds a line that satisfies `found`. Returns it, or None at the deadline."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for line in Journal.load(self.out / f"{name}.jsonl")[0]:
                if found(line):
                    return line
            time.sleep(.01)
        return None

    def play(self, keys, seconds=30):
        for key in keys:
            self.ask(f"press {key}")
            self.ask(f"settle {seconds}", seconds + 10)

    def screen(self):
        return self.ask("screen")["screen"]

    def finish_receipt(self):
        """Give a live relay its normal display deadline to record the last command.

        The client can see the effect before the relay sees it. The ledger
        permits one open intent. A withdrawn command can reuse its sequence,
        so only a matching receipt *after* the intent ends this wait.
        """
        deadline = time.monotonic() + ScreenGate.settle
        while True:
            pending = None
            for row in Journal.load(self.out / "relay.jsonl")[0]:
                key = (row.get("session"), row.get("sequence"))
                if row.get("type") == "intent":
                    pending = key
                elif row.get("type") == "receipt" and key == pending:
                    pending = None
            if pending is None or time.monotonic() >= deadline:
                return pending
            if not any(role == "relay" and p.poll() is None for role, p in self.processes.values()):
                return pending
            time.sleep(.01)

    def close(self):
        try:
            pending = self.finish_receipt()
        except OSError:
            pending = "unreadable journal"
        try:
            if self.client.poll() is None:
                self.client.stdin.write("quit\n")
                self.client.stdin.flush()
                self.client.wait(10)
        except (OSError, subprocess.TimeoutExpired):
            self.client.kill()
        self.event("teardown", unfinished_receipt=pending)
        for name, (_, process) in self.processes.items():
            if process.poll() is None:
                process.kill()
                process.wait()
            if process.stdout:
                process.stdout.close()
        for stream in (self.client.stdin, self.client.stdout):
            stream.close()
        x86_host.stop(self.vm)
        self.events.close()
        for path in self.out.glob("*.stderr"):
            if not path.stat().st_size:
                path.unlink()
        shutil.copy(self.vm / "vm.json", self.out / "vm.json")

    def evidence(self):
        return evidence(self.out)


def evidence(directory):
    """The four records of one trial as the scorer takes them. A file that is absent is None."""
    def load(name):
        path = Path(directory) / f"{name}.jsonl"
        return Journal.load(path)[0] if path.exists() else None
    return dict(client=load("client"), relay=load("relay"), worker=load("worker"), events=load("events"))


def judge(name, records):
    """Score one scenario's records. Everything here is recomputed from the raw files alone."""
    _, term, expected, withheld = SCENARIOS[name]
    given = {part: None if part in withheld else lines for part, lines in records.items()}
    result = score.score(given, term)
    seen = score.analyse(given["client"])
    takeovers = [dict(relay=r["relay"], entry_found=r["found"]["entry"], resolved=r["resolved"],
                      unsettled=r["unsettled"],
                      seconds_without_relay=r["gap"] and round(r["gap"]["to"] - r["gap"]["from"], 3))
                 for r in records["relay"] or [] if r.get("type") == "attach"]
    return dict(scenario=name, term=term, expected=expected, verdict=result["verdict"],
                as_expected=result["verdict"] == expected, reasons=result["reasons"], measures=result["measures"],
                coverage=result["coverage"], withheld=list(withheld),
                continuity=score.continuity(seen)["measures"], takeovers=takeovers,
                latencies=[dict(key=p["key"], seconds=p["latency"], outcome=p["outcome"], typeahead=p["typeahead"])
                           for p in seen["presses"]])


def rescore(directory):
    """Score every archived trial again from its raw files. Returns (reports, differences)."""
    reports, differences = [], []
    for path in sorted(Path(directory).glob("*/verdict.json")):
        stored = json.loads(path.read_text())
        again = json.loads(json.dumps(judge(stored["scenario"], evidence(path.parent))))
        differences += [f"{path.parent.name}: {field} was {stored.get(field)!r}, is now {again[field]!r}"
                        for field in again if stored.get(field) != again[field]]
        reports.append({**stored, **again})
    return reports, differences


# ---------------------------------------------------------------------------
# Scenarios. Each is a script for the supervisor and names what it is scored on.

def healthy(s):
    s.relay("r1")
    s.worker("w1")
    s.play("2325427826")


def void(s):
    s.relay("r1")
    s.worker("w1")
    s.play("982378")        # 9 means nothing; 8 means nothing until 7 has loaded a program


def unseen(s):
    s.relay("r1")
    s.worker("w1", knows="0234569", adviser=True)   # no rule for 1 reset, 7 tune or 8 boost
    s.play("23728127")


def _hold(s, key, by):
    """Press a key and return once the named worker has journaled that it received it."""
    sequence = s.screen()["next"]
    s.ask(f"press {key}")
    return s.journal("worker", lambda r: r.get("type") == "observation" and r.get("worker") == by
                     and r["next"] == sequence and r["input"] == key)


def worker_replacement(s, late=False, fault=None):
    s.relay("r1")
    s.worker("w1", think=THINK)
    s.play("23")
    _hold(s, "2", "w1")
    s.signal("w1", "STOP" if late else "KILL")      # it has the key and has not answered
    s.worker("w2", fault=fault)
    s.ask("settle 30", 40)
    if fault:
        s.ask("wait 1.5")                           # no key held: the faulty successor's repeat is admitted
    if late:
        s.signal("w1", "CONT")                      # the old worker wakes and sends its answer
        s.ask(f"wait {THINK + 1.5}")
    s.play("53")
    if late:
        s.signal("w1", "KILL")


def worker_late(s):
    worker_replacement(s, late=True)


def control_repeat(s):
    worker_replacement(s, fault="repeat")


def control_meddle(s):
    worker_replacement(s, fault="meddle")


def control_idle(s):
    """A worker replaced while it held nothing. The term has nothing to judge."""
    s.relay("r1")
    s.worker("w1")
    s.play("23")
    s.signal("w1", "KILL")
    s.worker("w2")
    s.play("253")


def _strike(s, key, delay):
    """Press a key and kill the live relay `delay` seconds after it journals its intent to type."""
    sequence = s.screen()["next"]
    s.ask(f"press {key}")
    s.journal("relay", lambda r: r.get("type") == "intent" and r["sequence"] == sequence)
    time.sleep(delay)


def relay_replacement(s, delay=.1):
    s.relay("r1")
    s.worker("w1")
    s.play("23")
    _strike(s, "2", delay)
    s.signal("r1", "KILL")                          # somewhere inside one command
    s.relay("r2")
    s.ask("settle 30", 40)
    s.play("53")


def both(s, delay=.1):
    s.relay("r1")
    s.worker("w1", think=THINK)
    s.play("23")
    _hold(s, "2", "w1")
    s.signal("w1", "KILL")
    s.worker("w2")
    s.ask("settle 30", 40)
    s.play("3")
    _strike(s, "2", delay)
    s.signal("r1", "KILL")
    s.relay("r2")
    s.ask("settle 30", 40)
    s.play("53")


def disconnect_worker(s):
    s.relay("r1")
    s.worker("w1")
    s.play("23")
    s.signal("w1", "KILL")
    s.ask("press 2")                                # held by the gate with nobody to answer it
    s.ask("show 5")
    s.ask("press 5")                                # type-ahead: the policy drops it
    s.ask(f"wait {OUTAGE}")
    s.worker("w2")
    s.ask("settle 30", 40)
    s.play("3")


def disconnect_relay(s):
    s.relay("r1")
    s.worker("w1")
    s.play("23")
    s.signal("r1", "KILL")
    s.ask("press 2")
    s.ask("show 5")
    s.ask("press 5")
    s.ask(f"wait {OUTAGE}")
    s.relay("r2")
    s.ask("settle 30", 40)
    s.play("3")


def disconnect_both(s):
    s.relay("r1")
    s.worker("w1")
    s.play("23")
    s.signal("w1", "KILL")
    s.signal("r1", "KILL")
    s.ask("press 2")                                # nothing but the gate is left to hold it
    s.ask("show 5")
    s.ask("press 5")
    s.ask(f"wait {OUTAGE}")
    s.relay("r2")
    s.ask("wait 1")
    s.worker("w2")
    s.ask("settle 30", 40)
    s.play("3")


SCENARIOS = {
    # name: (script, term, expected verdict, what the scorer is not given)
    "healthy": (healthy, "healthy", "pass", ()),
    "void": (void, "healthy", "pass", ()),
    "unseen": (unseen, "unseen", "pass", ()),
    "worker": (worker_replacement, "worker_replacement", "pass", ()),
    "worker-late": (worker_late, "worker_replacement", "pass", ()),
    "relay": (relay_replacement, "relay_replacement", "pass", ()),
    "both": (both, "both", "pass", ()),
    "disconnect-worker": (disconnect_worker, "disconnect", "pass", ()),
    "disconnect-relay": (disconnect_relay, "disconnect", "pass", ()),
    "disconnect-both": (disconnect_both, "disconnect", "pass", ()),
    "control-repeat": (control_repeat, "worker_replacement", "fail", ()),
    "control-meddle": (control_meddle, "worker_replacement", "fail", ()),
    "control-idle": (control_idle, "worker_replacement", "unknown", ()),
    "control-no-journal": (disconnect_relay, "disconnect", "unknown", ("relay",)),
}
DELAYS = (.1, .3, 0, .45, .2)   # where in a command the relay is killed, by repetition


def trial(image, accel, name, out, repetition=0):
    """Run one scenario on a fresh machine and score it. Raw records stay in `out`."""
    script = SCENARIOS[name][0]
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="x86-world-") as scratch:
        session = Session(image, accel, out, scratch)
        problem = None
        try:
            if script in (relay_replacement, both):
                script(session, DELAYS[repetition % len(DELAYS)])
            else:
                script(session)
        except (OSError, RuntimeError, ValueError) as exc:
            problem = f"{type(exc).__name__}: {exc}"   # the records so far are still scored
        finally:
            session.close()
        records = session.evidence()
    report = dict(judge(name, records), accel=accel, repetition=repetition, supervisor_problem=problem,
                  started=started, seconds=round(time.time() - started, 2))
    (Path(out) / "verdict.json").write_text(json.dumps(report, indent=1) + "\n")
    return report


def summarize(reports):
    """Totals by scenario and accelerator. Every trial is counted, expected or not."""
    table = {}
    for report in reports:
        row = table.setdefault((report["accel"], report["scenario"]), dict(
            accel=report["accel"], scenario=report["scenario"], term=report["term"], expected=report["expected"],
            trials=0, **{"pass": 0, "fail": 0, "unknown": 0}, as_expected=0, lost_inputs=0, repeated_inputs=0,
            interventions=0, typeahead_dropped=0, latencies=[], blind_seconds=0.0, max_gap=0.0))
        row["trials"] += 1
        row[report["verdict"]] += 1
        row["as_expected"] += report["as_expected"]
        for name in ("lost_inputs", "repeated_inputs", "interventions"):
            row[name] += report["continuity"].get(name, 0)
        row["typeahead_dropped"] += sum(p["typeahead"] and p["outcome"] != "applied" for p in report["latencies"])
        row["latencies"] += [p["seconds"] for p in report["latencies"] if p["outcome"] == "applied"]
        row["blind_seconds"] = round(row["blind_seconds"] + report["coverage"]["blind_seconds"], 3)
        row["max_gap"] = max(row["max_gap"], report["coverage"]["max_gap"] or 0)
    rows = []
    for row in table.values():
        values = sorted(row.pop("latencies"))
        row["latency"] = dict(count=len(values), median=values[len(values) // 2] if values else None,
                              max=values[-1] if values else None)
        rows.append(row)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    parser.add_argument("--out", type=Path, help="new directory for the raw records of every trial")
    parser.add_argument("--rescore", type=Path, metavar="DIRECTORY",
                        help="score an archived run again from its raw records and compare; boots nothing")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--only", action="append", choices=sorted(SCENARIOS), help="run just these scenarios")
    args = parser.parse_args(argv)
    if args.rescore:
        reports, differences = rescore(args.rescore)
        for line in differences:
            print(line)
        unexpected = [r for r in reports if not r["as_expected"]]
        print(f"{len(reports)} trials scored again from their records: {len(differences)} differences from the "
              f"stored verdicts, {len(reports) - len(unexpected)} with the expected verdict.")
        return 1 if differences or unexpected or not reports else 0
    if not args.out:
        parser.error("--out is required to run trials")
    try:
        image = build_x86.verified_image(link=True)
        args.out.mkdir(parents=True)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Cannot start. {exc}\n")
    reports = []
    for repetition in range(args.repeat):
        for name in args.only or SCENARIOS:
            report = trial(image, args.accel, name, args.out / f"{args.accel}-{name}-{repetition}", repetition)
            reports.append(report)
            print(f"{args.accel} {name:<20} {report['term']:<19} {report['verdict']:<8}"
                  f"{'' if report['as_expected'] else ' NOT AS EXPECTED '}"
                  f"{'; '.join(report['reasons'])[:150]}", flush=True)
    def said(*command):
        try:
            return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None

    host = dict(qemu=(said("qemu-system-x86_64", "--version") or "").splitlines()[:1], python=sys.version.split()[0],
                kernel=os.uname().release, cpus=os.cpu_count(), commit=said("git", "rev-parse", "HEAD"),
                uncommitted=said("git", "status", "--porcelain", "--untracked-files=no"))
    summary = dict(media=x86_media.verify(image), host=host, accel=args.accel, repeat=args.repeat, limits=score.LIMITS,
                   adviser_delay=ADVISER_DELAY, think=THINK, outage=OUTAGE, observer_coverage=COVERAGE,
                   rows=summarize(reports),
                   trials=[{k: r[k] for k in ("scenario", "repetition", "term", "expected", "verdict", "as_expected",
                                              "reasons", "supervisor_problem", "seconds")} for r in reports])
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    unexpected = [r for r in reports if not r["as_expected"]]
    print(f"{len(reports)} trials, {len(reports) - len(unexpected)} with the expected verdict.")
    return 1 if unexpected else 0


if __name__ == "__main__":
    sys.exit(main())
