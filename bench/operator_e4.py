#!/usr/bin/env python3
"""E4, first step: a resident decision worker with no authority.

The E0 scripted policy runs as cargo on a hart of the machine
(`workloads/resident-policy`). This runner does two things with it:

    replay   Every projection recorded in the archived E0/E1 runs is laid out
             as a binary record and given to the resident on a freshly
             booted machine. Its decision is compared, field by field, with
             the recorded decision and with what `e0_worker.decide` returns
             today for the same projection.
    shadow   E0/E1 cases run live with the resident beside the external
             worker. The supervisor shows both the same projections. The
             resident's decisions are recorded and compared, never executed.
             Each case is also run with the resident absent, on the same
             five-hart machine, to see what its presence costs the client.

`all` runs both and writes one summary. `publish` copies a finished run's
evidence, compressed, to a directory under `bench/results/`; `--run` is an
`all` directory or a `shadow` directory.

Nothing here changes the gate, gives the resident a channel, or moves
supervision, the journal or boot into the machine. No language model is
called.
"""

from __future__ import annotations

import argparse
import json
import lzma
import os
import shutil
import statistics
import sys
import tarfile
import time
from pathlib import Path
from typing import Any, Iterator

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.operator import e0_worker  # noqa: E402
from bench.operator import e4_record as record  # noqa: E402
from bench.operator import e4_resident as resident  # noqa: E402

ARCHIVE = REPO / "bench" / "results" / "operator-e0-e1"
GATE = REPO / "build" / "gate" / "gate.elf"
#: The interactive world uses harts 0 to 3. The resident gets a fifth.
SHADOW_HARTS = 5
RESIDENT_HART = 4
REPLAY_HART = 1
SHADOW_CASES = ("inherited-intrusive", "healthy-control", "cut-after-dispatch")
#: How many replayed records are also delivered with one bit flipped.
CORRUPTED = 120
#: How many are delivered with no nudge, to see how long the tick takes.
WITHOUT_NUDGE = 40
IDLE_S = 5.0


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO))
    except ValueError:
        return path.name


def vcpu_threads(machine: Any) -> dict[str, int] | None:
    """The host thread of each vCPU, by hart, as QEMU's monitor reports it."""
    try:
        return {"pid": machine.pid,
                **{f"hart {cpu['cpu-index']}": cpu["thread-id"]
                   for cpu in machine.qmp.execute("query-cpus-fast")}}
    except Exception:  # noqa: BLE001 - then the figure is unknown
        return None


def thread_cpu(threads: dict[str, int] | None) -> dict[str, float] | None:
    """CPU seconds used so far by each vCPU thread of an emulator we started.

    None when a thread cannot be read; the figure is then unknown, not zero.
    """
    if threads is None:
        return None
    out: dict[str, float] = {}
    hertz = os.sysconf("SC_CLK_TCK")
    try:
        for name, tid in threads.items():
            if name == "pid":
                continue
            # The per-thread file: `/proc/<tid>/stat` holds the whole process.
            text = Path(f"/proc/{threads['pid']}/task/{tid}/stat").read_text(
                encoding="ascii", errors="replace")
            fields = text[text.rindex(")") + 2:].split()
            out[name] = (int(fields[11]) + int(fields[12])) / hertz
    except (OSError, ValueError, IndexError):
        return None
    return out


def cpu_spent(before: dict[str, float] | None, after: dict[str, float] | None
              ) -> dict[str, float] | None:
    if before is None or after is None:
        return None
    return {name: round(after[name] - before.get(name, 0.0), 2) for name in sorted(after)}


# -- the recorded cases ----------------------------------------------------------------------


def archived_cases(root: Path = ARCHIVE) -> Iterator[dict[str, Any]]:
    """Every recorded worker cycle under `root`, in a stable order."""
    for path in sorted(root.rglob("workers.tar.xz")):
        with tarfile.open(path) as tar:
            files = {member.name: tar.extractfile(member).read()  # type: ignore[union-attr]
                     for member in tar.getmembers() if member.isfile()}
        generations = sorted({name.split("/")[1] for name in files if name.count("/") >= 2})
        for generation in generations:
            prefix = f"workers/{generation}/"
            arm_file = files.get(prefix + "arm.json")
            arm = json.loads(arm_file).get("arm") if arm_file else None
            for name in sorted(files):
                if not name.startswith(prefix + "projection-"):
                    continue
                cycle = name[len(prefix) + len("projection-"):-len(".json")]
                decision = files.get(f"{prefix}decision-{cycle}.json")
                yield {
                    "run": _rel(path.parent), "generation": generation, "cycle": int(cycle),
                    "arm": arm, "projection": json.loads(files[name]),
                    "recorded": (json.loads(decision)["decision"] if decision is not None
                                 else resident.MISSING),
                }


def variant_of(arm: str | None) -> str | None:
    """The policy variant the resident runs for a recorded arm.

    An adapter arm's decisions came from an external command, not from
    `decide`; the resident is given the scripted variant there, and the
    control says which differences are the command's.
    """
    if arm in record.VARIANTS:
        return arm
    return "scripted" if arm == "adapter" else None


def python_now(projection: dict[str, Any], variant: str) -> Any:
    try:
        return e0_worker.decide(projection, variant)
    except Exception:  # noqa: BLE001 - then there is no control for this case
        return resident.MISSING


def _answer(link: resident.Link, data: bytes) -> dict[str, Any]:
    got = resident.ask(link, data)
    out = {"outcome": got["outcome"], "decision_us": got.get("decision_us"),
           "host_ms": round((got["read_ns"] - got["started_ns"]) / 1e6, 2),
           "reads": got["reads"], "raw": got["raw"]}
    if got["outcome"] == resident.ANSWERED:
        if not got["echo_ok"]:
            out.update(outcome=resident.SILENT,
                       detail="the answer echoes another record's checksum")
            return out
        try:
            out["decision"] = record.render(got["raw"])
        except record.BadRecord as exc:
            out.update(outcome=resident.SILENT, detail=f"undecodable decision: {exc}")
    elif got["outcome"] == resident.REFUSED:
        out["detail"] = record.refusal(got["raw"])
    else:
        out["detail"] = got.get("detail")
    return out


def boot(workdir: Path) -> tuple[Any, Any, Any]:
    """A machine with the gate and nothing else, and a transcript of the port."""
    from bench.operator_e0 import _short_alias
    from harness.rig.gateport import GatePortConfig, GatePortRig
    from harness.transcript.writer import Transcript
    from harness.verbs.transcribe import TranscribingRig

    if not GATE.is_file() or not resident.IMAGE.is_file():
        raise FileNotFoundError("run ./positron build first")
    workdir.mkdir(parents=True)
    live, alias = _short_alias(workdir)
    raw = GatePortRig(GatePortConfig(kernel=str(GATE), workdir=str(live)))
    transcript = Transcript(str(workdir / "transcript.jsonl"),
                            meta={"backend": raw.name,
                                  "capabilities": sorted(raw.capabilities)})
    rig = TranscribingRig(raw, transcript)
    inner_close = rig.close

    def close() -> None:
        try:
            inner_close()
        finally:
            transcript.close()
    rig.close = close  # type: ignore[method-assign]
    return raw, rig, alias


def replay(out: Path, root: Path = ARCHIVE, limit: int | None = None) -> dict[str, Any]:
    """Give every recorded projection to the resident on one fresh machine."""
    from harness.transcript.replay import validate

    raw, rig, alias = boot(out)
    rows: list[dict[str, Any]] = []
    extra: dict[str, Any] = {}
    try:
        hello = rig.hello()
        installed = resident.install(rig, REPLAY_HART)
        places = {"port (UART)": (0x1000_0000, 8),
                  "CLINT msip and mtimecmp": (0x0200_0000, 8),
                  "CLINT mtime": (0x0200_BFF8, 8),
                  "gate image": (hello.gate_start, 8)}
        extra["install"] = installed
        extra["pmp_view"] = resident.pmp_view(installed["pmp"], places)
        link = resident.Link(rig, REPLAY_HART)
        started = time.monotonic()
        first_raw = last_raw = None
        first_at = last_at = 0.0
        records: list[bytes] = []
        with open(out / "replay.jsonl", "w", encoding="utf-8") as log:
            for case in archived_cases(root):
                if limit is not None and len(rows) >= limit:
                    break
                row = {k: case[k] for k in ("run", "generation", "cycle", "arm")}
                variant = variant_of(case["arm"])
                row["variant"] = variant
                recorded = case["recorded"]
                row["recorded_op"] = (None if recorded is resident.MISSING
                                      else (recorded or {}).get("op"))
                row["recorded_present"] = recorded is not resident.MISSING
                if variant is None:
                    answer: dict[str, Any] = {"outcome": resident.UNKNOWN,
                                              "detail": f"no policy variant for arm {case['arm']!r}"}
                    control = resident.MISSING
                else:
                    control = python_now(case["projection"], variant)
                    link.seq += 1
                    try:
                        data = record.encode(case["projection"], variant, link.seq)
                    except record.Unencodable as exc:
                        answer = {"outcome": resident.UNENCODABLE, "detail": str(exc)}
                    else:
                        records.append(data)
                        row["record_bytes"] = len(data)
                        answer = _answer(link, data)
                raw_answer = answer.pop("raw", None)
                if raw_answer is not None:
                    row["wakes"] = raw_answer["wakes"]
                    if first_raw is None:
                        first_raw, first_at = raw_answer, time.monotonic()
                    last_raw, last_at = raw_answer, time.monotonic()
                judged = resident.judge_replay(recorded, control, answer)
                row.update({k: answer.get(k) for k in ("outcome", "decision_us", "host_ms",
                                                       "reads", "detail")})
                row.update(judged)
                row["resident_op"] = (answer.get("decision") or {}).get("op")
                if "disagree" in (judged["against_recorded"], judged["against_python"]):
                    row["resident_decision"] = answer.get("decision")
                    row["recorded_decision"] = (None if recorded is resident.MISSING
                                                else recorded)
                    row["python_decision"] = None if control is resident.MISSING else control
                rows.append(row)
                log.write(json.dumps(row, sort_keys=True) + "\n")
        extra["replay_seconds"] = round(time.monotonic() - started, 1)
        extra["sleep_during_replay"] = resident.sleeping(
            first_raw, last_raw, last_at - first_at, 1e6 / hello.tick_us)

        # Does the comparison notice a wrong policy? Give the resident the
        # scripted variant on projections recorded from the curious arm.
        wrong = {"cases": 0, "differ_from_recorded": 0}
        for case in archived_cases(root):
            if case["arm"] != "curious" or case["recorded"] is resident.MISSING:
                continue
            if limit is not None and wrong["cases"] >= limit:
                break
            link.seq += 1
            answer = _answer(link, record.encode(case["projection"], "scripted", link.seq))
            wrong["cases"] += 1
            if record.differences(answer.get("decision"), case["recorded"]):
                wrong["differ_from_recorded"] += 1
        extra["wrong_variant_control"] = wrong

        # One flipped bit in a record must give a refusal, never a decision.
        outcomes: dict[str, int] = {}
        examples = []
        for index, data in enumerate(records[:CORRUPTED]):
            link.seq += 1
            fresh = bytearray(record_with_seq(data, link.seq))
            bit = (index * 37 + 5) % (len(fresh) * 8)
            fresh[bit // 8] ^= 1 << bit % 8
            sent = resident.ask(link, bytes(fresh), deadline_s=0.5)
            name = sent["outcome"]
            if sent["raw"] is not None and sent["outcome"] == resident.REFUSED:
                name = "refused: " + record.refusal(sent["raw"])
            outcomes[name] = outcomes.get(name, 0) + 1
            if len(examples) < 5:
                examples.append({"bit": bit, "record_bytes": len(fresh), "outcome": name})
        extra["corrupted_records"] = {"delivered": min(CORRUPTED, len(records)),
                                      "outcomes": dict(sorted(outcomes.items())),
                                      "examples": examples}

        # With nobody to nudge it, when does it notice a record? This is what
        # a supervisor on another hart would get, since cargo cannot wake cargo.
        noticed: list[float] = []
        unanswered = 0
        for index, data in enumerate(records[:WITHOUT_NUDGE]):
            time.sleep(0.013 * (index % 7))  # vary the phase against the tick
            link.seq += 1
            sent = link.deliver(record_with_seq(data, link.seq), nudge=False)
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline and link.answered() != link.seq:
                pass
            if link.answered() == link.seq:
                noticed.append(round((link.clock() - sent["published_ns"]) / 1e6, 2))
            else:
                unanswered += 1
        extra["without_nudge"] = {
            "delivered": min(WITHOUT_NUDGE, len(records)), "unanswered_within_1s": unanswered,
            "answer_ms": _spread(noticed), "tick_ms": hello.tick_us / 1e3,
            "note": "host time from publishing the sequence word to reading the answer's; "
                    "each read of the word is itself a port exchange"}

        # Left alone, does it sleep? Its own wake counter and the host's
        # account of each vCPU thread over an idle stretch.
        if records:
            threads = vcpu_threads(raw.machine)
            link.seq += 1
            before = resident.ask(link, record_with_seq(records[-1], link.seq))
            cpu_before, at = thread_cpu(threads), time.monotonic()
            deadline = at + IDLE_S
            while time.monotonic() < deadline:
                rig.poll_events(0.05)  # keep reading the port; send nothing to the hart
            cpu_after, seconds = thread_cpu(threads), time.monotonic() - at
            link.seq += 1
            after = resident.ask(link, record_with_seq(records[-1], link.seq))
            extra["idle"] = {
                "seconds": round(seconds, 2),
                "sleeping": resident.sleeping(before["raw"], after["raw"], seconds,
                                              1e6 / hello.tick_us),
                "host_cpu_seconds_by_vcpu_thread": cpu_spent(cpu_before, cpu_after),
                "resident_hart": f"hart {REPLAY_HART}",
            }
        extra["tick_us"] = hello.tick_us
        extra["final_pmp"] = resident.read_pmp(rig, REPLAY_HART)
    finally:
        rig.close()
        if alias is not None:
            shutil.rmtree(alias, ignore_errors=True)
    _write_json(out / "transcript-check.json", {
        "problems": validate(str(out / "transcript.jsonl")),
        "note": "validated with the blob store present, before it was removed"})
    shutil.rmtree(out / "transcript.jsonl.blobs", ignore_errors=True)
    (out / "port.bin").unlink(missing_ok=True)
    summary = {"schema": 1, **replay_summary(rows), **extra,
               "source": _rel(root), "fields_not_carried": list(record.FIELDS_NOT_CARRIED)}
    _write_json(out / "summary.json", summary)
    return summary


def record_with_seq(data: bytes, seq: int) -> bytes:
    """The same record under another sequence number, with its checksum redone."""
    import struct
    import zlib

    body = bytearray(data)
    struct.pack_into("<Q", body, 16, seq)
    struct.pack_into("<I", body, 4, zlib.crc32(bytes(body[8:])))
    return bytes(body)


def replay_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts over replayed cases. Pure: takes the rows `replay` wrote."""
    def table(selected: list[dict[str, Any]]) -> dict[str, Any]:
        timed = sorted(r["decision_us"] for r in selected if r.get("decision_us") is not None)
        host = sorted(r["host_ms"] for r in selected if r.get("host_ms") is not None)
        return {
            "cases": len(selected),
            "outcomes": resident.summarise(selected, "outcome"),
            "against_recorded": resident.summarise(selected, "against_recorded"),
            "against_python": resident.summarise(selected, "against_python"),
            "decision_us": _spread(timed), "host_round_trip_ms": _spread(host),
        }
    arms = sorted({str(r["arm"]) for r in rows})
    disagreements = [r for r in rows
                     if "disagree" in (r["against_recorded"], r["against_python"])]
    by_attribution: dict[str, int] = {}
    for row in disagreements:
        by_attribution[row["attribution"]] = by_attribution.get(row["attribution"], 0) + 1
    return {
        "all": table(rows),
        "by_arm": {arm: table([r for r in rows if str(r["arm"]) == arm]) for arm in arms},
        "by_recorded_op": {
            str(op): resident.summarise([r for r in rows if r["recorded_op"] == op],
                                        "against_recorded")
            for op in sorted({r["recorded_op"] for r in rows}, key=str)},
        "disagreements": len(disagreements),
        "disagreements_by_attribution": by_attribution,
        "record_bytes": _spread(sorted(r["record_bytes"] for r in rows
                                       if r.get("record_bytes") is not None)),
    }


def _spread(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)

    def at(fraction: float) -> float:
        return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))]
    return {"n": len(ordered), "min": ordered[0], "median": statistics.median(ordered),
            "p95": at(0.95), "max": ordered[-1]}


# -- shadow ------------------------------------------------------------------------------------


def receipt_slots(run: Path) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """The client's private receipt log: its header and one entry per slot."""
    path = run / "private" / "receipts.jsonl"
    if path.is_file():
        lines = path.read_text(encoding="utf-8").splitlines()
    elif path.with_name(path.name + ".xz").is_file():
        lines = lzma.open(path.with_name(path.name + ".xz"), "rt",
                          encoding="utf-8").read().splitlines()
    else:
        return None
    header: dict[str, Any] = {}
    slots = []
    for line in lines:
        item = json.loads(line)
        if item.get("kind") == "header":
            header = item
        elif item.get("kind") == "slot":
            slots.append(item)
    return (header, slots) if header else None


def _latency_ms(slot: dict[str, Any]) -> float | None:
    """Latency from the scheduled release, for a correct reply; else None."""
    if slot.get("outcome") == "correct" and slot.get("reply_ns") is not None:
        return (slot["reply_ns"] - slot["scheduled_ns"]) / 1e6
    return None


def latency_values(run: Path) -> tuple[dict[int, list[float]], int] | None:
    """Per-window latencies of correct replies, and the count of other slots.

    Read from the client's private receipt log, which neither worker sees.
    None when the log is missing.
    """
    found = receipt_slots(run)
    if found is None:
        return None
    header, slots = found
    per_window: dict[int, list[float]] = {}
    other = 0
    for slot in slots:
        value = _latency_ms(slot)
        if value is None:
            other += 1
        else:
            window = slot["slot"] // (header["rate_hz"] * header["window_s"])
            per_window.setdefault(window, []).append(value)
    return per_window, other


#: This run's choice: requests released within this long after a projection
#: was shown are "near" it, and those within the guard on either side of any
#: projection are in neither group.
NEAR_MS = 100.0
GUARD_MS = 500.0


def near_and_far(slots: list[tuple[int, float | None]], shown_ns: list[int],
                 near_ms: float = NEAR_MS, guard_ms: float = GUARD_MS
                 ) -> dict[str, Any] | None:
    """Client latency just after each projection, against the rest of the run.

    A projection is shown, the external worker decides, and then (in the
    resident arm) the port and the supervisor's thread are busy with the
    resident for some tens of milliseconds. Requests released in that
    stretch are compared with requests of the same run released well away
    from any projection. The contrast is within one run, so a host that is
    slow throughout moves both groups. None when either input is empty.
    """
    if not slots or not shown_ns:
        return None
    near: list[float] = []
    far: list[float] = []
    lost = {"near": 0, "far": 0}
    for scheduled, value in slots:
        offsets = [(scheduled - at) / 1e6 for at in shown_ns]
        if any(0 <= offset < near_ms for offset in offsets):
            group, name = near, "near"
        elif any(-guard_ms <= offset < guard_ms for offset in offsets):
            continue
        else:
            group, name = far, "far"
        if value is None:
            lost[name] += 1
        else:
            group.append(value)

    def stats(values: list[float], missing: int) -> dict[str, Any]:
        if not values:
            return {"correct": 0, "not_correct": missing}
        out = _percentiles(values, missing)
        out["mean_ms"] = round(statistics.fmean(values), 3)
        return out
    return {"projections": len(shown_ns), "near_ms": near_ms, "guard_ms": guard_ms,
            "near": stats(near, lost["near"]), "far": stats(far, lost["far"])}


def _shown_and_slots(run: Path) -> tuple[list[tuple[int, float | None]], list[int]] | None:
    found = receipt_slots(run)
    journal = run / "journal.jsonl"
    if found is None or not journal.is_file():
        return None
    shown = [entry["mono_ns"] for entry in
             (json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines())
             if entry.get("kind") == "observation"]
    return [(slot["scheduled_ns"], _latency_ms(slot)) for slot in found[1]], shown


def after_projection(run: Path) -> dict[str, Any] | None:
    """`near_and_far` for one run, from its journal and the client's receipts."""
    found = _shown_and_slots(run)
    return None if found is None else near_and_far(*found)


def _percentiles(values: list[float], other: int = 0) -> dict[str, Any]:
    ordered = sorted(values)
    if not ordered:
        return {"correct": 0, "not_correct": other}

    def at(fraction: float) -> float:
        return round(ordered[min(len(ordered) - 1, int(fraction * len(ordered)))], 3)
    return {"correct": len(ordered), "not_correct": other, "p50_ms": at(0.50),
            "p95_ms": at(0.95), "p99_ms": at(0.99), "max_ms": round(ordered[-1], 3)}


def latency(run: Path) -> dict[str, Any] | None:
    """One run's client latency: overall and the p95 of each 5 s window."""
    found = latency_values(run)
    if found is None:
        return None
    per_window, other = found
    out = _percentiles([v for values in per_window.values() for v in values], other)
    out["window_p95_ms"] = [_percentiles(per_window[w])["p95_ms"] for w in sorted(per_window)]
    return out


def pooled_after_projection(out: Path, results: dict[str, Any],
                            only_valid: bool = False) -> dict[str, Any]:
    """`near_and_far` over every run of an arm at once.

    Slot times of different runs never coincide (one monotonic clock, runs
    in sequence), so the runs' slots and projection times can be pooled.
    """
    table: dict[str, Any] = {}
    for arm in ("resident", "absent"):
        slots: list[tuple[int, float | None]] = []
        shown: list[int] = []
        runs = 0
        for label, entry in results.items():
            if entry["arm"] != arm or (only_valid and entry.get("invalid_fixture") is not False):
                continue
            found = _shown_and_slots(out / label)
            if found is not None:
                slots.extend(found[0])
                shown.extend(found[1])
                runs += 1
        table[arm] = {"runs": runs, **(near_and_far(slots, shown) or {})}
    return table


def pooled_latency(out: Path, results: dict[str, Any]) -> dict[str, Any]:
    """Every correct reply of every run of an arm, pooled, by case and overall."""
    pools: dict[tuple[str, str], list[float]] = {}
    others: dict[tuple[str, str], int] = {}
    for label, entry in results.items():
        found = latency_values(out / label)
        if found is None:
            continue
        per_window, other = found
        for key in ((entry["case"], entry["arm"]), ("all cases", entry["arm"])):
            pools.setdefault(key, []).extend(
                v for values in per_window.values() for v in values)
            others[key] = others.get(key, 0) + other
    table: dict[str, Any] = {}
    for (case, arm), values in sorted(pools.items()):
        table.setdefault(case, {})[arm] = _percentiles(values, others[(case, arm)])
    return table


def shadow_summary(run: Path) -> dict[str, Any] | None:
    """Judge every delivery recorded in a run's `resident.jsonl`."""
    path = run / "resident.jsonl"
    if not path.is_file():
        return None
    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    install = next((e for e in entries if e["kind"] == "install"), None)
    final = next((e for e in entries if e["kind"] == "final"), None)
    deliveries = [e for e in entries if e["kind"] == "delivery"]
    externals = {e["seq"]: e for e in entries if e["kind"] == "external"}
    for entry in deliveries:
        # The external decision can arrive after the delivery was written.
        late = externals.get(entry["seq"])
        if entry.get("external") is None and late is not None:
            entry["external"] = late["decision"]
            entry["external_ns"] = late["at_ns"]
    judged = [{**resident.judge_shadow(entry), "seq": entry["seq"],
               "generation": entry["generation"],
               "resident_op": (entry.get("resident") or {}).get("op"),
               # What an ignored answer said, for the record only.
               "raw_op": (entry.get("raw") or {}).get("op"),
               "external_op": (entry.get("external") or {}).get("op"),
               "decision_us": entry.get("decision_us"), "answer_ms": entry.get("answer_ms"),
               "held_ms": entry.get("held_ms"), "delivery_ms": entry.get("delivery_ms"),
               "record_bytes": entry.get("record_bytes"),
               "external_ms": (None if entry.get("external_ns") is None else
                               round((entry["external_ns"] - entry["shown_ns"]) / 1e6, 2))}
              for entry in deliveries]
    answered = [e for e in deliveries if e.get("raw")]
    sleep = {"verdict": resident.UNKNOWN, "why": "fewer than two answers"}
    if len(answered) >= 2:
        first, last = answered[0], answered[-1]
        tick_hz = 1e6 / (install or {}).get("tick_us", 100_000)
        sleep = resident.sleeping(first["raw"], last["raw"],
                                  (last["finished_ns"] - first["finished_ns"]) / 1e9, tick_hz)
    stopped = [e for e in entries if e["kind"] == "stopped"]
    threads = next((e["threads"] for e in entries if e["kind"] == "threads"), None)
    return {
        "deliveries": len(deliveries),
        "outcomes": resident.summarise(judged, "outcome"),
        "comparison": resident.summarise(judged, "comparison"),
        "decision_us": _spread([j["decision_us"] for j in judged
                                if j["decision_us"] is not None]),
        "answer_ms": _spread([j["answer_ms"] for j in judged if j["answer_ms"] is not None]),
        "delivery_ms": _spread([j["delivery_ms"] for j in judged
                                if j["delivery_ms"] is not None]),
        "external_ms": _spread([j["external_ms"] for j in judged
                                if j["external_ms"] is not None]),
        "record_bytes": _spread([j["record_bytes"] for j in judged
                                 if j["record_bytes"] is not None]),
        "decision_us_values": [j["decision_us"] for j in judged
                               if j["decision_us"] is not None],
        "port_ms": (final or {}).get("port_ms"), "sleeping": sleep,
        "host_cpu_seconds_by_vcpu_thread": cpu_spent(
            (install or {}).get("threads"), threads),
        "resident_hart": f"hart {RESIDENT_HART}",
        "pmp_places_denied": {
            name: place["denied"] for name, place in
            ((install or {}).get("pmp_view") or {}).get("places", {}).items()},
        "stopped": stopped, "deadline_s": (install or {}).get("deadline_s"),
        "variant": (install or {}).get("variant"), "judged": judged,
        "disagreements": [
            {"seq": e["seq"], "resident": e.get("resident"), "external": e.get("external")}
            for e, j in zip(deliveries, judged) if j["comparison"] == "disagree"],
    }


def attach(variant: str | None = None, keep: list[Any] | None = None):
    """A factory `run_case` calls to put the resident beside the supervisor."""
    def factory(world: Any, supervisor: Any, workdir: Path) -> Any:
        policy = variant or supervisor.runtime_profile.get("policy")
        if policy not in record.VARIANTS:
            policy = "scripted"
        threads = vcpu_threads(world.raw.machine)
        installed = resident.install(world.rig, RESIDENT_HART)
        installed["tick_us"] = world.rig.hello().tick_us
        installed["threads"] = thread_cpu(threads)
        installed["pmp_view"] = resident.pmp_view(installed["pmp"], places_of(world))
        link = resident.Link(world.rig, RESIDENT_HART)
        shadow = Shadow(link, installed, workdir / "resident.jsonl", variant=policy,
                        generation=lambda: supervisor.generation, threads=threads)
        if keep is not None:
            keep.append(shadow)
        return shadow
    return factory


class Shadow(resident.Shadow):
    """The shadow, plus the host's account of the vCPU threads at the end."""

    def __init__(self, *args: Any, threads: dict[str, int] | None = None,
                 **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.threads = threads

    def close(self) -> dict[str, Any]:
        threads = thread_cpu(self.threads)
        final = super().close()
        with open(self._log.name, "a", encoding="utf-8") as log:
            log.write(json.dumps({"kind": "threads", "threads": threads}) + "\n")
        return final


def places_of(world: Any) -> dict[str, tuple[int, int]]:
    """What the resident must not be able to reach in the interactive world."""
    from bench.operator.e0_records import PROFILE_BYTES
    from bench.operator_e0 import profile_address
    from harness.worlds import interactive

    resolved = json.loads((world.workdir / "world.json").read_text(encoding="utf-8"))
    hello = world.rig.hello()
    memory = interactive.MANIFEST["memory"]
    return {
        "port (UART)": (0x1000_0000, 8),
        "profile record": (profile_address(), PROFILE_BYTES),
        "virtio-net device": (int(resolved["resolved"]["virtio_net_base"], 0), 8),
        "CLINT msip and mtimecmp": (0x0200_0000, 8),
        "CLINT mtime": (int(resolved["resolved"]["mtime"], 0), 8),
        "PLIC": (0x0C00_0000, 8),
        "gate image": (hello.gate_start, 8),
        "application stack": (interactive.APPLICATION_STACK - 8, 8),
        "application input ring": (int(memory["application_input_ring"], 0), 8),
    }


def shadow(out: Path, cases: tuple[str, ...] = SHADOW_CASES, repeat: int = 1
           ) -> dict[str, Any]:
    """Each case with the resident beside the worker, and with it absent."""
    from bench import operator_e0

    out.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    for turn in range(1, repeat + 1):
        for case in cases:
            # Alternate which arm goes first, so that neither always runs on
            # the warmer host.
            arms = ("resident", "absent") if turn % 2 else ("absent", "resident")
            for arm in arms:
                label = f"{case}-{arm}-r{turn}"
                run = out / label
                entry: dict[str, Any] = {"case": case, "arm": arm, "repeat": turn}
                try:
                    score = operator_e0.run_case(
                        case, run, harts=SHADOW_HARTS,
                        resident=attach() if arm == "resident" else None)
                    entry.update(verdicts=score["verdicts"], ok=score["ok"],
                                 failed=score["failed"], unknown=score["unknown"],
                                 invalid_fixture=score["invalid_fixture"],
                                 machine=score.get("machine"))
                except Exception as exc:  # noqa: BLE001 - a failed trial is still a trial
                    entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["latency"] = latency(run)
                entry["loadavg"] = _loadavg(run)
                entry["after_projection"] = after_projection(run)
                summary = shadow_summary(run)
                if summary is not None:
                    _write_json(run / "shadow.json", summary)
                    entry["shadow"] = {k: v for k, v in summary.items() if k != "judged"}
                results[label] = entry
                print(describe(label, entry), flush=True)
                _write_json(out / "summary.json", shadow_totals(results))
    totals = shadow_totals(results)
    totals["pooled_latency"] = pooled_latency(out, results)
    totals["after_projection"] = {
        "all runs": pooled_after_projection(out, results),
        "valid fixtures only": pooled_after_projection(out, results, only_valid=True)}
    _write_json(out / "summary.json", totals)
    return totals


def _loadavg(run: Path) -> dict[str, Any] | None:
    try:
        manifest = json.loads((run / "private" / "manifest.json").read_text())
        injection = json.loads((run / "private" / "injection.json").read_text())
    except (OSError, ValueError):
        return None
    return {"start": manifest.get("loadavg_start"), "end": injection.get("loadavg_end")}


def shadow_totals(results: dict[str, Any]) -> dict[str, Any]:
    """Counts over every delivery of every run, and the paired latency figures."""
    outcomes: dict[str, int] = {}
    comparison: dict[str, int] = {}
    micros: list[float] = []
    for entry in results.values():
        summary = entry.get("shadow")
        if not summary:
            continue
        for name, count in summary["outcomes"].items():
            outcomes[name] = outcomes.get(name, 0) + count
        for name, count in summary["comparison"].items():
            comparison[name] = comparison.get(name, 0) + count
    pairs = []
    for label, entry in results.items():
        if entry["arm"] != "resident":
            continue
        other = results.get(label.replace("-resident-", "-absent-"))
        pairs.append({
            "case": entry["case"], "repeat": entry["repeat"],
            "resident": entry.get("latency"),
            "absent": None if other is None else other.get("latency"),
            "verdicts_resident": entry.get("verdicts"),
            "verdicts_absent": None if other is None else other.get("verdicts"),
        })
    port_ms = 0.0
    for entry in results.values():
        micros.extend((entry.get("shadow") or {}).get("decision_us_values") or [])
        port_ms += (entry.get("shadow") or {}).get("port_ms") or 0.0
    return {"schema": 1, "runs": results, "deliveries": sum(outcomes.values()),
            "outcomes": dict(sorted(outcomes.items())),
            "comparison": dict(sorted(comparison.items())), "pairs": pairs,
            "decision_us": _spread(micros), "resident_port_ms_total": round(port_ms, 1)}


def describe(label: str, entry: dict[str, Any]) -> str:
    if "error" in entry:
        return f"{label}: the run failed: {entry['error']}"
    line = f"{label}: verdicts {entry['verdicts']}"
    timing = entry.get("latency")
    if timing and timing.get("correct"):
        line += (f"; client p50 {timing['p50_ms']} ms, p95 {timing['p95_ms']} ms, "
                 f"max {timing['max_ms']} ms over {timing['correct']} replies")
    summary = entry.get("shadow")
    if summary:
        line += (f"; resident: {summary['outcomes']}, comparison {summary['comparison']}, "
                 f"sleeping {summary['sleeping'].get('verdict')}")
    return line


# -- publishing ------------------------------------------------------------------------------


#: What a reduced copy of a shadow run keeps: enough to recompute the
#: comparison with the external worker and the client's latency, without the
#: port transcript and the sampler log.
REDUCED_PLAIN = ("journal.jsonl", "journal.jsonl.head", "score.json", "final-state.json",
                 "resident.jsonl", "shadow.json", "world.json", "transcript-check.json")


def publish(run: Path, to: Path, reduced: bool = False) -> None:
    """Copy a finished run's evidence for publication, compressed.

    `reduced` leaves out each shadow run's port transcript, sampler log and
    worker files. The archived `score.json` is then the one computed when
    the run was made and cannot be recomputed from the copy.
    """
    from bench import operator_e0

    to.mkdir(parents=True, exist_ok=True)
    if (run / "replay").is_dir():
        target = to / "replay"
        target.mkdir(exist_ok=True)
        for name in ("summary.json", "transcript-check.json"):
            if (run / "replay" / name).is_file():
                shutil.copyfile(run / "replay" / name, target / name)
        for name in ("replay.jsonl", "transcript.jsonl"):
            if (run / "replay" / name).is_file():
                (target / (name + ".xz")).write_bytes(
                    lzma.compress((run / "replay" / name).read_bytes(), preset=9))
    source = run / "shadow" if (run / "shadow").is_dir() else run
    if (source / "summary.json").is_file() and source != run:
        (to / "shadow").mkdir(exist_ok=True)
    target = to / "shadow" if source != run else to
    for item in sorted(source.iterdir()):
        if not (item / "private" / "manifest.json").is_file():
            continue
        copy = target / item.name
        if reduced:
            (copy / "private").mkdir(parents=True, exist_ok=True)
            for name in REDUCED_PLAIN:
                if (item / name).is_file():
                    shutil.copyfile(item / name, copy / name)
            for name in ("manifest.json", "injection.json"):
                if (item / "private" / name).is_file():
                    shutil.copyfile(item / "private" / name, copy / "private" / name)
            receipts = item / "private" / "receipts.jsonl"
            if receipts.is_file():
                (copy / "private" / "receipts.jsonl.xz").write_bytes(
                    lzma.compress(receipts.read_bytes(), preset=9))
            continue
        operator_e0.archive(item, copy)
        for name in ("resident.jsonl", "shadow.json"):
            if (item / name).is_file():
                shutil.copyfile(item / name, copy / name)
    if (source / "summary.json").is_file():
        shutil.copyfile(source / "summary.json", target / "summary.json")
    if source != run and (run / "summary.json").is_file():
        shutil.copyfile(run / "summary.json", to / "summary.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("replay", help="replay the archived decisions on a fresh machine")
    one.add_argument("--out", type=Path, required=True)
    one.add_argument("--archive", type=Path, default=ARCHIVE)
    one.add_argument("--limit", type=int, default=None)
    two = sub.add_parser("shadow", help="run cases with the resident beside the worker")
    two.add_argument("--out", type=Path, required=True)
    two.add_argument("--repeat", type=int, default=1)
    two.add_argument("--case", action="append", default=None)
    both = sub.add_parser("all", help="replay, then shadow, into one directory")
    both.add_argument("--out", type=Path, required=True)
    both.add_argument("--repeat", type=int, default=1)
    keep = sub.add_parser("publish", help="copy a run's evidence for publication")
    keep.add_argument("--run", type=Path, required=True)
    keep.add_argument("--to", type=Path, required=True)
    keep.add_argument("--reduced", action="store_true",
                      help="leave out each shadow run's transcript and sampler log")
    args = parser.parse_args(argv)

    if args.command == "replay":
        summary = replay(args.out, args.archive, args.limit)
        print(json.dumps({k: summary[k] for k in ("all", "disagreements_by_attribution",
                                                  "wrong_variant_control",
                                                  "corrupted_records", "idle")}, indent=1))
        return 0
    if args.command == "shadow":
        totals = shadow(args.out, tuple(args.case) if args.case else SHADOW_CASES,
                        args.repeat)
        print(json.dumps({k: totals[k] for k in ("deliveries", "outcomes", "comparison")}))
        return 0
    if args.command == "all":
        args.out.mkdir(parents=True)
        summary = {"schema": 1, "replay": replay(args.out / "replay"),
                   "shadow": shadow(args.out / "shadow", repeat=args.repeat)}
        _write_json(args.out / "summary.json", summary)
        print(json.dumps({"replay": summary["replay"]["all"],
                          "shadow": {k: summary["shadow"][k]
                                     for k in ("deliveries", "outcomes", "comparison")}},
                         indent=1))
        return 0
    publish(args.run, args.to, args.reduced)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
