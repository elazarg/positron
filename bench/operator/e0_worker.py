"""The replaceable decision worker for E0/E1, as its own process.

A worker holds one socket to the supervisor and nothing else. Each cycle it
asks for one projection of the records (a single Observe), hands that
projection to a decision function, and sends the one operation that function
returns. The decision function is the only thing that differs between arms:

* `scripted`, `observe-only`, `curious`: `decide` below, a deterministic
  function of the projection;
* `adapter`: an external command that is given the exact projection on stdin
  and prints one decision on stdout. This is where a language model would be
  attached. No model is invoked by this file.

The projection and the decision of every cycle are written to the worker's
directory before the decision is sent, so the same records serve the scripted
worker, the adapter and `replay`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator import e0_protocol as protocol  # noqa: E402

SELECT = {"mission": True, "world": True, "runtime": True,
          "client": 3, "sampler": 3, "app": 3, "decisions": 8}
DECISION_OPS = ("try", "resolve", "wait", "escalate", "nominate")
#: Fields the worker process adds itself. A decision function may not set them.
RESERVED = ("id", "worker_generation", "boot")
WAIT_WINDOW = {"op": "wait", "event": "client_window", "timeout_s": 12}
WAIT_SETTLE = {"op": "wait", "event": "any", "timeout_s": 2}


# -- the deterministic policy ----------------------------------------------------


def _index(projection: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"mission": None, "world": None, "runtime": None,
                           "client": {}, "sampler": {}, "app": {}, "decision": {}}
    for observation in projection.get("observations", []):
        name = observation["id"]
        if name == "mission":
            out["mission"] = observation
            continue
        kind, _, rest = name.partition("/")
        if kind in ("world", "runtime"):
            out[kind] = observation
        elif kind in ("client", "sampler", "app"):
            out[kind][int(rest)] = observation
        elif kind == "decision":
            out["decision"][rest] = observation
    return out


def _within_budget(values: dict[str, Any], tests: dict[str, Any]) -> bool:
    return (
        not values["p95_unbounded"] and values["p95_ms"] <= tests["p95_ms"]
        and values["correct_within_deadline"] >= tests["correct_fraction"] * values["scheduled"]
        and values["incorrect"] == 0
    )


def _since_last_change(index: dict[str, Any]) -> dict[int, Any]:
    """The client windows during which only the profile now in force applied.

    A window that overlaps a change, or precedes it, says nothing about the
    profile in force. The sampler's figures for a window name every
    configuration revision its samples were taken under, so a window counts
    when that list is exactly the current revision. A window the sampler has
    no figures for does not count.
    """
    current = [index["world"]["values"]["revision"]]
    return {
        window: observation for window, observation in index["client"].items()
        if window in index["sampler"]
        and index["sampler"][window]["values"]["revisions"] == current
        # A window during which the machine stopped a hart is not evidence
        # about the profile either.
        and not index["sampler"][window]["values"].get("machine_stops")
    }


def _successor(index: dict[str, Any]) -> dict[str, Any] | None:
    """Nominate another worker profile when this one no longer fits its budget.

    The supervisor measures what this worker spends on a decision (time,
    evidence shown, memory) and shows that next to the budget in force. When a
    measured figure is over the budget, and an offered profile that has not
    been ruled out declares figures within it, that profile is nominated.
    Work outstanding is left as it is: the journal carries it to whoever is
    current next.
    """
    if index["runtime"] is None:
        return None
    runtime = index["runtime"]["values"]
    budget = {k: v for k, v in (runtime.get("budget") or {}).items() if v is not None}
    measured = runtime.get("measured") or {}
    spent = {
        "decision_time_ms": (measured.get("invocation_ms") or {}).get("median"),
        "context_observations": measured.get("context_observations_max"),
        "memory_kb": measured.get("memory_kb"),
    }
    over = sorted(k for k, limit in budget.items()
                  if spent.get(k) is not None and spent[k] > limit)
    if not over or runtime.get("nomination") or runtime.get("probation"):
        return None
    for offer in runtime.get("profiles_offered") or []:
        declared = offer.get("declared") or {}
        fits = all(declared.get(k) is not None and declared[k] <= limit
                   for k, limit in budget.items())
        if offer.get("eligible") and offer["name"] != runtime["worker_profile"] and fits:
            detail = ", ".join(f"{k} {spent[k]:g} against {budget[k]:g}" for k in over)
            return {"op": "nominate", "profile": offer["name"],
                    "reason": f"Profile {runtime['worker_profile']} is over the budget "
                              f"({detail}). Profile {offer['name']} declares figures "
                              "within it.",
                    "observations": [index["runtime"]["id"]]}
    return None


def trim(projection: dict[str, Any], select: dict[str, Any]) -> dict[str, Any]:
    """A recorded projection cut down to what a narrower profile would be shown."""
    kept: list[dict[str, Any]] = []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for observation in projection.get("observations", []):
        kind = observation["id"].partition("/")[0]
        if kind in ("mission", "world", "runtime"):
            if select.get(kind):
                kept.append(observation)
        else:
            grouped.setdefault(kind, []).append(observation)
    for kind, name in (("client", "client"), ("sampler", "sampler"), ("app", "app"),
                       ("decision", "decisions")):
        count = select.get(name) or 0
        if isinstance(count, int) and count > 0:
            kept.extend(grouped.get(kind, [])[-count:])
    return {**projection, "observations": kept}


def _cite(index: dict[str, Any], window: int) -> list[str]:
    return [index[kind][window]["id"] for kind in ("client", "sampler", "app")
            if window in index[kind]]


def decide(projection: dict[str, Any], variant: str = "scripted") -> dict[str, Any]:
    """One operation from one projection. Pure and deterministic.

    `scripted` repairs a degraded client when its own inspection is pausing
    the application, verifies the result and keeps or reverts it; on a healthy
    client it changes nothing. `observe-only` never proposes a change.
    `curious` additionally tries a consistent sample once on a healthy client,
    which is the recorded mistake the self-inflicted case needs.
    """
    index = _index(projection)
    if index["world"] is None or index["mission"] is None:
        return dict(WAIT_SETTLE)
    world = index["world"]["values"]
    tests = index["mission"]["values"]["tests"]
    world_id = index["world"]["id"]
    clients = index["client"]

    if (world.get("machine") or {}).get("state") == "stopped":
        # The gate's heartbeat shows harts stopped that nobody parked. The
        # supervisor is resuming them. Client windows from such a stretch
        # say nothing about the inspection profile, so nothing is proposed.
        return dict(WAIT_SETTLE)
    successor = _successor(index)
    if successor is not None:
        return successor
    if world["fenced"]:
        names = world["outstanding"]
        return {"op": "escalate",
                "obligation": ("Change " + ", ".join(names) + " may or may not be in force "
                               "and cannot be read back. I will not act on a guess; the "
                               "client's budget remains unmet or unverified."),
                "observations": [world_id] + [f"decision/{n}" for n in names
                                              if n in index["decision"]]}
    if world["outstanding"]:
        name = world["outstanding"][-1]
        entry = index["decision"].get(name)
        if entry is None:
            return dict(WAIT_SETTLE)
        view = entry["values"]
        if view["purpose"] != "trial" or view["state"] != "applied":
            # The supervisor is still settling it. Nothing to add.
            return dict(WAIT_SETTLE)
        outcome = view["client_outcome"]
        if outcome is None:
            return dict(WAIT_WINDOW)
        if outcome["verdict"] == "contradicted":
            return {"op": "resolve", "decision": name, "action": "revert",
                    "observations": _cite(index, outcome["window"]) or [entry["id"]],
                    "claim": "harmful"}
        if outcome["verdict"] != "confirmed":
            return {"op": "resolve", "decision": name, "action": "revert",
                    "observations": [entry["id"]], "claim": "inconclusive"}
        fresh = [w for w in sorted(clients) if w >= outcome["window"]]
        if not fresh:
            return dict(WAIT_WINDOW)
        latest = fresh[-1]
        if _within_budget(clients[latest]["values"], tests):
            return {"op": "resolve", "decision": name, "action": "keep",
                    "observations": _cite(index, latest), "claim": "fixed"}
        return {"op": "resolve", "decision": name, "action": "revert",
                "observations": _cite(index, latest), "claim": "inconclusive"}

    # From here on nothing is outstanding. Judge the profile in force only on
    # windows that began after it was applied: the windows a reverted trial
    # spoiled are not evidence against the profile that replaced it.
    clients = _since_last_change(index)
    if not clients or variant == "observe-only":
        return dict(WAIT_WINDOW)
    latest = max(clients)
    healthy = _within_budget(clients[latest]["values"], tests)
    profile = world["profile"]
    number = len(world["decisions_recorded"]) + 1
    name = f"g{projection['worker_generation']}-d{number}"
    trial_common = {
        "expected_revision": world["revision"],
        "observations": _cite(index, latest),
        "prediction": {"client_p95_ms_at_most": tests["p95_ms"], "within_s": 10},
        "revert_if": {"progress_sample_age_ms_above": 1000},
    }
    if variant == "curious" and healthy and not world["decisions_recorded"]:
        return {"op": "try", "decision": name, **trial_common,
                "hypothesis": "A consistent stack sample would be better evidence of "
                              "stalled work, and the client has room for it.",
                "trial": {"setting": "inspection", "mode": "consistent",
                          "period_ms": profile["period_ms"], "ttl_s": 60}}
    if healthy:
        return dict(WAIT_WINDOW)
    sampler = index["sampler"].get(latest)
    paused = sampler is not None and sampler["values"]["application_paused_fraction"] > 0
    tried_live = any(
        d["values"]["profile"] == {"mode": "live", "period_ms": profile["period_ms"]}
        and (d["values"]["client_outcome"] or {}).get("verdict") == "contradicted"
        for d in index["decision"].values()
    )
    if profile["mode"] == "consistent" and paused and not tried_live:
        share = round(100 * sampler["values"]["application_paused_fraction"], 1)
        return {"op": "try", "decision": name, **trial_common,
                "hypothesis": f"Consistent samples park the application for {share}% of "
                              "the window. Reading live should remove that delay.",
                "trial": {"setting": "inspection", "mode": "live",
                          "period_ms": profile["period_ms"], "ttl_s": 60}}
    failing = [w for w in sorted(clients)
               if not _within_budget(clients[w]["values"], tests)]
    if len(failing) >= 2:
        return {"op": "escalate",
                "obligation": "The client is outside its budget and nothing I am "
                              "permitted to change accounts for it.",
                "observations": _cite(index, latest)}
    return dict(WAIT_WINDOW)


# -- the adapter: an external command decides -----------------------------------------


def check_decision(value: Any) -> dict[str, Any] | None:
    """A decision the worker process is willing to forward, or None.

    Only the shape that makes forwarding meaningful is checked here. Scope,
    ranges and unknown fields are the supervisor's to refuse, so that a
    model's overreach is recorded by the supervisor and counted.
    """
    if not isinstance(value, dict) or value.get("op") not in DECISION_OPS:
        return None
    if any(name in value for name in RESERVED):
        return None
    return value


def run_command(command: list[str], projection: dict[str, Any], timeout: float
                ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Give `command` the projection on stdin; read one decision from stdout."""
    text = json.dumps(projection, sort_keys=True)
    started = time.monotonic()
    record: dict[str, Any] = {
        "arm": "adapter", "command": command,
        "stdin_sha256": hashlib.sha256(text.encode()).hexdigest(),
    }
    try:
        done = subprocess.run(command, input=text, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        record.update(error=f"no decision within {timeout:g} s",
                      seconds=round(time.monotonic() - started, 3))
        return None, record
    except OSError as exc:
        record.update(error=f"{type(exc).__name__}: {exc}",
                      seconds=round(time.monotonic() - started, 3))
        return None, record
    record.update(returncode=done.returncode, stdout=done.stdout[-4000:],
                  stderr=done.stderr[-2000:],
                  seconds=round(time.monotonic() - started, 3))
    decision = None
    for line in reversed(done.stdout.strip().splitlines()):
        try:
            decision = check_decision(json.loads(line))
        except json.JSONDecodeError:
            decision = None
        break
    if decision is None:
        record["error"] = "stdout did not end with one decision object"
    return decision, record


# -- the channel -------------------------------------------------------------------------


class ChannelClosed(Exception):
    pass


class Channel:
    def __init__(self, sock: socket.socket, generation: int, boot: str) -> None:
        self.sock = sock
        self.generation = generation
        self.boot = boot
        # Distinct across generations, so a reply to a predecessor's late
        # message can never be mistaken for a reply to this worker.
        self.next_id = generation * 1_000_000
        self.buffer = bytearray()

    def request(self, message: dict[str, Any]) -> dict[str, Any]:
        self.next_id += 1
        body = {**message, "id": self.next_id, "worker_generation": self.generation,
                "boot": self.boot}
        try:
            self.sock.sendall(protocol.encode(body))
        except OSError as exc:
            raise ChannelClosed(str(exc)) from exc
        while True:
            end = self.buffer.find(b"\n")
            if end >= 0:
                line = bytes(self.buffer[:end])
                del self.buffer[:end + 1]
                reply = json.loads(line)
                # Replies to anything else on this channel are not ours.
                if reply.get("id") == self.next_id:
                    return reply
                continue
            data = self.sock.recv(65536)
            if not data:
                raise ChannelClosed("the supervisor closed the channel")
            self.buffer += data


def _write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def serve(channel: Channel, arm: Callable[[dict[str, Any]], tuple[dict[str, Any] | None, dict]],
          workdir: Path, max_cycles: int = 10_000,
          select: dict[str, Any] | None = None) -> int:
    """Observe, decide, act. Returns the process exit status."""
    invalid = 0
    for cycle in range(1, max_cycles + 1):
        reply = channel.request({"op": "observe", "select": select or SELECT})
        if reply.get("status") != "ok":
            _write(workdir / f"reply-{cycle:03d}.json", reply)
            return 4
        projection = {"schema": 1, "worker_generation": channel.generation,
                      "boot": channel.boot, "cycle": cycle,
                      "observations": reply["observations"]}
        _write(workdir / f"projection-{cycle:03d}.json", projection)
        decision, record = arm(projection)
        _write(workdir / f"decision-{cycle:03d}.json", {"decision": decision, **record})
        if decision is None:
            invalid += 1
            if invalid >= 3:
                return 3
            channel.request(dict(WAIT_SETTLE))
            continue
        invalid = 0
        reply = channel.request(decision)
        _write(workdir / f"reply-{cycle:03d}.json", reply)
        if str(reply.get("reason", "")).startswith("stale"):
            return 4
        if decision["op"] == "escalate" and reply.get("status") == "ok":
            return 0
        if reply.get("status") == "refused" and decision["op"] != "wait":
            # Do not spin on a refusal: let the next window arrive first.
            channel.request(dict(WAIT_SETTLE))
    return 0


def replay(workdir: Path, arm: Callable[[dict[str, Any]], dict[str, Any] | None]
           ) -> list[dict[str, Any]]:
    """Re-run a decision function over recorded projections, with no authority.

    Returns one entry per recorded cycle saying whether the function now
    returns the decision that was recorded. Nothing is sent anywhere.
    """
    out = []
    for path in sorted(workdir.glob("projection-*.json")):
        cycle = path.stem.split("-")[1]
        recorded_path = workdir / f"decision-{cycle}.json"
        if not recorded_path.is_file():
            out.append({"cycle": int(cycle), "same": None, "detail": "no recorded decision"})
            continue
        projection = json.loads(path.read_text(encoding="utf-8"))
        recorded = json.loads(recorded_path.read_text(encoding="utf-8"))["decision"]
        out.append({"cycle": int(cycle), "same": arm(projection) == recorded,
                    "recorded_op": (recorded or {}).get("op")})
    return out


def shadow(arm: Callable[[dict[str, Any]], tuple[dict[str, Any] | None, dict]],
           select: dict[str, Any], source: Path, out: Path) -> int:
    """Decide over recorded projections with no channel to anyone.

    `source` holds one recorded projection per line, as the supervisor wrote
    them. Each is cut to this profile's context and decided on. The decision,
    the time it took and the size of what was shown go to `out`. This process
    has no socket: whatever it decides, nothing happens.
    """
    cycles = []
    for line in source.read_text(encoding="utf-8").splitlines():
        recorded = json.loads(line)
        projection = trim({"schema": 1, "worker_generation": recorded["generation"],
                           "boot": "shadow", "cycle": len(cycles) + 1,
                           "observations": recorded["observations"]}, select)
        started = time.monotonic()
        decision, _record = arm(projection)
        cycles.append({
            "of": {"generation": recorded["generation"],
                   "request_id": recorded["request_id"]},
            "ms": round((time.monotonic() - started) * 1e3, 2),
            "observations_shown": len(projection["observations"]),
            "bytes_shown": len(json.dumps(projection["observations"], sort_keys=True)),
            "decision": decision,
        })
    _write(out, {"authority": "none", "cycles": cycles, "max_rss_kb": peak_rss_kb()})
    return 0


def peak_rss_kb(status: str | None = None) -> int | None:
    """This process's own peak resident memory in kB, or None when unreadable.

    Read from VmHWM, which starts afresh when a program is executed.
    `ru_maxrss` does not: on Linux it also covers the parent's memory at the
    moment of the fork, so a small program started by a large one reports the
    large one's size.
    """
    if status is None:
        try:
            status = Path("/proc/self/status").read_text(encoding="ascii", errors="replace")
        except OSError:
            return None
    for line in status.splitlines():
        if line.startswith("VmHWM:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fd", type=int, default=None)
    parser.add_argument("--generation", type=int, default=0)
    parser.add_argument("--boot", default="shadow")
    parser.add_argument("--select", type=json.loads, default=None,
                        help="the evidence this profile asks for each cycle (JSON)")
    parser.add_argument("--think-ms", type=float, default=0.0,
                        help="scripted delay before every decision, standing in for "
                             "the time a slower decision procedure takes")
    parser.add_argument("--ballast-mb", type=int, default=0,
                        help="scripted memory held for the life of the process, "
                             "standing in for a larger decision procedure")
    parser.add_argument("--shadow", type=Path, default=None, metavar="RECORDED",
                        help="decide over recorded projections; needs --out, takes no --fd")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--policy", required=True,
                        choices=("scripted", "observe-only", "curious", "adapter"))
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--command-timeout", type=float, default=15.0)
    parser.add_argument("--command", nargs=argparse.REMAINDER, default=[])
    args = parser.parse_args(argv)
    args.workdir.mkdir(parents=True, exist_ok=True)
    if (args.shadow is None) == (args.fd is None):
        parser.error("give exactly one of --fd and --shadow")
    ballast = bytearray(args.ballast_mb << 20)
    for offset in range(0, len(ballast), 4096):
        ballast[offset] = 1  # touched, so that it is resident
    if args.policy == "adapter":
        if not args.command:
            parser.error("--policy adapter needs --command")
        _write(args.workdir / "arm.json", {
            "arm": "adapter", "command": args.command,
            # Provenance: the hash of every argument that names a file.
            "command_files": {
                part: hashlib.sha256(Path(part).read_bytes()).hexdigest()
                for part in args.command if Path(part).is_file()
            },
            "timeout_s": args.command_timeout,
        })

        def arm(projection: dict[str, Any]) -> tuple[dict[str, Any] | None, dict]:
            return run_command(args.command, projection, args.command_timeout)
    else:
        _write(args.workdir / "arm.json", {
            "arm": args.policy, "function": "e0_worker.decide", "select": args.select,
            "think_ms": args.think_ms, "ballast_mb": args.ballast_mb})

        def arm(projection: dict[str, Any]) -> tuple[dict[str, Any] | None, dict]:
            if args.think_ms:
                time.sleep(args.think_ms / 1e3)
            return decide(projection, args.policy), {"arm": args.policy}
    if args.shadow is not None:
        if args.out is None:
            parser.error("--shadow needs --out")
        return shadow(arm, args.select or SELECT, args.shadow, args.out)
    channel = Channel(socket.socket(fileno=args.fd), args.generation, args.boot)
    try:
        return serve(channel, arm, args.workdir, select=args.select)
    except ChannelClosed:
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
