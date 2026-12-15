"""Time one ordinary client across live provider changes, with no model or API."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import select
import subprocess
import time

from harness.transcript.writer import read_transcript
from harness.worlds.unix.control import send, stage
from harness.worlds.unix.machine import GATE, RELAY, ROOT
from .unix_worker import wrap


def micros():
    return time.monotonic_ns() // 1000


def measure(directory, samples):
    source = ROOT / "worlds/unix/identity.rs"
    guards = ROOT / "worlds/unix/guards.json"
    argv = [str(ROOT / "positron"), "world", "unix", "--workdir", str(directory),
            "--evolve", "--guards", str(guards)]

    def control(*args):
        result = send(directory, list(map(str, args)))
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def expect(expected):
        if not select.select([shell.stdout], [], [], 10)[0]:
            raise TimeoutError("missing client response")
        actual = shell.stdout.readline()
        if actual != expected + b"\n":
            raise RuntimeError(f"expected {expected!r}, got {actual!r}")

    def request(expected, direct=False):
        if direct:
            control("watch", 0, 160, 2000)
        start = micros()
        shell.stdin.write(b"uname -r\n")
        if direct:
            while not (held := control("status")["evolution"]["held"]):
                if micros() - start > 2_000_000:
                    raise TimeoutError("missed the request")
            control("answer", 0, held["id"], 0, 0, data.hex())
        expect(expected)
        return micros() - start

    report = {"source": "scripted", "unit": "microseconds", "client": "uname -r",
              "hashes": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (GATE, RELAY, source, guards)}}
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as shell:
        try:
            shell.stdin.write(b"echo saved > x; exec 3<x; rm x; echo ready\n")
            expect(b"ready")
            original = b"6.0-positron"
            release = b"6.8-lab"
            request(original)
            report["original"] = [request(original) for _ in range(samples)]
            data = b"".join(s.ljust(65, b"\0") for s in
                            (b"Linux", b"positron", release, b"#1 POSITRON", b"riscv64", b"local"))
            report["direct"] = [request(release, direct=True) for _ in range(samples)]
            control("watch", 0, 160, 100)
            report["unanswered"] = request(original)

            image = directory / "identity.elf"
            start = micros()
            subprocess.run(["rustc", "--target", "riscv64imac-unknown-none-elf", "--edition", "2021",
                            "-C", "opt-level=s", "-C", "panic=abort", "-C", "strip=symbols",
                            str(source), "-o", str(image)], cwd=ROOT, check=True)
            report["compile"] = micros() - start
            start = micros()
            digest = stage(directory, 0, "160", image.read_bytes())["staged"]
            preview = control("test", 0, digest, 160)
            if bytes.fromhex(preview["hex"]) != data or preview["result"] != 0:
                raise RuntimeError("unexpected synthetic reply")
            control("try", 0, digest, 60)
            report.update(stage_preview_activate=micros() - start, program=digest)
            report["native"] = [request(release) for _ in range(samples)]
            control("keep", 1)
            loop = stage(directory, 2, "160", wrap(bytes.fromhex("6f000000")))["staged"]
            control("try", 2, loop, 10)
            report["with_timeout"] = request(release)
            status = control("status")
            failure = status["evolution"]["last_failure"]
            if failure["outcome"] != "timeout" or status["active"] != digest:
                raise RuntimeError("failed to restore installed program")
            shell.stdin.write(b"cat <&3\n")
            expect(b"saved")
        finally:
            shell.stdin.close()
            shell.wait(timeout=15)
    session = json.loads((directory / "session.json").read_text())
    if shell.returncode or session["transcript_errors"]:
        raise RuntimeError("session or transcript failed")
    report.update(changes=session["changes"], image_sha256=session["image_sha256"])
    records = read_transcript(str(directory / "transcript.jsonl"), tolerant=False)
    notes = [r.args for r in records if r.dir == "note"]
    report["native_invocations"] = [n["elapsed_us"] for n in notes
                                    if n.get("operation") == "syscall" and n["digest"] == digest]
    report["held"] = [n["elapsed_us"] for n in notes if n.get("outcome") == "answered"]
    report["failed_invocation"] = failure["elapsed_us"]
    if len(report["native_invocations"]) != samples + 1 or len(report["held"]) != samples:
        raise RuntimeError("unexpected observation count")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.samples <= 100:
        parser.error("choose 1–100 samples")
    report = measure(args.workdir.resolve(), args.samples)
    (args.workdir / "timings.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
