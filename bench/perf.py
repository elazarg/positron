"""Small measurement primitives shared by the two M2 benchmark guests."""

from __future__ import annotations

import math
from pathlib import Path


def process_cpu_ns(pid: int) -> int:
    """Return scheduled CPU time summed across every thread in one process.

    Linux exposes nanosecond runtime as the first field of each task's
    ``schedstat`` file. QEMU uses one host thread per vCPU under MTTCG, so
    process ``stat`` alone is not an explicit enough measurement.
    """
    total = 0
    task_dir = Path("/proc") / str(pid) / "task"
    for path in task_dir.glob("*/schedstat"):
        try:
            fields = path.read_text(encoding="ascii").split()
        except FileNotFoundError:
            # A helper thread can disappear while the task directory is read.
            continue
        if not fields:
            raise RuntimeError(f"empty scheduler accounting file {path}")
        total += int(fields[0])
    return total


def nearest_rank(samples: list[int], percentile: float) -> int:
    """Return an observed sample using the defined nearest-rank convention."""
    if not samples:
        raise ValueError("a percentile needs at least one sample")
    if not 0 < percentile <= 100:
        raise ValueError("percentile must be in (0, 100]")
    ordered = sorted(samples)
    rank = math.ceil(percentile / 100 * len(ordered))
    return ordered[rank - 1]
