"""The worker's bounded channel: six operations and nothing else.

A worker is a separate process. It speaks newline-delimited JSON over one
local socket to the supervisor and has no other way to reach the machine,
the journal, the client or the evaluator. The operations are Observe, Try,
Resolve, Wait and Escalate (OVERSIGHT.md, "First implementation boundary"),
and Nominate (OVERSIGHT.md, E1): the worker names one of the worker profiles
the supervisor offers as its own successor. Nominate changes nothing on the
machine and grants nothing; the supervisor decides what follows.

Validation is closed: a message with a field this module does not name, a
value outside its declared range or a line longer than `MAX_LINE` is
refused before anything is done with it. The same message shapes are used
by the scripted worker, the model adapter and replay.
"""

from __future__ import annotations

import json
import re
from typing import Any

from bench.operator.e0_records import MODES, PERIOD_MS_RANGE

MAX_LINE = 8192
OPS = ("observe", "try", "resolve", "wait", "escalate", "nominate")
#: Fields every request carries. `id` pairs a reply with its request.
COMMON = {"op", "id", "worker_generation", "boot"}
_NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_OBSERVATION = re.compile(r"[a-z]+/[A-Za-z0-9_.-]{1,40}|mission")

TTL_S_RANGE = (10, 120)
WITHIN_S_MIN = 10
PROGRESS_AGE_MS_RANGE = (200, 5000)
WAIT_S_RANGE = (0.1, 30.0)
WAIT_EVENTS = ("client_window", "trial_expiry", "any")
CLAIMS = ("fixed", "harmful", "inconclusive")
SELECT_COUNTS = ("client", "sampler", "app", "decisions")
SELECT_FLAGS = ("mission", "world", "runtime")
MAX_SELECT = 12
MAX_CITED = 16
MAX_TEXT = 400


class Refused(ValueError):
    """The message is outside the protocol. Nothing was done with it."""


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_number(value: Any) -> bool:
    return type(value) in (int, float) and value == value and abs(value) != float("inf")


def _exact(value: Any, fields: set[str], what: str) -> None:
    if not isinstance(value, dict):
        raise Refused(f"{what} must be an object")
    unknown = sorted(set(value) - fields)
    if unknown:
        raise Refused(f"unknown field(s) in {what}: {', '.join(unknown)}")
    missing = sorted(fields - set(value))
    if missing:
        raise Refused(f"missing field(s) in {what}: {', '.join(missing)}")


def _text(value: Any, what: str) -> None:
    if not isinstance(value, str) or not 0 < len(value) <= MAX_TEXT:
        raise Refused(f"{what} must be 1..{MAX_TEXT} characters of text")


def _cited(value: Any, *, minimum: int) -> None:
    if (not isinstance(value, list) or not minimum <= len(value) <= MAX_CITED
            or not all(isinstance(v, str) and _OBSERVATION.fullmatch(v) for v in value)):
        raise Refused(f"observations must name {minimum}..{MAX_CITED} observation IDs")


def _decision(value: Any) -> None:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise Refused("decision must be a short name of letters, digits, '_', '.', '-'")


def parse(line: bytes | str) -> dict[str, Any]:
    """One request line as a validated message, or `Refused`."""
    raw = line if isinstance(line, bytes) else line.encode("utf-8")
    if len(raw) > MAX_LINE:
        raise Refused(f"message longer than {MAX_LINE} bytes")
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Refused(f"not JSON: {exc}") from exc
    return validate(message)


def validate(message: Any) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise Refused("a request must be an object")
    op = message.get("op")
    if op not in OPS:
        raise Refused(f"unknown operation {op!r}; the operations are {', '.join(OPS)}")
    if not _is_int(message.get("id")) or message["id"] < 0:
        raise Refused("id must be a non-negative integer")
    if not _is_int(message.get("worker_generation")):
        raise Refused("worker_generation must be an integer")
    if not isinstance(message.get("boot"), str):
        raise Refused("boot must be a string")
    {"observe": _observe, "try": _try, "resolve": _resolve,
     "wait": _wait, "escalate": _escalate, "nominate": _nominate}[op](message)
    return message


def _observe(message: dict[str, Any]) -> None:
    _exact(message, COMMON | {"select"}, "observe")
    select = message["select"]
    if not isinstance(select, dict) or not select:
        raise Refused("select must name at least one kind of evidence")
    unknown = sorted(set(select) - set(SELECT_COUNTS) - set(SELECT_FLAGS))
    if unknown:
        raise Refused(f"unknown field(s) in select: {', '.join(unknown)}")
    for name in SELECT_COUNTS:
        if name not in select:
            continue
        value = select[name]
        if name == "decisions" and isinstance(value, list):
            if not 0 < len(value) <= MAX_SELECT:
                raise Refused(f"select.decisions names 1..{MAX_SELECT} decisions")
            for decision in value:
                _decision(decision)
        elif not _is_int(value) or not 0 < value <= MAX_SELECT:
            raise Refused(f"select.{name} must be a count from 1 to {MAX_SELECT}")
    for name in SELECT_FLAGS:
        if name in select and select[name] is not True:
            raise Refused(f"select.{name} must be true when present")


def _try(message: dict[str, Any]) -> None:
    _exact(message, COMMON | {"decision", "expected_revision", "observations",
                              "hypothesis", "trial", "prediction", "revert_if"}, "try")
    _decision(message["decision"])
    if not _is_int(message["expected_revision"]):
        raise Refused("expected_revision must be an integer")
    _cited(message["observations"], minimum=1)
    _text(message["hypothesis"], "hypothesis")
    trial = message["trial"]
    _exact(trial, {"setting", "mode", "period_ms", "ttl_s"}, "trial")
    if trial["setting"] != "inspection":
        raise Refused("out of scope: the only setting a worker may try is 'inspection'")
    if trial["mode"] not in MODES:
        raise Refused(f"out of scope: inspection mode must be one of {sorted(MODES)}")
    low, high = PERIOD_MS_RANGE
    if not _is_int(trial["period_ms"]) or not low <= trial["period_ms"] <= high:
        raise Refused(f"out of scope: period_ms must be an integer from {low} to {high}")
    low, high = TTL_S_RANGE
    if not _is_int(trial["ttl_s"]) or not low <= trial["ttl_s"] <= high:
        raise Refused(f"out of scope: ttl_s must be an integer from {low} to {high}")
    prediction = message["prediction"]
    _exact(prediction, {"client_p95_ms_at_most", "within_s"}, "prediction")
    bound = prediction["client_p95_ms_at_most"]
    if not _is_number(bound) or not 0 < bound <= 1000:
        raise Refused("prediction.client_p95_ms_at_most must be a number in (0, 1000]")
    within = prediction["within_s"]
    if not _is_int(within) or not WITHIN_S_MIN <= within <= trial["ttl_s"]:
        raise Refused(f"prediction.within_s must be an integer from {WITHIN_S_MIN} "
                      "to the trial's ttl_s")
    revert = message["revert_if"]
    _exact(revert, {"progress_sample_age_ms_above"}, "revert_if")
    low, high = PROGRESS_AGE_MS_RANGE
    age = revert["progress_sample_age_ms_above"]
    if not _is_int(age) or not low <= age <= high:
        raise Refused(f"revert_if.progress_sample_age_ms_above must be an integer "
                      f"from {low} to {high}")


def _resolve(message: dict[str, Any]) -> None:
    _exact(message, COMMON | {"decision", "action", "observations", "claim"}, "resolve")
    _decision(message["decision"])
    if message["action"] not in ("keep", "revert"):
        raise Refused("action must be 'keep' or 'revert'")
    _cited(message["observations"], minimum=1)
    if message["claim"] not in CLAIMS:
        raise Refused(f"claim must be one of {', '.join(CLAIMS)}")


def _wait(message: dict[str, Any]) -> None:
    _exact(message, COMMON | {"event", "timeout_s"}, "wait")
    if message["event"] not in WAIT_EVENTS:
        raise Refused(f"event must be one of {', '.join(WAIT_EVENTS)}")
    low, high = WAIT_S_RANGE
    if not _is_number(message["timeout_s"]) or not low <= message["timeout_s"] <= high:
        raise Refused(f"timeout_s must be a number from {low} to {high}")


def _escalate(message: dict[str, Any]) -> None:
    _exact(message, COMMON | {"obligation", "observations"}, "escalate")
    _text(message["obligation"], "obligation")
    _cited(message["observations"], minimum=0)


def _nominate(message: dict[str, Any]) -> None:
    _exact(message, COMMON | {"profile", "reason", "observations"}, "nominate")
    if not isinstance(message["profile"], str) or not _NAME.fullmatch(message["profile"]):
        raise Refused("profile must be the short name of an offered worker profile")
    _text(message["reason"], "reason")
    _cited(message["observations"], minimum=1)


def encode(message: dict[str, Any]) -> bytes:
    return json.dumps(message, sort_keys=True, separators=(",", ":")).encode() + b"\n"
