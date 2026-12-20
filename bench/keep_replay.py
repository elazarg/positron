"""Identical workload for CPython and Pyodide. No platform imports."""

from harness import counts
from harness.ganglion import Worker
from harness.keep import Keep
from harness.workspace import Snapshot, Workspace

DRAFT = "Éclair\n☀\n".encode()
EXPECTED = b"9 characters\n2 lines\n"


class Interrupted:
    """Hide the offer, then lose one reply after the underlying write."""

    def __init__(self, store):
        self.store = store
        self.online = True
        self.writes = self.reads = 0

    def probe(self):
        if not self.online:
            raise OSError("No observation")
        return self.store.probe()

    def put(self, number, data):
        self.writes += 1
        self.store.put(number, data)
        self.online = False
        raise TimeoutError("Injected loss after publication")

    def read(self, number):
        self.reads += 1
        return self.store.read(number)

    def close(self):
        self.store.close()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def replay(store, temporary=None):
    w = Workspace()
    log = []
    try:
        target = Interrupted(store)
        offer = w.attach("target", target)
        check(offer.head == 0 and offer.reopen, "Need a new reopenable store")
        allowed = ["target"]
        if temporary:
            short = w.attach("temporary", temporary)
            check(not short.reopen and short.head == 0, "Need temporary storage")
            # A matching revision that cannot outlive this tab must not win.
            previous = Keep(w, EXPECTED, ("temporary",)).advance()
            check(previous == Snapshot("temporary", 1, EXPECTED), "Missing control")
            allowed.insert(0, "temporary")

        target.online = False
        job = Keep(
            w,
            DRAFT,
            allowed,
            reopen=True,
            product=counts.REPORT,
            computations=(counts.local(),),
            record=log.append,
        )
        job.advance()
        check(
            job.status == "waiting" and not w.pending and not target.writes,
            "Claimed a result with no eligible store",
        )
        job.replace(Worker())
        target.online = True
        job.advance()
        check(
            job.status == "unknown"
            and w.pending == Snapshot("target", 1, EXPECTED, counts.REPORT),
            "Lost the pending effect",
        )
        stale = job.propose()
        job.replace(Worker())
        check(stale is not None and not job.apply(stale), "Retired proposal accepted")
        job.advance()
        check(job.status == "unknown" and w.pending, "Unobserved effect reported")
        target.online = True
        result = job.advance()
        check(
            result == Snapshot("target", 1, EXPECTED, counts.REPORT)
            and w.pending is None,
            "Unverified report",
        )
        check(target.writes == target.reads == 1, "Repeated publication or read")
        check(
            [d["operation"] for d in log]
            == ["wait", "compute", "append", "check", "check"],
            "Unexpected decisions",
        )
        return {
            "decisions": log,
            "writes": target.writes,
            "reads": target.reads,
            "stale_proposal_rejected": True,
            "max_bytes": offer.max_bytes,
            "matching_temporary_copy_excluded": temporary is not None,
        }
    finally:
        w.close()
