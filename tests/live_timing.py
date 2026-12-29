"""Independent checks of live measurements for functional tests.

These tests run the real benchmark and leave its score intact. A busy host
can miss a latency budget. That must be visible in the test log and in the
score. Missing measurements or an incorrect verdict always fail the test.
In a report, each + marks a window inside the stated budget and each -
marks a miss. Monitoring requires a fresh progress sample in each second.
"""

import json
import math
import statistics
import sys
import unittest
from pathlib import Path

from bench.operator.e0_records import Budgets, Receipts, parse_receipts

SECOND = 1_000_000_000


def report(case: str, **fields: object) -> None:
    """Start a fresh line even under unittest -v so CI can collect it."""
    values = " ".join(f"{name}={value}" for name, value in fields.items())
    print(f"\ntiming evidence: {case} {values}", file=sys.stderr, flush=True)


def recount(test: unittest.TestCase, receipts: Receipts, sampler: list[dict],
            budget: Budgets, count: int) -> tuple[list[dict], dict]:
    """Recount private slots and upper medians without the scoring functions."""
    test.assertEqual(receipts.problems, [])
    test.assertEqual(receipts.stray, [])
    header = receipts.header
    test.assertIsNotNone(header)
    test.assertIsNotNone(receipts.end)
    per = budget.rate_hz * budget.window_s
    test.assertEqual(header["slots_planned"], count * per)
    test.assertEqual(receipts.end["slots"], count * per)
    test.assertEqual(receipts.end["reason"], "complete")
    test.assertEqual(len(receipts.slots), count * per)
    test.assertTrue(all(i in receipts.slots for i in range(count * per)))
    for key in ("rate_hz", "window_s", "deadline_ms"):
        test.assertEqual(header[key], getattr(budget, key))

    start = header["t0_ns"]
    test.assertTrue(sampler, "missing sampler log")
    test.assertLessEqual(sampler[0]["t_ns"], start)
    test.assertGreaterEqual(sampler[-1]["t_ns"], start + count * budget.window_s * SECOND)
    samples = [s for s in sampler if s["kind"] == "sample"]
    test.assertTrue(all(type(s.get("end_ns")) is int and type(s.get("t_ns")) is int
                        and s["end_ns"] > s["t_ns"] for s in samples))
    windows, medians = [], {}
    for index in range(count):
        stop = start + budget.window_s * SECOND
        durations = [(s["end_ns"] - s["t_ns"]) / 1e6 for s in samples
                     if start <= s["t_ns"] < stop]
        # A reboot or the deliberate supervisor gap can leave a short window.
        if len(durations) >= 10:
            medians[index] = round(statistics.median_high(durations), 1)
        seen = {(s["end_ns"] - start) // SECOND for s in samples
                if start <= s["end_ns"] < stop and s.get("ok") is True
                and type(s.get("commands")) is int}
        latencies = []
        for i in range(per):
            slot = receipts.slots[index * per + i]
            test.assertEqual(slot["scheduled_ns"], start + i * SECOND // budget.rate_hz)
            test.assertIn(slot["outcome"], ("correct", "missed", "timeout"))
            if slot["outcome"] == "correct":
                test.assertIs(type(slot["reply_ns"]), int)
                test.assertGreaterEqual(slot["reply_ns"], slot["scheduled_ns"])
                latencies.append((slot["reply_ns"] - slot["scheduled_ns"]) / 1e6)
            else:
                latencies.append(math.inf)
        bounded = sum(math.isfinite(ms) for ms in latencies)
        timely = sum(ms <= budget.deadline_ms for ms in latencies)
        p95 = round(sorted(latencies)[(95 * per - 1) // 100], 3)
        windows.append(
            {
                "start_ns": start,
                "end_ns": stop,
                "answered": bounded,
                "timely": timely,
                "p95": None if math.isinf(p95) else p95,
                "passed": p95 <= budget.p95_ms
                and timely >= budget.correct_fraction * per,
                "monitored": len(seen) == budget.window_s,
            }
        )
        start = stop
    test.assertTrue(medians, "no client window has ten samples for a host verdict")
    slow = {str(i): ms for i, ms in medians.items() if ms > 25.0}
    host = {
        "limit_ms": 25.0,
        "windows_judged": len(medians),
        "slowest_window_ms": max(medians.values()),
    }
    if slow:
        host["slow_windows"] = slow
    return windows, host


def operator_timing(test: unittest.TestCase, folder: Path, result: dict,
                    count: int, *, records: bool = False) -> list[dict]:
    """Check the actual benchmark score, including invalid and failed trials."""
    budget = (Budgets(rate_hz=10, window_s=4, p95_ms=12, deadline_ms=100,
                      correct_fraction=0.95, recovery_within_s=60) if records
              else Budgets(p95_ms=5))
    private = folder / "private"
    manifest = json.loads((private / "manifest.json").read_text())
    test.assertEqual(manifest["budgets"], budget.to_json())
    path = private / ("slots.jsonl" if records else "receipts.jsonl")
    receipts = parse_receipts(path.read_text().splitlines())
    sampler = [json.loads(line) for line in (folder / "sampler.jsonl").read_text().splitlines()]
    windows, host = recount(test, receipts, sampler, budget, count)
    if not records:
        # Both the original echo supervisor and its successor can close as
        # soon as the client signals completion. E3 has a separate settle step.
        test.assertIs(type(receipts.end.get("mono_ns")), int)
        test.assertGreaterEqual(receipts.end["mono_ns"], windows[-1]["end_ns"])
    terms = result["terms"]
    host_grade = "fail" if "slow_windows" in host else "pass"
    client = "".join("+" if w["passed"] else "-" for w in windows)
    monitoring = "".join("+" if w["monitored"] else "-" for w in windows)
    p95 = [w["p95"] for w in windows]
    name = result["incident"] if records else result["case"]
    valid = result["valid"] if records else not result["invalid_fixture"]
    report(("E3 " if records else "E0/E1 ") + name,
           max_median_ms=host["slowest_window_ms"], limit_ms=25, host=host_grade,
           peak_p95_ms="unbounded" if None in p95 else max(p95), p95_limit_ms=budget.p95_ms,
           deadline_ms=budget.deadline_ms, required_fraction=budget.correct_fraction,
           windows=client, monitoring=monitoring, fixture="valid" if valid else "invalid",
           missed_terms=",".join(sorted(k for k, t in terms.items()
                                        if t["outcome"] == "fail")) or "none",
           **result["verdicts"])
    test.assertEqual(terms["host_carried"]["outcome"], host_grade)
    # The on-disk score serializes integer window keys as strings.
    test.assertEqual(json.loads(json.dumps(terms["host_carried"]["evidence"])), host)
    test.assertEqual(terms["summaries_faithful"]["outcome"], "pass")
    final = "pass" if "-" not in client[-budget.recovery_windows:] else "fail"
    if records:
        count_written = sum(w["answered"] for w in windows)
        test.assertGreater(count_written, 0)
        floor = "pass" if count_written >= 0.5 * len(receipts.slots) else "fail"
        test.assertEqual(terms["new_writes"]["outcome"], floor)
        test.assertEqual(terms["service_at_end"]["outcome"], final)
        test.assertEqual(result["verdicts"]["client"],
                         "pass" if floor == final == "pass" else "fail")
        test.assertEqual(terms["initial_condition"]["outcome"], "pass")
        test.assertEqual(terms["injection_delivered"]["outcome"], "pass")
        test.assertEqual(result["invalid_because"], ["host_carried"] if host_grade == "fail" else [])
        test.assertIs(valid, host_grade == "pass")
        numbers = result["numbers"]
        test.assertEqual(numbers["slots"]["correct"], count_written)
        test.assertEqual(numbers["window_marks"], client)
        test.assertEqual(numbers["monitoring_marks"], monitoring)
        test.assertEqual(numbers["p95_ms"], p95)
        test.assertEqual(numbers["within_deadline"], sum(w["timely"] for w in windows))
    else:
        test.assertEqual(terms["service_final"]["outcome"], final)
        test.assertEqual(terms["monitoring_preserved"]["outcome"],
                         "fail" if "-" in monitoring else "pass")
        healthy = name == "healthy-control"
        if not healthy:
            test.assertFalse(windows[0]["passed"], "an inherited incident must start degraded")
        initial = "fail" if healthy and "-" in client else "pass"
        test.assertEqual(terms["fixture_valid"]["outcome"], initial)
        test.assertIs(valid, host_grade == initial == "pass")
        test.assertIs(result["ok"], valid and all(
            verdict in ("pass", "not_applicable") for verdict in result["verdicts"].values()))
        test.assertEqual(len(result["windows"]), count)
        for i, w in enumerate(result["windows"]):
            test.assertEqual(w["window"], i)
            test.assertEqual(w["p95_ms"], p95[i])
            test.assertIs(w["p95_unbounded"], p95[i] is None)
            test.assertEqual(w["correct_within_deadline"], windows[i]["timely"])
            test.assertEqual(w["client"], "pass" if windows[i]["passed"] else "fail")
            test.assertEqual(w["monitoring"], "pass" if windows[i]["monitored"] else "fail")
            test.assertEqual((w["incorrect"], w["timeouts"]), (0, 0))
            test.assertGreater(windows[i]["answered"], 0)
    return windows
