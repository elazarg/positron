"""Choosing a backend — the one place that knows which machines exist.

`harness/verbs/` is backend-agnostic by design (PLAN.md §1): the same eight
verbs drive QEMU's gdbstub at M0 and the real gate from M1 on. Something,
somewhere, still has to pick. It is here, and it is a dictionary lookup, not a
policy: the caller names a backend, or gets the default.

Spec syntax, deliberately shell-friendly::

    puppet                        the M0 workshop, defaults
    puppet:harts=2,mem=512        ... with a different machine
    puppet:kernel=build/gate/gate.elf     ... booting something at reset
    gate                          the real gate over its port (M1+)
    gate:kernel=build/gate/gate.elf,harts=4
    serial:path=/dev/ttyUSB0,baud=115200,timeout=30
                                    a physical gate (start before cold reset)
"""

from __future__ import annotations

from typing import Any

from ..verbs.api import Rig
from .machine import MachineConfig


def parse_spec(spec: str) -> tuple[str, dict[str, str]]:
    name, _, rest = spec.partition(":")
    opts: dict[str, str] = {}
    for item in rest.split(",") if rest else []:
        if not item:
            continue
        k, _, v = item.partition("=")
        opts[k.strip()] = v.strip()
    return name.strip() or "puppet", opts


def _machine_config(opts: dict[str, str], **over: Any) -> MachineConfig:
    kw: dict[str, Any] = {}
    if "harts" in opts:
        kw["harts"] = int(opts["harts"], 0)
    if "mem" in opts:
        kw["memory_mb"] = int(opts["mem"], 0)
    if "kernel" in opts:
        kw["kernel"] = opts["kernel"]
    if "icount" in opts:
        v = opts["icount"]
        kw["icount_shift"] = None if v in ("", "off", "none") else int(v, 0)
    if "qemu" in opts:
        kw["qemu"] = opts["qemu"]
    kw.update(over)
    return MachineConfig(**kw)


def open_rig(spec: str = "puppet", workdir: str | None = None, **over: Any) -> Rig:
    """Open a machine. The caller owns it and must `close()` it."""
    name, opts = parse_spec(spec)

    if name in ("puppet", "m0", "qemu"):
        from .puppet import PuppetConfig, PuppetRig

        cfg = PuppetConfig(
            machine=_machine_config(opts, **over),
            workdir=workdir,
            watchdog_s=float(opts["watchdog"]) if "watchdog" in opts else None,
        )
        return PuppetRig.launch(cfg)

    if name in ("gate", "m1"):
        from .gateport import GatePortConfig, GatePortRig

        cfg = GatePortConfig(
            machine=_machine_config(opts, **over),
            workdir=workdir,
            timeout=float(opts.get("timeout", 10.0)),
        )
        return GatePortRig.launch(cfg)

    if name in ("serial", "metal"):
        from .gateport import GatePortConfig, GatePortRig

        path = opts.get("path")
        if not path:
            raise ValueError(
                "the serial backend needs path=/dev/tty...; start it before "
                "cold-resetting the board"
            )
        cfg = GatePortConfig(
            workdir=workdir,
            serial_path=path,
            baud=int(opts.get("baud", "115200"), 0),
            timeout=float(opts.get("timeout", "30")),
        )
        return GatePortRig.launch(cfg)

    raise ValueError(
        f"unknown backend {name!r}. Known: puppet (M0 workshop), "
        "gate (QEMU gate), serial (physical gate)"
    )


BACKENDS = {
    "puppet": "QEMU's gdbstub standing in for the gate (M0). No route, no tick.",
    "gate": "the real machine-side stub over its port (M1+). All twelve verbs.",
    "serial": "the physical machine-side gate over a POSIX tty. All twelve verbs.",
}
