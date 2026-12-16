"""The fixed facts of the three arms: CPUs and Linux command lines.

`PREDECLARATION.md` is the authority. The tuned command line is the one its
amendment records; changing it here after the scored run would describe a
different experiment.
"""

from __future__ import annotations

#: Efficiency cores of one type on the measuring host (see PREDECLARATION.md).
QEMU_CPUS = "6-10"
CLIENT_CPUS = "11"

#: Identical to bench/linux/run.py, the M2 baseline.
LINUX_STOCK = "console=ttyS0 earlycon=sbi rdinit=/server panic=-1 loglevel=5"

#: Set by amendment after calibration; None until then, and a tuned trial
#: without an explicit command line refuses to run.
LINUX_TUNED: str | None = (
    "console=ttyS0 rdinit=/server panic=-1 quiet nohlt positron.tune=s"
)

LINUX_COMMAND_LINES = {"linux": LINUX_STOCK, "linux-tuned": LINUX_TUNED}
