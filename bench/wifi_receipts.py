"""Read a private Wi-Fi job journal without contacting either machine."""

import argparse
import asyncio
import json
import os
import stat
import sys
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / "tmp/wifi-receipts"
ACTIVE = ContextVar("wifi_receipts", default=None)
OPERATIONS = {
    "guard": (),
    "ring": ("stage", "faults"),
    "loader": (),
    "init": ("passed",),
    "stop": ("stopped",),
    "init_stop": ("stopped",),
    "recovery": ("stopped",),
    "switch": ("translation_off",),
    "open_station": ("phase",),
    "batch": ("completed", "requested"),
    "publication": ("serial", "volume", "attempt", "seen"),
    "close_station": ("phase", "completed"),
}
CLEANUP = {"stop", "init_stop", "recovery", "switch", "close_station"}
OBSERVATIONS = {
    "cycle": ("runtime",),
    "recovered_report": ("page", "sequence", "generation"),
    "report_owner": ("confirmed",),
    "ring": ("stage", "faults"),
    "firmware": ("stage", "closed", "polls", "faults"),
    "paging": ("stage", "passed"),
    "phy": ("passed",),
    "profile": ("passed",),
    "join": ("stage", "error", "wpa_error"),
    "reassociate": (),
    "beacon": ("stage",),
    "station": ("passed",),
    "aux": ("passed",),
    "command": ("passed", "faults"),
    "init_step": ("stage", "faults", "stopped"),
    "stopped": ("stopped",),
    "translation_off": ("translation_off",),
    "restored": (),
    "service": ("phase", "completed"),
    "committed": ("serial", "volume", "attempt", "commits", "seen", "missed"),
    "readback": ("serial", "volume", "probes"),
    "delivered": ("serial", "volume"),
    "runtime_skipped": (),
}
END = {"returned", "interrupted", "failed"}


def measurements(kind, name, fields):
    """No text, payloads, radio addresses, session data, or exception details."""
    allowed = OBSERVATIONS if kind == "observed" else OPERATIONS
    return {
        k: v
        for k, v in fields.items()
        if k in allowed.get(name, ())
        and type(v) in (int, bool)
        and 0 <= v <= 0xFFFFFFFF
    }


def valid(row, number):
    if (
        not isinstance(row, dict)
        or type(row.get("n")) is not int
        or row["n"] != number
        or type(row.get("kind")) is not str
    ):
        return False
    kind = row["kind"]
    if number == 1:
        from bench.wifi_modes import MODES

        return (
            set(row) == {"n", "kind", "platform", "mode"}
            and kind == "wifi-job-v1"
            and row["platform"] in ("physical", "kvm", "tcg")
            and row["mode"] in ("init", "bare", *MODES)
        )
    if kind in END:
        return set(row) == {"n", "kind"}
    if (
        kind not in ("intent", "receipt", "observed")
        or type(row.get("name")) is not str
        or row["name"] not in (OBSERVATIONS if kind == "observed" else OPERATIONS)
    ):
        return False
    if row["name"] == "cycle" and type(row.get("runtime")) is not bool:
        return False
    if row["name"] == "recovered_report" and not all(
        type(row.get(k)) is int and row[k] > 0 for k in OBSERVATIONS["recovered_report"]
    ):
        return False
    if row["name"] == "report_owner" and type(row.get("confirmed")) is not bool:
        return False
    if row["name"] == "publication":
        if not all(
            type(row.get(k)) is int and row[k] > 0 for k in ("serial", "attempt")
        ):
            return False
        if "volume" in row and (
            type(row["volume"]) is not int or row["volume"] not in (0, 1)
        ):
            return False
    if row["name"] == "batch" and (
        type(row.get("completed")) is not int
        or type(row.get("requested")) is not int
        or row["requested"] <= 0
    ):
        return False
    return set(row) == {"n", "kind", "name", *measurements(kind, row["name"], row)}


class Journal:
    def __init__(self, stream):
        self.stream = stream
        self.number = 0
        self.failed = False

    def write(self, kind, **fields):
        if self.failed:
            return
        self.number += 1
        row = {"n": self.number, "kind": kind, **fields}
        if not valid(row, self.number):
            self.failed = True
            return
        line = json.dumps(row, separators=(",", ":")).encode() + b"\n"
        try:
            if self.stream.write(line) != len(line):
                raise OSError("Short journal write")
            os.fsync(self.stream.fileno())
        except OSError:
            # A full disk must never prevent the driver's existing cleanup.
            # Do not append anything to a possibly torn line.
            self.failed = True

    def require(self):
        if self.failed:
            raise OSError("Wi-Fi receipts unavailable. Last action may be unknown.")

    def event(self, kind, name, facts):
        self.write(kind, name=name, **measurements(kind, name, facts))


def intent(name, **facts):
    """Publish before dispatch. Cleanup still runs if storage failed."""
    if journal := ACTIVE.get():
        journal.event("intent", name, facts)
        if name not in CLEANUP:
            journal.require()


def receipt(name, **facts):
    if journal := ACTIVE.get():
        journal.event("receipt", name, facts)


def observed(name, **facts):
    if journal := ACTIVE.get():
        journal.event("observed", name, facts)


def matches(intent, receipt):
    if intent is None:
        return False
    if intent["name"] == "publication":
        return all(
            intent.get(k) == receipt.get(k) for k in ("serial", "volume", "attempt")
        )
    if intent["name"] == "batch":
        return (
            intent["requested"] == receipt["requested"]
            and receipt["completed"] == intent["completed"] + intent["requested"]
        )
    return True


def interrupted(error):
    """A second failure during teardown can mask the original cancellation."""
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, (KeyboardInterrupt, asyncio.CancelledError)):
            return True
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    return False


@contextmanager
def recording(args):
    """One new file per job. Keep nested drivers on the same task-local log."""
    path = getattr(args, "journal", None)
    if path is None and not args.session:
        yield
        return
    import fcntl

    if path is None:
        DEFAULT.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = DEFAULT.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid != os.getuid()
        ):
            raise ValueError("Expected a private Wi-Fi receipt directory")
        fd, name = tempfile.mkstemp(prefix="job-", suffix=".jsonl", dir=DEFAULT)
        path = Path(name)
    else:
        path = Path(path)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb", buffering=0) as stream:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        journal = Journal(stream)
        journal.write(
            "wifi-job-v1",
            platform="physical" if args.session else args.accel,
            mode=getattr(args, "mode", None) or ("bare" if args.bare else "init"),
        )
        journal.require()
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        print(json.dumps({"wifi_journal": str(path)}), file=sys.stderr, flush=True)
        token = ACTIVE.set(journal)
        try:
            yield
        except BaseException as error:
            journal.write("interrupted" if interrupted(error) else "failed")
            if journal.failed:
                error.add_note(
                    "Wi-Fi journal incomplete. Check the last observed state."
                )
            raise
        else:
            journal.write("returned")
            journal.require()
        finally:
            ACTIVE.reset(token)


def last_cycle(rows):
    """An earlier calibration shutdown says nothing about a later runtime."""
    cycle = None
    for row in rows:
        name = row.get("name")
        if name == "cycle":
            cycle = {
                "runtime": row["runtime"],
                "radio_stop": "unknown",
                "translation_off": "unknown",
                "dashboard_restored": "unknown",
            }
        elif cycle and row["kind"] in ("observed", "receipt"):
            if (
                name in ("stop", "stopped", "init_stop", "recovery")
                and row.get("stopped") == 1
            ):
                cycle["radio_stop"] = "observed"
            if (
                name in ("switch", "translation_off")
                and row.get("translation_off") is True
            ):
                cycle["translation_off"] = "observed"
            if name == "restored":
                cycle["dashboard_restored"] = "observed"
    return cycle


def inspect(path):
    """Report a complete prefix only. Never resolve an intent from a later stop."""
    import fcntl

    rows = []
    pending = {}
    damaged = active = False
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid != os.getuid()
        ):
            raise ValueError("Expected a private Wi-Fi journal")
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            active = True
        while line := stream.readline(1024):
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                damaged = True
                break
            if (
                not line.endswith(b"\n")
                or not valid(row, len(rows) + 1)
                or (rows and rows[-1]["kind"] in END)
                or (pending and row.get("name") == "cycle")
            ):
                damaged = True
                break
            if row["kind"] == "intent":
                if row["name"] in pending:
                    damaged = True
                    break
                pending[row["name"]] = row
            if row["kind"] == "receipt":
                if not matches(pending.get(row["name"]), row):
                    damaged = True
                    break
                del pending[row["name"]]
            rows.append(row)
    if not rows:
        raise ValueError("No complete Wi-Fi journal header")
    outcome = rows[-1]["kind"]
    if active:
        outcome = "active"
    elif damaged:
        outcome = "damaged"
    elif outcome not in END:
        outcome = "missing"
    return {
        "driver": outcome,
        "current_radio_state": "unknown",
        "last_cycle": last_cycle(rows),
        "dispatch_or_result_unknown": list(pending.values()),
        "damaged": damaged,
        "records": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    try:
        report = inspect(args.journal)
    except (OSError, ValueError):
        parser.error("Cannot read a private Wi-Fi job journal")
    print(json.dumps(report, indent=2))
    if report["driver"] != "returned" or report["dispatch_or_result_unknown"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
