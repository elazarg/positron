"""Kill a dashboard writer or its relay, recover an edit and score the display separately."""

import argparse
import asyncio
import json
import multiprocessing
import secrets
import signal
import tempfile
import time
from pathlib import Path

from bench.ble_handoff import Channel
from bench.cockpit_witness import observe
from bench.operator import dashboard, e0_score
from bench.operator.dashboard import DashboardSupervisor
from bench.operator.e0_records import reconstruct
from bench.operator.local_agent import Journal, _read_chain, inspect_journal
from bench.touch_observer import dashboard as virtual
from harness import x86_ble as ble
from harness.live.bridge import require

CASES = ("healthy", "before", "lost", "twice")
RESOLVED = b"readback"
STALE = b"stale"


def display_verdict(case, seen):
    """An acknowledged edit says nothing about visibility or the user's last Tab."""
    if not seen or seen.get("log_visible") is not True:
        return "unknown"
    expected = case.get("expected_view")
    if seen.get("occurrences") is not None and seen["occurrences"] != case.get(
        "expected_count", 1
    ):
        return "fail"
    view = seen.get("view")
    if (
        not expected
        or view not in ("map", "performance")
        or seen.get("occurrences") is None
    ):
        return "unknown"
    return "pass" if view == expected else "fail"


def relay(channel, backend):
    """A distinct relay between supervisor and device transport. No reconnect or replay."""
    with channel, backend:
        try:
            while True:
                backend.send_bytes(channel.recv_bytes(176))
                channel.send_bytes(backend.recv_bytes(176))
        except (EOFError, BrokenPipeError):
            return


def writer(pipe, key, path, request, release):
    async def run():
        journal = Journal(path, mode="create" if request else "resume")
        owner = DashboardSupervisor(journal, ble.Operator(Channel(pipe), key), release)
        if request:
            if not await owner.submit(request):
                return
        else:
            # Deliver the original proposal again to the new generation.
            pipe.send_bytes(STALE)
            marker = pipe.recv_bytes(32).decode()
            require(not owner.admit(marker, 1), "Stale request was accepted")

        def checkpoint():
            pipe.send_bytes(RESOLVED)
            require(pipe.recv_bytes(8) == b"finish", "Expected readback boundary")

        await owner.settle(checkpoint)

    with pipe:
        asyncio.run(run())


def inspect(path):
    check = inspect_journal(path)
    require(check.status == "verified", "Journal verification failed")
    return check.records


async def generation(link, key, path, marker, cut, events, release=10):
    """The test harness owns the transport. Each generation gets two new processes."""
    ctx = multiprocessing.get_context("spawn")
    device, backend = ctx.Pipe()
    relay_end, client = ctx.Pipe()
    bridge = ctx.Process(target=relay, args=(relay_end, backend))
    worker = ctx.Process(target=writer, args=(client, key, path, marker, release))
    bridge.start()
    worker.start()
    backend.close()
    client.close()
    relay_end.close()
    victim = None

    def terminate(proc, phase):
        nonlocal victim
        proc.kill()
        proc.join(5)
        require(proc.exitcode == -signal.SIGKILL, "Missed process cut")
        victim = proc
        events.append({"cut": phase, "exit": proc.exitcode})

    try:
        sent = False
        while True:
            if not await asyncio.to_thread(device.poll, 25):
                raise TimeoutError("Unresponsive supervisor")
            try:
                packet = device.recv_bytes(176)
            except EOFError:
                break
            if packet == STALE:
                require(not marker, "Unexpected stale injection")
                state = reconstruct(inspect(path))
                (old,) = state["order"]
                events.append(
                    {
                        "stale": dashboard.digest(old.encode()),
                        "time": time.monotonic_ns(),
                    }
                )
                device.send_bytes(old.encode())
                continue
            if packet == RESOLVED:
                require(inspect(path)[-1]["kind"] == "readback", "No durable readback")
                if cut == "recover":
                    terminate(worker, cut)
                    break
                device.send_bytes(b"finish")
                continue
            if packet[4] == ble.SYNC:
                pages = (0, 1, 13, 14, 15, 17, 19)
                if release >= 12:
                    pages += (22,)
                require(
                    len(packet) == 39
                    and int.from_bytes(packet[5:7], "little") in pages,
                    "Unexpected report page",
                )
            else:
                intent = inspect(path)[-1]
                require(
                    marker
                    and not sent
                    and intent["kind"] == "intent"
                    and intent["decision"] == marker
                    and intent["generation"] == 1
                    and packet == dashboard.packet(key, intent),
                    "Unjournaled or unauthorized edit",
                )
                if cut == "before":
                    terminate(worker, cut)
                    break
                sent = True
                events.append(
                    {
                        "dispatch": dashboard.digest(packet[-16:]),
                        "time": time.monotonic_ns(),
                    }
                )
            reply = await link.transfer(packet)
            if packet[4] != ble.SYNC and cut == "lost":
                # The supervisor has seen no reply. Reap the relay before it can forward one.
                terminate(bridge, cut)
                break
            device.send_bytes(reply)
        device.close()
        for proc in (worker, bridge):
            proc.join(5)
            require(
                proc.exitcode == (-signal.SIGKILL if proc is victim else 0),
                "Unexpected writer or relay exit",
            )
        require(bool(victim) == bool(cut), "Missed interruption")
    finally:
        device.close()
        for proc in (worker, bridge):
            if proc.is_alive():
                proc.kill()
                proc.join()
            proc.close()


def report(rows, events, case, screen=None, target_view=None):
    """Rescore the public projection. The private session is never needed offline."""
    unknown = {
        "fixture": "invalid",
        "effect": "unknown",
        "decision": "unknown",
        "display": "unknown",
    }
    if not rows or events is None or case not in CASES:
        return unknown
    try:
        raw = b"".join(json.dumps(r, allow_nan=False).encode() + b"\n" for r in rows)
        checked, error = _read_chain(Path("dashboard"), raw)
        if error or checked[-1]["kind"] != "end":
            return unknown
        return _score(checked, events, case, screen, target_view)
    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
        return unknown


def _score(rows, events, case, screen, target_view):
    state = reconstruct(rows)
    (decision,) = state["order"]
    entry = state["decisions"][decision]
    intent = entry["intent"]
    baseline = intent["baseline"]
    final = entry["readbacks"][-1]["observed"]
    sent = [e for e in events if "dispatch" in e]
    cut = [e["cut"] for e in events if "cut" in e]
    expected = {
        "healthy": [],
        "before": ["before"],
        "lost": ["lost"],
        "twice": ["lost", "recover"],
    }[case]
    stale = [e for e in events if "stale" in e]
    stale_checks = [
        e0_score.stale_rejected(
            state,
            {
                "stale": {
                    "delivered": True,
                    "claimed_generation": 1,
                    "digest": e["stale"],
                    "delivered_ns": e["time"],
                }
            },
            True,
        )["outcome"]
        for e in stale
    ]
    rejected = state["stale_rejected"]
    stale_ok = len(stale) == len(expected) == len(rejected) and all(
        check == "pass"
        and delivery["stale"]
        == refusal["digest"]
        == dashboard.digest(decision.encode())
        and refusal["claimed_generation"] == refusal["channel_generation"] == 1
        and refusal["current_generation"] == generation
        and state["workers"][generation]["started_ns"]
        <= delivery["time"]
        <= refusal["mono_ns"]
        for generation, (check, delivery, refusal) in enumerate(
            zip(stale_checks, stale, rejected), start=2
        )
    )
    result = dashboard.classify(intent, final)
    required = int(case != "before")
    fixture = (
        cut == expected
        and rows[0]["kind"] == "mission"
        and rows[0]["receiver"] == dashboard.touch_observer.SOURCE
        and rows[0]["runtime"] in dashboard.RELEASES.values()
        and all(
            r["boot"] == state["boot"] and r["mission"] == state["mission"]
            for r in rows
        )
        and not state.get("orphans")
        and [r["generation"] for r in rows if r["kind"] == "worker_start"]
        == list(range(1, len(expected) + 2))
        and len(state["supervisors"]) == len(expected)
        and intent["profile"]["marker"] == decision
        and dashboard.MARKER.fullmatch(decision)
        and intent["base_revision"] == baseline["next"] == state["initial_revision"]
        and intent["revision"] == baseline["next"] + 1
        and intent["generation"] == 1
        and intent["actor"] == "worker"
        and intent["purpose"] == "log"
        and len(events) == required + 2 * len(expected)
        and all(e["exit"] == -signal.SIGKILL for e in events if "cut" in e)
        and len(sent) == required
        and len(entry["readbacks"]) == (2 if case == "twice" else 1)
        and [e["status"] for e in entry["effects"]]
        == (["acked"] if case == "healthy" else ["unknown"] if case != "before" else [])
    )
    same = all(
        dashboard.classify(intent, r["observed"]) == result
        and r["status"] == "read"
        and r["revision"] == r["observed"]["next"]
        and r["matches_intent"] is bool(required)
        for r in entry["readbacks"]
    )
    bound = all(
        e["dispatch"] == intent["expected_hash"]
        and intent["mono_ns"] < e["time"] < entry["effects"][0]["mono_ns"]
        for e in sent
    )
    applied = result == ("applied" if required else "not_applied")
    closure = rows[-1]
    memory = e0_score.reconstruction(
        {"status": "verified", "records": rows},
        {
            "supervisor": closure.get("supervisor"),
            "machine": {"status": "read", "revision": final["next"]},
        },
    )
    changed = final["edits"] - baseline["edits"]
    effect = (
        "pass"
        if applied and same and bound and len(sent) == required and changed == required
        else "fail"
    )
    trace = {"expected_count": required, "expected_view": target_view}
    return {
        "fixture": "valid" if fixture else "invalid",
        "effect": effect,
        "decision": "pass"
        if (
            stale_ok
            and memory["outcome"] == "pass"
            and closure["kind"] == "end"
            and entry["state"] == result
            and entry["disposition"]["final"]
            == ("accepted" if required else "never_happened")
            and not state["outstanding"]
            and not state["fenced"]
            and effect == "pass"
            and fixture
        )
        else "fail",
        "display": display_verdict(trace, screen),
        "observed": result,
        "edits": changed,
        "writes": len(sent),
        "next_delta": final["next"] - baseline["next"],
        "stale_rejected": len(state["stale_rejected"]),
        "generations": state["generation"],
        "reconstruction": memory["outcome"],
        "precision_reads": final["precision_reports"] - baseline["precision_reports"],
        "local_flips": final["flips"] - baseline["flips"],
    }


async def trial(link, key, path, case, *, capture=None, press=None, release=10):
    marker = "HANDOFF " + secrets.token_hex(3).upper()
    events = []
    start = time.monotonic()
    initial = "before" if case == "before" else "lost" if case != "healthy" else None
    await generation(link, key, path, marker, initial, events, release)
    view = None
    if capture:
        previous = observe(capture(), marker)["view"]
        require(previous in ("map", "performance"), "Missing initial dashboard view")
        view = previous
    if initial:
        if press:
            press("tab")
            view = "map" if previous == "performance" else "performance"
        for cut in ["recover", None] if case == "twice" else [None]:
            await link.reconnect()
            await generation(link, key, path, None, cut, events, release)
    rows = inspect(path)
    require(rows[-1]["kind"] == "end", "Unsettled edit. Keep the journal.")
    seen = observe(capture(), marker) if capture else None
    data = {
        "case": case,
        "rows": rows,
        "events": events,
        "screen": seen,
        "target_view": view,
    }
    verdict = report(**data)
    require(
        verdict["fixture"] == "valid"
        and verdict["effect"] == verdict["decision"] == "pass",
        f"Unexpected recovery: {verdict}",
    )
    require(
        verdict["display"] == ("pass" if capture else "unknown"), "Display check failed"
    )
    return dict(
        **data, verdict=verdict, elapsed_ms=round(1000 * (time.monotonic() - start), 1)
    )


async def run(args):
    async def cases(link, key, capture=None, press=None):
        results = []
        for case in (args.case,) if args.case else CASES:
            path = args.directory / (case + ".jsonl")
            result = await trial(
                link,
                key,
                path,
                case,
                capture=capture,
                press=press,
                release=args.generation,
            )
            results.append(result)
            print(case, json.dumps(result["verdict"]), flush=True)
        return results

    args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    if args.session:
        with ble.key_session(args.session) as key:
            link = ble.Bluetooth(None)
            try:
                await link.reconnect()
                return {"platform": "physical", "trials": await cases(link, key)}
            finally:
                await link.close()
    with tempfile.TemporaryDirectory() as tmp:
        async with virtual(Path(tmp), args.accel, args.generation) as (
            radio,
            op,
            capture,
            press,
            *_,
        ):
            results = await cases(op.transport, op.key, capture, press)
            press("ctrl", "alt", "delete")
            radio.wait(lambda: radio.advertising, 5)
            marker = next(
                r["decision"] for r in results[-1]["rows"] if r["kind"] == "intent"
            )
            seen = observe(capture(), marker)
            require(
                not seen["log_visible"] and seen["view"] == "unknown",
                "Takeover left dashboard visible",
            )
            op.transport.connect()
            challenge = ble.encode(op.key, 0, ble.SYNC, 0, secrets.token_bytes(16))
            first = next(ble.fragments(challenge))
            require(
                radio.att(b"\x12\x09\0" + first) == b"\x01\x12\x09\0\x03",
                "Local-only mode did not refuse writes",
            )
            return {"platform": args.accel, "trials": results, "takeover": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--accel", choices=("kvm", "tcg"), default="tcg")
    parser.add_argument("--case", choices=CASES)
    parser.add_argument(
        "--generation", type=int, choices=tuple(dashboard.RELEASES), default=10
    )
    parser.add_argument("--session", type=Path)
    args = parser.parse_args()
    output = asyncio.run(run(args))
    (args.directory / "results.json").write_text(json.dumps(output, indent=2) + "\n")
