"""E2: keep records across lost replies, full media, failed writes and power cuts.

Runs the cases of `bench.records_cases` against the guest record service in
QEMU, with no worker of any kind: the runner launches the world, an
independent client process stores and reads records over TCP, and the runner
injects one fault per trial. Each trial is scored afterwards from the client's
private log, the injector's timeline and an offline scan of the disk image.

    ./positron bench records --workdir run/e2            # the whole suite
    ./positron bench records --workdir run/e2 --case cut-before-second-flush
    ./positron bench records --verify bench/results/operator-e2
    ./positron bench records --model                     # the host model only

Every trial names its backend. `file` is QEMU's raw file driver with
`cache=writeback`: a write the guest saw complete is in the host's page cache
and survives a kill of the emulator. `nbd-volatile` is a test backend that
keeps completed writes in memory until a flush and discards them when the
emulator dies. `nbd-writethrough` is the same backend applying every write at
once. A durability result holds for the backend it was measured on.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench import records_verdict as verdict  # noqa: E402
from bench.record_client import read_log  # noqa: E402
from bench.records_cases import (  # noqa: E402
    CASE_SLOTS, CASES, DURABLE, ModelRig, Rig, _expect, run_case, write_trial,
)
from harness.devices.faultdisk import FaultDisk  # noqa: E402
from harness.devices.nbd_backend import NbdBackend  # noqa: E402

BACKENDS = ("file", "nbd-volatile", "nbd-writethrough")
SLOTS = {**CASE_SLOTS, "random-kill": 64}
#: How long a cut at a held request waits for a reply that is already in
#: transit. Well under the driver's 5 s request timeout, so the guest is still
#: waiting on the held request when the emulator is killed.
GRACE_S = 0.75
DEFECT = "record-store-earlyack"


class ClientProcess:
    """The independent client, in its own process, driven over a pipe."""

    def __init__(self, log: Path, seed: int):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "bench.record_client", "--log", str(log), "--seed", str(seed)],
            cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self._answers: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._read, name="positron-client-answers", daemon=True).start()
        self.port = self.receive(20.0)["port"]

    def _read(self) -> None:
        for line in self.process.stdout:
            self._answers.put(line)

    def send(self, cmd: str, **arguments: Any) -> None:
        self.process.stdin.write(json.dumps({"cmd": cmd, **arguments}) + "\n")
        self.process.stdin.flush()

    def receive(self, timeout: float = 90.0) -> dict[str, Any]:
        try:
            return json.loads(self._answers.get(timeout=timeout))
        except queue.Empty:
            raise RuntimeError("the client process did not answer") from None

    def ask(self, cmd: str, **arguments: Any) -> dict[str, Any]:
        self.send(cmd, **arguments)
        return self.receive()

    def __getattr__(self, name: str) -> Callable[..., dict[str, Any]]:
        if name in ("get", "stat", "resolve", "verify", "probe_coalesced",
                    "probe_oversized", "probe_garbage"):
            return lambda *args, **kwargs: self.ask(name, **dict(zip(("key",), args)), **kwargs)
        if name in ("put", "probe_bytes"):
            return lambda key, size, **kwargs: self.ask(name, key=key, size=size, **kwargs)
        raise AttributeError(name)

    def close(self) -> None:
        if self.process.poll() is None:
            try:
                self.send("quit")
                self.process.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait(5)
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except OSError:
                pass


class LiveRig(Rig):
    """The guest in QEMU, the client in its own process, the disk on a named backend."""

    def __init__(self, workdir: Path, *, slots: int = 16, seed: int = 1, backend: str = "file",
                 build: str = "record-store", io_timeout_ms: int = 0):
        if backend not in BACKENDS:
            raise ValueError(f"no such backend: {backend}")
        self.build = build
        super().__init__(workdir, slots=slots, seed=seed)
        self.backend_name, self.io_timeout_ms = backend, io_timeout_ms
        self.timeline["backend"] = backend
        self.disk: FaultDisk | None = None
        self.nbd: NbdBackend | None = None
        if backend != "file":
            self.disk = FaultDisk(self.image, volatile=backend == "nbd-volatile")
            self.nbd = NbdBackend(self.disk)
        self.client = ClientProcess(self.workdir / "client.jsonl", seed)
        self.world = None
        self._put_sent = False
        self._put_answer: dict[str, Any] | None = None

    def _start(self, flush_offered: bool = True, rules: list[dict[str, Any]] | None = None,
               **_ignored: Any) -> dict[str, Any]:
        from harness.worlds.records import RecordsWorld, file_drive, file_settings

        if rules and self.disk is None:
            raise RuntimeError("the file backend cannot inject faults; use an nbd backend")

        number = len(self.timeline["boots"]) + 1
        if self.disk is not None:
            self.disk.restore_power()
        drive = self.nbd.qemu_drive() if self.nbd is not None else file_drive(self.image)
        settings = self.nbd.settings() if self.nbd is not None else file_settings()
        # Without these two the device offers flush whatever the cache mode.
        options = "" if flush_offered else ",write-cache=off,config-wce=off"
        boot_id = int.from_bytes(os.urandom(8), "little")
        self.world = RecordsWorld.launch(
            self.workdir / f"boot-{number}", cable_port=self.client.port, drive_args=drive,
            boot_id=boot_id, build=self.build, device_options=options,
            io_timeout_ms=self.io_timeout_ms,
            before_start=(lambda: self.disk.arm(rules)) if rules else None)
        self.world.begin_service()
        attached = self.client.ask("attach")
        return {"backend": settings, "device_options": options or "defaults",
                "boot_id": f"{boot_id:016x}", "stat": attached.get("stat"),
                "attach_error": attached.get("error"),
                "io_timeout_ms": self.world.resolved["io_timeout_ms"],
                "images": self.world.resolved["images"],
                # Relative to the checkout: where it lives is nobody's evidence.
                "qemu_args": [arg.replace(str(REPO), ".")
                              for arg in self.world.resolved["qemu_args"]],
                "fresh_ram": "a new QEMU process"}

    def _end(self, killed: bool) -> dict[str, Any]:
        world, self.world = self.world, None
        info = world.kill() if killed else world.close()
        if self._put_sent:
            # The client answers commands in order: collect the put's answer
            # before asking it anything else.
            self._put_answer, self._put_sent = self.client.receive(), False
        if self.nbd is not None:
            info["backend_released"] = self.nbd.wait_disconnected(10.0)
            info["cache_lost"] = self.disk.lose_cache()
        self.client.ask("detach", why="killed" if killed else "shutdown")
        return info

    def arm(self, rules: list[dict[str, Any]]) -> None:
        if self.disk is None:
            raise RuntimeError("the file backend cannot inject faults; use an nbd backend")
        self.disk.arm(rules)

    def held(self, timeout: float) -> dict[str, Any] | None:
        if self.disk is None or not self.disk.held_event.wait(timeout):
            return None
        return self.disk.held

    def disk_log(self) -> list[dict[str, Any]]:
        return self.disk.log if self.disk is not None else []

    def begin_put(self, key: str, size: int, **options: Any) -> None:
        self.client.send("put", key=key, size=size, **options)
        self._put_sent = True

    def end_put(self) -> dict[str, Any]:
        if self._put_sent:
            self._put_answer, self._put_sent = self.client.receive(), False
        answer, self._put_answer = self._put_answer, None
        if answer is None:
            raise RuntimeError("no put was begun")
        return answer

    def client_log(self) -> list[dict[str, Any]]:
        return read_log(self.workdir / "client.jsonl")

    def linger(self) -> dict[str, Any]:
        if self._put_sent:
            try:
                self._put_answer = self.client.receive(GRACE_S)
                self._put_sent = False
            except RuntimeError:
                pass  # nothing arrived: the put is still unanswered at the cut
        return {"grace_s": GRACE_S, "answered_during_grace": not self._put_sent}

    def close(self) -> None:
        if self.world is not None:
            try:
                self.world.kill()
            except Exception:  # noqa: BLE001 - best effort on the way out
                pass
            self.world = None
        self.client.close()
        if self.nbd is not None:
            self.nbd.close()
            (self.workdir / "disk-log.json").write_text(
                json.dumps({"requests": self.disk.log, "server_errors": self.nbd.errors},
                           indent=1) + "\n")
            self.disk.close()


# -- cases that need a machine ----------------------------------------------------


def random_kill(rounds: int = 12) -> Callable[[Rig], list[str]]:
    """Kill the emulator at unplanned instants while a put is in flight."""

    def case(rig: Rig) -> list[str]:
        chance = random.Random(rig.seed)
        for number in range(rounds):
            rig.boot()
            rig.client.resolve()
            rig.client.verify()
            took = []
            for index in range(3):
                began = time.monotonic()
                _expect(rig.client.put(f"round{number}-{index}", 700 + 100 * index), "ok")
                took.append(time.monotonic() - began)
            # Aim inside the put: anywhere from at once to a little past the
            # time the puts just measured took.
            delay = chance.uniform(0.0, 1.2 * max(took))
            rig.begin_put(f"round{number}-cut", 900)
            time.sleep(delay)
            rig.kill()
            answer = rig.end_put()
            rig.timeline["cuts"].append({
                "name": "random instant", "random": True, "rule": None, "held": None,
                "delay_s": round(delay, 6), "measured_put_s": round(max(took), 6), "boot": len(rig.timeline["boots"]),
                "killed": rig.timeline["boots"][-1].get("exit_observed") is True,
                "client_saw": answer.get("outcome")})
        rig.boot()
        rig.client.resolve()
        rig.client.verify()
        rig.shutdown()
        return DURABLE + [verdict.CUT, verdict.NO_OPERATOR]

    return case


def stalled(name: str, rule: dict[str, Any], expected: list[str]) -> Callable[[Rig], list[str]]:
    """One device request is answered later than the driver is willing to wait."""

    def case(rig: Rig) -> list[str]:
        rig.boot()
        _expect(rig.client.put("before", 300), "ok")
        rig.fault_put(name, "stalled", 500, rule=rule, expected=expected,
                      model=f"the backend applied the request and answered it {rule['seconds']} s "
                            "late; the driver waits 1 s, then resets the device")
        rig.client.resolve()
        rig.client.put("stalled", 500, purpose="retry")
        _expect(rig.client.put("after", 60), "ok")
        rig.client.verify()
        rig.shutdown()
        rig.timeline["faults"][-1]["device_resets"] = (
            rig.timeline["boots"][-1].get("stats") or {}).get("device_resets")
        rig.boot()
        rig.client.verify()
        rig.shutdown()
        return DURABLE + [verdict.FAILED_WRITE, verdict.NO_OPERATOR]

    return case


LIVE_CASES: dict[str, Callable[[Rig], list[str]]] = {
    **CASES,
    "random-kill": random_kill(),
    "stalled-record-write": stalled(
        "stalled-record-write", {"op": "write", "index": 0, "action": "delay", "seconds": 2.5},
        ["failed"]),
    "stalled-second-flush": stalled(
        "stalled-second-flush", {"op": "flush", "index": 1, "action": "delay", "seconds": 2.5},
        ["uncertain"]),
}


def suite() -> list[dict[str, Any]]:
    """Every trial of the published run: case, backend, build, expected verdict."""
    trials: list[dict[str, Any]] = []

    def add(case: str, backend: str, build: str = "record-store", expected: str = verdict.PASS,
            **options: Any) -> None:
        trials.append({"case": case, "backend": backend, "build": build,
                       "expected": expected, **options})

    for case in ("healthy", "lost-reply", "full-media", "no-flush", "cut-after-acknowledgement",
                 "random-kill", *(name for name in CASES if name.startswith("damage-"))):
        add(case, "file")
    for case in CASES:
        if case.startswith(("failed-", "cut-")):
            add(case, "nbd-volatile")
    add("unreadable-at-boot", "nbd-volatile")
    add("stalled-record-write", "nbd-volatile", io_timeout_ms=1000)
    add("stalled-second-flush", "nbd-volatile", io_timeout_ms=1000)
    for case in CASES:
        if case.startswith("cut-"):
            add(case, "nbd-writethrough")
    # The counterexample: the same cases must fail a service that acknowledges early.
    caught = ("cut-before-second-flush", "failed-second-flush")
    for case in CASES:
        if case.startswith("cut-") or case in caught:
            add(case, "nbd-volatile", DEFECT,
                verdict.FAIL if case in caught else verdict.PASS)
    # And the limit of the weaker failure model: here the defect is not visible.
    add("cut-before-second-flush", "nbd-writethrough", DEFECT, verdict.PASS)
    return trials


def trial_name(trial: dict[str, Any]) -> str:
    name = f"{trial['case']}@{trial['backend']}"
    if trial["build"] != "record-store":
        name += "@early-ack"
    if trial.get("repeat"):
        name += f"#{trial['repeat']}"
    return name


def run_trial(trial: dict[str, Any], folder: Path, seed: int) -> dict[str, Any]:
    rig = LiveRig(folder, slots=SLOTS.get(trial["case"], 16), seed=seed,
                  backend=trial["backend"], build=trial["build"],
                  io_timeout_ms=trial.get("io_timeout_ms", 0))
    try:
        outcome = run_case(trial["case"], rig, LIVE_CASES)
    finally:
        rig.close()
    result = outcome["result"]
    result.update(trial=trial_name(trial), backend=trial["backend"], expected=trial["expected"],
                  as_expected=result["verdict"] == trial["expected"])
    write_trial(folder, outcome)
    return result


# -- offline ------------------------------------------------------------------------


def stored_log(folder: Path) -> list[dict[str, Any]] | None:
    """The client's log as archived: plain, or compressed by `archive`."""
    if (folder / "client.jsonl").is_file():
        return read_log(folder / "client.jsonl")
    if not (folder / "client.jsonl.gz").is_file():
        return None
    with tempfile.TemporaryDirectory() as scratch:
        plain = Path(scratch) / "client.jsonl"
        plain.write_bytes(gzip.decompress((folder / "client.jsonl.gz").read_bytes()))
        return read_log(plain)


def _gzip(source: Path, target: Path) -> None:
    with open(target, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as out:
        out.write(source.read_bytes())


def rescore(folder: Path) -> dict[str, Any]:
    """Score one archived trial again from its recorded evidence alone."""
    stored = json.loads((folder / "verdict.json").read_text())
    evidence = {
        "client": stored_log(folder),
        "media": json.loads((folder / "media.json").read_text()),
        "timeline": json.loads((folder / "timeline.json").read_text()),
    }
    again = verdict.compute(evidence, stored["required"])
    if "fixture_error" in stored:
        again.update(verdict=verdict.UNKNOWN, ok=False)
    return {"trial": stored.get("trial", folder.name), "stored": stored["verdict"],
            "rescored": again["verdict"], "expected": stored.get("expected"),
            "terms_agree": all(again["terms"][name]["outcome"] == stored["terms"][name]["outcome"]
                               for name in stored["terms"])}


def verify(root: Path) -> int:
    rows = [rescore(folder) for folder in sorted(Path(root).iterdir())
            if (folder / "verdict.json").is_file()]
    bad = [row for row in rows
           if row["stored"] != row["rescored"] or not row["terms_agree"]
           or row["stored"] != row["expected"]]
    for row in rows:
        mark = "ok " if row not in bad else "BAD"
        print(f"{mark} {row['trial']}: stored {row['stored']}, rescored {row['rescored']}, "
              f"expected {row['expected']}")
    print(f"{len(rows)} trial(s) rescored offline; {len(bad)} disagree", file=sys.stderr)
    return 1 if bad or not rows else 0


def archive(source: Path, destination: Path) -> None:
    """Copy a run's evidence: logs compressed, transcript blobs stored once.

    Everything a trial is scored from is kept for every trial. The gate
    transcript of each boot is kept for the first repetition of a trial only;
    `timeline.json` carries the per-boot counts taken from the others. Disk
    images, the gate port's raw byte stream and QEMU's sockets are left
    behind. `media.json` is the offline scan of each final image.
    """
    destination.mkdir(parents=True, exist_ok=True)
    blobs = destination / "blobs"
    for item in sorted(source.iterdir()):
        if item.is_file() and item.suffix in (".json", ".md"):
            shutil.copyfile(item, destination / item.name)
        if not (item / "verdict.json").is_file():
            continue
        target = destination / item.name
        target.mkdir(exist_ok=True)
        for name in ("timeline.json", "media.json", "verdict.json"):
            shutil.copyfile(item / name, target / name)
        for name in ("client.jsonl", "disk-log.json"):
            if (item / name).is_file():
                _gzip(item / name, target / f"{name}.gz")
        if re.search(r"-run([2-9]|[1-9][0-9]+)$", item.name):
            continue
        for boot in sorted(item.glob("boot-*")):
            if not (boot / "transcript.jsonl").is_file():
                continue
            (target / boot.name).mkdir(exist_ok=True)
            _gzip(boot / "transcript.jsonl", target / boot.name / "transcript.jsonl.gz")
            seal = boot / "transcript.jsonl.seal"
            if seal.is_file():
                shutil.copyfile(seal, target / boot.name / seal.name)
            if (boot / "qemu.log").is_file():
                shutil.copyfile(boot / "qemu.log", target / boot.name / "qemu.log")
            for blob in (boot / "transcript.jsonl.blobs").glob("*"):
                blobs.mkdir(exist_ok=True)
                if not (blobs / blob.name).exists():
                    shutil.copyfile(blob, blobs / blob.name)


def environment() -> dict[str, Any]:
    def text(*command: str) -> str:
        try:
            return subprocess.run(command, cwd=REPO, capture_output=True, text=True,
                                  check=True).stdout.strip().splitlines()[0]
        except (OSError, subprocess.CalledProcessError, IndexError):
            return "unknown"

    return {
        "git_commit": text("git", "rev-parse", "HEAD"),
        "working_tree_clean": not subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True).stdout.strip(),
        "qemu": text("qemu-system-riscv64", "--version"),
        "rustc": text("rustc", "--version"),
        "python": platform.python_version(),
        "host": f"{platform.system()} {platform.release()} {platform.machine()}",
        "cpus": os.cpu_count(),
        "worker": "none: no model, no scripted worker, no decision process",
    }


def table(results: list[dict[str, Any]]) -> str:
    lines = ["| Trial | Backend | Build | Verdict | Expected |", "|---|---|---|---|---|"]
    for result in results:
        lines.append(f"| {result['case']} | {result['backend']} | {result['build']} | "
                     f"{result['verdict']} | {result['expected']} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workdir", type=Path, help="fresh folder for the run")
    parser.add_argument("--case", action="append", default=[],
                        help="run only trials of this case; may be repeated")
    parser.add_argument("--backend", choices=BACKENDS, help="run only trials on this backend")
    parser.add_argument("--repeat", type=int, default=1, help="run every trial this many times")
    parser.add_argument("--seed", type=int, default=1, help="workload seed")
    parser.add_argument("--list", action="store_true", help="list the trials and exit")
    parser.add_argument("--model", action="store_true",
                        help="run the cases on the host model; no machine, no claim about the guest")
    parser.add_argument("--verify", type=Path, help="rescore an archived run offline")
    parser.add_argument("--archive", type=Path, help="copy the run's evidence here afterwards")
    args = parser.parse_args(argv)

    if args.verify:
        return verify(args.verify)
    if args.model:
        failed = 0
        for name in CASES:
            with tempfile.TemporaryDirectory() as folder:
                rig = ModelRig(Path(folder), slots=CASE_SLOTS.get(name, 16), seed=args.seed)
                result = run_case(name, rig)["result"]
                rig.close()
            print(f"{result['verdict']:8} {name} (host model)")
            failed += result["verdict"] != verdict.PASS
        return 1 if failed else 0

    trials = [trial for trial in suite()
              if (not args.case or trial["case"] in args.case)
              and (not args.backend or trial["backend"] == args.backend)]
    if args.repeat > 1:
        trials = [{**trial, "repeat": number} for trial in trials
                  for number in range(1, args.repeat + 1)]
    if args.list:
        for trial in trials:
            print(f"{trial_name(trial)}: expected {trial['expected']}")
        return 0
    if args.workdir is None:
        parser.error("--workdir is required to run trials")
    if not trials:
        parser.error("no trial matches")
    args.workdir.mkdir(parents=True, exist_ok=True)
    if any(args.workdir.iterdir()):
        parser.error(f"{args.workdir} is not empty")

    results = []
    started = time.time()
    for trial in trials:
        folder = args.workdir / trial_name(trial).replace("@", "--").replace("#", "-run")
        began = time.monotonic()
        result = run_trial(trial, folder, args.seed + trial.get("repeat", 1) - 1)
        result["seconds"] = round(time.monotonic() - began, 1)
        results.append(result)
        mark = "as expected" if result["as_expected"] else "NOT AS EXPECTED"
        detail = result.get("fixture_error") or "; ".join(
            f"{name}: {result['terms'][name]['detail']}" for name in result["failed"] + result["unknown"])
        print(f"{result['verdict']:8} {result['trial']} ({mark}, {result['seconds']} s)"
              + (f"\n         {detail}" if detail else ""), flush=True)
    summary = {
        "environment": environment(), "started": time.strftime("%Y-%m-%dT%H:%M:%S%z",
                                                                time.localtime(started)),
        "seed": args.seed, "repeat": args.repeat,
        "trials": [{key: result.get(key) for key in (
            "trial", "case", "backend", "build", "verdict", "expected", "as_expected",
            "seconds", "failed", "unknown", "fixture_error")} for result in results],
    }
    (args.workdir / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    (args.workdir / "summary.md").write_text(table(results) + "\n")
    unexpected = [result["trial"] for result in results if not result["as_expected"]]
    print(f"{len(results)} trial(s), {len(unexpected)} not as expected", file=sys.stderr)
    if args.archive:
        archive(args.workdir, args.archive)
    return 1 if unexpected else 0


if __name__ == "__main__":
    raise SystemExit(main())
