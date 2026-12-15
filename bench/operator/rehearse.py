"""Play a candidate DOS binary on a separate PC using a private X display."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from bench.operator.in_play import Player
from harness.contract import Mission, checked, encode, reconstruct
from harness.transcript.replay import validate
from harness.worlds.dos.assist import delivery, respond, resume, scene
from harness.worlds.dos.machine import ROOT
from harness.worlds.dos.media import SOURCE
from harness.worlds.dos.tracking import digest
from harness.worlds.dos.watch import target


def play(session, disk, program, checker, contract, keys, seconds):
    player = Player()
    live = session/".live"
    observation = session/"watch.json"
    args = [sys.executable, "-m", "harness.worlds.dos", "--evolve", "--drive", disk,
            "--workdir", session, "--rehearsal", "--screen-contract", checker, contract]
    env = dict(os.environ, SDL_VIDEODRIVER="x11", SDL_AUDIODRIVER="dummy")
    deadline = time.monotonic()+seconds+35
    prompt = issued = until = delivered = None
    sent = set()
    leaving = False
    with (session.parent/(session.name+".log")).open("x") as log, \
            subprocess.Popen(args, env=env, stdout=log, stderr=subprocess.STDOUT) as pc:
        try:
            while pc.poll() is None:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Rehearsal exceeded its deadline")
                time.sleep(.015)
                if not (live/"scene.json").exists():
                    continue
                try:
                    state = scene(live)
                except FileNotFoundError:
                    continue
                if state["prompt"] and prompt != state["serial"]:
                    prompt = state["serial"]
                    player.x.XSetInputFocus(player.display, target(session), 1, 0)
                    player.x.XFlush(player.display)
                    player.keys(*("off" if issued else "trial"), "Return")
                ticket = state["pending"]
                if ticket and ticket not in sent and state["status"] == "held":
                    sent.add(ticket)
                    if issued is None:
                        issued = ticket
                        delivered = time.monotonic()
                        respond(live, ticket, delivery(program, "GAMES\\TRIAL.COM", "C:\\GAMES\\TRIAL.COM"),
                                checker=checker, expect="Observe the declared rehearsal contract")
                    else:
                        respond(live, ticket, resume(None))
                if not leaving and observation.is_file():
                    snap = json.loads(observation.read_text())
                    if snap["request"] != issued or snap["revision"] != digest(program.read_bytes()):
                        raise ValueError("Unexpected program or ticket")
                    if until is None and (snap["result"]["status"] in ("observing", "failed")
                                          or time.monotonic() - delivered > 2):
                        player.keys(*keys)
                        until = time.monotonic()+seconds
                    if until and time.monotonic() >= until:
                        leaving = True
                        player.keys("Escape")
            if pc.returncode or not issued:
                raise RuntimeError(f"Rehearsal failed. See {log.name}")
        finally:
            if pc.poll() is None:
                pc.terminate()
                try:
                    pc.wait(5)
                except subprocess.TimeoutExpired:
                    pc.kill()
                    pc.wait()
    if not observation.exists() or not until:
        return dict(status="unknown", reason="No recognized display after EXEC")
    snap = json.loads(observation.read_text())
    view = snap.get("mission")
    if not view or view["revision"] != digest(program.read_bytes()) or snap["grade"]["scope"] != "rehearsal":
        raise ValueError("Missing revision-bound evidence")
    with Mission(session/(digest(checker.read_bytes())+".sqlite"), readonly=True) as mission:
        with (session/"mission.jsonl").open("x") as out:
            for row in mission.history():
                print(encode(row), file=out)
    return dict(status=view["status"], checks=view["checks"], samples=snap["samples"],
                failures=snap["failures"], last_failure=snap["last_failure"])


def run(folder, program, checker, contract, keys, seconds):
    folder.mkdir(parents=True)
    spec = checked(json.loads(contract.read_text()))
    (folder/"contract.json").write_text(encode(spec)+"\n")
    with tempfile.TemporaryDirectory() as tmp:
        private = Path(tmp)
        if program:
            candidate = private/"binary"
            candidate.write_bytes(program.read_bytes())
            candidates = [candidate]
        else:
            candidates = []
            for name, flags in (("regression", ["-DSKIP_FALL"]), ("corrected", [])):
                subprocess.run(["nasm", "-f", "bin", "-I", str(SOURCE)+"/", "-DEVOLVE", *flags,
                                SOURCE/"deep.asm", "-o", private/name], check=True)
                candidates.append(private/name)
        frozen = private/"checker.py"
        frozen.write_bytes(checker.read_bytes())
        for candidate in candidates:
            if not 0 < candidate.stat().st_size <= 65536:
                raise ValueError("Choose a COM up to 64 KiB")
            result = play(folder/candidate.name, private/(candidate.name+"-disk"),
                          candidate, frozen, folder/"contract.json", keys, seconds)
            receipt = dict(**result, revision=digest(candidate.read_bytes()), checker=digest(frozen.read_bytes()),
                           keys=keys, seconds=seconds, scope="rehearsal")
            (folder/candidate.name/"result.json").write_text(encode(receipt)+"\n")
            print(candidate.name, encode(receipt), flush=True)
    verify(folder)


def verify(folder):
    """Check the witness ledger, program identity and observations offline."""
    contract = checked(json.loads((folder/"contract.json").read_text()))
    names = ["binary"] if (folder/"binary").is_dir() else ["regression", "corrected"]
    results = {}
    for name in names:
        session = folder/name
        result = json.loads((session/"result.json").read_text())
        path = session/"transcript.jsonl"
        if validate(str(path)) or result["scope"] != "rehearsal":
            raise ValueError("Invalid rehearsal recording")
        lines = [json.loads(line)["args"] for line in path.read_text().splitlines()]
        if lines[-1].get("text") != "rig closed" or not any(r.get("text") == "PC stopped" for r in lines):
            raise ValueError("Interrupted PC")
        events = [json.loads(line) for line in (session/"interventions.jsonl").read_text().splitlines()]
        start, = [r for r in events if r["event"] == "EXEC requested"]
        if start["revision"] != result["revision"] or start["checker"] != result["checker"]:
            raise ValueError("Rehearsal identity mismatch")
        if not (session/"mission.jsonl").exists():
            if result["status"] != "unknown" or "reason" not in result:
                raise ValueError("Missing observer journal")
        else:
            watch = json.loads((session/"watch.json").read_text())
            history = [json.loads(line) for line in (session/"mission.jsonl").read_text().splitlines()]
            view = watch["mission"]
            reconstruct(contract, history, [view])
            if (watch["launch"] != start["launch"] or watch["revision"] != start["revision"]
                    or view["revision"] != start["revision"] or view["seq"] != len(history)
                    or result["status"] != view["status"] or result["checks"] != view["checks"]
                    or any(result[k] != watch[k] for k in ("failures", "samples", "last_failure"))
                    or any(e["event"] == "observed" and (e["scope"] != "rehearsal" or e["exhaustive"])
                           for e in history)):
                raise ValueError("Assessment differs from screen evidence")
        results[name] = result["status"]
    return results


def main(private=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--program", type=Path, help="Trusted COM to deliver to a fresh drive")
    parser.add_argument("--checker", type=Path, default=SOURCE/"deep_check.py", help="Trusted local Python checker")
    parser.add_argument("--contract", type=Path, default=ROOT/"contracts/descent.json")
    parser.add_argument("--keys", default=",".join("dddddwwwdddddddx"), help="Comma-separated X key names")
    parser.add_argument("--seconds", type=float, default=5, help="Watch after the last key")
    parser.add_argument("--verify", type=Path, help="Check an archived rehearsal without executing it")
    args = parser.parse_args()
    if args.verify:
        print(encode(verify(args.verify)))
        return 0
    keys = args.keys.split(",") if args.keys else []
    if not 0 < args.seconds <= 60 or len(keys) > 128:
        parser.error("Use at most 128 keys and 60 seconds of play")
    if not private:
        return subprocess.call(["xvfb-run", "-a", "-s", "-screen 0 1600x1200x24", sys.executable,
                                "-c", "from bench.operator.rehearse import main; main(True)", *sys.argv[1:]])
    folder = args.workdir or Path("run")/time.strftime("rehearsal-%Y%m%d-%H%M%S")
    run(folder, args.program, args.checker, args.contract, keys, args.seconds)


if __name__ == "__main__":
    sys.exit(main())
