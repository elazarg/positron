"""Automatic policy, exclusive handoff and unattended runs for the memory exchange."""
from __future__ import annotations

import json
import time

from bench.control_loop import machine, read
from bench.exchange import (CONSUMER, FRAME, LANES, MAIL, MASK, PLANNER, PRODUCER, SEARCH, STREAM,
                            TILES, Exchange, digest, encode, layouts, obstruction, save, summary)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def plan(x, path=SEARCH):
    sha = x.install(path)
    deadline = time.monotonic() + .25
    x.wait(lambda r: r["certified"] == x.all_planned or time.monotonic() > deadline)
    return sha


def adapt(x, report, emit):
    """Same decisions for interactive auto and the non-interactive benchmark."""
    first = report["initial"] = x.wait(lambda r: r["verified"] >= 64)
    emit("initial", first)
    if first["certified"] != x.all_planned:
        report["planner_sha256"] = plan(x)
    state = report["after_search"] = x.status()
    if "planner_sha256" in report:
        emit("planned", state)
    if state["certified"] == x.all_planned:
        report["revocation"] = x.reclaim()
        emit("reclaimed", report["revocation"])
        return "tile schedules"
    emit("testing", None)
    report["replacement"] = x.replace(LANES)
    emit("replaced", report["replacement"])
    report["placement"] = x.tune()
    emit("tuned", report["placement"])
    return "replacement"


def observe(x, transcript, duration=.25):
    before = x.status()
    tenant_before = read(x.rig, x.progress, 1)[0] if x.reclaimed else 0
    start = transcript.seq
    time.sleep(duration)
    end = transcript.seq
    tenant_after = read(x.rig, x.progress, 1)[0] if x.reclaimed else 0
    after = x.status()
    return dict(sequence=[start, end], tenant=[tenant_before, tenant_after],
                stream=[before["verified"], after["verified"]])


def automatic(directory, seed, graphs, emit=lambda event, data: None):
    """Respond to telemetry only. Simple catalogs need no planner at all."""
    report = {}
    with machine(directory / "machine") as (rig, transcript):
        x = Exchange(rig, seed, graphs)
        x.boot()
        method = adapt(x, report, emit)
        before = x.status()
        quiet = report["quiet"] = observe(x, transcript)
        emit("quiet", quiet)
        require(quiet["sequence"][0] == quiet["sequence"][1] and
                all(quiet[k][1] > quiet[k][0] for k in ("tenant", "stream")),
                "both jobs must progress during the hands-off window")
        final = report["final"] = x.finish()
        require([r["full"] for r in final["layouts"]] == [r["full"] for r in before["layouts"]],
                "snapshot used after reclamation")
    if method == "replacement":
        state = report["after_search"]
        report["blocked_prefixes"] = [obstruction(g) if not (state["certified"] >> k & 1) else None
                                      for k, g in enumerate(graphs)]
    report["summary"] = dict(method=method, quiet=report["quiet"], **summary(final))
    save(directory / "verdict.json", report)
    return report


def exclusive(directory, seed, graph):
    """Transfer the entire payload and control region twice under PMP."""
    with machine(directory / "machine") as (rig, _):
        x = Exchange(rig, seed, [graph])
        x.boot(limit=1, strict=True)
        x.wait(lambda r: r["ready"] == 1)
        state = rig.park(1)
        x.grant(1, "pmpshared", 0)
        x.grant(2, "pmpshared", STREAM | 15)
        x.launch(2, CONSUMER, "_consume")
        x.wait(lambda r: r["done"] == 1)
        stale = x.probe(1, x.pc(PRODUCER, "_probe"), FRAME)
        rig.park(2)
        x.grant(2, "pmpshared", 0)
        x.grant(1, "pmpshared", STREAM | 15)
        x.resume(1, state)
        row = x.wait(lambda r: r["verified"] == 1)
        rig.park(1)
        result = dict(fault=stale, final=x.check_frame(row))
    save(directory / "verdict.json", result)
    return result


def unattended(directory, seed, graphs, *, cache=None, direct=False, source=None):
    """Boot once, leave all work to guest code, then collect the frozen result."""
    count = 2048
    with machine(directory / "machine") as (rig, transcript):
        x = Exchange(rig, seed, graphs)
        planner = SEARCH if cache is None and not direct else None
        x.boot(limit=count, cache=cache, planner=planner, direct=direct)
        start = transcript.seq
        time.sleep(.5)
        end = transcript.seq
        row = x.status()
        require(start == end and row["verified"] == row["done"] == row["ready"] == count,
                "unattended batch did not finish inside the observation window")
        for hart in (1, 2, 3):
            rig.park(hart)
        result = dict(sequence=[start, end], seed=seed, graphs=graphs, final=x.check_frame(row),
                      reserve=rig.sysreg("pmpio", hart=2), planner=planner is not None)
        if source:
            result.update(direct=direct, source_verdict=source)
        if not direct:
            require(row["certified"] == x.all_planned, "guest did not solve every layout")
        if cache is not None or direct:
            require(not result["reserve"] and not any(s["full"] for s in row["layouts"]),
                    "cached launch used the reserve")
    save(directory / "verdict.json", result)
    return result


def rejection(directory, seed, graphs):
    with machine(directory / "machine") as (rig, _):
        x = Exchange(rig, seed, graphs)
        x.boot()
        start = x.wait(lambda r: r["verified"] >= 64)
        for index, bad in enumerate(([0] * TILES, [255] * TILES), 1):
            x.submit([bad] * len(graphs))
            x.wait(lambda r: all(s["refused"] == index for s in r["layouts"]))
        # A planner with its own cell and the shared inbox tries to overwrite
        # the real payload. Only the planner should freeze.
        rig.poke_chunked(PLANNER, x.code)
        x.grant(3, "pmpshared", MAIL | 12)
        fault = x.probe(3, x.pc(PLANNER, "_probe"), FRAME)
        after = x.wait(lambda r: r["verified"] > start["verified"] + 256)
        require(after["certified"] == start["certified"], "rejected plans changed authority")
        x.install(SEARCH)
        x.wait(lambda r: r["certified"] == x.all_planned)
        result = dict(before=start, after=after, fault=fault, final=x.finish())
    save(directory / "verdict.json", result)
    return result


def controls(directory, seed):
    directory.mkdir(parents=True, exist_ok=True)
    graphs = layouts(seed)
    runs = {}
    for label in ("exclusive", "rejection", "unattended", "cached"):
        folder = directory / label
        folder.mkdir()
        if label == "exclusive":
            result = exclusive(folder, seed, graphs[2])
        elif label == "rejection":
            result = rejection(folder, seed, graphs)
        elif label == "unattended":
            result = unattended(folder, seed, graphs)
            cache = [s["order"] for s in result["final"]["layouts"]]
        else:
            result = unattended(folder, (seed + 1) & MASK, graphs[::-1], cache=cache[::-1])
        runs[label] = result["final"]["verified"]
    save(directory / "verdict.json", dict(seed=seed, runs=runs, search=digest(SEARCH.read_bytes())))
    return runs


def reuse(directory, prior, seed, graphs):
    """Load checked schedules by content or a known local consumer by digest."""
    path = prior / "verdict.json"
    if path.exists():
        previous = json.loads(path.read_text())
    else:
        path = prior / "history.json"
        history = json.loads(path.read_text())
        previous = {"final": json.loads((prior / "final.json").read_text())}
        for entry in history:
            if entry["action"] == "replaced":
                previous["replacement"] = entry
    source = json.loads((prior / "input.json").read_text())
    direct = "replacement" in previous
    cache = None
    if direct:
        if previous["replacement"]["consumer_sha256"] != digest(LANES.read_bytes()):
            raise ValueError("the installed lane consumer differs from the prior run")
    else:
        mapping = {encode([g]): s["order"] for g, s in zip(
            source["layouts"], previous["final"]["layouts"], strict=True)}
        try:
            cache = [mapping[encode([g])] for g in graphs]
        except KeyError as exc:
            raise ValueError("no certificate for this layout, run without --reuse to learn it") from exc
    return unattended(directory, seed, graphs, cache=cache, direct=direct,
                      source=digest(path.read_bytes()))
