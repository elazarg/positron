"""Host side of the resident decision worker: install, deliver, read, compare.

The resident (`workloads/resident-policy`) is cargo on one hart, confined
to one PMP cell. Everything here goes through the port the caller already
owns; nothing here gives the resident a way to act. Its decisions are read,
recorded and compared, never executed.

* `install` loads the image into the cell, installs the cell as the hart's
  whole world, permits the `time` CSR and starts the hart. It reads the PMP
  registers back, and `pmp_view` says what that layout lets the hart touch.
* `Link` is the mailbox: `deliver` writes one projection record and nudges
  the hart, `poll` reads the decision cell.
* `Shadow` attaches a link to the E0 supervisor. The supervisor hands it the
  projection it has just shown the external worker and, later, the external
  worker's decision; the shadow records what the resident said about the
  same projection.
* `judge_replay`, `judge_shadow` and `summarise` are the scorer: pure
  functions over what was recorded.
"""

from __future__ import annotations

import json
import struct
import time
from pathlib import Path
from typing import Any, Callable

from bench.operator import e4_record as record
from harness.protocol.schema import Priv
from harness.verbs.api import RigClosed, VerbError

REPO = Path(__file__).resolve().parents[2]
IMAGE = REPO / "build" / "workloads" / "resident-policy.elf"

CELL_BASE = 0x8190_0000
CELL_SHIFT = 16
CELL_SETTING = CELL_BASE | CELL_SHIFT
STACK_TOP = CELL_BASE + 0xC000
PROJECTION_CELL = CELL_BASE + 0xD000
DECISION_CELL = CELL_BASE + 0xE000
PROBE_MARK = CELL_BASE + 0xF000
PROBE_DONE = 0x4534_5052
#: `mcounteren.TM`: lets S-mode read the `time` CSR on that hart.
COUNTEREN_TM = 1 << 1
FLAG_TIMED = 1

#: This run's choice, not a project requirement: how long the resident has
#: to answer before the delivery is recorded as silent.
DEADLINE_S = 1.0

# Outcomes of one delivery to the resident.
ANSWERED = "answered"
REFUSED = "refused"
SILENT = "silent"
STALE = "stale"
PARKED = "parked"
UNENCODABLE = "unencodable"
NOT_DELIVERED = "not_delivered"
UNKNOWN = "unknown"


# -- what the PMP layout permits ------------------------------------------------------


def pmp_entries(config_words: list[int], addresses: list[int]) -> list[dict[str, Any]]:
    """The hart's PMP entries as ranges, from `pmpcfg*` and `pmpaddr*` read-backs.

    Only off and top-of-range entries are understood, because the gate
    writes no other kind. Any other mode makes the whole view unknown.
    """
    entries = []
    previous = 0
    for index, address in enumerate(addresses):
        config = config_words[index // 8] >> (8 * (index % 8)) & 0xFF
        mode = config >> 3 & 3
        end = address << 2
        entries.append({"index": index, "mode": ("off", "tor", "na4", "napot")[mode],
                        "start": previous, "end": end,
                        "r": bool(config & 1), "w": bool(config & 2), "x": bool(config & 4)})
        previous = end
    return entries


def pmp_permits(entries: list[dict[str, Any]], address: int, length: int = 1) -> str | None:
    """What S-mode may do at `[address, address + length)`: a string of r, w, x.

    The lowest-numbered matching entry decides; no match denies. None when
    the layout holds an entry this function cannot interpret, or the range
    straddles an entry boundary.
    """
    if any(entry["mode"] not in ("off", "tor") for entry in entries):
        return None
    for entry in entries:
        if entry["mode"] != "tor":
            continue
        inside = entry["start"] <= address and address + length <= entry["end"]
        overlaps = address < entry["end"] and address + length > entry["start"]
        if inside:
            return "".join(flag for flag in "rwx" if entry[flag])
        if overlaps:
            return None
    return ""


def _pmp_address_count(cfg2: int) -> int:
    """Keep the original nine reads for old traces and include every active TOR limit."""
    if type(cfg2) is not int or not 0 <= cfg2 < 1 << 64:
        raise TypeError("expected a 64-bit PMP configuration word")
    return max(9, 8 + (cfg2.bit_length() + 7) // 8)


def pmp_view(readback: dict[str, Any], places: dict[str, tuple[int, int]]) -> dict[str, Any]:
    """Whether each named place is denied to the hart, from the read-back.

    `denied` is True, False, or None when the read-back is missing or
    cannot be interpreted. The cell itself must be reachable, or the view
    is of some other layout.
    """
    try:
        count = _pmp_address_count(readback["pmpcfg2"])
        entries = pmp_entries([readback["pmpcfg0"], readback["pmpcfg2"]],
                              [readback[f"pmpaddr{i}"] for i in range(count)])
    except (KeyError, TypeError):
        return {"interpreted": False, "cell_reachable": None,
                "places": {name: {"denied": None} for name in places}}
    cell = pmp_permits(entries, CELL_BASE, 1 << CELL_SHIFT)
    out = {}
    for name, (address, length) in places.items():
        permitted = pmp_permits(entries, address, length)
        out[name] = {"address": address, "length": length, "permitted": permitted,
                     "denied": None if permitted is None else permitted == ""}
    return {"interpreted": cell is not None, "cell_reachable": cell,
            "entries": entries, "places": out}


def read_pmp(port: Any, hart: int) -> dict[str, Any]:
    result = {name: port.sysreg(name, hart=hart) for name in ("pmpcell", "pmpcfg0", "pmpcfg2")}
    for i in range(_pmp_address_count(result["pmpcfg2"])):
        result[f"pmpaddr{i}"] = port.sysreg(f"pmpaddr{i}", hart=hart)
    return result


# -- installing the resident ----------------------------------------------------------------


def install(port: Any, hart: int, *, image: Path = IMAGE, start: bool = True
            ) -> dict[str, Any]:
    """Put the resident in its cell on a parked hart and start it."""
    from harness.elf import ElfImage

    elf = ElfImage.from_file(str(image))
    low, high = CELL_BASE, CELL_BASE + (1 << CELL_SHIFT)
    for segment in elf.segments:
        if segment.paddr < low or segment.end > STACK_TOP - 0x1000:
            raise RuntimeError("the resident image does not fit below its stack")
    for address, data in elf.load_plan():
        port.poke_chunked(address, data)
    port.poke(PROJECTION_CELL, bytes(8))
    port.poke(DECISION_CELL, bytes(8))
    port.poke(PROBE_MARK, bytes(8))
    port.sysreg("pmpcell", "w", CELL_SETTING, hart=hart)
    timed = False
    counteren: Any
    try:
        before = port.sysreg("mcounteren", hart=hart)
        port.sysreg("mcounteren", "w", before | COUNTEREN_TM, hart=hart)
        counteren = port.sysreg("mcounteren", hart=hart)
        timed = bool(counteren & COUNTEREN_TM)
    except VerbError as exc:
        counteren = f"{type(exc).__name__}: {exc}"
    result = {
        "hart": hart, "cell": [low, high], "cell_setting": CELL_SETTING,
        "entry": elf.symbols["_resident_start"], "probe_entry": elf.symbols["_resident_probe"],
        "projection_cell": PROJECTION_CELL, "decision_cell": DECISION_CELL,
        "stack_top": STACK_TOP, "mcounteren": counteren, "timed": timed,
        "image_bytes": sum(segment.memsz for segment in elf.segments),
    }
    if start:
        run(port, hart, result)
    result["pmp"] = read_pmp(port, hart)
    return result


def run(port: Any, hart: int, installed: dict[str, Any]) -> None:
    port.run(hart, installed["entry"],
             {"a0": PROJECTION_CELL, "a1": DECISION_CELL,
              "a2": FLAG_TIMED if installed["timed"] else 0, "sp": STACK_TOP}, Priv.S)


def probe(port: Any, hart: int, installed: dict[str, Any], address: int, *,
          store: bool = False) -> None:
    """Start the hart at the image's probe entry: one access at `address`."""
    port.poke(PROBE_MARK, bytes(8))
    port.run(hart, installed["probe_entry"],
             {"a0": address, "a1": 1 if store else 0, "a2": PROBE_MARK,
              "sp": STACK_TOP}, Priv.S)


def probe_done(port: Any) -> bool:
    return struct.unpack("<Q", port.peek(PROBE_MARK, 8))[0] == PROBE_DONE


def stopped_context(port: Any, hart: int) -> dict[str, Any]:
    """Park the hart and say where and why it stopped.

    Parking a hart that is already stopped returns the context it stopped
    in. An exception cause means the hart trapped and the gate froze it; an
    interrupt cause means something parked it.
    """
    snapshot = port.park(hart)
    cause = snapshot.csrs["mcause"]
    return {"pc": snapshot.pc, "priv": snapshot.priv, "mcause": cause,
            "mtval": snapshot.csrs["mtval"], "mepc": snapshot.csrs["mepc"],
            "trapped": cause >> 63 == 0}


# -- the mailbox -----------------------------------------------------------------------------


class Link:
    """Deliver projection records to the resident and read its answers."""

    def __init__(self, port: Any, hart: int, *, clock: Callable[[], int] = time.monotonic_ns,
                 timebase_hz: int = 10_000_000) -> None:
        self.port = port
        self.hart = hart
        self.clock = clock
        self.timebase_hz = timebase_hz
        self.seq = 0

    def deliver(self, data: bytes, *, nudge: bool = True) -> dict[str, Any]:
        """Write one record, publish its sequence and nudge the hart.

        The record goes in before the mailbox word. The resident reads the
        record only after the word changes, so it never sees half of one.
        The nudge is a `sysreg` read addressed to the hart: the gate serves
        it on that hart, which ends its `wfi`. What it reads back is the
        cell the hart is still confined to. Without the nudge the hart
        finds the record when the gate's next watchdog tick wakes it.
        """
        seq = struct.unpack_from("<Q", data, 16)[0]
        started = self.clock()
        self.port.poke_chunked(PROJECTION_CELL + 8, data)
        self.port.poke(PROJECTION_CELL, struct.pack("<Q", seq))
        published = self.clock()
        cell = self.port.sysreg("pmpcell", hart=self.hart) if nudge else None
        return {"seq": seq, "bytes": len(data), "crc": record.record_crc(data),
                "started_ns": started, "published_ns": published,
                "nudged_ns": self.clock(), "cell_read_back": cell}

    def answered(self) -> int:
        """The decision cell's mailbox word: the last sequence answered."""
        return struct.unpack("<Q", self.port.peek(DECISION_CELL, 8))[0]

    def read(self) -> tuple[dict[str, Any] | None, str | None]:
        """The decision cell as it is now: `(decoded, None)` or `(None, why)`."""
        cell = self.port.peek(DECISION_CELL, record.CELL_DECISION_BYTES)
        if not any(cell[:8]):
            return None, "empty"
        try:
            return record.decode(cell), None
        except record.BadRecord as exc:
            return None, str(exc)

    def micros(self, raw: dict[str, Any]) -> float | None:
        """Machine time the resident spent on a decision, when it was timed."""
        if not raw["seen_ticks"] or raw["done_ticks"] < raw["seen_ticks"]:
            return None
        return round((raw["done_ticks"] - raw["seen_ticks"]) * 1e6 / self.timebase_hz, 1)


def ask(link: Link, data: bytes, *, deadline_s: float = DEADLINE_S,
        gap_s: float = 0.002) -> dict[str, Any]:
    """Deliver one record and wait for the answer to it. For replay and tests."""
    sent = link.deliver(data)
    deadline = link.clock() + int(deadline_s * 1e9)
    last_problem = None
    reads = 0
    while True:
        raw, problem = link.read()
        reads += 1
        if raw is not None and raw["seq"] == sent["seq"]:
            return {**sent, "outcome": ANSWERED if raw["op"] != "refused" else REFUSED,
                    "raw": raw, "reads": reads, "read_ns": link.clock(),
                    "echo_ok": raw["projection_crc"] == sent["crc"],
                    "decision_us": link.micros(raw)}
        last_problem = problem or f"the cell holds an answer to {raw['seq']}"
        if link.clock() >= deadline:
            return {**sent, "outcome": SILENT, "raw": None, "reads": reads,
                    "read_ns": link.clock(), "detail": last_problem}
        time.sleep(gap_s)


# -- shadowing the external worker ------------------------------------------------------------


class Shadow:
    """The resident beside the external worker, with no authority.

    The supervisor calls `shown` with each projection it has just sent the
    external worker, `external` with each decision that worker returns, and
    `step` from its loop. Every projection ends in exactly one outcome, and
    none of them changes anything the supervisor does.
    """

    #: Times a hart that something else parked is started again.
    MAX_RESUMES = 3
    #: This run's choice: how long a projection waits for the external
    #: worker's decision before it is delivered to the resident anyway.
    HOLD_S = 0.05
    #: Projections that may wait for delivery, and how long closing waits
    #: for the ones still waiting.
    MAX_BACKLOG = 16
    CLOSE_S = 3.0

    def __init__(self, link: Link, installed: dict[str, Any], log: Path, *,
                 variant: str, generation: Callable[[], int],
                 deadline_s: float = DEADLINE_S) -> None:
        self.link = link
        self.installed = installed
        self.variant = variant
        self.generation = generation
        self.deadline_ns = int(deadline_s * 1e9)
        self.deadline_s = deadline_s
        self.parked: dict[str, Any] | None = None
        #: Heartbeats queued before the hart was started show it stopped and
        #: say nothing. Only one that follows a heartbeat showing it running
        #: is evidence that it stopped.
        self.seen_running = False
        self.resumes = 0
        self.backlog: list[tuple[dict[str, Any], bytes]] = []
        self.pending: dict[str, Any] | None = None
        self.entries: list[dict[str, Any]] = []
        self.port_ns = 0
        self._log = open(log, "a", encoding="utf-8")
        self._write({"kind": "install", **installed, "variant": variant,
                     "deadline_s": deadline_s})

    def _write(self, entry: dict[str, Any]) -> None:
        self._log.write(json.dumps(entry, sort_keys=True) + "\n")
        self._log.flush()

    def _timed(self, action: Callable[[], Any]) -> Any:
        started = self.link.clock()
        try:
            return action()
        finally:
            self.port_ns += self.link.clock() - started

    def shown(self, generation: int, request_id: int,
              observations: list[dict[str, Any]]) -> None:
        """A projection the external worker has just been sent.

        It is laid out now and delivered from `step`, once the external
        worker has answered or `HOLD_S` has passed. The port and this
        thread are the supervisor's; the worker with authority is not made
        to wait behind a delivery to the one without. Projections wait
        their turn: the external worker often asks for the next one before
        the resident has been given the last.
        """
        seq = self.link.seq = self.link.seq + 1
        entry: dict[str, Any] = {
            "kind": "delivery", "seq": seq, "generation": generation,
            "request_id": request_id, "shown_ns": self.link.clock(),
            "external": None, "external_ns": None, "outcome": None}
        self.entries.append(entry)
        projection = {"worker_generation": generation, "observations": observations}
        try:
            data = record.encode(projection, self.variant, seq)
        except record.Unencodable as exc:
            entry.update(outcome=UNENCODABLE, detail=str(exc))
            self._write(entry)
            return
        entry.update(record_bytes=len(data), record_crc=record.record_crc(data),
                     record_hex=data.hex())
        if self.parked is not None:
            entry.update(outcome=PARKED, detail="the resident's hart is stopped; "
                                                "nothing was delivered")
            self._write(entry)
            return
        if len(self.backlog) >= self.MAX_BACKLOG:
            entry.update(outcome=NOT_DELIVERED, finished_ns=self.link.clock(),
                         detail=f"{len(self.backlog)} projections were already waiting")
            self._write(entry)
            return
        self.backlog.append((entry, data))

    @property
    def queued(self) -> tuple[dict[str, Any], bytes] | None:
        return self.backlog[0] if self.backlog else None

    def _deliver(self) -> None:
        entry, data = self.backlog.pop(0)
        try:
            sent = self._timed(lambda: self.link.deliver(data))
        except (VerbError, RigClosed) as exc:
            entry.update(outcome=UNKNOWN, detail=f"delivery: {type(exc).__name__}: {exc}",
                         finished_ns=self.link.clock())
            self._write(entry)
            return
        entry["delivery"] = sent
        self.pending = entry

    def external(self, generation: int, message: dict[str, Any]) -> None:
        """The external worker's decision on the projection it was last shown."""
        decision = {k: v for k, v in message.items()
                    if k not in ("id", "worker_generation", "boot")}
        for entry in reversed(self.entries):
            if entry["generation"] == generation:
                if entry["external"] is None:
                    entry["external"] = decision
                    entry["external_ns"] = self.link.clock()
                    self._write({"kind": "external", "seq": entry["seq"],
                                 "generation": generation, "decision": decision,
                                 "at_ns": entry["external_ns"]})
                return

    def _finish(self, outcome: str, **fields: Any) -> None:
        entry, self.pending = self.pending, None
        assert entry is not None
        entry.update(outcome=outcome, finished_ns=self.link.clock(), **fields)
        self._write(entry)

    def _stopped(self, why: str, event: dict[str, Any] | None = None) -> None:
        try:
            context = self._timed(lambda: stopped_context(self.link.port, self.link.hart))
        except (VerbError, RigClosed) as exc:
            context = {"error": f"{type(exc).__name__}: {exc}", "trapped": None}
        stopped = {"kind": "stopped", "why": why, "event": event, "context": context,
                   "at_ns": self.link.clock(), "left_parked": True}
        if context.get("trapped") is False and self.resumes < self.MAX_RESUMES:
            # Something parked it; it did not fault. Continue it from where
            # it stopped, as the supervisor does for the world's own harts.
            try:
                self._timed(lambda: self.link.port.run(
                    self.link.hart, context["pc"], {}, Priv(context["priv"])))
                stopped["left_parked"] = False
                self.resumes += 1
                self.seen_running = False
            except (VerbError, RigClosed, ValueError) as exc:
                stopped["resume_error"] = f"{type(exc).__name__}: {exc}"
        self._write(stopped)
        if stopped["left_parked"]:
            self.parked = stopped
        if self.pending is not None:
            self._finish(PARKED, detail="the resident's hart stopped before it answered")
        while self.backlog and self.parked is not None:
            entry, _data = self.backlog.pop(0)
            entry.update(outcome=PARKED, finished_ns=self.link.clock(),
                         detail="the resident's hart is stopped; nothing was delivered")
            self._write(entry)

    def step(self, events: list[Any]) -> None:
        """One turn: at most one exchange with the resident's cell."""
        if self.parked is None:
            for event in events:
                name = getattr(event, "name", None)
                fields = getattr(event, "fields", {}) or {}
                if name == "trap" and fields.get("hart") == self.link.hart:
                    self._stopped("the gate reported a trap on the resident's hart",
                                  {k: v for k, v in fields.items()
                                   if isinstance(v, (int, str))})
                    break
                if name == "tick" and type(fields.get("running_mask")) is int:
                    running = bool(fields["running_mask"] >> self.link.hart & 1)
                    if running:
                        self.seen_running = True
                    elif self.seen_running:
                        self._stopped("a heartbeat shows the resident's hart not running")
                        break
        if self.queued is not None and self.pending is None:
            waiting = self.queued[0]
            if (waiting["external"] is not None
                    or self.link.clock() - waiting["shown_ns"] >= self.HOLD_S * 1e9):
                self._deliver()
                return  # read on the next step: one port exchange per step
        entry = self.pending
        if entry is None:
            return
        now = self.link.clock()
        try:
            raw, problem = self._timed(self.link.read)
        except (VerbError, RigClosed) as exc:
            raw, problem = None, f"{type(exc).__name__}: {exc}"
        if raw is not None and raw["seq"] == entry["seq"]:
            current = self.generation()
            sent = entry["delivery"]
            fields = {"raw": raw, "decision_us": self.link.micros(raw),
                      "held_ms": round((sent["started_ns"] - entry["shown_ns"]) / 1e6, 2),
                      "delivery_ms": round((sent["nudged_ns"] - sent["started_ns"]) / 1e6, 2),
                      "answer_ms": round((now - sent["nudged_ns"]) / 1e6, 2)}
            if raw["projection_crc"] != entry["record_crc"]:
                self._finish(STALE, detail="the answer echoes another record's checksum",
                             **fields)
            elif entry["generation"] != current:
                self._finish(STALE, detail=f"answer for generation {entry['generation']}; "
                                           f"the current generation is {current}", **fields)
            elif raw["op"] == "refused":
                self._finish(REFUSED, detail=record.refusal(raw), **fields)
            else:
                try:
                    decision = record.render(raw)
                except record.BadRecord as exc:
                    self._finish(UNKNOWN, detail=f"undecodable decision: {exc}", **fields)
                else:
                    self._finish(ANSWERED, resident=decision, **fields)
        elif now - entry["delivery"]["nudged_ns"] > self.deadline_ns:
            self._finish(SILENT, detail=problem or (
                "the cell holds no answer to this delivery" if raw is None
                else f"the cell holds an answer to delivery {raw['seq']}"))

    def close(self) -> dict[str, Any]:
        # Give what is still waiting its turn, for a bounded time.
        self.HOLD_S = 0
        deadline = self.link.clock() + int(self.CLOSE_S * 1e9)
        while (self.pending is not None or self.backlog) and self.link.clock() < deadline:
            self.step([])
            time.sleep(0.002)
        while self.backlog:
            entry, _data = self.backlog.pop(0)
            entry.update(outcome=NOT_DELIVERED, finished_ns=self.link.clock(),
                         detail="the run ended before delivery")
            self._write(entry)
        if self.pending is not None:
            self._finish(UNKNOWN, detail="the run ended before the deadline")
        final: dict[str, Any] = {"kind": "final", "port_ms": round(self.port_ns / 1e6, 1),
                                 "deliveries": len(self.entries)}
        try:
            raw, problem = self.link.read()
            final["last_cell"] = raw or problem
            final["pmp"] = read_pmp(self.link.port, self.link.hart)
        except (VerbError, RigClosed) as exc:
            final["error"] = f"{type(exc).__name__}: {exc}"
        self._write(final)
        self._log.close()
        return final


# -- the scorer: pure functions over recorded evidence ---------------------------------------


def judge_replay(recorded: Any, python_now: Any, resident: dict[str, Any]) -> dict[str, Any]:
    """One recorded case: does the resident return what was recorded?

    `recorded` is the decision in the archive, or `MISSING`. `python_now` is
    what `e0_worker.decide` returns today for the same projection, or
    `MISSING` when it could not be run. `resident` is `{"outcome": ...,
    "decision": ...}`. A term whose evidence is missing is `unknown`.
    """
    outcome = resident.get("outcome")
    if outcome not in (ANSWERED, REFUSED, SILENT, UNENCODABLE):
        return {"against_recorded": UNKNOWN, "against_python": UNKNOWN,
                "attribution": "no usable record of what the resident did"}
    if outcome != ANSWERED:
        return {"against_recorded": outcome, "against_python": outcome,
                "attribution": f"the resident gave no decision ({outcome}): "
                               f"{resident.get('detail', '')}".strip()}
    decision = resident.get("decision")

    def against(reference: Any) -> tuple[str, list[str]]:
        if reference is MISSING:
            return UNKNOWN, []
        fields = record.differences(decision, reference)
        return ("agree" if not fields else "disagree"), fields

    verdict_recorded, fields_recorded = against(recorded)
    verdict_python, fields_python = against(python_now)
    if verdict_python == "disagree":
        attribution = "the resident differs from the Python policy on the same projection"
    elif verdict_recorded == "disagree" and verdict_python == "agree":
        attribution = ("the resident agrees with the Python policy as it is now; the "
                       "recorded decision came from something else")
    elif verdict_recorded == "disagree":
        attribution = "the resident differs from the record and there is no control"
    elif UNKNOWN in (verdict_recorded, verdict_python):
        attribution = "one of the two references is missing"
    else:
        attribution = "agreement with both"
    return {"against_recorded": verdict_recorded, "fields_recorded": fields_recorded,
            "against_python": verdict_python, "fields_python": fields_python,
            "attribution": attribution}


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


#: No evidence, as distinct from a recorded `None` (which an adapter records
#: when its command returned no usable decision).
MISSING: Any = _Missing()


def judge_shadow(entry: dict[str, Any]) -> dict[str, Any]:
    """One live delivery: what the resident said beside the external worker.

    The external worker's decision stands in every case; this only says
    what the comparison shows. `comparison` is `agree`, `disagree`, or
    `unknown` when either side has nothing to compare.
    """
    outcome = entry.get("outcome")
    if outcome not in (ANSWERED, REFUSED, SILENT, STALE, PARKED, UNENCODABLE, NOT_DELIVERED):
        return {"outcome": UNKNOWN, "comparison": UNKNOWN, "counted": False,
                "why": entry.get("detail") or "no outcome was recorded"}
    if outcome != ANSWERED:
        return {"outcome": outcome, "comparison": UNKNOWN, "counted": False,
                "why": entry.get("detail") or outcome}
    if entry.get("external") is None:
        return {"outcome": outcome, "comparison": UNKNOWN, "counted": True,
                "why": "the external worker returned no decision on this projection"}
    fields = record.differences(entry.get("resident"), entry["external"])
    return {"outcome": outcome, "comparison": "disagree" if fields else "agree",
            "counted": True, "fields": fields, "why": ""}


def summarise(judged: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in judged:
        counts[item[key]] = counts.get(item[key], 0) + 1
    return dict(sorted(counts.items()))


def sleeping(first: dict[str, Any], last: dict[str, Any], seconds: float,
             tick_hz: float) -> dict[str, Any]:
    """Did the resident sleep between decisions? From its own wake counter.

    Every return from `wfi` is counted by the resident. A hart that sleeps
    is woken by the gate's watchdog tick and by each nudge, and by nothing
    else, so the count is bounded by those. A hart that spins never
    executes `wfi` and its count does not move.
    """
    if not seconds or seconds <= 0 or first is None or last is None:
        return {"verdict": UNKNOWN, "why": "no interval to judge"}
    wakes = last["wakes"] - first["wakes"]
    answers = last["answers"] - first["answers"]
    rate = wakes / seconds
    # Each answer can cost a few gate traps on the hart (the nudge, the
    # reads that follow); the tick is the rest.
    ceiling = (tick_hz * seconds + 4 * answers) * 1.5 + 4
    verdict = ("sleeping" if 0 < wakes <= ceiling
               else "not_sleeping" if wakes > ceiling else UNKNOWN)
    return {"verdict": verdict, "wakes": wakes, "answers": answers,
            "seconds": round(seconds, 2), "wakes_per_s": round(rate, 2),
            "ceiling": round(ceiling, 1),
            "why": "" if verdict != UNKNOWN else "the wake counter did not move"}
