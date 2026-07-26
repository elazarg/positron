"""Backend drivers (PLAN.md §1).

M0's backend is QEMU driven through two sockets: `rsp` (the gdbstub — every
verb at M0 is an RSP operation) and `qmp` (the power switch).  `machine` owns
the emulator process that both attach to.  M1 adds `gateport` beside them,
speaking the real port protocol to real machine-side code; nothing above
`harness/verbs/` will notice the difference.
"""

from .machine import Machine, MachineConfig, MachineError
from .qmp import QmpClient, QmpError
from .rsp import (
    RegInfo,
    RspBusy,
    RspClient,
    RspError,
    RspTimeout,
    RspUnsupported,
    StopReply,
    hart_to_thread,
    thread_to_hart,
)

__all__ = [
    "Machine", "MachineConfig", "MachineError",
    "QmpClient", "QmpError",
    "RspClient", "RspError", "RspUnsupported", "RspTimeout", "RspBusy",
    "StopReply", "RegInfo", "hart_to_thread", "thread_to_hart",
]
