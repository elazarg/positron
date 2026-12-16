"""The two binary records a resident decision worker exchanges (E4, first step).

A resident worker is cargo on a hart of the machine. It cannot read JSON
from a socket, so the projection the external worker is shown is laid out as
one fixed binary record, and the decision comes back as another. This module
is the host's side of both, and nothing else: pure functions, no machine.

* `encode` turns the projection `e0_worker.decide` takes into a projection
  record. It carries every field that function reads and none it does not
  (`FIELDS_NOT_CARRIED` lists what is left out). It is strict: a projection
  whose fields are missing, of another type or beyond the record's capacity
  raises `Unencodable`, and nothing is delivered. The encoder never decides.
* `decode` checks and unpacks a decision record. `render` turns it into the
  same dictionary `e0_worker.decide` returns. The prose in a decision (a
  hypothesis, an obligation, a reason) is rendered here from a template the
  resident chose, with every number and name supplied by the resident. The
  resident does not format text.
* `differences` compares two decisions field by field.

Layouts (little-endian; offsets within the record, which follows the cell's
8-byte mailbox word). `workloads/resident-policy/README.md` has the same
tables beside the guest that reads them.
"""

from __future__ import annotations

import struct
import zlib
from typing import Any

PROJECTION_MAGIC = 0x4A50_3445  # "E4PJ"
DECISION_MAGIC = 0x4344_3445  # "E4DC"
VERSION = 1
MAX_RECORD = 4088
FIXED = 168
DECISION_LEN = 504
CELL_DECISION_BYTES = 8 + DECISION_LEN

MAX_OUTSTANDING = 8
MAX_OFFERS = 8
MAX_WINDOWS = 16
MAX_DECISIONS = 16
MAX_REFS = 12
NAME = 24
PROFILE_NAME = 32

VARIANTS = ("scripted", "observe-only", "curious")
#: Budget keys in sorted order, which is the order the policy reports them in.
BUDGET_KEYS = ("context_observations", "decision_time_ms", "memory_kb")
MACHINE_STATES = {"running": 1, "stopped": 2, "unknown": 3}
MODES = {"consistent": 1, "live": 2}
OTHER = 255

OPS = ("refused", "wait", "try", "resolve", "escalate", "nominate")
REFUSALS = {
    1: "bad magic", 2: "unknown version", 3: "length does not match the counts",
    4: "checksum mismatch", 5: "sequence word and record disagree",
    6: "a count is beyond the record's capacity", 7: "a field holds no defined value",
    8: "a number is outside what the decision record can carry",
}
EVENTS = {1: "client_window", 2: "any"}
ACTIONS = {1: "keep", 2: "revert"}
CLAIMS = {1: "fixed", 2: "harmful", 3: "inconclusive"}
REF_KINDS = {1: "client", 2: "sampler", 3: "app", 4: "world", 5: "runtime", 6: "decision"}

HYPOTHESIS_CURIOUS = ("A consistent stack sample would be better evidence of "
                      "stalled work, and the client has room for it.")
HYPOTHESIS_LIVE = ("Consistent samples park the application for {share}% of "
                   "the window. Reading live should remove that delay.")
OBLIGATION_FENCED = ("Change {names} may or may not be in force "
                     "and cannot be read back. I will not act on a guess; the "
                     "client's budget remains unmet or unverified.")
OBLIGATION_OUTSIDE = ("The client is outside its budget and nothing I am "
                      "permitted to change accounts for it.")
REASON_NOMINATE = ("Profile {current} is over the budget ({detail}). Profile "
                   "{profile} declares figures within it.")

#: Fields of a projection the external worker is shown that the record does
#: not carry, because `e0_worker.decide` does not read them.
FIELDS_NOT_CARRIED = (
    "boot, cycle and schema of the projection",
    "source, age_ms, interval_ms, complete and sample_count of every observation",
    "mission: everything but tests.p95_ms and tests.correct_fraction",
    "world: boot, profile_author, last_known_good_revision, worker_generation, "
    "the names in decisions_recorded (their count is carried), and of machine "
    "everything but state",
    "runtime: decision_timeout_s, proposal counts, replacements, known_good_profile, "
    "the content of nomination and probation (whether each is set is carried), "
    "and of each offered profile its measured figures and reason",
    "client: answered, missed, timeouts and max_ms",
    "sampler: modes, period_ms, sample counts, pause totals and port time",
    "app: every value (only that the window has an entry is carried)",
    "decision: everything but purpose, state, profile and the verdict and "
    "window of client_outcome",
)


class Unencodable(ValueError):
    """The projection cannot be laid out as a record. Nothing was guessed."""


class BadRecord(ValueError):
    """The bytes are not a decision record that can be trusted."""


# -- encoding a projection ------------------------------------------------------------


def _int(value: Any, what: str, high: int = 0xFFFF_FFFF) -> int:
    if type(value) is not int or not 0 <= value <= high:
        raise Unencodable(f"{what} is not an integer in 0..{high}: {value!r}")
    return value


def _number(value: Any, what: str) -> float:
    if type(value) not in (int, float):
        raise Unencodable(f"{what} is not a number: {value!r}")
    if value != value or abs(value) == float("inf"):
        raise Unencodable(f"{what} is not finite: {value!r}")
    if type(value) is int and abs(value) > 1 << 53:
        raise Unencodable(f"{what} does not fit a binary64 exactly: {value!r}")
    return float(value)


def _name(value: Any, what: str, size: int) -> bytes:
    if not isinstance(value, str):
        raise Unencodable(f"{what} is not text: {value!r}")
    try:
        raw = value.encode("ascii")
    except UnicodeEncodeError as exc:
        raise Unencodable(f"{what} is not ASCII: {value!r}") from exc
    if not 0 < len(raw) < size or b"\0" in raw:
        raise Unencodable(f"{what} is not 1..{size - 1} bytes: {value!r}")
    return raw.ljust(size, b"\0")


def _get(mapping: Any, key: str, what: str) -> Any:
    if not isinstance(mapping, dict):
        raise Unencodable(f"{what} is not an object")
    if key not in mapping:
        raise Unencodable(f"{what} has no {key}")
    return mapping[key]


def _numbered(name: str, kind: str) -> int:
    rest = name.partition("/")[2]
    if not rest.isascii() or not rest.isdigit() or str(int(rest)) != rest:
        raise Unencodable(f"observation id {name!r} does not end in a plain number")
    return _int(int(rest), f"the number of {name}")


def _mode(value: Any) -> int:
    return MODES.get(value, OTHER) if isinstance(value, str) else OTHER


def _masked(source: dict[str, Any], keys: tuple[str, ...], what: str
            ) -> tuple[int, list[float]]:
    mask, values = 0, [0.0, 0.0, 0.0]
    for position, key in enumerate(keys):
        if source.get(key) is not None:
            mask |= 1 << position
            values[position] = _number(source[key], f"{what}.{key}")
    return mask, values


def encode(projection: dict[str, Any], variant: str, seq: int) -> bytes:
    """One projection record for `seq`, or `Unencodable`."""
    if variant not in VARIANTS:
        raise Unencodable(f"no such policy variant: {variant!r}")
    if type(seq) is not int or not 0 < seq < 1 << 64:
        raise Unencodable(f"sequence must be a positive 64-bit integer: {seq!r}")
    generation = _int(_get(projection, "worker_generation", "the projection"),
                      "worker_generation")
    observations = _get(projection, "observations", "the projection")
    if not isinstance(observations, list):
        raise Unencodable("observations is not a list")
    singles: dict[str, dict[str, Any]] = {}
    grouped: dict[str, dict[Any, dict[str, Any]]] = {
        "client": {}, "sampler": {}, "app": {}, "decision": {}}
    for observation in observations:
        name = _get(observation, "id", "an observation")
        if not isinstance(name, str):
            raise Unencodable(f"observation id is not text: {name!r}")
        kind, _, rest = name.partition("/")
        if name == "mission":
            key, target = "mission", singles
        elif kind in ("world", "runtime"):
            _numbered(name, kind)
            key, target = kind, singles
        elif kind in ("client", "sampler", "app"):
            key, target = _numbered(name, kind), grouped[kind]
        elif kind == "decision":
            key, target = rest, grouped[kind]
        else:
            continue  # the policy ignores kinds it does not know
        if key in target:
            raise Unencodable(f"two observations for {name}")
        target[key] = observation

    present = 0
    p95 = fraction = 0.0
    if "mission" in singles:
        present |= 1
        tests = _get(_get(singles["mission"], "values", "mission"), "tests", "mission")
        p95 = _number(_get(tests, "p95_ms", "mission tests"), "tests.p95_ms")
        fraction = _number(_get(tests, "correct_fraction", "mission tests"),
                           "tests.correct_fraction")

    world_fixed = struct.pack("<IIIBBBBd", 0, 0, 0, 0, 0, OTHER, 0, 0.0)
    outstanding = b""
    if "world" in singles:
        present |= 2
        world = _get(singles["world"], "values", "world")
        names = _get(world, "outstanding", "world")
        recorded = _get(world, "decisions_recorded", "world")
        if not isinstance(names, list) or not isinstance(recorded, list):
            raise Unencodable("world.outstanding or decisions_recorded is not a list")
        if len(names) > MAX_OUTSTANDING:
            raise Unencodable(f"{len(names)} outstanding changes; the record holds "
                              f"{MAX_OUTSTANDING}")
        profile = _get(world, "profile", "world")
        machine = (world.get("machine") or {})
        if not isinstance(machine, dict):
            raise Unencodable("world.machine is not an object")
        state = machine.get("state")
        world_fixed = struct.pack(
            "<IIIBBBBd", _numbered(singles["world"]["id"], "world"),
            _int(_get(world, "revision", "world"), "world.revision"),
            _int(len(recorded), "the number of decisions recorded"),
            1 if _get(world, "fenced", "world") else 0,
            0 if state is None else MACHINE_STATES.get(state, OTHER)
            if isinstance(state, str) else OTHER,
            _mode(_get(profile, "mode", "world.profile")), len(names),
            _number(_get(profile, "period_ms", "world.profile"), "profile.period_ms"))
        outstanding = b"".join(_name(n, "an outstanding decision name", NAME)
                               for n in names)

    runtime_fixed = struct.pack("<IBBBBB7x3d3d32s", 0, 0, 0, 0, 0, 0,
                                0.0, 0.0, 0.0, 0.0, 0.0, 0.0, b"")
    offers = b""
    if "runtime" in singles:
        present |= 4
        runtime = _get(singles["runtime"], "values", "runtime")
        budget = runtime.get("budget") or {}
        measured = runtime.get("measured") or {}
        offered = runtime.get("profiles_offered") or []
        if (not isinstance(budget, dict) or not isinstance(measured, dict)
                or not isinstance(offered, list)):
            raise Unencodable("runtime.budget, measured or profiles_offered has "
                              "the wrong shape")
        unknown = sorted(k for k, v in budget.items()
                         if v is not None and k not in BUDGET_KEYS)
        if unknown:
            raise Unencodable(f"budget keys the record has no place for: {unknown}")
        if len(offered) > MAX_OFFERS:
            raise Unencodable(f"{len(offered)} offered profiles; the record holds "
                              f"{MAX_OFFERS}")
        invocation = measured.get("invocation_ms") or {}
        if not isinstance(invocation, dict):
            raise Unencodable("runtime.measured.invocation_ms is not an object")
        spent = {"context_observations": measured.get("context_observations_max"),
                 "decision_time_ms": invocation.get("median"),
                 "memory_kb": measured.get("memory_kb")}
        budget_mask, budget_values = _masked(budget, BUDGET_KEYS, "budget")
        spent_mask, spent_values = _masked(spent, BUDGET_KEYS, "measured")
        runtime_fixed = struct.pack(
            "<IBBBBB7x3d3d32s", _numbered(singles["runtime"]["id"], "runtime"),
            1 if runtime.get("nomination") else 0, 1 if runtime.get("probation") else 0,
            len(offered), budget_mask, spent_mask, *budget_values, *spent_values,
            _name(_get(runtime, "worker_profile", "runtime"), "worker_profile",
                  PROFILE_NAME))
        for offer in offered:
            if not isinstance(offer, dict):
                raise Unencodable("an offered profile is not an object")
            declared = offer.get("declared") or {}
            if not isinstance(declared, dict):
                raise Unencodable("an offered profile's declared figures are not an object")
            mask, values = _masked(declared, BUDGET_KEYS, "declared")
            offers += struct.pack(
                "<32sBB6x3d", _name(_get(offer, "name", "an offered profile"),
                                    "an offered profile's name", PROFILE_NAME),
                1 if offer.get("eligible") else 0, mask, *values)

    for kind in ("client", "sampler", "app"):
        if len(grouped[kind]) > MAX_WINDOWS:
            raise Unencodable(f"{len(grouped[kind])} {kind} windows; the record "
                              f"holds {MAX_WINDOWS}")
    if len(grouped["decision"]) > MAX_DECISIONS:
        raise Unencodable(f"{len(grouped['decision'])} decisions; the record holds "
                          f"{MAX_DECISIONS}")
    clients = b""
    for window, observation in grouped["client"].items():
        values = _get(observation, "values", f"client/{window}")
        unbounded = bool(_get(values, "p95_unbounded", f"client/{window}"))
        latency = _get(values, "p95_ms", f"client/{window}")
        if latency is None and not unbounded:
            raise Unencodable(f"client/{window} has a bounded p95 and no figure for it")
        flags = (1 if unbounded else 0) | (0 if latency is None else 2)
        clients += struct.pack(
            "<IB3x4d", window, flags,
            0.0 if latency is None else _number(latency, "p95_ms"),
            *(_number(_get(values, key, f"client/{window}"), key)
              for key in ("correct_within_deadline", "scheduled", "incorrect")))
    samplers = b""
    for window, observation in grouped["sampler"].items():
        values = _get(observation, "values", f"sampler/{window}")
        revisions = _get(values, "revisions", f"sampler/{window}")
        if not isinstance(revisions, list) or len(revisions) > 255:
            raise Unencodable(f"sampler/{window} revisions is not a short list")
        first = [_int(r, "a sampler revision") for r in revisions[:4]]
        for revision in revisions[4:]:
            _int(revision, "a sampler revision")
        samplers += struct.pack(
            "<IBB2x4Id", window, len(revisions),
            1 if values.get("machine_stops") else 0, *(first + [0] * (4 - len(first))),
            _number(_get(values, "application_paused_fraction", f"sampler/{window}"),
                    "application_paused_fraction"))
    apps = b"".join(struct.pack("<I", window) for window in grouped["app"])
    decisions = b""
    for name, observation in grouped["decision"].items():
        values = _get(observation, "values", f"decision/{name}")
        purpose = _get(values, "purpose", f"decision/{name}")
        state = _get(values, "state", f"decision/{name}")
        outcome = _get(values, "client_outcome", f"decision/{name}")
        profile = _get(values, "profile", f"decision/{name}")
        verdict, window = 0, 0
        if outcome is not None:
            found = _get(outcome, "verdict", f"decision/{name} client_outcome")
            verdict = {"confirmed": 1, "contradicted": 2}.get(found, OTHER) \
                if isinstance(found, str) else OTHER
            if verdict != OTHER:
                window = _int(_get(outcome, "window", f"decision/{name} client_outcome"),
                              "client_outcome.window")
        mode, period = 0, 0.0
        if profile is not None:
            # Only a profile of exactly these two fields can equal the live
            # profile the policy compares it with.
            exact = (isinstance(profile, dict) and set(profile) == {"mode", "period_ms"}
                     and type(profile["period_ms"]) in (int, float))
            mode = _mode(profile["mode"]) if exact else OTHER
            period = _number(profile["period_ms"], "decision profile period") if exact else 0.0
        decisions += struct.pack(
            "<24sBBBBId", _name(name, "a decision name", NAME),
            1 if purpose == "trial" else 2 if purpose == "revert" else OTHER,
            1 if state == "applied" else OTHER, verdict, mode, window, period)

    body = (struct.pack("<HBBQIBBBB", VERSION, VARIANTS.index(variant), present, seq,
                        generation, len(grouped["client"]), len(grouped["sampler"]),
                        len(grouped["app"]), len(grouped["decision"]))
            + struct.pack("<dd", p95, fraction) + world_fixed + runtime_fixed
            + outstanding + offers + clients + samplers + apps + decisions)
    length = 12 + len(body)
    assert length - len(outstanding + offers + clients + samplers + apps + decisions) == FIXED
    if length > MAX_RECORD:
        raise Unencodable(f"the record would be {length} bytes; a cell holds {MAX_RECORD}")
    tail = struct.pack("<I", length) + body
    return struct.pack("<II", PROJECTION_MAGIC, zlib.crc32(tail)) + tail


def record_crc(record: bytes) -> int:
    """The checksum field of a projection record, which a decision echoes."""
    return struct.unpack_from("<I", record, 4)[0]


# -- decoding and rendering a decision -------------------------------------------------


def _text(raw: bytes, what: str) -> str:
    text, _, rest = raw.partition(b"\0")
    if rest.strip(b"\0") or not text.isascii():
        raise BadRecord(f"{what} is not NUL-padded ASCII")
    return text.decode("ascii")


def decode(cell: bytes) -> dict[str, Any]:
    """Check and unpack the decision cell (mailbox word and record)."""
    if len(cell) != CELL_DECISION_BYTES:
        raise BadRecord(f"{len(cell)} bytes read; a decision cell is {CELL_DECISION_BYTES}")
    word = struct.unpack_from("<Q", cell, 0)[0]
    record = cell[8:]
    magic, crc, length, version, op, reason = struct.unpack_from("<IIIHBB", record, 0)
    if magic != DECISION_MAGIC:
        raise BadRecord(f"magic {magic:#x}")
    if length != DECISION_LEN or version != VERSION:
        raise BadRecord(f"length {length}, version {version}")
    if zlib.crc32(record[8:]) != crc:
        raise BadRecord("checksum mismatch")
    seq, generation, echoed, seen, done, wakes, answers = struct.unpack_from(
        "<QIIQQQQ", record, 16)
    if word != seq:
        raise BadRecord(f"mailbox word {word} and record sequence {seq} disagree")
    if op >= len(OPS):
        raise BadRecord(f"operation code {op}")
    n_refs, template, a, b = struct.unpack_from("<BBBB", record, 64)
    numbers = struct.unpack_from("<5I", record, 68)
    share = struct.unpack_from("<Q", record, 88)[0]
    floats = struct.unpack_from("<6d", record, 96)
    n_names = record[304]
    if n_refs > MAX_REFS or n_names > MAX_OUTSTANDING:
        raise BadRecord(f"{n_refs} references, {n_names} names")
    names = [_text(record[312 + NAME * i:312 + NAME * (i + 1)], "a name")
             for i in range(n_names)]
    refs = []
    for i in range(n_refs):
        kind, number = struct.unpack_from("<B3xI", record, 144 + 8 * i)
        if kind not in REF_KINDS or (kind == 6 and number >= n_names):
            raise BadRecord(f"reference {i} is ({kind}, {number})")
        refs.append((kind, number))
    return {
        "op": OPS[op], "reason_code": reason, "seq": seq, "generation": generation,
        "projection_crc": echoed, "seen_ticks": seen, "done_ticks": done,
        "wakes": wakes, "answers": answers, "template": template, "a": a, "b": b,
        "numbers": list(numbers), "share_tenths": share, "floats": list(floats),
        "refs": refs, "names": names,
        "name_a": _text(record[240:272], "a profile name"),
        "name_b": _text(record[272:304], "a profile name"),
    }


def _observations(raw: dict[str, Any]) -> list[str]:
    return [f"decision/{raw['names'][number]}" if kind == 6
            else f"{REF_KINDS[kind]}/{number}" for kind, number in raw["refs"]]


def _pick(table: dict[int, str], code: int, what: str) -> str:
    if code not in table:
        raise BadRecord(f"{what} code {code}")
    return table[code]


def render(raw: dict[str, Any]) -> dict[str, Any] | None:
    """The decision as `e0_worker.decide` would have returned it.

    None for a refusal: the resident declined to decide, and `refusal(raw)`
    says why.
    """
    op, numbers, floats = raw["op"], raw["numbers"], raw["floats"]
    if op == "refused":
        return None
    if op == "wait":
        return {"op": "wait", "event": _pick(EVENTS, raw["a"], "event"),
                "timeout_s": numbers[0]}
    if op == "try":
        mode = _pick({v: k for k, v in MODES.items()}, raw["a"], "mode")
        if raw["template"] == 1:
            hypothesis = HYPOTHESIS_CURIOUS
        elif raw["template"] == 2:
            hypothesis = HYPOTHESIS_LIVE.format(share=raw["share_tenths"] / 10)
        else:
            raise BadRecord(f"hypothesis template {raw['template']}")
        return {
            "op": "try", "decision": f"g{raw['generation']}-d{numbers[2]}",
            "expected_revision": numbers[1], "observations": _observations(raw),
            "prediction": {"client_p95_ms_at_most": floats[0], "within_s": numbers[3]},
            "revert_if": {"progress_sample_age_ms_above": numbers[4]},
            "hypothesis": hypothesis,
            "trial": {"setting": "inspection", "mode": mode, "period_ms": floats[1],
                      "ttl_s": numbers[0]},
        }
    if op == "resolve":
        if not raw["names"]:
            raise BadRecord("a resolve names no decision")
        return {"op": "resolve", "decision": raw["names"][0],
                "action": _pick(ACTIONS, raw["a"], "action"),
                "observations": _observations(raw),
                "claim": _pick(CLAIMS, raw["b"], "claim")}
    if op == "escalate":
        if raw["template"] == 1:
            obligation = OBLIGATION_FENCED.format(names=", ".join(raw["names"]))
        elif raw["template"] == 2:
            obligation = OBLIGATION_OUTSIDE
        else:
            raise BadRecord(f"obligation template {raw['template']}")
        return {"op": "escalate", "obligation": obligation,
                "observations": _observations(raw)}
    detail = ", ".join(
        f"{key} {floats[position]:g} against {floats[3 + position]:g}"
        for position, key in enumerate(BUDGET_KEYS) if raw["b"] >> position & 1)
    return {"op": "nominate", "profile": raw["name_a"],
            "reason": REASON_NOMINATE.format(current=raw["name_b"], detail=detail,
                                             profile=raw["name_a"]),
            "observations": _observations(raw)}


def refusal(raw: dict[str, Any]) -> str:
    return REFUSALS.get(raw["reason_code"], f"reason code {raw['reason_code']}")


def differences(left: Any, right: Any, path: str = "") -> list[str]:
    """The fields in which two decisions differ. Numbers compare by value."""
    if isinstance(left, dict) and isinstance(right, dict):
        out: list[str] = []
        for key in sorted(set(left) | set(right)):
            where = f"{path}.{key}" if path else key
            if key not in left or key not in right:
                out.append(where)
            else:
                out.extend(differences(left[key], right[key], where))
        return out
    same = (left == right and isinstance(left, bool) == isinstance(right, bool)
            and (isinstance(left, (int, float)) == isinstance(right, (int, float))))
    return [] if same else [path or "(whole decision)"]
