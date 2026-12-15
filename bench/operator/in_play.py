"""Repair a running DOS game, test transfer, and add paddle assistance in another."""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from bench.operator.dos_worker import apply, observe
from harness.worlds.decisions import Interface, build, infer
from harness.worlds.dos.assist import delivery, respond, resume, scene, write_atomic
from harness.worlds.dos.media import SOURCE
from harness.worlds.dos.watch import target

GAMES = {"deep": "Sentries fall through missing floor", "prism": "Return the ball with one serve"}
HOLES = [14, 16]


def assemble(folder):
    for name in GAMES:
        flags = ["-DSKIP_FALL"] if name == "deep" else []
        subprocess.run(["nasm", "-f", "bin", "-I", str(SOURCE)+"/", "-DEVOLVE", *flags,
                        SOURCE / (name+".asm"), "-o", folder / name], check=True)


def teach(samples, location):
    # Label examples by associating a displayed object with a program input.
    # The learner has to discover which feature explains the error.
    x, y = location
    return [[s["seq"], "fall" if s["values"]["tile"] == 30*y+x else "local"] for s in samples]


class Operator:
    """A deterministic operator using the same observations and actions as dos_worker."""

    def __init__(self, session, folder):
        self.session, self.folder = session, folder
        self.seen, self.answered, self.installed = set(), set(), set()
        self.evidence = {}
        self.issued = set()

    def supply(self, state):
        ticket = state["pending"]
        if state["status"] != "held" or ticket in self.answered:
            return
        self.answered.add(ticket)
        name = state["recent"][-1]["line"].lower().strip().removesuffix(".com")
        live = self.session / ".live"
        if name not in GAMES:
            return respond(live, ticket, resume(None))
        path = "GAMES\\" + name.upper() + ".COM"
        line = "C:\\" + path
        data = (resume(line) if name in self.installed
                else delivery(self.folder / name, path, line))
        respond(live, ticket, data, expect=GAMES[name], checker=SOURCE/(name+"_check.py"))
        self.installed.add(name)

    def follow(self):
        obs = observe(self.session, "operator", self.seen, interval=.025)
        if not obs or not (port := obs["event"].get("port")):
            return
        event = obs["event"]
        last = event["observed"]
        launch = port["launch"]
        record = self.evidence.setdefault(launch, dict(revision=port["revision"], schema=port["schema"]))
        if last["event"] in ("rule trial", "rule kept", "rule restored", "rule rejected", "rule resumed"):
            print(f'Launch {launch} · {last["event"]} · {last.get("reason", port["spec"])}', flush=True)
        if last["event"] == "rule kept":
            record["kept"] = True
        if port["token"] in self.issued:
            return

        def issue(action, prediction, arg=None):
            args = [] if arg is None else [json.dumps(arg)]
            apply(self.session, obs, dict(action=action, args=args, prediction=prediction))
            self.issued.add(port["token"])
            print(f'Launch {launch} · {action} · {prediction}', flush=True)

        if not port["generation"]:
            if port["schema"].startswith("sentry:") and last["event"] == "observer failed":
                location = last["result"].get("unsupported")
                if location and not last["result"]["crossings"]:
                    labels = teach(port["samples"], location)
                    if any(a == "fall" for _, a in labels):
                        record.update(examples=port["samples"], labels=labels, failure=last["result"])
                        issue("teach", f"Sentry at {location} should fall. Preserve other patrols.", labels)
            elif port["schema"].startswith("paddle:"):
                issue("try", "Move toward the ball and return it.",
                      [["offset", ">", 1, "right"], ["offset", "<", -1, "left"]])
            return
        if not port["trial"] or not port["changed"]:
            return
        watch = event.get("watch", {})
        result = watch.get("result", {})
        if result.get("status") != "observing":
            return
        if "failure" in record:
            x, y = record["failure"]["unsupported"]
            # Platforms are three rows apart. A repair can start at any floor.
            if result["descents"] and not result["crossings"] and [x, y+3] in result["sentries"]:
                record.update(landing=result, observed=watch["observed"], inferred=port["spec"])
                issue("keep", f"Sentry landed below the opening at {x}. Apply at other gaps.")
        elif "paddle" in result and not watch["failures"]:
            if result["hits"] == 1 and result["paddle"] > 170 and result["ball"]:
                y = result["ball"][1]
                if y >= 160:
                    record["approach"] = result
                elif y <= 130 and "approach" in record:
                    record["rebound"] = result
            if result["hits"] >= 2 and "rebound" in record:
                record.update(returned=result, observed=watch["observed"])
                issue("keep", "Paddle moved and the ball broke a second brick. Continue tracking.")


class Player:
    """Synthetic keys for our private xvfb-run server only."""

    def __init__(self):
        self.x = C.CDLL("libX11.so.6")
        self.xt = C.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = C.c_void_p
        self.display = C.c_void_p(self.x.XOpenDisplay(None))
        if not self.display:
            raise RuntimeError("No private display")
        self.started = self.finished = self.prompt = 0

    def keys(self, *names):
        for name in names:
            sym = self.x.XStringToKeysym(name.encode())
            code = self.x.XKeysymToKeycode(self.display, sym)
            if not code:
                raise ValueError(name)
            for down in (1, 0):
                self.xt.XTestFakeKeyEvent(self.display, code, down, 0)
                self.x.XFlush(self.display)
                time.sleep(.05)

    def tick(self, session, state, operator):
        if state["prompt"] and self.prompt != state["serial"]:
            self.prompt = state["serial"]
            self.x.XSetInputFocus(self.display, target(session), 1, 0)
            self.x.XFlush(self.display)
            line = ("deep", "deep", "prism", "off")[self.finished]
            self.keys(*line, "Return")
        active = state["active"]
        if not active or not (session/"watch.json").is_file():
            return
        launch = active["launch"]
        watch = json.loads((session/"watch.json").read_text())
        result = watch["result"]
        if watch["launch"] != launch or result["status"] != "observing":
            return
        if self.started < launch:
            self.started = launch
            if launch <= 2:
                self.keys(*("dddddwww"+"d"*(HOLES[launch-1]-7)+"x"))
            else:
                self.keys("space")
            return
        if self.finished >= launch:
            return
        record = operator.evidence.get(launch, {})
        if launch == 2 and [HOLES[1], 14] in result.get("sentries", []):
            if (watch["failures"] or result["crossings"] or not result["descents"]
                    or [HOLES[1], 12] not in result["holes"]):
                raise ValueError("Unverified transfer")
            record.update(transfer=result, observed=watch["observed"])
            print("Launch 2 · transferred · sentry fell at the new opening", flush=True)
        elif "landing" not in record and "returned" not in record:
            return
        # Allow the next call to commit the operator's request before leaving.
        if "transfer" in record or record.get("kept"):
            self.keys("Escape")
            self.finished = launch


def verify(session, evidence=None):
    """Check the captured observations and reconstruct the native programs offline."""
    replay = evidence is None
    if replay:
        evidence = {int(k): v for k, v in json.loads((session/"result.json").read_text()).items()}
    events = [json.loads(v) for v in (session/"interventions.jsonl").read_text().splitlines()]
    if [v["launch"] for v in events if v["event"] == "EXEC requested"] != [1, 2, 3]:
        raise ValueError("Unexpected launch sequence")
    for launch in (1, 2, 3):
        notes = [v for v in events if v.get("launch") == launch]
        record = evidence[launch]

        def one(name):
            item, = (v for v in notes if v["event"] == name)
            return item

        start = one("EXEC requested")
        mode = one("rule restored" if launch == 2 else "rule trial")
        ack = one("decision acknowledged")
        end = one("interface closed")
        if (any(v["revision"] != record["revision"] for v in notes)
                or any(v["event"] in ("rule rejected", "rule withdrawn", "receipt mismatch",
                                      "observer unavailable") for v in notes)
                or not start["time"] <= mode["time"] <= ack["time"] < record["observed"] <= end["time"]
                or not mode["rule"] == ack["rule"] == end["rule"] or end["unkept"]
                or one("observation ended")["failures"] != int(launch == 1)
                or one("interface opened")["schema"] != record["schema"]):
            raise ValueError(f"Unverified transition in launch {launch}")
        counts = dict(rule=mode["rule"], calls=end["calls"], changed=end["changed"],
                      evaluations=end["evaluations"], max_us=end["max_us"])
        if launch != 2:
            kept = one("rule kept")
            rule = build(Interface.parse(record["schema"]), mode["spec"])
            if (kept["time"] < record["observed"] or not kept["changed"]
                    or kept["rule"] != mode["rule"] or rule.digest != mode["rule"]):
                raise ValueError("Premature or mismatched promotion")
        if launch == 1:
            failure = one("observer failed")
            labels = teach(record["examples"], failure["result"]["unsupported"])
            if (failure["time"] > mode["time"] or record["failure"] != failure["result"]
                    or record["labels"] != labels or record["inferred"] != mode["spec"]
                    or infer(record["examples"], labels) != mode["spec"]):
                raise ValueError("Could not reconstruct the lesson")
            counts["failure_to_receipt_ms"] = round(1000*(ack["time"]-failure["time"]))
        if launch == 2 and (record["revision"] != evidence[1]["revision"]
                            or mode["rule"] != evidence[1]["rule"]
                            or any(v["event"] == "rule trial" for v in notes)):
            raise ValueError("Expected automatic reuse of the first rule")
        if launch <= 2:
            x = HOLES[launch-1]
            frame = record["landing" if launch == 1 else "transfer"]
            if (ack["action"] != "fall" or [x, 14] not in frame["sentries"] or [x, 12] not in frame["holes"]
                    or frame["crossings"] or not frame["descents"]):
                raise ValueError("No observed descent at the target hole")
        elif (record["approach"]["ball"][1] < 160 or record["approach"]["paddle"] <= 170
              or record["rebound"]["ball"][1] > 130 or record["returned"]["hits"] < 2):
            raise ValueError("Did not see ball return from the paddle")
        if replay and any(record[k] != v for k, v in counts.items()):
            raise ValueError("Summary disagrees with the journal")
        record.update(counts)
    if not replay:
        write_atomic(session/"result.json", (json.dumps(evidence, indent=2)+"\n").encode())
    print(f'Verified repair, transfer and paddle return · {session}/result.json')


def run(session, auto=False, external=False, optimize=False):
    player = Player() if auto else None
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        assemble(folder)
        operator = Operator(session, folder)
        env = dict(os.environ, SDL_VIDEODRIVER="x11")
        if auto:
            env["SDL_AUDIODRIVER"] = "dummy"
        print("Temporary disk. Type DEEP or PRISM at the DOS prompt. Esc exits each game. OFF shuts down.\n"
              "DEEP · D five times, W three times, X to dig, then wait. R resets. PRISM · Space to serve.", flush=True)
        if external:
            print(f"Waiting for external decisions. Inspect {session}/.live/port.json while playing.", flush=True)
        pc = subprocess.Popen([sys.executable, "-m", "harness.worlds.dos", "--evolve",
                               *(["--optimize"] if optimize else []), "--drive", folder/"disk", "--workdir", session], env=env)
        end = time.monotonic()+60
        try:
            while pc.poll() is None:
                if auto and time.monotonic() > end:
                    raise RuntimeError(f"Timed out. See {session}/interventions.jsonl")
                if (session/".live/scene.json").exists():
                    try:
                        state = scene(session/".live")
                        operator.supply(state)
                        if not external:
                            operator.follow()
                        if player:
                            player.tick(session, state, operator)
                    except FileNotFoundError:
                        if (session/".live").exists():
                            raise
                time.sleep(.01)
            if pc.returncode:
                raise RuntimeError(f"DOS stopped ({pc.returncode})")
            if auto:
                verify(session, operator.evidence)
        finally:
            if pc.poll() is None:
                pc.terminate()
                pc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--external", action="store_true", help="Supply the games but leave decisions to your own worker")
    mode.add_argument("--auto", action="store_true", help="Run the full experiment in private Xvfb")
    mode.add_argument("--verify", type=Path, metavar="SESSION", help="Recheck an automatic run offline")
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--optimize", action="store_true", help="tune drive and decision paths during play")
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify)
    session = args.workdir or Path("run")/time.strftime("dos-evolve-%Y%m%d-%H%M%S")
    if session.exists():
        parser.error("Choose a new session directory")
    if args.auto:
        return subprocess.call(["xvfb-run", "-a", "-s", "-screen 0 1600x1200x24",
                                sys.executable, "-c", "from bench.operator.in_play import run; "
                                "from pathlib import Path; import sys; run(Path(sys.argv[1]), True, optimize=len(sys.argv)>2)",
                                session, *(["--optimize"] if args.optimize else [])])
    run(session, external=args.external, optimize=args.optimize)


if __name__ == "__main__":
    sys.exit(main())
