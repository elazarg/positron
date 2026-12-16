"""Two unscored QEMU boots with the same HTTP client, with and without renewals."""

import hashlib
import json
from pathlib import Path
import tempfile
import time

from bench import m2_service as service

COUNT = 1500
PERIOD_NS = 10_000_000


def trial(sustain):
    report = dict(sustain=sustain, exact_replies=0)

    def paced(client, _pid):
        start = time.perf_counter_ns()
        for slot in range(COUNT):
            delay = start + slot * PERIOD_NS - time.perf_counter_ns()
            if delay > 0:
                time.sleep(delay / 1e9)
            try:
                response = client.get()
            except TimeoutError:
                report["timeout_at_request"] = slot + 1
                raise
            if response.response != service.OK_RESPONSE:
                raise ValueError(f"Incorrect response at slot {slot}")
            report["exact_replies"] += 1
            report["last_reply_ns"] = time.perf_counter_ns() - start
            yield response

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            result = service.run(root / "run", root / "ledger.json", requests=COUNT,
                                 warmups=20, window=paced, sustain=sustain)
        except TimeoutError:
            if "timeout_at_request" not in report:
                raise
            report["completed"] = False
        else:
            report.update(completed=True, audit_passed=result["ok"], lease=result["lease"],
                          operator_commands=result["operator_commands_during_window"],
                          qemu_cpu_ns=result["qemu_cpu_ns"], elapsed_ns=result["elapsed_ns"])
    return report


def compare():
    hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
              for path in (service.GATE, service.DRIVER, service.HTTP)}
    return dict(physical=False, requests=COUNT, period_ns=PERIOD_NS, warmups=20,
                image_sha256=hashes, silent=trial(False), renewed=trial(True))


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
