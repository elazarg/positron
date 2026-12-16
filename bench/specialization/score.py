"""Score the specialization benchmark from recorded trials.

Every function here is pure: it takes trial records (the dictionaries that
`trial.py` writes) or counts and returns a value. Nothing reads a clock, a
file or a process. The rules are the ones in `PREDECLARATION.md`; the
constants below are its numbers and are not parameters of the experiment.

A missing measurement is never a pass and never a loss. A trial whose
accounting is absent has unknown validity and is not scored; a comparison
with no data makes its verdict undetermined.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

POSITRON = "positron"
LINUX_ARMS = ("linux", "linux-tuned")
ARMS = (POSITRON,) + LINUX_ARMS
WORKLOADS = ("sequential", "paced")
PRIMARY_METRICS = ("p50_ns", "p99_ns", "cpu_ns_per_request")
REPORTED_METRICS = (
    "mean_ns",
    "p95_ns",
    "max_ns",
    "wire_bytes_per_request",
    "wire_frames_per_request",
)
TRIAL_METRICS = ("boot_to_first_reply_ns", "guest_ram_bytes", "qemu_peak_rss_bytes")

SCHEDULE_SEED = 20261216
#: Complete blocks wanted, and the fewest that allow a decisive verdict.
BLOCKS = 30
MIN_COMPLETE_BLOCKS = 24
#: Amendment 1 (before any scored trial): on a host shared with other
#: emulators an invalid trial is repeated up to five times, not two, and the
#: schedule continues past block 30, from the same generator, until 30 blocks
#: are complete or 60 have been started.
MAX_REPEATS = 5
MAX_BLOCKS_STARTED = 60

FOREIGN_BOUND = 0.10
CLIENT_WAIT_BOUND = 0.02

BOOTSTRAP_SEED = 3
BOOTSTRAP_RESAMPLES = 10_000
INTERVAL = 0.95
MARGIN = 1.05

SIMPLICITY_METRICS = (
    "loaded_bytes_machine",
    "loaded_bytes_machine_construction",
    "executed_bytes_machine",
)
SIMPLICITY_BETTER = 0.5
SIMPLICITY_WORSE = 2.0

FIRES = "fires"
DOES_NOT_FIRE = "does-not-fire"
UNDETERMINED = "undetermined"

VALID = "valid"
INVALID = "invalid"
FAILED = "failed"
UNKNOWN = "unknown"


# -- schedule ---------------------------------------------------------------


def schedule(blocks: int = BLOCKS, seed: int = SCHEDULE_SEED) -> list[list[str]]:
    """The predeclared order of arms: one shuffle per block, in block order."""
    generator = random.Random(seed)
    order = []
    for _block in range(blocks):
        arms = list(ARMS)
        generator.shuffle(arms)
        order.append(arms)
    return order


# -- per-trial values -------------------------------------------------------


def nearest_rank(samples: list[int], percentile: float) -> int:
    if not samples:
        raise ValueError("a percentile needs at least one sample")
    ordered = sorted(samples)
    rank = math.ceil(percentile / 100 * len(ordered))
    return ordered[max(rank, 1) - 1]


def window_fractions(window: dict | None) -> dict | None:
    """Foreign CPU and client run-queue wait as fractions of one window.

    Returns None when any input is absent or the window has no duration:
    the load during that window is then unknown.
    """
    if not isinstance(window, dict):
        return None
    try:
        wall = window["wall_ns"]
        busy = window["reserved_busy_ns"]
        own = window["own_cpu_ns"]
        waited = window["client_wait_ns"]
        cpus = window["reserved_cpus"]
    except KeyError:
        return None
    values = (wall, busy, own, waited, cpus)
    if any(not isinstance(value, (int, float)) or isinstance(value, bool) for value in values):
        return None
    if wall <= 0 or cpus <= 0:
        return None
    return {
        "foreign": max(0.0, busy - own) / (wall * cpus),
        "client_wait": waited / wall,
    }


def trial_state(trial: dict) -> tuple[str, list[str]]:
    """Classify one trial as valid, invalid, failed or unknown, with reasons.

    Validity is judged first, as predeclared: a trial that is both loaded
    and failed is invalid, so that a failure caused by the host is repeated
    and not charged to the arm.
    """
    excluded = trial.get("excluded")
    if isinstance(excluded, str) and excluded:
        # A recorded deviation: the run's exclusion list names this trial for
        # a host event the accounting above cannot see. The list is drawn up
        # from timestamps, never from measured values, and is published.
        return INVALID, [excluded]
    reasons: list[str] = []
    unknown: list[str] = []
    host = trial.get("host") or {}
    if host.get("wait_expired") is True:
        reasons.append("reserved CPUs stayed busy for the whole pre-trial wait")
    windows = trial.get("windows")
    status = trial.get("status")
    expected = ("boot",) + WORKLOADS
    for name in expected:
        fractions = window_fractions((windows or {}).get(name))
        if fractions is None:
            unknown.append(f"{name}: host accounting missing")
            continue
        if fractions["foreign"] > FOREIGN_BOUND:
            reasons.append(
                f"{name}: foreign CPU {fractions['foreign']:.3f} of the reserved "
                f"CPUs exceeds {FOREIGN_BOUND}"
            )
        if fractions["client_wait"] > CLIENT_WAIT_BOUND:
            reasons.append(
                f"{name}: client waited {fractions['client_wait']:.3f} of the "
                f"window on a run queue, above {CLIENT_WAIT_BOUND}"
            )
    if reasons:
        return INVALID, reasons
    if status == "failed":
        return FAILED, [str(trial.get("failure") or "the arm did not complete")]
    if status != "ok":
        return UNKNOWN, ["no status recorded"]
    if unknown:
        return UNKNOWN, unknown
    return VALID, []


def trial_metrics(trial: dict) -> dict[str, float]:
    """Every scored or reported value of one trial, keyed `workload/metric`.

    A value that cannot be computed from the record is left out. It is not
    replaced by zero.
    """
    out: dict[str, float] = {}
    workloads = trial.get("workloads") or {}
    for name in WORKLOADS:
        record = workloads.get(name)
        if not isinstance(record, dict):
            continue
        samples = record.get("latency_ns")
        requests = record.get("requests")
        if (
            isinstance(samples, list)
            and samples
            and isinstance(requests, int)
            and requests == len(samples)
            and record.get("responses_exact") is True
        ):
            out[f"{name}/p50_ns"] = nearest_rank(samples, 50)
            out[f"{name}/p95_ns"] = nearest_rank(samples, 95)
            out[f"{name}/p99_ns"] = nearest_rank(samples, 99)
            out[f"{name}/max_ns"] = max(samples)
            out[f"{name}/mean_ns"] = sum(samples) / len(samples)
            cpu = record.get("qemu_cpu_ns")
            if isinstance(cpu, int) and cpu > 0:
                out[f"{name}/cpu_ns_per_request"] = cpu / requests
            wire = record.get("wire")
            if isinstance(wire, dict) and all(
                isinstance(wire.get(key), int)
                for key in ("tx_bytes", "rx_bytes", "tx_frames", "rx_frames")
            ):
                out[f"{name}/wire_bytes_per_request"] = (
                    wire["tx_bytes"] + wire["rx_bytes"]
                ) / requests
                out[f"{name}/wire_frames_per_request"] = (
                    wire["tx_frames"] + wire["rx_frames"]
                ) / requests
    boot = trial.get("boot_to_first_reply_ns")
    if isinstance(boot, int) and boot > 0:
        out["boot_to_first_reply_ns"] = boot
    memory = trial.get("memory") or {}
    if isinstance(memory.get("guest_ram_bytes"), int):
        out["guest_ram_bytes"] = memory["guest_ram_bytes"]
    if isinstance(memory.get("qemu_peak_rss_bytes"), int):
        out["qemu_peak_rss_bytes"] = memory["qemu_peak_rss_bytes"]
    return out


def metric_keys() -> list[str]:
    keys = [
        f"{workload}/{metric}"
        for workload in WORKLOADS
        for metric in PRIMARY_METRICS + REPORTED_METRICS
    ]
    return keys + list(TRIAL_METRICS)


def primary_keys() -> list[str]:
    return [f"{workload}/{metric}" for workload in WORKLOADS for metric in PRIMARY_METRICS]


# -- blocks -----------------------------------------------------------------


def blocks_of(trials: list[dict]) -> dict[int, dict[str, dict]]:
    """Group the valid trials by block: at most one per arm, the earliest."""
    out: dict[int, dict[str, dict]] = {}
    ordered = sorted(trials, key=lambda trial: (trial.get("block", -1), trial.get("attempt", 0)))
    for trial in ordered:
        block = trial.get("block")
        arm = trial.get("arm")
        if not isinstance(block, int) or isinstance(block, bool) or arm not in ARMS:
            continue
        if trial_state(trial)[0] != VALID:
            continue
        out.setdefault(block, {}).setdefault(arm, trial)
    return out


def complete_blocks(trials: list[dict]) -> dict[int, dict[str, dict]]:
    return {
        block: arms
        for block, arms in sorted(blocks_of(trials).items())
        if all(arm in arms for arm in ARMS)
    }


def census(trials: list[dict]) -> dict:
    """Count trials by arm and state. Published so nothing dropped is hidden."""
    counts = {arm: {VALID: 0, INVALID: 0, FAILED: 0, UNKNOWN: 0} for arm in ARMS}
    for trial in trials:
        arm = trial.get("arm")
        if arm in counts:
            counts[arm][trial_state(trial)[0]] += 1
    return counts


# -- statistics -------------------------------------------------------------


def geometric_mean(values: list[float]) -> float:
    if not values or any(value <= 0 for value in values):
        raise ValueError("a geometric mean needs positive values")
    return math.exp(sum(math.log(value) for value in values) / len(values))


def bootstrap_interval(
    ratios: list[float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
    level: float = INTERVAL,
) -> tuple[float, float]:
    """Percentile bootstrap interval for the geometric mean of block ratios."""
    if len(ratios) < 2:
        raise ValueError("an interval needs at least two blocks")
    logs = [math.log(ratio) for ratio in ratios]
    count = len(logs)
    generator = random.Random(seed)
    means = sorted(
        sum(generator.choices(logs, k=count)) / count for _ in range(resamples)
    )
    tail = (1 - level) / 2
    low = means[max(0, math.floor(tail * resamples))]
    high = means[min(resamples - 1, math.ceil((1 - tail) * resamples) - 1)]
    return math.exp(low), math.exp(high)


@dataclass(frozen=True)
class Comparison:
    """POSITRON over one Linux arm on one metric, across complete blocks."""

    key: str
    linux_arm: str
    blocks: int
    missing: int
    ratio: float | None
    low: float | None
    high: float | None
    outcome: str  # better | worse | unresolved | no-data
    excludes_benefit: bool
    excludes_cost: bool

    def to_json(self) -> dict:
        return {
            "key": self.key,
            "linux_arm": self.linux_arm,
            "blocks": self.blocks,
            "missing": self.missing,
            "ratio": self.ratio,
            "low": self.low,
            "high": self.high,
            "outcome": self.outcome,
            "excludes_benefit": self.excludes_benefit,
            "excludes_cost": self.excludes_cost,
        }


def classify(low: float, high: float) -> tuple[str, bool, bool]:
    if high < 1.0:
        return "better", False, True
    if low > 1.0:
        return "worse", True, False
    return "unresolved", low >= 1 / MARGIN, high <= MARGIN


def block_ratios(
    complete: dict[int, dict[str, dict]], key: str, linux_arm: str
) -> tuple[list[float], int]:
    """One ratio per complete block, and the number of blocks without one."""
    ratios: list[float] = []
    missing = 0
    for _block, arms in sorted(complete.items()):
        ours = trial_metrics(arms[POSITRON]).get(key)
        theirs = trial_metrics(arms[linux_arm]).get(key)
        if ours is None or theirs is None or ours <= 0 or theirs <= 0:
            missing += 1
            continue
        ratios.append(ours / theirs)
    return ratios, missing


def compare(
    complete: dict[int, dict[str, dict]], key: str, linux_arm: str
) -> Comparison:
    ratios, missing = block_ratios(complete, key, linux_arm)
    if len(ratios) < 2:
        return Comparison(key, linux_arm, len(ratios), missing, None, None, None,
                          "no-data", False, False)
    low, high = bootstrap_interval(ratios)
    outcome, excludes_benefit, excludes_cost = classify(low, high)
    return Comparison(
        key,
        linux_arm,
        len(ratios),
        missing,
        geometric_mean(ratios),
        low,
        high,
        outcome,
        excludes_benefit,
        excludes_cost,
    )


# -- decisions --------------------------------------------------------------


def _arm_fires(comparisons: list[Comparison]) -> bool:
    return all(
        item.outcome == "worse"
        or (item.outcome == "unresolved" and item.excludes_benefit)
        for item in comparisons
    )


def _arm_beaten(comparisons: list[Comparison]) -> bool:
    """POSITRON beats this arm: on each workload one better, the rest no cost."""
    for workload in WORKLOADS:
        mine = [item for item in comparisons if item.key.startswith(workload + "/")]
        if not mine or not any(item.outcome == "better" for item in mine):
            return False
        if any(
            item.outcome != "better"
            and not (item.outcome == "unresolved" and item.excludes_cost)
            for item in mine
        ):
            return False
    return True


def overhead_decision(
    comparisons: list[Comparison], complete_block_count: int
) -> dict:
    """Apply the predeclared overhead rule to the twelve primary comparisons."""
    by_arm = {
        arm: [item for item in comparisons if item.linux_arm == arm]
        for arm in LINUX_ARMS
    }
    wanted = set(primary_keys())
    reasons: list[str] = []
    if complete_block_count < MIN_COMPLETE_BLOCKS:
        reasons.append(
            f"{complete_block_count} complete blocks, fewer than {MIN_COMPLETE_BLOCKS}"
        )
    for arm, items in by_arm.items():
        have = {item.key for item in items}
        for key in sorted(wanted - have):
            reasons.append(f"{arm}: no comparison for {key}")
        for item in items:
            if item.key not in wanted:
                continue
            if item.outcome == "no-data":
                reasons.append(f"{arm}: no data for {item.key}")
            elif item.missing:
                reasons.append(
                    f"{arm}: {item.missing} complete blocks lack {item.key}"
                )
    per_arm = {}
    for arm, items in by_arm.items():
        primary = [item for item in items if item.key in wanted]
        per_arm[arm] = {
            "better": sorted(item.key for item in primary if item.outcome == "better"),
            "worse": sorted(item.key for item in primary if item.outcome == "worse"),
            "unresolved": sorted(
                item.key for item in primary if item.outcome == "unresolved"
            ),
            "fires": bool(primary) and not reasons and _arm_fires(primary),
            "beaten_by_positron": bool(primary) and not reasons and _arm_beaten(primary),
        }
    if reasons:
        return {"verdict": UNDETERMINED, "label": "missing evidence",
                "reasons": reasons, "per_arm": per_arm}
    firing = [arm for arm in LINUX_ARMS if per_arm[arm]["fires"]]
    if firing:
        return {
            "verdict": FIRES,
            "label": "no benefit over " + ", ".join(firing),
            "reasons": [
                f"against {arm} no primary comparison is better and each is "
                "worse or excludes a benefit"
                for arm in firing
            ],
            "per_arm": per_arm,
        }
    if all(per_arm[arm]["beaten_by_positron"] for arm in LINUX_ARMS):
        return {
            "verdict": DOES_NOT_FIRE,
            "label": "benefit over every Linux arm on each workload",
            "reasons": [],
            "per_arm": per_arm,
        }
    closest = min(
        LINUX_ARMS,
        key=lambda arm: (len(per_arm[arm]["better"]), -len(per_arm[arm]["worse"])),
    )
    trade_off = bool(per_arm[closest]["better"]) and bool(per_arm[closest]["worse"])
    return {
        "verdict": UNDETERMINED,
        "label": "trade-off" if trade_off else "unresolved",
        "reasons": [
            f"against {closest}: better on {per_arm[closest]['better'] or 'nothing'}, "
            f"worse on {per_arm[closest]['worse'] or 'nothing'}, unresolved on "
            f"{per_arm[closest]['unresolved'] or 'nothing'}"
        ],
        "per_arm": per_arm,
    }


def simplicity_decision(counts: dict) -> dict:
    """Apply the predeclared simplicity rule to per-arm counts.

    `counts[arm][metric]` is a positive integer. An absent or non-positive
    count is missing evidence.
    """
    reasons: list[str] = []
    ratios: dict[str, dict[str, float]] = {}
    for arm in ARMS:
        for metric in SIMPLICITY_METRICS:
            value = (counts.get(arm) or {}).get(metric)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                reasons.append(f"{arm}: no count for {metric}")
    if reasons:
        return {"verdict": UNDETERMINED, "label": "missing evidence",
                "reasons": reasons, "ratios": ratios}
    better: dict[str, list[str]] = {}
    for arm in LINUX_ARMS:
        ratios[arm] = {
            metric: counts[POSITRON][metric] / counts[arm][metric]
            for metric in SIMPLICITY_METRICS
        }
        better[arm] = [
            metric
            for metric in SIMPLICITY_METRICS
            if ratios[arm][metric] <= SIMPLICITY_BETTER
        ]
    firing = [arm for arm in LINUX_ARMS if not better[arm]]
    if firing:
        return {
            "verdict": FIRES,
            "label": "not smaller than " + ", ".join(firing),
            "reasons": [
                f"against {arm} no count is at or below {SIMPLICITY_BETTER} of Linux's"
                for arm in firing
            ],
            "ratios": ratios,
        }
    if all(len(better[arm]) == len(SIMPLICITY_METRICS) for arm in LINUX_ARMS):
        return {
            "verdict": DOES_NOT_FIRE,
            "label": "smaller by every count under both accountings",
            "reasons": [],
            "ratios": ratios,
        }
    return {
        "verdict": UNDETERMINED,
        "label": "the accountings disagree",
        "reasons": [
            f"against {arm}: at or below {SIMPLICITY_BETTER} on {better[arm]}, not on "
            f"{[m for m in SIMPLICITY_METRICS if m not in better[arm]]}"
            for arm in LINUX_ARMS
        ],
        "ratios": ratios,
    }


def criterion_3(overhead: str, simplicity: str) -> str:
    """Criterion 3 as written: it fires only if neither respect shows a benefit."""
    if overhead == DOES_NOT_FIRE or simplicity == DOES_NOT_FIRE:
        return DOES_NOT_FIRE
    if overhead == FIRES and simplicity == FIRES:
        return FIRES
    return UNDETERMINED


# -- the whole score --------------------------------------------------------


def quartiles(values: list[float]) -> dict:
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "min": ordered[0],
        "q1": nearest_rank(ordered, 25),
        "median": nearest_rank(ordered, 50),
        "q3": nearest_rank(ordered, 75),
        "max": ordered[-1],
    }


def distributions(complete: dict[int, dict[str, dict]]) -> dict:
    """Spread across boots of every metric, per arm, over complete blocks."""
    out: dict[str, dict[str, dict]] = {}
    for arm in ARMS:
        out[arm] = {}
        for key in metric_keys():
            values = [
                value
                for value in (
                    trial_metrics(arms[arm]).get(key) for arms in complete.values()
                )
                if value is not None
            ]
            if values:
                out[arm][key] = quartiles(values) | {"per_boot": values}
    return out


def score(trials: list[dict], simplicity_counts: dict | None) -> dict:
    """Everything the report needs, from the scored trials and the counts."""
    complete = complete_blocks(trials)
    comparisons = [
        compare(complete, key, arm) for arm in LINUX_ARMS for key in metric_keys()
    ]
    primary = [item for item in comparisons if item.key in set(primary_keys())]
    overhead = overhead_decision(primary, len(complete))
    simplicity = simplicity_decision(simplicity_counts or {})
    states = [
        {
            "block": trial.get("block"),
            "attempt": trial.get("attempt"),
            "arm": trial.get("arm"),
            "state": trial_state(trial)[0],
            "reasons": trial_state(trial)[1],
        }
        for trial in trials
    ]
    return {
        "schema": "specialization-score-v1",
        "trials": len(trials),
        "census": census(trials),
        "trial_states": states,
        "complete_blocks": sorted(complete),
        "distributions": distributions(complete),
        "comparisons": [item.to_json() for item in comparisons],
        "overhead": overhead,
        "simplicity": simplicity,
        "criterion_3": criterion_3(overhead["verdict"], simplicity["verdict"]),
    }
