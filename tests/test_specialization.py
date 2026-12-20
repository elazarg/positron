"""The specialization scorer and decision rule, as pure functions.

Each scored term has a case that passes, a counterexample that changes the
verdict, and a case where the evidence is missing or the trial is invalid
and the verdict is undetermined. No emulator runs here.
"""

from __future__ import annotations

import copy
import contextlib
import gzip
import hashlib
import io
import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bench.specialization import run as R
from bench.specialization import score as S
from bench.specialization import simplicity as C
from bench.specialization import trial as T


def window(*, wall=1_000_000_000, foreign=0.0, wait=0.0, cpus=6):
    own = 400_000_000
    return {
        "wall_ns": wall,
        "reserved_busy_ns": own + int(foreign * wall * cpus),
        "own_cpu_ns": own,
        "client_wait_ns": int(wait * wall),
        "reserved_cpus": cpus,
    }


def workload(latency_ns: int, cpu_ns: int, *, requests=10, exact=True, tail=None):
    samples = [latency_ns] * requests
    if tail is not None:
        samples[-1] = tail
    return {
        "requests": requests,
        "latency_ns": samples,
        "qemu_cpu_ns": cpu_ns * requests,
        "responses_exact": exact,
        "wire": {"tx_bytes": 300 * requests, "rx_bytes": 400 * requests,
                 "tx_frames": 5 * requests, "rx_frames": 4 * requests},
    }


def trial(arm, block, *, latency=1_000_000, cpu=2_000_000, tail=None,
          attempt=0, status="ok", boot=3_000_000_000, ram=50 << 20):
    """A valid, successful trial. `tail` sets the largest sample, hence p99."""
    return {
        "arm": arm,
        "block": block,
        "attempt": attempt,
        "status": status,
        "failure": None if status == "ok" else "timed out",
        "host": {"wait_expired": False},
        "windows": {name: window() for name in ("boot", "sequential", "paced")},
        "workloads": {
            "sequential": workload(latency, cpu, tail=tail),
            "paced": workload(latency, cpu, tail=tail),
        },
        "boot_to_first_reply_ns": boot,
        "memory": {"guest_ram_bytes": ram, "qemu_peak_rss_bytes": ram * 2},
    }


def experiment(positron, linux, tuned, *, blocks=S.BLOCKS, jitter=0.02):
    """`blocks` complete blocks. Each arm is `(latency, cpu)` in ns.

    A small deterministic per-block factor common to the three arms stands
    in for host drift, and a per-arm one keeps the block ratios from being
    identical.
    """
    trials = []
    for block in range(blocks):
        drift = 1 + 0.1 * ((block % 5) - 2) / 2
        for index, (arm, (latency, cpu)) in enumerate(
            (("positron", positron), ("linux", linux), ("linux-tuned", tuned))
        ):
            wobble = 1 + jitter * (((block * (index + 3)) % 7) - 3) / 3
            trials.append(
                trial(
                    arm,
                    block,
                    latency=int(latency * drift * wobble),
                    cpu=int(cpu * drift * wobble),
                )
            )
    return trials


COUNTS_SMALL = {
    "positron": {"loaded_bytes_machine": 80_000,
                 "loaded_bytes_machine_construction": 9_000_000,
                 "executed_bytes_machine": 30_000},
    "linux": {"loaded_bytes_machine": 30_000_000,
              "loaded_bytes_machine_construction": 30_000_000,
              "executed_bytes_machine": 1_500_000},
    "linux-tuned": {"loaded_bytes_machine": 30_000_100,
                    "loaded_bytes_machine_construction": 30_000_100,
                    "executed_bytes_machine": 1_400_000},
}


class TestSchedule(unittest.TestCase):
    def test_is_fixed_and_interleaved(self) -> None:
        order = S.schedule()
        self.assertEqual(order, S.schedule())
        self.assertEqual(len(order), S.BLOCKS)
        for block in order:
            self.assertEqual(sorted(block), sorted(S.ARMS))
        firsts = {block[0] for block in order}
        self.assertEqual(firsts, set(S.ARMS), "every arm leads some block")
        self.assertNotEqual(order, S.schedule(seed=S.SCHEDULE_SEED + 1))

    def test_a_longer_schedule_continues_the_same_sequence(self) -> None:
        longer = S.schedule(S.MAX_BLOCKS_STARTED)
        self.assertEqual(len(longer), S.MAX_BLOCKS_STARTED)
        self.assertEqual(longer[: S.BLOCKS], S.schedule())


class TestTrialState(unittest.TestCase):
    def test_quiet_successful_trial_is_valid(self) -> None:
        self.assertEqual(S.trial_state(trial("linux", 0)), (S.VALID, []))

    def test_foreign_load_above_the_bound_invalidates(self) -> None:
        loaded = trial("linux", 0)
        loaded["windows"]["paced"] = window(foreign=S.FOREIGN_BOUND + 0.01)
        state, reasons = S.trial_state(loaded)
        self.assertEqual(state, S.INVALID)
        self.assertIn("paced", reasons[0])
        at_bound = trial("linux", 0)
        at_bound["windows"]["paced"] = window(foreign=S.FOREIGN_BOUND - 0.01)
        self.assertEqual(S.trial_state(at_bound)[0], S.VALID)

    def test_client_run_queue_wait_above_the_bound_invalidates(self) -> None:
        loaded = trial("positron", 0)
        loaded["windows"]["sequential"] = window(wait=S.CLIENT_WAIT_BOUND + 0.01)
        self.assertEqual(S.trial_state(loaded)[0], S.INVALID)
        loaded["windows"]["sequential"] = window(wait=S.CLIENT_WAIT_BOUND / 2)
        self.assertEqual(S.trial_state(loaded)[0], S.VALID)

    def test_boot_window_counts(self) -> None:
        loaded = trial("positron", 0)
        loaded["windows"]["boot"] = window(foreign=0.5)
        self.assertEqual(S.trial_state(loaded)[0], S.INVALID)

    def test_expired_wait_invalidates(self) -> None:
        waited = trial("linux", 0)
        waited["host"]["wait_expired"] = True
        self.assertEqual(S.trial_state(waited)[0], S.INVALID)

    def test_failure_is_kept_distinct_from_invalid(self) -> None:
        failed = trial("linux", 0, status="failed")
        self.assertEqual(S.trial_state(failed), (S.FAILED, ["timed out"]))
        # The same failure on a loaded host is the host's, not the arm's.
        failed["windows"]["boot"] = window(foreign=0.9)
        self.assertEqual(S.trial_state(failed)[0], S.INVALID)

    def test_failure_before_a_window_ran_is_still_a_failure(self) -> None:
        failed = trial("positron", 0, status="failed")
        del failed["windows"]["sequential"]
        del failed["windows"]["paced"]
        self.assertEqual(S.trial_state(failed)[0], S.FAILED)

    def test_missing_accounting_is_unknown_not_valid(self) -> None:
        for damage in ("drop-window", "drop-field", "zero-wall", "no-status"):
            with self.subTest(damage=damage):
                broken = trial("linux", 0)
                if damage == "drop-window":
                    del broken["windows"]["paced"]
                elif damage == "drop-field":
                    del broken["windows"]["boot"]["reserved_busy_ns"]
                elif damage == "zero-wall":
                    broken["windows"]["boot"]["wall_ns"] = 0
                else:
                    del broken["status"]
                self.assertEqual(S.trial_state(broken)[0], S.UNKNOWN)


class TestExcludedTrial(unittest.TestCase):
    REASON = "host affinity was changed by the operator during the trial"

    def test_an_excluded_trial_is_invalid_with_the_recorded_reason(self) -> None:
        item = trial("linux", 0)
        self.assertEqual(S.trial_state(item)[0], S.VALID)
        item["excluded"] = self.REASON
        self.assertEqual(S.trial_state(item), (S.INVALID, [self.REASON]))

    def test_exclusion_is_judged_before_failure_and_breaks_the_block(self) -> None:
        failed = trial("positron", 0, status="failed")
        failed["excluded"] = self.REASON
        self.assertEqual(S.trial_state(failed)[0], S.INVALID)
        block = [trial(arm, 0) for arm in S.ARMS]
        self.assertEqual(list(S.complete_blocks(block)), [0])
        block[1]["excluded"] = self.REASON
        self.assertEqual(list(S.complete_blocks(block)), [])

    def test_an_empty_or_malformed_mark_excludes_nothing(self) -> None:
        for mark in (None, "", False, 0, []):
            item = trial("linux", 0)
            item["excluded"] = mark
            self.assertEqual(S.trial_state(item)[0], S.VALID, mark)


class TestTrialMetrics(unittest.TestCase):
    def test_percentiles_and_cpu_come_from_the_samples(self) -> None:
        record = trial("linux", 0, latency=1000, cpu=5000, tail=9000)
        values = S.trial_metrics(record)
        self.assertEqual(values["sequential/p50_ns"], 1000)
        self.assertEqual(values["sequential/p99_ns"], 9000)
        self.assertEqual(values["sequential/max_ns"], 9000)
        self.assertEqual(values["paced/cpu_ns_per_request"], 5000)
        self.assertEqual(values["sequential/wire_bytes_per_request"], 700)
        self.assertEqual(values["sequential/wire_frames_per_request"], 9)
        self.assertEqual(values["boot_to_first_reply_ns"], 3_000_000_000)

    def test_inexact_or_short_windows_have_no_values(self) -> None:
        wrong = trial("linux", 0)
        wrong["workloads"]["sequential"]["responses_exact"] = False
        self.assertNotIn("sequential/p50_ns", S.trial_metrics(wrong))
        self.assertIn("paced/p50_ns", S.trial_metrics(wrong))
        short = trial("linux", 0)
        short["workloads"]["paced"]["latency_ns"].pop()
        self.assertNotIn("paced/p50_ns", S.trial_metrics(short))

    def test_missing_cpu_is_absent_not_zero(self) -> None:
        record = trial("linux", 0)
        del record["workloads"]["sequential"]["qemu_cpu_ns"]
        values = S.trial_metrics(record)
        self.assertIn("sequential/p50_ns", values)
        self.assertNotIn("sequential/cpu_ns_per_request", values)


class TestStatistics(unittest.TestCase):
    def test_interval_contains_the_geometric_mean_and_is_repeatable(self) -> None:
        ratios = [0.8, 0.9, 1.0, 1.1, 1.25, 0.95, 1.05, 0.85]
        low, high = S.bootstrap_interval(ratios)
        self.assertLess(low, S.geometric_mean(ratios))
        self.assertGreater(high, S.geometric_mean(ratios))
        self.assertEqual((low, high), S.bootstrap_interval(ratios))
        self.assertAlmostEqual(S.geometric_mean([0.5, 2.0]), 1.0)

    def test_interval_refuses_one_block(self) -> None:
        with self.assertRaises(ValueError):
            S.bootstrap_interval([1.2])

    def test_classes(self) -> None:
        self.assertEqual(S.classify(0.80, 0.95), ("better", False, True))
        self.assertEqual(S.classify(1.02, 1.30), ("worse", True, False))
        self.assertEqual(S.classify(0.97, 1.03), ("unresolved", True, True))
        self.assertEqual(S.classify(0.80, 1.03), ("unresolved", False, True))
        self.assertEqual(S.classify(0.97, 1.30), ("unresolved", True, False))
        self.assertEqual(S.classify(0.70, 1.40), ("unresolved", False, False))

    def test_ratios_are_paired_within_a_block(self) -> None:
        # Host drift of +-10% is common to a block and cancels in the ratio.
        complete = S.complete_blocks(
            experiment((1_200_000, 2_000_000), (1_000_000, 2_000_000),
                       (1_000_000, 2_000_000), jitter=0.0)
        )
        ratios, missing = S.block_ratios(complete, "sequential/p50_ns", "linux")
        self.assertEqual(missing, 0)
        self.assertEqual(len(ratios), S.BLOCKS)
        for ratio in ratios:
            self.assertAlmostEqual(ratio, 1.2, places=4)


class TestOverheadDecision(unittest.TestCase):
    def decide(self, trials):
        complete = S.complete_blocks(trials)
        comparisons = [
            S.compare(complete, key, arm)
            for arm in S.LINUX_ARMS
            for key in S.primary_keys()
        ]
        return S.overhead_decision(comparisons, len(complete))

    def test_faster_and_cheaper_than_both_does_not_fire(self) -> None:
        decision = self.decide(
            experiment((700_000, 1_400_000), (1_000_000, 2_000_000),
                       (900_000, 2_600_000))
        )
        self.assertEqual(decision["verdict"], S.DOES_NOT_FIRE)
        self.assertTrue(decision["per_arm"]["linux"]["beaten_by_positron"])

    def test_slower_and_dearer_than_one_arm_fires(self) -> None:
        # The counterexample: only POSITRON's numbers change.
        decision = self.decide(
            experiment((1_150_000, 2_600_000), (1_000_000, 2_000_000),
                       (900_000, 2_600_000))
        )
        self.assertEqual(decision["verdict"], S.FIRES)
        self.assertTrue(decision["per_arm"]["linux"]["fires"])
        self.assertEqual(decision["per_arm"]["linux"]["better"], [])

    def test_no_measurable_difference_fires(self) -> None:
        decision = self.decide(
            experiment((1_000_000, 2_000_000), (1_000_000, 2_000_000),
                       (1_000_000, 2_000_000), jitter=0.01)
        )
        self.assertEqual(decision["verdict"], S.FIRES)

    def test_beating_only_the_tuned_arm_still_fires(self) -> None:
        decision = self.decide(
            experiment((950_000, 2_100_000), (900_000, 1_000_000),
                       (1_200_000, 2_600_000))
        )
        self.assertEqual(decision["verdict"], S.FIRES)
        self.assertFalse(decision["per_arm"]["linux-tuned"]["fires"])

    def test_faster_but_dearer_is_a_trade_off(self) -> None:
        decision = self.decide(
            experiment((700_000, 3_000_000), (1_000_000, 2_000_000),
                       (900_000, 2_600_000))
        )
        self.assertEqual(decision["verdict"], S.UNDETERMINED)
        self.assertEqual(decision["label"], "trade-off")

    def test_wide_intervals_are_unresolved(self) -> None:
        trials = experiment((1_000_000, 2_000_000), (1_000_000, 2_000_000),
                            (1_000_000, 2_000_000))
        for record in trials:
            if record["arm"] == "positron":
                factor = 0.5 if record["block"] % 2 else 2.0
                for name in S.WORKLOADS:
                    samples = record["workloads"][name]["latency_ns"]
                    record["workloads"][name]["latency_ns"] = [
                        int(sample * factor) for sample in samples
                    ]
        decision = self.decide(trials)
        self.assertEqual(decision["verdict"], S.UNDETERMINED)
        self.assertEqual(decision["label"], "unresolved")

    def test_too_few_complete_blocks_is_undetermined(self) -> None:
        clear_loss = experiment((1_500_000, 3_000_000), (1_000_000, 2_000_000),
                                (900_000, 2_600_000))
        self.assertEqual(self.decide(clear_loss)["verdict"], S.FIRES)
        kept = [record for record in clear_loss
                if record["block"] < S.MIN_COMPLETE_BLOCKS - 1]
        decision = self.decide(kept)
        self.assertEqual(decision["verdict"], S.UNDETERMINED)
        self.assertEqual(decision["label"], "missing evidence")

    def test_invalid_and_failed_trials_do_not_score(self) -> None:
        for damage in ("invalid", "failed", "unknown"):
            with self.subTest(damage=damage):
                trials = experiment((1_500_000, 3_000_000), (1_000_000, 2_000_000),
                                    (900_000, 2_600_000))
                spoiled = 0
                for record in trials:
                    if record["arm"] == "linux" and record["block"] % 4 == 0:
                        spoiled += 1
                        if damage == "invalid":
                            record["windows"]["sequential"] = window(foreign=0.4)
                        elif damage == "failed":
                            record["status"] = "failed"
                        else:
                            del record["windows"]["boot"]
                self.assertEqual(len(S.complete_blocks(trials)), S.BLOCKS - spoiled)
                self.assertLess(S.BLOCKS - spoiled, S.MIN_COMPLETE_BLOCKS)
                self.assertEqual(self.decide(trials)["verdict"], S.UNDETERMINED)

    def test_a_valid_repeat_completes_the_block(self) -> None:
        trials = experiment((1_500_000, 3_000_000), (1_000_000, 2_000_000),
                            (900_000, 2_600_000))
        first = next(r for r in trials if r["arm"] == "linux" and r["block"] == 0)
        repeat = copy.deepcopy(first)
        repeat["attempt"] = 1
        first["windows"]["paced"] = window(foreign=0.4)
        self.assertNotIn(0, S.complete_blocks(trials))
        complete = S.complete_blocks(trials + [repeat])
        self.assertIn(0, complete)
        self.assertEqual(complete[0]["linux"]["attempt"], 1)

    def test_a_metric_missing_from_complete_blocks_is_undetermined(self) -> None:
        trials = experiment((1_500_000, 3_000_000), (1_000_000, 2_000_000),
                            (900_000, 2_600_000))
        for record in trials:
            if record["arm"] == "positron" and record["block"] == 3:
                del record["workloads"]["paced"]["qemu_cpu_ns"]
        decision = self.decide(trials)
        self.assertEqual(decision["verdict"], S.UNDETERMINED)
        self.assertTrue(any("paced/cpu_ns_per_request" in reason
                            for reason in decision["reasons"]))

    def test_an_absent_comparison_is_undetermined(self) -> None:
        complete = S.complete_blocks(
            experiment((1_500_000, 3_000_000), (1_000_000, 2_000_000),
                       (900_000, 2_600_000))
        )
        comparisons = [
            S.compare(complete, key, arm)
            for arm in S.LINUX_ARMS
            for key in S.primary_keys()
            if not (arm == "linux" and key == "paced/p99_ns")
        ]
        decision = S.overhead_decision(comparisons, len(complete))
        self.assertEqual(decision["verdict"], S.UNDETERMINED)


class TestSimplicityDecision(unittest.TestCase):
    def test_smaller_on_every_count_does_not_fire(self) -> None:
        decision = S.simplicity_decision(COUNTS_SMALL)
        self.assertEqual(decision["verdict"], S.DOES_NOT_FIRE)
        self.assertLess(decision["ratios"]["linux"]["loaded_bytes_machine"], 0.01)

    def test_no_count_smaller_by_half_fires(self) -> None:
        counts = copy.deepcopy(COUNTS_SMALL)
        counts["positron"] = {
            "loaded_bytes_machine": 20_000_000,
            "loaded_bytes_machine_construction": 45_000_000,
            "executed_bytes_machine": 900_000,
        }
        decision = S.simplicity_decision(counts)
        self.assertEqual(decision["verdict"], S.FIRES)

    def test_host_software_can_reverse_the_machine_count(self) -> None:
        # Small in the machine, large once the interpreter is counted.
        counts = copy.deepcopy(COUNTS_SMALL)
        counts["positron"]["loaded_bytes_machine_construction"] = 20_000_000
        decision = S.simplicity_decision(counts)
        self.assertEqual(decision["verdict"], S.UNDETERMINED)
        self.assertEqual(decision["label"], "the accountings disagree")

    def test_threshold_is_inclusive_at_one_half(self) -> None:
        counts = copy.deepcopy(COUNTS_SMALL)
        counts["positron"]["loaded_bytes_machine_construction"] = 15_000_000
        self.assertEqual(S.simplicity_decision(counts)["verdict"], S.DOES_NOT_FIRE)
        counts["positron"]["loaded_bytes_machine_construction"] = 15_000_051
        self.assertEqual(S.simplicity_decision(counts)["verdict"], S.UNDETERMINED)

    def test_a_missing_count_is_undetermined(self) -> None:
        for damage in ("absent", "none", "zero", "arm"):
            with self.subTest(damage=damage):
                counts = copy.deepcopy(COUNTS_SMALL)
                if damage == "absent":
                    del counts["linux"]["executed_bytes_machine"]
                elif damage == "none":
                    counts["positron"]["executed_bytes_machine"] = None
                elif damage == "zero":
                    counts["positron"]["loaded_bytes_machine"] = 0
                else:
                    del counts["linux-tuned"]
                decision = S.simplicity_decision(counts)
                self.assertEqual(decision["verdict"], S.UNDETERMINED)
                self.assertEqual(decision["label"], "missing evidence")


class TestCriterion(unittest.TestCase):
    def test_fires_only_when_both_fire(self) -> None:
        self.assertEqual(S.criterion_3(S.FIRES, S.FIRES), S.FIRES)
        self.assertEqual(S.criterion_3(S.FIRES, S.DOES_NOT_FIRE), S.DOES_NOT_FIRE)
        self.assertEqual(S.criterion_3(S.DOES_NOT_FIRE, S.FIRES), S.DOES_NOT_FIRE)
        self.assertEqual(S.criterion_3(S.FIRES, S.UNDETERMINED), S.UNDETERMINED)
        self.assertEqual(S.criterion_3(S.UNDETERMINED, S.UNDETERMINED), S.UNDETERMINED)
        self.assertEqual(
            S.criterion_3(S.UNDETERMINED, S.DOES_NOT_FIRE), S.DOES_NOT_FIRE
        )


class TestWholeScore(unittest.TestCase):
    def test_a_loss_on_overhead_with_a_smaller_image(self) -> None:
        trials = experiment((1_150_000, 2_600_000), (1_000_000, 2_000_000),
                            (900_000, 2_600_000), blocks=S.MIN_COMPLETE_BLOCKS)
        loaded = trial("linux", 0, attempt=1)
        loaded["windows"]["boot"] = window(foreign=0.3)
        result = S.score(trials + [loaded], COUNTS_SMALL)
        self.assertEqual(result["overhead"]["verdict"], S.FIRES)
        self.assertEqual(result["simplicity"]["verdict"], S.DOES_NOT_FIRE)
        self.assertEqual(result["criterion_3"], S.DOES_NOT_FIRE)
        self.assertEqual(result["census"]["linux"][S.INVALID], 1)
        self.assertEqual(len(result["complete_blocks"]), S.MIN_COMPLETE_BLOCKS)
        self.assertEqual(result["trials"], 3 * S.MIN_COMPLETE_BLOCKS + 1)
        spread = result["distributions"]["positron"]["sequential/p50_ns"]
        self.assertEqual(spread["n"], S.MIN_COMPLETE_BLOCKS)
        self.assertLessEqual(spread["min"], spread["median"])
        self.assertLessEqual(spread["median"], spread["max"])

    def test_no_trials_and_no_counts_is_undetermined_everywhere(self) -> None:
        result = S.score([], None)
        self.assertEqual(result["overhead"]["verdict"], S.UNDETERMINED)
        self.assertEqual(result["simplicity"]["verdict"], S.UNDETERMINED)
        self.assertEqual(result["criterion_3"], S.UNDETERMINED)


def elf64(segments=(), sections=()) -> bytes:
    """A minimal little-endian ELF64: only the headers the counters read."""
    phoff = 64
    shoff = phoff + 56 * len(segments)
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack(
        "<HHIQQQIHHHHHH", 2, 243, 1, 0, phoff, shoff, 0, 64, 56,
        len(segments), 64, len(sections), 0,
    )
    body = b"".join(
        struct.pack("<IIQQQQQQ", kind, 5, 0, paddr, paddr, filesz, memsz, 4096)
        for kind, paddr, filesz, memsz in segments
    ) + b"".join(
        struct.pack("<IIQQQQIIQQ", 0, kind, flags, 0, 0, size, 0, 0, 1, 0)
        for kind, flags, size in sections
    )
    return header + body


class TestSimplicityCounters(unittest.TestCase):
    def test_elf_loaded_bytes_are_file_bytes_of_load_segments(self) -> None:
        image = elf64(segments=[(1, 0x8000_0000, 100, 4096), (1, 0x8000_2000, 50, 50),
                                (4, 0, 999, 999)])
        self.assertEqual(C.elf_loaded_bytes(image), 150)
        self.assertEqual(
            [segment["paddr"] for segment in C.elf_load_segments(image)],
            [0x8000_0000, 0x8000_2000],
        )
        with self.assertRaises(ValueError):
            C.elf_loaded_bytes(b"MZ" + bytes(100))

    def test_module_bytes_exclude_bss_and_unallocated_sections(self) -> None:
        module = elf64(sections=[(1, 2, 64), (8, 2, 1000), (1, 0, 500), (1, 6, 16)])
        self.assertEqual(C.module_loaded_bytes(module), 80)

    def test_executed_bytes_count_each_address_once(self) -> None:
        log = [
            "----------------",
            "IN: ",
            "0x80000000:  00006297          auipc                   t0,6",
            "0x80000004:  8082              ret",
            "",
            "IN: ",
            "0x80000000:  00006297          auipc                   t0,6",
            "0xffffffff80001000:  0001              nop",
            "0x00010000:  00000073          ecall",
            "Trace 0: not an instruction line",
        ]
        seen = C.executed_instructions(log)
        self.assertEqual(seen, {0x8000_0000: 4, 0x8000_0004: 2,
                                0xFFFF_FFFF_8000_1000: 2, 0x1_0000: 4})
        result = C.classify_executed(seen, C.LINUX_REGIONS)
        self.assertEqual(result["executed_bytes"], 12)
        self.assertEqual(result["instructions"], 4)
        self.assertEqual(result["by_region"]["OpenSBI (M-mode, physical)"], 6)
        self.assertEqual(result["by_region"]["kernel image"], 2)
        self.assertEqual(result["by_region"]["user: /server"], 4)
        self.assertEqual(result["by_region"]["elsewhere"], 0)
        self.assertEqual(
            C.classify_executed(seen, [])["by_region"], {"elsewhere": 12}
        )

    def test_lock_packages(self) -> None:
        lock = (
            'version = 4\n\n[[package]]\nname = "http"\nversion = "0.1.0"\n'
            'dependencies = [\n "smoltcp",\n]\n\n[[package]]\n'
            'name = "smoltcp"\nversion = "0.13.1"\nsource = "registry"\n'
        )
        self.assertEqual(C.lock_packages(lock),
                         [("http", "0.1.0"), ("smoltcp", "0.13.1")])

    def test_construction_totals_count_an_extension_once(self) -> None:
        probe = {
            "ok": True,
            "python": "3.14.4",
            "modules": [
                {"name": "bench.m2_service", "kind": "repository", "bytes": 1000,
                 "path": "bench/m2_service.py"},
                {"name": "json", "kind": "standard library", "bytes": 300,
                 "path": "__init__.py"},
                {"name": "_hashlib", "kind": "extension", "bytes": 64,
                 "path": "_hashlib.so"},
                {"name": "sys", "kind": "built into the interpreter"},
            ],
            "executable_mappings": [{"file": "python3.14", "bytes": 7000},
                                    {"file": "_hashlib.so", "bytes": 64}],
        }
        summary = C.summarize_construction(probe)
        self.assertEqual(summary["total_bytes"], 1000 + 300 + 7000 + 64)
        self.assertEqual(summary["repository_modules"], [("bench/m2_service.py", 1000)])
        with self.assertRaises(RuntimeError):
            C.summarize_construction(probe | {"ok": False})


class TestTranslationReceipt(unittest.TestCase):
    block = b"----------------\nIN: \n0x00001000:  0001              nop\n\n"
    service = (b"----------------\nIN: \n0x80000000:  00006297          auipc\n"
               b"0x80000004:  8082              ret\n0x80000006:  0001              nop\n\n")

    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.out / "instrumented" / "instrumented-positron"
        self.regions = [("reset ROM", 0x1000, 0x2000), ("gate", 0x80000000, 0x80000004),
                        ("virtio-net", 0x80000004, 0x80000006), ("http", 0x80000006, 0x80000008)]
        self.log = self.block + self.service + self.block
        self.write_trial("positron", self.log)

    def write_trial(self, arm, raw):
        folder = self.out / "instrumented" / f"instrumented-{arm}"
        folder.mkdir(parents=True, exist_ok=True)
        workload = dict(requests=20, responses_exact=True, latency_ns=[1] * 20)
        trial = dict(arm=arm, status="ok", phase="instrumented", first_reply_exact=True,
                     host={"translation_log": True}, warmup=workload,
                     workloads={"sequential": workload, "paced": workload},
                     translation_receipt=dict(log_bytes=len(raw),
                                              log_sha256="sha256:" + hashlib.sha256(raw).hexdigest()))
        (folder / "trial.json").write_text(json.dumps(trial))
        (folder / "in_asm.log.gz").write_bytes(gzip.compress(raw))
        return folder

    def test_whole_block_removed_after_runner_exit_is_detected(self):
        result = C.recount("positron", self.directory, self.regions)
        self.assertEqual((result["instructions"], result["executed_bytes"]), (4, 10))
        self.assertEqual(result["requests_served"], 60)
        (self.directory / "in_asm.log.gz").write_bytes(gzip.compress(self.block + self.service))
        with self.assertRaisesRegex(ValueError, "differs from the trial"):
            C.recount("positron", self.directory, self.regions)

    def test_partial_or_empty_capture_fails_even_with_matching_digest(self):
        for broken in (b"", self.log[:-1], self.log[:-18], self.block, self.service,
                       self.log.replace(b"0001", b"00001"), self.log.replace(b"0x8", b"bad")):
            with self.subTest(log=broken), self.assertRaises(ValueError):
                self.write_trial("positron", broken)
                C.recount("positron", self.directory, self.regions)

    def test_incomplete_workload_does_not_claim_sixty_replies(self):
        path = self.directory / "trial.json"
        trial = json.loads(path.read_bytes())
        trial["workloads"]["paced"]["latency_ns"].pop()
        path.write_text(json.dumps(trial))
        with self.assertRaisesRegex(ValueError, "paced"):
            C.recount("positron", self.directory, self.regions)

    def test_recount_after_publication_rejects_a_changed_count(self):
        (self.out / "trials").mkdir()
        (self.out / "manifest.json").write_text('{"finished_utc": "test"}')
        report = {"counts": {}, "arms": {}}
        for arm in ("positron", "linux", "linux-tuned"):
            regions = self.regions if arm == "positron" else [
                self.regions[0], ("kernel image", 0x80000000, 0x80000006), ("user: /server", 0x80000006, 0x80000008)]
            folder = self.write_trial(arm, self.log)
            measured = C.recount(arm, folder, regions)
            counts = {"executed_bytes_machine": measured["executed_bytes"]}
            report["arms"][arm] = {"executed": measured, "counts": counts}
            report["counts"][arm] = counts
        (self.out / "simplicity.json").write_text(json.dumps(report))
        args = SimpleNamespace(out=self.out, dest=self.out / "published", tuning=None)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.cmd_publish(args), 0)
        self.assertEqual(R._verified_simplicity(args.dest), report)
        report["counts"]["linux"]["executed_bytes_machine"] = 1
        (args.dest / "simplicity.json").write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "counts differ"):
            R._verified_simplicity(args.dest)

    def test_legacy_archive_is_not_rewritten_or_treated_as_a_recount(self):
        old = C.REPO / "bench/results/specialization-v1"
        shutil.copyfile(old / "simplicity.json", self.out / "simplicity.json")
        recorded = self.out / "score.json"
        recorded.write_bytes(b"historical")
        with contextlib.redirect_stdout(io.StringIO()) as text, contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(R.cmd_score(SimpleNamespace(out=self.out)), 1)
        self.assertIn("lacks retained translation inputs", log.getvalue())
        self.assertIn("simplicity: **undetermined**", text.getvalue())
        self.assertEqual(recorded.read_bytes(), b"historical")
        self.assertFalse((self.out / "tables.md").exists())


class FakeCable:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.sent = []

    def recv(self, length):
        chunk = self.chunks.pop(0)
        assert len(chunk) <= length
        return chunk

    def sendall(self, data):
        self.sent.append(data)

    def gettimeout(self):
        return 3.0


class TestClientAccounting(unittest.TestCase):
    def test_frames_are_counted_across_arbitrary_reads(self) -> None:
        first = (60).to_bytes(4, "big") + bytes(60)
        second = (1514).to_bytes(4, "big") + bytes(1514)
        stream = first + second
        cable = FakeCable([stream[:2], stream[2:4], stream[4:70], stream[70:]])
        wire = T.CountingSocket(cable)
        for length in (2, 2, 66, 2000):
            wire.recv(length)
        self.assertEqual(wire.counts(), {"tx_frames": 0, "tx_bytes": 0,
                                         "rx_frames": 2, "rx_bytes": 1574})
        wire.sendall((42).to_bytes(4, "big") + bytes(42))
        self.assertEqual(wire.counts()["tx_frames"], 1)
        self.assertEqual(wire.counts()["tx_bytes"], 42)
        self.assertEqual(wire.gettimeout(), 3.0)

    def test_cpu_list(self) -> None:
        self.assertEqual(T.cpu_list("6-10"), [6, 7, 8, 9, 10])
        self.assertEqual(T.cpu_list("11"), [11])
        self.assertEqual(T.cpu_list("4,6-7"), [4, 6, 7])

    def test_window_subtracts_snapshots_and_feeds_the_validity_rule(self) -> None:
        host = T.Host([6, 7, 8, 9, 10], [11])
        before = {"t": 0, "busy": 0, "qemu": 100, "qemu_clock": 100,
                  "client": 10, "client_wait": 0}
        after = {"t": 1_000_000_000, "busy": 1_500_000_000, "qemu": 700_000_100,
                 "qemu_clock": 700_000_100, "client": 100_000_010,
                 "client_wait": 5_000_000}
        window = host.window(before, after)
        self.assertEqual(window["qemu_cpu_ns"], 700_000_000)
        self.assertEqual(window["own_cpu_ns"], 800_000_000)
        self.assertEqual(window["reserved_cpus"], 6)
        fractions = S.window_fractions(window)
        self.assertAlmostEqual(fractions["foreign"], 0.7 / 6, places=6)
        self.assertAlmostEqual(fractions["client_wait"], 0.005)


class TestTables(unittest.TestCase):
    def test_tables_state_the_decision_and_every_arm(self) -> None:
        result = S.score(
            experiment((1_150_000, 2_600_000), (1_000_000, 2_000_000),
                       (900_000, 2_600_000), blocks=S.MIN_COMPLETE_BLOCKS),
            COUNTS_SMALL,
        )
        text = R.tables(result)
        self.assertIn("overhead: **fires**", text)
        self.assertIn("simplicity: **does-not-fire**", text)
        self.assertIn("criterion 3 as written: **does-not-fire**", text)
        for arm in S.ARMS:
            self.assertIn(f"`{arm}`", text)
        self.assertIn("sequential/p50_ns | primary", text)
        self.assertIn("boot_to_first_reply_ns | reported", text)


class TestThreadTable(unittest.TestCase):
    def with_threads(self, arm, block, shares, *, foreign=0.0):
        item = trial(arm, block)
        for name in S.WORKLOADS:
            item["windows"][name] = window(foreign=foreign)
            wall = item["windows"][name]["wall_ns"]
            item["windows"][name]["qemu_thread_cpu_ns"] = {
                thread: int(share * wall) for thread, share in shares.items()
            }
        return item

    def test_the_median_share_of_each_thread_is_reported_per_arm(self) -> None:
        trials = [
            self.with_threads("positron", block, {"CPU 1/TCG": share, "CPU 3/TCG": 0.0})
            for block, share in enumerate((0.90, 1.00, 0.98))
        ] + [self.with_threads("linux", 0, {"CPU 0/TCG": 0.25})]
        text = R.thread_table(trials)
        self.assertIn("| `positron` | sequential | none | 0.98 | 0.00 |", text)
        self.assertIn("| `linux` | paced | 0.25 | none | none |", text)

    def test_an_invalid_trial_does_not_move_the_median(self) -> None:
        trials = [
            self.with_threads("linux", 0, {"CPU 0/TCG": 0.25}),
            self.with_threads("linux", 1, {"CPU 0/TCG": 0.99}, foreign=0.5),
        ]
        self.assertEqual(S.trial_state(trials[1])[0], S.INVALID)
        self.assertIn("| `linux` | sequential | 0.25 |", R.thread_table(trials))

    def test_trials_without_thread_records_yield_no_data(self) -> None:
        self.assertIn("No data.", R.thread_table([trial("linux", 0)]))
        self.assertIn("No data.", R.thread_table([]))


class TestTuningSelection(unittest.TestCase):
    def test_lowest_median_wins_and_missing_medians_do_not_compete(self) -> None:
        self.assertEqual(R.select_tuning({"A": 900.0, "B": 700.0, "C": None}), "B")
        self.assertEqual(R.select_tuning({"A": 900.0, "B": 950.0}), "A")
        self.assertIsNone(R.select_tuning({"A": None, "B": None}))
        self.assertIsNone(R.select_tuning({}))

    def test_candidates_differ_and_extend_one_command_line(self) -> None:
        names = [name for name, _options in R.TUNE_STAGE_1]
        options = [text for _name, text in R.TUNE_STAGE_1]
        self.assertEqual(len(set(names)), len(names))
        self.assertEqual(len(set(options)), len(options))
        self.assertEqual(R._with_letter("nohlt", "m"), "nohlt positron.tune=m")
        self.assertEqual(
            R._with_letter("isolcpus=2 positron.tune=s,a2", "m"),
            "isolcpus=2 positron.tune=s,a2,m",
        )


class TestScheduleExecution(unittest.TestCase):
    """The scored loop with a stand-in for the trial process."""

    def setUp(self) -> None:
        import argparse
        import json
        from unittest import mock

        from bench.specialization import arms

        self.json = json
        self.out = Path(tempfile.mkdtemp(prefix="spec-loop-"))
        self.addCleanup(shutil.rmtree, self.out, True)
        self.launched: list[tuple[int, str, int]] = []
        original = S.schedule

        def launch(arm, workdir, *, block, attempt, phase, **_ignored):
            self.launched.append((block, arm, attempt))
            record = trial(arm, block, attempt=attempt)
            record["phase"] = phase
            # Block 1: Linux is loaded twice, then quiet. Block 2: POSITRON
            # is loaded every time. Block 0: the tuned arm fails outright.
            if (block, arm) == (1, "linux") and attempt < 2:
                record["windows"]["paced"] = window(foreign=0.5)
            if (block, arm) == (2, "positron"):
                record["windows"]["boot"] = window(wait=0.5)
            if (block, arm) == (0, "linux-tuned"):
                record["status"] = "failed"
                record["failure"] = "QEMU exited"
            workdir.mkdir(parents=True, exist_ok=True)
            (workdir / "trial.json").write_text(json.dumps(record))
            return record

        for patcher in (
            mock.patch.object(R, "launch", launch),
            mock.patch.object(R, "wait_for_quiet_host",
                              lambda patience: {"waited_s": 0.0, "quiet": True}),
            mock.patch.object(R, "provenance",
                              lambda: {"commit": "abc", "dirty": []}),
            mock.patch.object(S, "schedule", lambda blocks=None: original(blocks=3)),
            mock.patch.object(arms, "LINUX_TUNED", "console=ttyS0"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.args = argparse.Namespace(out=self.out, allow_dirty=False, patience=0.0,
                                       rehearsal_blocks=0)

    def test_invalid_trials_repeat_at_the_end_of_their_block_and_nothing_else_does(self) -> None:
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.cmd_scored(self.args), 0)
        order = S.schedule()
        expected = []
        for block, arms_in_block in enumerate(order):
            expected += [(block, arm, 0) for arm in arms_in_block]
            if block == 1:
                expected += [(1, "linux", 1), (1, "linux", 2)]
            if block == 2:
                expected += [(2, "positron", attempt)
                             for attempt in range(1, S.MAX_REPEATS + 1)]
        self.assertEqual(self.launched, expected)
        manifest = self.json.loads((self.out / "manifest.json").read_text())
        self.assertEqual(
            [(item["block"], item["arm"], item["attempt"]) for item in manifest["executed"]],
            expected,
        )
        states = {(item["block"], item["arm"], item["attempt"]): item["state"]
                  for item in manifest["executed"]}
        self.assertEqual(states[(0, "linux-tuned", 0)], S.FAILED)
        self.assertEqual(states[(1, "linux", 1)], S.INVALID)
        self.assertEqual(states[(1, "linux", 2)], S.VALID)
        self.assertEqual(states[(2, "positron", S.MAX_REPEATS)], S.INVALID)
        self.assertNotIn((2, "positron", S.MAX_REPEATS + 1), states)
        # Every attempt keeps its record; only block 1 is complete.
        trials = R.load_trials(self.out / "trials")
        self.assertEqual(len(trials), len(expected))
        self.assertEqual(sorted(S.complete_blocks(trials)), [1])
        self.assertEqual(S.census(trials)["positron"][S.INVALID], S.MAX_REPEATS + 1)

        self.assertFalse(manifest["rehearsal"])
        self.assertIn("finished_utc", manifest)

        # Running again re-reads the records and starts nothing.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.cmd_scored(self.args), 0)
        self.assertEqual(self.launched, expected)

    def exclude(self, *directories, reason="host affinity was changed") -> None:
        (self.out / R.EXCLUSIONS).write_text(self.json.dumps(
            {"reason": reason, "directories": list(directories)}))

    def test_an_excluded_trial_is_replaced_by_a_later_block_not_repeated(self) -> None:
        import contextlib
        import io
        from unittest import mock

        # Two complete blocks are wanted. Block 0 never completes (a failure),
        # so blocks 1 and 2 would do if block 2's POSITRON were quiet.
        with mock.patch.object(S, "BLOCKS", 1):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.cmd_scored(self.args), 0)
        before = list(self.launched)
        self.assertEqual({block for block, _arm, _attempt in before}, {0, 1})
        # Block 1 was complete. Exclude its valid tuned trial and resume.
        self.exclude("b01-linux-tuned-a0")
        trials = R.load_trials(self.out / "trials")
        self.assertEqual(list(S.complete_blocks(trials)), [])
        with mock.patch.object(S, "BLOCKS", 1):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.cmd_scored(self.args), 0)
        after = self.launched[len(before):]
        # Nothing in block 1 ran again; the schedule went on to block 2.
        self.assertTrue(after)
        self.assertEqual({block for block, _arm, _attempt in after}, {2})
        # The record on disk still says what was measured.
        on_disk = self.json.loads(
            (self.out / "trials" / "b01-linux-tuned-a0" / "trial.json").read_text())
        self.assertNotIn("excluded", on_disk)

    def test_without_an_exclusion_the_same_resume_runs_nothing(self) -> None:
        import contextlib
        import io
        from unittest import mock

        with mock.patch.object(S, "BLOCKS", 1):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.cmd_scored(self.args), 0)
                before = list(self.launched)
                self.assertEqual(R.cmd_scored(self.args), 0)
        self.assertEqual(self.launched, before)

    def test_an_exclusion_without_a_reason_or_a_record_is_refused(self) -> None:
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.cmd_scored(self.args), 0)
        self.exclude("b01-linux-a0", reason=" ")
        with self.assertRaises(ValueError):
            R.load_trials(self.out / "trials")
        self.exclude("b77-linux-a0")
        with self.assertRaises(ValueError):
            R.load_trials(self.out / "trials")
        (self.out / R.EXCLUSIONS).write_text(self.json.dumps(
            {"reason": "x", "directories": []}))
        with self.assertRaises(ValueError):
            R.load_trials(self.out / "trials")

    def test_a_run_continues_from_another_commit_only_as_a_deviation(self) -> None:
        import contextlib
        import io
        from unittest import mock

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(R.cmd_scored(self.args), 0)
            with mock.patch.object(R, "provenance", lambda: {"commit": "def", "dirty": []}):
                self.assertEqual(R.cmd_scored(self.args), 2)
                self.args.resume_after_deviation = True
                self.assertEqual(R.cmd_scored(self.args), 0)
        manifest = self.json.loads((self.out / "manifest.json").read_text())
        self.assertEqual(manifest["provenance"]["commit"], "abc")
        self.assertEqual(manifest["resumed_at_commits"][0]["commit"], "def")
        self.assertIn("finished_utc", manifest)

    def test_the_run_stops_when_enough_blocks_are_complete(self) -> None:
        import contextlib
        import io
        from unittest import mock

        with mock.patch.object(S, "BLOCKS", 1):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(R.cmd_scored(self.args), 0)
        # Block 0 is incomplete (a failure), block 1 completes, block 2 never starts.
        self.assertEqual({block for block, _arm, _attempt in self.launched}, {0, 1})

    def test_a_rehearsal_is_marked_and_cannot_be_published(self) -> None:
        import argparse
        import contextlib
        import io

        self.args.rehearsal_blocks = 1
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.cmd_scored(self.args), 0)
        manifest = self.json.loads((self.out / "manifest.json").read_text())
        self.assertTrue(manifest["rehearsal"])
        self.assertEqual({item["block"] for item in manifest["executed"]}, {0})
        publish = argparse.Namespace(out=self.out, dest=self.out / "published",
                                     tuning=None)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(R.cmd_publish(publish), 2)
        self.assertFalse((self.out / "published").exists())

    def test_a_run_refuses_uncommitted_changes_and_an_unset_tuned_arm(self) -> None:
        import contextlib
        import io
        from unittest import mock

        from bench.specialization import arms

        with mock.patch.object(R, "provenance",
                               lambda: {"commit": "abc", "dirty": [" M bench/x.py"]}):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(R.cmd_scored(self.args), 2)
        with mock.patch.object(arms, "LINUX_TUNED", None):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(R.cmd_scored(self.args), 2)
        self.assertEqual(self.launched, [])


def _linux_inputs_cached() -> bool:
    from bench.linux import build

    return all(path.exists() for path in (build.KERNEL, build.OPENSBI,
                                         build.DEBIAN_INITRD))


def _compiler_available() -> bool:
    from bench.linux import build

    try:
        build._tool("clang")
        build._tool("rust-lld")
    except (RuntimeError, OSError):
        return False
    return True


@unittest.skipUnless(_linux_inputs_cached() and _compiler_available(),
                     "pinned Linux inputs or a compiler are not available")
class TestTunedImage(unittest.TestCase):
    def test_tuned_build_leaves_the_m2_image_unchanged(self) -> None:
        from bench.linux import build

        build.build(download=False)
        before = (build.SERVER.read_bytes(), build.INITRAMFS.read_bytes())
        tuned = build.build_tuned()
        self.assertEqual(before, (build.SERVER.read_bytes(), build.INITRAMFS.read_bytes()))
        stock = build._newc_files(gzip.decompress(build.INITRAMFS.read_bytes()))
        files = build._newc_files(gzip.decompress(tuned["initramfs"].read_bytes()))
        self.assertEqual(set(files), set(stock))
        self.assertNotEqual(files["server"], stock["server"])
        for name in files:
            if name.startswith("modules/"):
                self.assertEqual(files[name], stock[name], name)
        first = tuned["initramfs"].read_bytes()
        self.assertEqual(build.build_tuned()["initramfs"].read_bytes(), first)


def _emulator_fixture() -> str | None:
    """Why a live trial cannot run here, or None."""
    from bench import m2_service
    from bench.linux import build

    if os.environ.get("POSITRON_NO_QEMU"):
        return "POSITRON_NO_QEMU is set"
    if shutil.which("qemu-system-riscv64") is None or shutil.which("taskset") is None:
        return "qemu-system-riscv64 or taskset is not installed"
    wanted = (m2_service.GATE, m2_service.DRIVER, m2_service.HTTP, build.KERNEL,
              build.OPENSBI, build.INITRAMFS, build.TUNED_INITRAMFS)
    missing = [path.name for path in wanted if not path.exists()]
    if missing:
        return f"not built: {missing}"
    return None


@unittest.skipIf(_emulator_fixture(), _emulator_fixture() or "")
class TestLiveTrial(unittest.TestCase):
    """One short boot per arm through the real trial code.

    Nothing here depends on speed. The step timeouts are the trial's own
    (30 s to connect, 240 s for Linux to be ready, 3 s per request), and a
    busy host may make the trial invalid under the load rule, which is an
    accepted outcome: the assertions are about what was recorded.
    """

    COUNTS = (3, 6, 4)
    TUNED = ("console=ttyS0 rdinit=/server panic=-1 quiet isolcpus=2 "
             "positron.tune=s,a2,i1,m")

    def trial(self, arm: str, command_line: str | None = None) -> dict:
        cpus = ",".join(str(cpu) for cpu in sorted(os.sched_getaffinity(0)))
        directory = Path(tempfile.mkdtemp(prefix="spec-test-"))
        self.addCleanup(shutil.rmtree, directory, True)
        return T.run_trial(
            arm, directory / "t", block=0, attempt=0, phase="calibration",
            command_line=command_line, counts=self.COUNTS, qemu_cpus=cpus,
            client_cpus=cpus, wait=False, ready_timeout=240.0,
        )

    def check(self, record: dict) -> None:
        self.assertEqual(record["status"], "ok", record.get("failure"))
        state, reasons = S.trial_state(record)
        self.assertIn(state, (S.VALID, S.INVALID), reasons)
        self.assertEqual(set(record["windows"]), {"boot", "sequential", "paced"})
        for name, count in (("sequential", self.COUNTS[1]), ("paced", self.COUNTS[2])):
            window = record["workloads"][name]
            self.assertEqual(len(window["latency_ns"]), count)
            self.assertTrue(all(sample > 0 for sample in window["latency_ns"]))
            self.assertTrue(window["responses_exact"])
            self.assertGreater(window["qemu_cpu_ns"], 0)
            self.assertGreaterEqual(window["wire"]["tx_frames"], 4 * count)
            self.assertGreaterEqual(window["wire"]["rx_frames"], 3 * count)
        self.assertEqual(len(record["workloads"]["paced"]["late_ns"]), self.COUNTS[2])
        self.assertEqual(len(record["warmup"]["latency_ns"]), self.COUNTS[0])
        self.assertGreater(record["boot_to_first_reply_ns"], 0)
        self.assertGreater(record["memory"]["guest_ram_bytes"], 0)
        self.assertEqual(record["memory"]["guest_ram_mapping_bytes"], 1 << 30)
        self.assertEqual(record["host"]["qemu_accelerators"], ["tcg"])
        self.assertEqual(
            T.cpu_list(record["qemu_affinity"][0]), sorted(os.sched_getaffinity(0))
        )
        values = S.trial_metrics(record)
        for key in S.primary_keys():
            self.assertIn(key, values)

    def test_positron_arm(self) -> None:
        record = self.trial("positron")
        self.check(record)
        self.assertEqual(record["operator_commands_during_windows"], 0)
        self.assertTrue(all(record["positron"]["checks"].values()))

    def test_linux_arm_uses_the_m2_command_line(self) -> None:
        from bench.linux import run as m2_linux
        from bench.specialization import arms

        record = self.trial("linux")
        self.check(record)
        self.assertEqual(record["linux"]["command_line"], arms.LINUX_STOCK)
        source = Path(m2_linux.__file__).read_text(encoding="utf-8")
        for word in arms.LINUX_STOCK.split():
            self.assertIn(word, source)

    def test_tuned_arm_reads_its_settings_back(self) -> None:
        record = self.trial("linux-tuned", self.TUNED)
        self.check(record)
        lines = record["linux"]["console_tune_lines"]
        for expected in ("POSITRON_TUNE NIC interrupt: 2", "POSITRON_TUNE isolated: 2",
                         "POSITRON_TUNE server affinity: 0x4",
                         "POSITRON_TUNE loop: spin", "POSITRON_TUNE send: MSG_MORE"):
            self.assertIn(expected, lines)

    def test_a_tuned_trial_without_a_command_line_fails_closed(self) -> None:
        from bench.specialization import arms

        from unittest import mock

        with mock.patch.dict(arms.LINUX_COMMAND_LINES, {"linux-tuned": None}):
            with self.assertRaisesRegex(ValueError, "has no command line"):
                self.trial("linux-tuned")


if __name__ == "__main__":
    unittest.main()
