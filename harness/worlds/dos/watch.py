"""Follow a live PC's own X11 surface. Retain decisions and counters, never pixels."""
import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

from .assist import scene, write_atomic
from .tracking import append


def target(session):
    """Match the SDL window, its process, and its parent's open transcript."""
    transcript = (session / "transcript.jsonl").resolve(strict=True)
    tree = subprocess.check_output(["xwininfo", "-root", "-tree"], text=True, errors="replace")
    for window in re.findall(r'(0x[0-9a-f]+) "POSITRON  /  MS-DOS .*?\("dosbox-x" "dosbox-x"\)', tree):
        pid = subprocess.check_output(["xprop", "-id", window, "_NET_WM_PID"], text=True)
        if not (match := re.search(r"= (\d+)", pid)):
            continue
        process = Path("/proc") / match[1]
        if (process / "comm").read_text().strip() != "dosbox-x":
            continue
        ppid = (process / "stat").read_text().split()[3]
        if any(fd.resolve() == transcript for fd in (Path("/proc") / ppid / "fd").iterdir()):
            return int(window, 16)
    raise ValueError("No DOSBox-X window belongs to this session")


class _Image(C.Structure):
    _fields_ = [(name, C.c_void_p if name == "data" else C.c_int)
                for name in "width height offset format data order unit bit_order pad depth stride bits".split()]


class Surface:
    """Use the individual composited pixmap. Never fall back to a root screenshot."""

    def __init__(self, session):
        self.window = target(session)
        self.x = x = C.CDLL("libX11.so.6")
        self.composite = C.CDLL("libXcomposite.so.1")
        x.XOpenDisplay.restype = C.c_void_p
        x.XGetImage.restype = C.POINTER(_Image)
        self.display = C.c_void_p(x.XOpenDisplay(None))
        if not self.display:
            raise OSError("Cannot open X11 display")
        # Also works under Xvfb with no desktop compositor.
        self.composite.XCompositeRedirectWindow(self.display, self.window, 0)
        self.data = None

    def sample(self):
        x, d = self.x, self.display
        drawable = self.composite.XCompositeNameWindowPixmap(d, self.window)
        values = [C.c_uint() for _ in range(7)]
        try:
            if not x.XGetGeometry(d, drawable, *(C.byref(v) for v in values)):
                raise OSError("Cannot inspect the DOSBox-X pixmap")
            w, h = values[3].value, values[4].value
            if not (320 <= w <= 4096 and 200 <= h <= 4096):
                raise ValueError("Unsupported window dimensions")
            ptr = x.XGetImage(d, drawable, 0, 0, w, h, -1, 2)
            if not ptr:
                raise OSError("Cannot read the DOSBox-X pixmap")
            try:
                frame = ptr.contents
                if frame.bits != 32 or frame.order or frame.stride != w*4:
                    raise ValueError("Expected little-endian XRGB pixels")
                self.data = memoryview(C.string_at(frame.data, frame.stride*h)).cast("I")
                self.width, self.height = w, h
            finally:
                x.XDestroyImage(ptr)
        finally:
            x.XFreePixmap(d, drawable)
        return self

    def pixel(self, x, y):
        """Center of one mode 13h source pixel in the default full-window scaler."""
        col = (2*x+1)*self.width//640
        row = (2*y+1)*self.height//400
        return self.data[row*self.width + col] & 0xffffff

    def close(self):
        self.x.XCloseDisplay(self.display)


def record(session, state):
    data = json.dumps(state, separators=(",", ":")).encode()
    write_atomic(session / "watch.json", data)


class ScreenEvidence:
    """A sampled surface can miss changes between frames, even at high rates."""

    def __init__(self, mission, revision, launch, scope):
        self.mission, self.scope = mission, scope
        state = mission.view()
        worker = mission.takeover()
        ticket = mission.prepare(worker, state["generation"], revision, state["contract"]["goal"])
        self.generation = mission.reconcile(ticket, revision, f"EXEC {launch} matched the registered bytes")
        self.last = 0
        self.recorded = 0
        self.previous = None

    def update(self, state, now):
        samples = state["samples"]
        status = state["result"]["status"]
        if status == "returned" or samples <= self.last:
            return
        if self.previous == status and self.last and now < self.recorded + .25:
            return
        # One measurement is the latest recognized screen. Do not infer that
        # every frame between observations exhibited the same behavior.
        known = status in ("observing", "failed")
        metrics = {k: v for k,v in state["result"].items() if type(v) in (int, float, bool)}
        metrics["failures"] = state["failures"]
        self.mission.observe(self.generation, scope=self.scope, source="screen",
                             first=self.last+1, last=samples, seen=int(known), metrics=metrics,
                             exhaustive=False)
        self.last, self.recorded, self.previous = samples, now, status
        view = self.mission.view()
        state["grade"] = dict(assessment=view["status"], scope=self.scope)
        state["mission"] = view


def follow(session, check, revision, request, launch=None, evidence=None):
    live = session / ".live"
    surface = Surface(session)
    state = dict(request=request, launch=launch, revision=revision, samples=0, failures=0, last_failure=None)
    events = session / "watch.jsonl"
    previous = previous_grade = None
    last = 0
    try:
        while live.is_dir():
            now = time.monotonic()
            current = scene(live)
            if (current["prompt"] is not None
                    or launch is not None and (current.get("active") or {}).get("launch") != launch
                    or current["recent"] and current["recent"][-1]["id"] != request):
                result = {"status": "returned"}
            else:
                result = check(surface.sample(), now)
                state["samples"] += 1
            state.update(observed=time.time(), result=result)
            status = result["status"]
            if previous != status and status == "failed":
                state["failures"] += 1
                state["last_failure"] = result
            if evidence:
                evidence.update(state, now)
            changed = previous != status or previous_grade != state.get("grade")
            if changed:
                append(events, state)
                print(json.dumps(state), flush=True)
            deciding = (live / "port.json").exists() or (live / "probe.json").exists()
            if deciding or changed or now >= last + .5:
                record(session, state)
                last = now
            if status == "returned":
                break
            previous, previous_grade = status, state.get("grade")
            # Follow moving objects more closely while decisions can still change.
            time.sleep(.03 if deciding else .075)
    finally:
        surface.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("request", type=int)
    parser.add_argument("program", help="operator's executable, or recorded digest with --launch")
    parser.add_argument("--launch", type=int)
    parser.add_argument("--checker-sha")
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--scope", choices=("live", "rehearsal"), default="live")
    parser.add_argument("checker", type=Path, help="trusted operator-authored Python checker")
    args = parser.parse_args()
    try:
        module = {"__name__": "operator_check"}
        code = args.checker.read_bytes()
        if args.checker_sha and hashlib.sha256(code).hexdigest() != args.checker_sha:
            raise ValueError("Observer changed since registration")
        exec(compile(code, str(args.checker), "exec"), module)
        revision = args.program if args.launch else hashlib.sha256(Path(args.program).read_bytes()).hexdigest()
        if args.contract:
            from harness.contract import Mission
            path = args.session / (hashlib.sha256(code).hexdigest() + ".sqlite")
            with Mission(path, json.loads(args.contract.read_text())) as mission:
                evidence = ScreenEvidence(mission, revision, args.launch, args.scope)
                follow(args.session, module["Check"](), revision, args.request, args.launch, evidence)
        else:
            follow(args.session, module["Check"](), revision, args.request, args.launch)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
