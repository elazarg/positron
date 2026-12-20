"""A single dashboard edit under the E0 supervisor's durable decision protocol."""

import hashlib
import hmac
import re
import secrets
import time

from bench.operator.e0_records import reconstruct, summary_state
from bench.operator.e0_supervisor import DecisionSupervisor
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render
from tools import touch_observer

RELEASES = {
    10: touch_observer.GEN10_SHA,
    11: touch_observer.GEN11_SHA,
    12: touch_observer.GEN12_SHA,
    13: touch_observer.GEN13_SHA,
}
MARKER = re.compile(r"HANDOFF [0-9A-F]{6}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def packet(key, intent):
    marker = intent["profile"]["marker"]
    stamp = intent["stamp"]
    if not MARKER.fullmatch(marker) or not re.fullmatch(
        r"[0-9]{2}:[0-9]{2}:[0-9]{2}", stamp
    ):
        raise ValueError("Unexpected log entry")
    body = render.field("LOG", stamp + " " + marker)
    return ble.encode(key, intent["base_revision"], 12, 9, body)


class ReceiverCheck:
    """The boot build is immutable for the life of a companion connection."""

    def __init__(self):
        self.receiver = None

    @staticmethod
    def connection(op):
        transport = getattr(op, "transport", None)
        return (
            op,
            transport,
            getattr(transport, "client", None),
            getattr(transport, "connections", None),
            op.retries,
        )

    def verify(self, op):
        if self.bound != self.connection(op):
            raise ValueError("Companion connection changed")

    async def identify(self, op):
        if self.receiver is None:
            self.bound = self.connection(op)
            self.receiver = await touch.receiver_report(op)
        self.verify(op)
        return self.receiver


async def sample(
    op,
    release,
    *,
    receivers=(touch_observer.SOURCE,),
    companion=None,
    compact=False,
    receiver_check=None,
):
    """Only SYNC reads. Reject a snapshot spanning a second writer's action."""
    if compact and companion is None:
        raise ValueError("Compact edit checks need a dashboard companion")
    if receiver_check is not None:
        if not compact:
            raise ValueError("Receiver reuse needs a compact companion check")
        receiver = await receiver_check.identify(op)
    else:
        receiver = await (touch.receiver_report(op) if compact else touch.identify(op))
    if receiver not in receivers:
        raise ValueError("Unexpected boot image")
    initial = op.state
    runtime = await (touch.active_revision(op) if compact else touch.revision(op))
    # Only the service receiver can keep a confirmed generation 13 in
    # the foreground. Match the specific signed service at both reads.
    if companion is not None and (
        receiver not in touch_observer.SERVICE_RECEIVERS
        or runtime["trial"] != 2
        or runtime["staged"]
        or not runtime["enabled"]
        or (runtime["generation"], runtime["digest"]) != companion
    ):
        raise ValueError("Expected the active dashboard companion")
    automatic = release is None
    if automatic:
        release = 13 if companion is not None else runtime["generation"]
        if release not in (12, 13):
            raise ValueError("Expected generation 12 or 13")
    if companion is not None and release != 13:
        raise ValueError("Expected the generation 13 foreground")
    if companion is None and (
        runtime["generation"] != release
        or runtime["digest"]
        != (
            touch_observer.dashboard_digest(receiver, 13)
            if release == 13
            else RELEASES[release]
        )
        or runtime["trial"]
        or runtime["staged"]
    ):
        raise ValueError(f"Expected the confirmed generation {release} dashboard")
    return await view(
        op,
        release,
        initial,
        automatic=automatic,
        compact=compact,
        receiver_check=receiver_check,
    )


async def view(op, release, initial, *, automatic, compact, receiver_check=None):
    """Read one stable frame after the caller has identified the active program."""
    if release >= 12 and await render.keyboard(op) != "dashboard":
        raise ValueError("Dashboard paused for local typing")
    details = None if compact else await render.details(op)
    status = await render.status(op)
    if receiver_check is not None:
        receiver_check.verify(op)
    if (
        not status["frames"]
        or status["received"]
        or (initial.next, initial.receipt) != (op.state.next, op.state.receipt)
    ):
        raise ValueError("Dashboard changing or not loaded")
    snapshot = {
        **({"generation": release} if automatic else {}),
        "next": op.state.next,
        "receipt_hash": digest(op.state.receipt),
        "frames": status["frames"],
        "edits": status["edits"],
    }
    if compact:
        return snapshot
    return {
        **snapshot,
        "windows": status["windows"],
        "polls_s": status["polls_s"],
        "flips": details["flips"],
        "performance": status["performance"],
        "precision_reports": details["precision_reports"],
    }


def classify(intent, current):
    """An unrelated action, changed layout or absent reading never authorizes a retry."""
    before = intent["baseline"]
    if current["frames"] != before["frames"]:
        return "conflict"
    if (
        current["next"] == intent["revision"]
        and current["receipt_hash"] == intent["expected_hash"]
        and current["edits"] == before["edits"] + 1
    ):
        return "applied"
    if all(current[k] == before[k] for k in ("next", "receipt_hash", "edits")):
        return "not_applied"
    return "conflict"


class DashboardSupervisor(DecisionSupervisor):
    """A fresh process owns each generation. Its successor can only inspect."""

    def __init__(self, journal, op, release=10):
        self.release = release
        self.op = op
        super().__init__(
            journal=journal,
            clock=time.monotonic_ns,
            transcript_seq=lambda: self.op.state.next,
        )
        self.hold = False
        if journal.records:
            if (
                journal.records[0].get("runtime") != RELEASES[release]
                or journal.records[0].get("receiver") != touch_observer.SOURCE
            ):
                raise ValueError("Journal is for another receiver or runtime")
            state = reconstruct(journal.records)
            if (
                len(state["order"]) != 1
                or state["fenced"]
                or state["ended"]
                or len(state["outstanding"]) != 1
            ):
                raise ValueError("No single outstanding edit")
            self.mission_id = state["mission"]
            self.boot = state["boot"]
            for name, value in summary_state(state).items():
                if name != "outstanding":
                    setattr(self, name, value)
            self.order = state["order"]
            self.hold = any(r["kind"] == "owner_hold" for r in journal.records)
            self._journal(
                "supervisor_start", cause="adopt", head_recovered=journal.head_recovered
            )
        else:
            self.mission_id = "map-" + secrets.token_hex(6)
            self.boot = secrets.token_hex(8)
            self._journal(
                "mission", runtime=RELEASES[release], receiver=touch_observer.SOURCE
            )
        self.generation += 1
        self._journal(
            "worker_start", generation=self.generation, policy="one-log-entry"
        )

    def owner_hold(self):
        self._journal("owner_hold", held=True, reason="test owner hold")
        self.hold = True

    def admit(self, marker, generation):
        if generation != self.generation:
            self._record_stale(
                generation,
                {"op": "log", "worker_generation": generation},
                digest(marker.encode()),
                "retired writer",
            )
            return False
        return (
            not self.fenced
            and not self.hold
            and not self.order
            and self.generation == 1
            and bool(MARKER.fullmatch(marker))
        )

    async def submit(self, marker):
        if not self.admit(marker, self.generation):
            raise ValueError("No authority for a new edit")
        before = await sample(self.op, self.release)
        if not self.admit(marker, self.generation):
            raise ValueError("Edit withdrawn during sample")
        self.revision = before["next"]
        if self.revision >= 0xFFFFFFFF or before["edits"] >= 0xFFFFFFFF:
            raise ValueError("Counter exhausted")
        self._journal("world", revision=self.revision, profile=None)
        stamp = time.strftime("%H:%M:%S", time.gmtime())
        profile = {"marker": marker}
        data = packet(
            self.op.key,
            {"profile": profile, "stamp": stamp, "base_revision": self.revision},
        )
        self._intent(
            decision=marker,
            actor="worker",
            generation=self.generation,
            purpose="log",
            profile=profile,
            of=None,
            extra={
                "baseline": before,
                "stamp": stamp,
                "expected_hash": digest(data[-16:]),
            },
        )
        try:
            # The only mutation. Losing the reply must not cause an automatic retry.
            reply = await self.op.transport.transfer(data)
            state = ble.decode(self.op.key, data, reply)
            if (
                state.rejected
                or state.next != self.revision + 1
                or state.receipt != data[-16:]
            ):
                raise ValueError("Unexpected acknowledgment")
        except (OSError, EOFError, ValueError):
            self._journal("effect", decision=marker, status="unknown")
            return False
        self._journal("effect", decision=marker, status="acked")
        return True

    async def settle(self, checkpoint):
        (marker,) = self.order
        entry = reconstruct(self.journal.records)["decisions"][marker]
        if entry["disposition"] or self.fenced:
            raise ValueError("Decision already closed or fenced")
        intent = entry["intent"]
        if not hmac.compare_digest(
            digest(packet(self.op.key, intent)[-16:]), intent["expected_hash"]
        ):
            raise ValueError("Session does not match the intent")
        current = await sample(self.op, self.release)
        result = classify(intent, current)
        changed = any(
            classify(intent, r["observed"]) != result for r in entry["readbacks"]
        )
        if (
            changed
            or result == "conflict"
            or (
                result == "not_applied"
                and (
                    any(e["status"] == "acked" for e in entry["effects"])
                    or any(r.get("matches_intent") for r in entry["readbacks"])
                )
            )
        ):
            self._fence(marker, "identity, receipt, counter or edit disagreement")
            raise ValueError("Cannot settle this edit")
        applied = result == "applied"
        self._journal(
            "readback",
            decision=marker,
            status="read",
            revision=current["next"],
            matches_intent=applied,
            observed=current,
        )
        checkpoint()
        self.decisions[marker]["state"] = result
        self.revision = current["next"]
        if applied:
            self.profile = intent["profile"]
        self._dispose(marker, "accepted" if applied else "never_happened", "supervisor")
        self._journal("end", supervisor=self.summary())
