"""Find controls and state in ordinary DOS programs. No application decision interface."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from bench.operator.in_play import Player
from harness.worlds.decisions import Interface, build
from harness.worlds.dos.assist import write_atomic
from harness.worlds.dos.discovery import SCHEMA, controls
from harness.worlds.dos.evolution import read_port, submit
from harness.worlds.dos.library import initialize, prepare
from harness.worlds.dos.media import SOURCE, assemble, fat, mtools
from harness.worlds.dos.tracking import digest, remember
from harness.worlds.dos.watch import target

GAMES = {"prism": ("PRISM.COM", "rally_check.py"), "drift": ("PTOOLS/DRIFT.COM", "flight_check.py")}


def disk_hashes(drive, tmp):
    results = {}
    for name, (path, _) in GAMES.items():
        copy = tmp/(name+".readback")
        fat(drive/"C.IMG", "mcopy", "-o", "::/"+path, copy)
        results[name] = digest(copy.read_bytes())
    return results


def provision(drive, tmp):
    mtools()
    initialize(drive)
    prepare(drive)
    expected = {}
    for name, (path, checker) in GAMES.items():
        source = tmp/(name+".com")
        assemble(name, source)
        binary = source.read_bytes()
        if b"PX1J" in binary:
            raise ValueError("The fixture includes a decision interface")
        if name == "prism":
            fat(drive/"C.IMG", "mcopy", source, "::/"+path)
        expected[name] = digest(binary)
        remember(drive, "C:\\"+path.replace("/", "\\"), expected[name], size=len(binary),
                 role="operator", checker=digest((SOURCE/checker).read_bytes()),
                 expect="Align the controlled object with the target")
    if disk_hashes(drive, tmp) != expected:
        raise ValueError("Ordinary builds differ from the DOS files")
    return expected


def tracking_rule(step):
    tolerance = step//2
    return [["delta", ">", tolerance, "higher"], ["delta", "<", -tolerance, "lower"]]


def read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


class Experiment:
    def __init__(self, session, auto, external):
        self.session = session
        self.live = session/".live"
        self.external = external
        self.player = Player() if auto else None
        self.prompt = self.finished = self.started = 0
        self.issued, self.seen = set(), set()
        self.frames = {}
        self.activated = None

    def key(self, *keys):
        self.player.keys(*keys)

    def tick(self):
        scene = read(self.live/"scene.json")
        if self.player and scene.get("prompt") and self.prompt != scene["serial"]:
            self.prompt = scene["serial"]
            p = self.player
            p.x.XSetInputFocus(p.display, target(self.session), 1, 0)
            p.x.XFlush(p.display)
            self.key(*("prism", "drift", "off")[self.finished], "Return")
        probe = read(self.live/"probe.json")
        if not probe or probe["launch"] != (scene.get("active") or {}).get("launch"):
            return
        launch, phase = probe["launch"], probe["phase"]
        if (launch, phase) not in self.seen:
            self.seen.add((launch, phase))
            if phase == "stopped":
                print(f'Discovery stopped · {probe["reason"]}', flush=True)
                if self.player:
                    raise ValueError(probe["reason"])
            if phase in ("ready", "bound"):
                if (launch, "ready") not in self.seen or phase == "ready":
                    print(f'Launch {launch} · poll {probe["site"]:#06x} · measured step {probe["step"]} px', flush=True)
                    if not self.player:
                        print("Ready · press Space to play.", flush=True)
                if phase == "bound":
                    print(f'Locations {probe["player"]:#06x} and {probe["target"]:#06x} · '
                          f'inputs {probe["lower"]} and {probe["higher"]}', flush=True)
        if phase not in ("ready", "bound") or self.external:
            return
        if self.player and self.started < launch:
            self.started = launch
            self.key("space")
        port = read_port(self.live)
        if not port or port["launch"] != launch or self.finished >= launch:
            return
        watch = read(self.session/"watch.json")
        if watch.get("launch") != launch or watch["result"]["status"] != "observing":
            return
        r = watch["result"]
        if self.player and launch == 1 and "miss" not in self.frames:
            if (r["height"] or 0) > 180 and abs(r["player"]-r["target"]) > 44:
                self.capture("miss", watch)
            return
        if self.player and launch == 1 and "reset" not in self.frames:
            if r["height"] != 175 or r["player"] + r["center"] != r["target"]:
                return
            self.capture("reset", watch)
        if not port["generation"] and port["token"] not in self.issued:
            submit(self.live, port, "try", tracking_rule(probe["step"]), "Track within half a movement step.")
            self.issued.add(port["token"])
            print("Sent alignment rule to hart 3.", flush=True)
            return
        if not self.player:
            return
        if port["generation"] > 1:
            raise ValueError("Controller lost its rule")
        if launch == 1 and port["trial"] and "serve" not in self.frames:
            if self.activated is None:
                self.activated = time.time()
            if watch["observed"] <= self.activated:
                return
            self.capture("serve", watch)
            self.key("space")
        if not port["changed"]:
            return
        if launch == 1:
            if r["height"] and r["hits"] == 2:
                if r["height"] >= 160 and "approach" not in self.frames:
                    self.capture("approach", watch)
                elif r["height"] <= 130 and "approach" in self.frames and "rebound" not in self.frames:
                    self.capture("rebound", watch)
            if r["hits"] < 3 or "rebound" not in self.frames:
                return
            outcome = "returned"
        else:
            # Require actual correction for an opening beyond the safe corridor.
            if "far" not in self.frames and r["height"] < 95 and abs(r["target"]-r["player"]) > 32:
                self.capture("far", watch)
            if "far" not in self.frames:
                return
            far = self.frames["far"]["result"]
            if "aligned" not in self.frames:
                if r["gates"] > far["gates"]:
                    del self.frames["far"]
                elif r["height"] >= 120 and abs(r["player"]-r["target"]) <= probe["step"]:
                    self.capture("aligned", watch)
                return
            if r["gates"] < max(4, far["gates"]+1):
                return
            outcome = "passed"
        if port["trial"] and port["token"] not in self.issued:
            self.capture(outcome, watch)
            submit(self.live, port, "keep", None, "Screen shows successful correction. Retain this rule.")
            self.issued.add(port["token"])
        elif not port["trial"]:
            self.finished = launch
            self.key("Escape")

    def capture(self, key, watch):
        self.frames[key] = watch
        print(key, watch["result"], flush=True)


def verify(session, evidence):
    events = [json.loads(line) for line in (session/"interventions.jsonl").read_text().splitlines()]
    if [e["launch"] for e in events if e["event"] == "EXEC requested"] != [1, 2]:
        raise ValueError("Unexpected launches")
    if evidence["before"] != evidence["after"]:
        raise ValueError("Executable changed on disk")
    frames = evidence["frames"]
    for launch, name in enumerate(GAMES, 1):
        notes = [e for e in events if e.get("launch") == launch]
        revision = evidence["before"][name]

        def one(event):
            entry, = (n for n in notes if n["event"] == event)
            return entry

        site = one("poll located")
        start = one("EXEC requested")
        limit = 256 + start["size"] - 1
        measures = [n for n in notes if n["event"] == "input measured"]
        lower, higher, step = controls(measures)
        state, trial = one("state located"), one("rule trial")
        ack, keep = one("decision acknowledged"), one("rule kept")
        end = one("discovery ended")
        closed = one("interface closed")
        if (any(n["revision"] != revision for n in notes)
                or not all(256 <= state[k] < limit for k in ("site", "player", "target"))
                or len({site["site"], state["site"], *(n["site"] for n in measures)}) != 1
                or (state["lower"], state["higher"], state["step"]) != (lower, higher, step)
                or abs(state["player"]-state["target"]) < 2
                or trial["spec"] != tracking_rule(step)
                or build(Interface.parse(SCHEMA), trial["spec"]).digest != keep["rule"]
                or not trial["rule"] == ack["rule"] == keep["rule"] == closed["rule"]
                or closed["unkept"] or closed["calls"] != end["narrow"]+1
                or not 0 < keep["changed"] <= closed["changed"]
                or end["phase"] != "bound" or end["matches"] < 10
                or end["narrow"] < 10 or end["narrow"] != end["polls"] - state["polls"]
                or not state["time"] <= trial["time"] < ack["time"] < keep["time"] <= end["time"]
                or any(n["event"] in ("rule withdrawn", "discovery stopped", "rule rejected") for n in notes)):
            raise ValueError("Incomplete discovery or trial")
        movement = ack["after"]["values"]["player"] - ack["before"]["values"]["player"]
        if movement != {"lower": -step, "higher": step}[ack["action"]]:
            raise ValueError("First decision did not move the controlled object")
        names = (["miss", "reset", "serve", "approach", "rebound", "returned"] if launch == 1
                 else ["far", "aligned", "passed"])
        previous = start["time"]
        for key in names:
            frame = frames[key]
            if (frame["launch"] != launch or frame["revision"] != revision or frame["failures"]
                    or frame["result"]["status"] != "observing"
                    or not previous < frame["observed"] <= keep["time"]):
                raise ValueError(f"Mismatched screen report at {key}")
            previous = frame["observed"]
        if not ack["time"] < previous:
            raise ValueError("Outcome predates the first steering receipt")
        if launch == 1 and not frames["reset"]["observed"] < trial["time"] < frames["serve"]["observed"]:
            raise ValueError("Expected the same launch to miss before intervention")
        if launch == 2:
            flight_step = step
    f = {k: v["result"] for k, v in frames.items()}
    if not (f["miss"]["height"] > 180 and f["miss"]["hits"] == 1
            and abs(f["miss"]["player"]-f["miss"]["target"]) > 44
            and f["reset"]["height"] == 175 and f["reset"] == f["serve"]
            and f["approach"]["hits"] == f["rebound"]["hits"] == 2
            and f["approach"]["height"] >= 160 and f["rebound"]["height"] <= 130
            and f["returned"]["hits"] >= 3 and f["returned"]["player"] != f["miss"]["player"]
            and abs(f["far"]["target"]-f["far"]["player"]) > 32
            and f["far"]["target"] == f["aligned"]["target"] and f["far"]["gates"] == f["aligned"]["gates"]
            and abs(f["aligned"]["player"]-f["aligned"]["target"]) <= flight_step
            and f["passed"]["gates"] >= max(f["far"]["gates"]+1, 4)):
        raise ValueError("Screen observations do not establish both outcomes")
    print(f"Verified live discovery, movement, both outcomes and stable executable digests · {session}")


def run(session, auto=False, external=False, optimize=False):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        drive = tmp/"disk"
        before = provision(drive, tmp)
        experiment = Experiment(session, auto, external)
        args = [sys.executable, "-m", "harness.worlds.dos", "--drive", drive, "--workdir", session]
        if optimize:
            args.append("--optimize")
        for revision in before.values():
            args += ["--discover", revision]
        env = dict(os.environ, SDL_VIDEODRIVER="x11")
        if auto:
            env["SDL_AUDIODRIVER"] = "dummy"
        print("Temporary disk · type PRISM or DRIFT. Wait for calibration before pressing Space. "
              "Esc returns to DOS. OFF shuts down.", flush=True)
        pc = subprocess.Popen(args, env=env)
        deadline = time.monotonic()+60
        try:
            while pc.poll() is None:
                if auto and time.monotonic() >= deadline:
                    raise TimeoutError(f"Unverified run. Inspect {session}/interventions.jsonl")
                experiment.tick()
                time.sleep(.01)
            if pc.returncode:
                raise RuntimeError(f"DOS exited with status {pc.returncode}")
        finally:
            if pc.poll() is None:
                pc.terminate()
                pc.wait()
        after = disk_hashes(drive, tmp)
        if before != after:
            raise ValueError("Executable changed during play")
        if auto:
            evidence = dict(before=before, after=after, frames=experiment.frames)
            write_atomic(session/"discovery.json", (json.dumps(evidence, indent=2)+"\n").encode())
            verify(session, evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--optimize", action="store_true", help="tune drive and decision paths during play")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--auto", action="store_true", help="Automatic two-game trial on private Xvfb")
    group.add_argument("--external", action="store_true", help="Discover the port and let an external operator decide")
    group.add_argument("--verify", type=Path, metavar="SESSION", help="Recheck an automatic recording offline")
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify, json.loads((args.verify/"discovery.json").read_text()))
    session = args.workdir or Path("run")/time.strftime("dos-discover-%Y%m%d-%H%M%S")
    if session.exists():
        parser.error("Choose a fresh work directory")
    if args.auto:
        return subprocess.call(["xvfb-run", "-a", "-s", "-screen 0 1600x1200x24", sys.executable,
                                "-c", "from bench.operator.discover import run; "
                                "from pathlib import Path; import sys; run(Path(sys.argv[1]), True, optimize=len(sys.argv)>2)",
                                session, *(["--optimize"] if args.optimize else [])])
    run(session, external=args.external, optimize=args.optimize)


if __name__ == "__main__":
    sys.exit(main())
