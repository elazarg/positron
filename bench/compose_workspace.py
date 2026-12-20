"""Exercise an unchanged decision worker with a new output and storage goal."""

import hashlib
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from bench.keep_workspace import Interrupted, check, witness
from harness import counts, ganglion
from harness.keep import Keep
from harness.workspace import Workspace
from harness.worlds.native.service import StatsClient

ROOT = Path(__file__).resolve().parents[1]
COUNTER = ROOT / "worlds/native/counter.py"
DRAFT = "Éclair\n☀\n".encode()
# Independent oracle. Éclair is six Unicode scalars. Include both line feeds.
EXPECTED = b"9 characters\n2 lines\n"


def exercise(path, case):
    w = Workspace()
    log = []
    try:
        client = StatsClient([sys.executable, COUNTER])
        w.statistics.attach("service", client)
        initial = client.seq
        service = counts.attached(w.statistics)
        ready = case != "store-first"

        def attempt(draft):
            result = service.compute(draft)
            if case == "lost-count":
                raise TimeoutError("Injected loss after count")
            return result

        offered = replace(
            service, available=lambda n: ready and service.available(n), compute=attempt
        )
        single = case == "count-only"
        if not single:
            store = Interrupted(path)
            w.attach("reports", store)
            store.online = case != "counter-first"
        sources = (offered, counts.local()) if case == "lost-count" else (offered,)
        job = Keep(
            w,
            DRAFT,
            None if single else ("reports",),
            product=counts.REPORT,
            computations=sources,
            record=log.append,
        )
        result = job.advance()
        if single:
            check(result == EXPECTED and w.pending is None, "Wrong count")
            check(client.seq == initial + 1, "Expected external count")
            return {"case": case, "decisions": log, "external_calls": 1, "writes": 0}
        if case in ("counter-first", "store-first"):
            check(
                job.status == "waiting" and client.seq == initial and not store.writes,
                "Acted without a complete route",
            )
            ready = store.online = True
            job.advance()
        check(
            job.status == "unknown" and store.writes == 1, "Missing interrupted write"
        )
        # The verified derived bytes must suffice from here onward.
        attempts = client.seq - initial
        check(attempts == 1, "Recomputed external result")
        w.statistics.close()
        job.replace(ganglion.Worker())
        store.online = True
        result = job.advance()
        external = witness(path, EXPECTED)
        check(
            result.data == EXPECTED
            and external["match"]
            and store.writes == store.reads == 1,
            "Missing or duplicate report",
        )
        return {
            "case": case,
            "decisions": log,
            "external_calls": attempts,
            "writes": store.writes,
            "reads": store.reads,
            "second_process": external,
        }
    finally:
        w.close()


def run(tmp):
    frozen = json.loads((ROOT / "bench/results/workspace/keep.json").read_text())
    digest = hashlib.sha256(Path(ganglion.__file__).read_bytes()).hexdigest()
    check(digest == frozen["worker_sha256"], "Decision worker changed")
    return {
        "worker_sha256": digest,
        "cases": [
            exercise(tmp / case, case)
            for case in ("count-only", "counter-first", "store-first", "lost-count")
        ],
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)), indent=2))
