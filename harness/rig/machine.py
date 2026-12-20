"""The QEMU process — and only that.

PLAN.md §1 calls the M0 rig "the permanent workshop": it is never thrown away,
because DESIGN.md §5.3 requires a scratch emulator for testing reflexes before
they touch the live machine.  So this module owns the bench, not the work:
launching, power-cycling and killing one emulated machine, and handing out the
two cables attached to it (`rsp`, `qmp`).  It contains no verb, no notion of a
hart's purpose, and no policy.  Anything that decides *what to do* with the
machine belongs above it.

Three things here are worth more than they look:

* **`stop()` must never leak a QEMU.**  A test suite that strands emulators
  poisons the next run's ports and the developer's machine, so termination is
  belt-and-braces (terminate, wait, kill, reap) and every live machine is also
  registered with `atexit`.
* **Serial is a file, never a pipe.**  A piped `-nographic` stdout silently
  loses the guest's output (verified the hard way), and an undrained pipe
  deadlocks QEMU.  `-serial file:` plus read-by-offset is boring and correct.
* **`icount` is off by default**, against one's first instinct.  See
  `MachineConfig.icount_shift`: on this QEMU build deterministic virtual time
  and per-hart `run`/`park` are mutually exclusive, and silently losing
  per-hart control is much worse than losing determinism.
"""

from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace

from ..elf import ElfError, verify_built_image
from .qmp import QmpClient, QmpError
from .rsp import RspClient

#: Every machine that has been started and not yet stopped.  The atexit hook
#: below is the last line of defence against orphaned emulators.
_LIVE: "set[Machine]" = set()


class MachineError(Exception):
    """QEMU would not start, would not stop, or died unexpectedly."""


@dataclass(frozen=True)
class MachineConfig:
    """Everything that distinguishes one workshop machine from another.

    Frozen because `reset()` means "the same machine again": if the config
    could drift between a stop and a start, the reset button would quietly
    become a reconfiguration button.
    """

    machine: str = "virt"
    cpu: str = "rv64"
    harts: int = 4
    memory_mb: int = 1024
    #: `-icount shift=N`, or None for wall-clock emulation.
    #:
    #: **Defaults to None, deviating from the obvious choice, for a measured
    #: reason.**  `-icount` forces QEMU into single-threaded round-robin TCG
    #: ("No MTTCG when icount is enabled"), and under that scheduler a
    #: `vCont;c:p1.N` whose thread set excludes the *first* vCPU executes zero
    #: instructions — forever, silently — while `vCont;c` for all harts still
    #: works.  See the measurement table in `rsp.py`.  M0's `run(hart, ...)`
    #: verb would therefore be a no-op on three harts out of four.  Set this
    #: only for whole-machine, single-hart-0 determinism runs, and know what
    #: you are trading away.
    icount_shift: int | None = None
    #: None means `-bios none`: no OpenSBI, the operator owns M-mode from the
    #: reset vector (DESIGN.md §4).
    bios: str | None = None
    kernel: str | None = None
    extra_args: tuple[str, ...] = ()
    qemu: str = "qemu-system-riscv64"
    #: "file" logs the console to `serial.log`; "socket" exposes it as a unix
    #: socket instead.  The gate's *port* is that UART (DESIGN.md §4), so a
    #: backend that speaks frames needs to read and write it, not just read a
    #: log — and QEMU `virt` has exactly one 16550 to offer.
    serial: str = "file"
    #: Start halted at the reset vector.  True for the puppet, which *is* the
    #: debugger; the gate backend also starts halted so that no `hello` can be
    #: emitted before the harness is listening.
    paused: bool = True
    exit_with_parent: bool = False

    def base_args(self) -> list[str]:
        """The arguments that describe the *machine*, shared with `dump_dtb`."""
        args = ["-M", self.machine, "-m", f"{self.memory_mb}M",
                "-smp", str(self.harts), "-display", "none"]
        if self.cpu:
            args += ["-cpu", self.cpu]
        args += ["-bios", self.bios if self.bios else "none"]
        if self.kernel:
            # Absolute, because QEMU is spawned with the workdir as its cwd and a
            # relative path would resolve against the wrong directory — a failure
            # that reads as "the gate is missing" rather than "the path moved".
            args += ["-kernel", os.path.abspath(self.kernel)]
        return args


class Machine:
    """One QEMU process, paused at the reset vector, with both cables attached."""

    def __init__(self, cfg: MachineConfig, workdir: str) -> None:
        self.cfg = cfg
        self.workdir = os.path.abspath(workdir)
        self.serial_path = os.path.join(self.workdir, "serial.log")
        self.qmp_path = os.path.join(self.workdir, "qmp.sock")
        self.serial_sock_path = os.path.join(self.workdir, "serial.sock")
        self.log_path = os.path.join(self.workdir, "qemu.log")
        self.gdb_port: int | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._rsp: RspClient | None = None
        self._qmp: QmpClient | None = None
        self._log: "object | None" = None

    # -- lifecycle ---------------------------------------------------------

    @property
    def pid(self) -> int:
        """Host PID of the live QEMU process, for external accounting.

        The liveness check is the point: `bench/m2_service.py` reads
        /proc/<pid>/stat around its measurement window, and a dead machine has to
        stop the benchmark rather than let a stale or absent PID's CPU time be
        attributed to POSITRON.  There must be exactly one `pid` on this class.
        """
        if self._proc is None or self._proc.poll() is not None:
            raise MachineError("machine process is not running")
        return self._proc.pid

    def start(self, timeout: float = 20.0) -> None:
        """Launch QEMU paused, with the gdb and QMP sockets connected.

        Returns only once both cables are live: a caller that had to poll for
        readiness itself would reinvent this badly, and a fixed sleep would be
        both slower and flakier than a deadline.
        """
        if self._proc is not None:
            raise MachineError("machine is already running")
        if self.cfg.kernel:
            try:
                verify_built_image(self.cfg.kernel)
            except (ElfError, OSError) as exc:
                raise MachineError(f"cannot boot {self.cfg.kernel}: {exc}") from exc
        os.makedirs(self.workdir, exist_ok=True)
        for path in (self.serial_path, self.qmp_path, self.log_path,
                     self.serial_sock_path):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        # The port race: we bind port 0, learn the number, and close before
        # QEMU binds it, so another process could take it in between.  There is
        # no way to hand a listening socket to `-gdb tcp:127.0.0.1:N`, so the honest fix
        # is to notice the collision and pick again rather than to pretend.
        last: Exception | None = None
        for _ in range(5):
            port = _free_port()
            _LIVE.add(self)
            try:
                self._spawn(port, timeout)
                return
            except BaseException as exc:
                # __exit__ cannot clean up an unsuccessful __enter__. Include
                # RSP protocol failures, spawn errors and interrupted startup.
                self.stop()
                if not isinstance(exc, MachineError):
                    raise
                last = exc
                if "bind" not in str(exc).lower() and "address" not in str(exc).lower():
                    raise
        raise MachineError(f"could not start QEMU after 5 attempts: {last}")

    def _spawn(self, port: int, timeout: float) -> None:
        serial_arg = ("unix:" + self.serial_sock_path + ",server=on,wait=off"
                      if self.cfg.serial == "socket" else "file:" + self.serial_path)
        argv = [self.cfg.qemu] + self.cfg.base_args() + [
            "-serial", serial_arg,
        ] + (["-S"] if self.cfg.paused else []) + [
            "-gdb", f"tcp:127.0.0.1:{port}",
            "-qmp", f"unix:{self.qmp_path},server=on,wait=off",
        ]
        if self.cfg.icount_shift is not None:
            argv += ["-icount", f"shift={self.cfg.icount_shift}"]
        argv += list(self.cfg.extra_args)
        self.gdb_port = port
        # QEMU's own diagnostics go to a file: an undrained pipe would wedge
        # the emulator the first time it printed a warning.
        log = open(self.log_path, "wb")
        self._log = log
        if self.cfg.exit_with_parent:
            helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "with_parent.py")
            argv = [sys.executable, helper, str(os.getpid()), *argv]
        self._proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                      stdout=log, stderr=log, cwd=self.workdir)
        deadline = time.monotonic() + timeout
        try:
            QmpClient.wait_for_socket(self.qmp_path, deadline)
            self._connect_qmp(deadline, timeout)
            _wait_port(port, deadline, self._proc)
            self._rsp = RspClient("127.0.0.1", port, timeout=max(1.0, timeout / 2))
            self._rsp.connect()
        except (QmpError, OSError, MachineError) as exc:
            raise MachineError(f"QEMU failed to come up: {exc}\n{self.log_tail()}") from exc
        if self._proc.poll() is not None:
            raise MachineError(f"QEMU exited immediately:\n{self.log_tail()}")

    def _connect_qmp(self, deadline: float, timeout: float) -> None:
        """Connect after the socket path appears, tolerating its pre-listen gap."""
        # Creating the Unix socket pathname and entering listen(2) are not
        # atomic. Under a full suite QEMU occasionally exposes the path for a
        # few milliseconds while connect still returns ECONNREFUSED. Path
        # existence is readiness to try, not proof that the cable is live.
        if self._proc is None:  # internal lifecycle invariant
            raise MachineError("QEMU process is missing during QMP startup")
        while True:
            self._qmp = QmpClient(
                self.qmp_path,
                timeout=max(1.0, min(timeout / 2, deadline - time.monotonic())),
            )
            try:
                self._qmp.connect()
                return
            except ConnectionRefusedError:
                self._qmp.close()
                self._qmp = None
                if self._proc.poll() is not None:
                    raise MachineError(
                        f"QEMU exited before QMP listened:\n{self.log_tail()}"
                    )
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)

    def stop(self, grace: float = 2.0) -> None:
        """Terminate the machine and release everything.  Idempotent."""
        try:
            self._teardown(grace)
        finally:
            if self._proc is None:
                _LIVE.discard(self)

    def _teardown(self, grace: float = 2.0) -> None:
        try:
            for cable in (self._rsp, self._qmp):
                try:
                    if cable is not None:
                        cable.close()
                except Exception:  # a dying QEMU makes every close path noisy
                    pass
            self._rsp = self._qmp = None
        finally:
            try:
                self._stop_child(grace)
            finally:
                if self._proc is not None and self._proc.returncode is not None:
                    self._proc = None
                self._close_log()

    def _stop_child(self, grace: float) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(grace)
            except subprocess.TimeoutExpired:
                pass
            finally:
                if proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(grace)
                    except subprocess.TimeoutExpired as exc:
                        # Leave the handle in _LIVE for another cleanup attempt.
                        raise MachineError("QEMU did not exit after kill") from exc
        self._proc = None

    def _close_log(self) -> None:
        log, self._log = self._log, None
        if log is not None:
            try:
                log.close()  # type: ignore[attr-defined]
            except Exception:
                pass
        self.gdb_port = None

    def reset(self) -> None:
        """The workshop's reset button: power-cycle to the identical machine.

        A full relaunch, not QMP `system_reset`, because a reset that leaves
        RAM full of the previous run's bytes is not a power cycle and would
        make a replayed transcript disagree with the original for reasons the
        transcript does not record (PLAN.md M0 item 5).
        """
        cfg = self.cfg
        self.stop()
        self.cfg = replace(cfg)  # identical by construction; frozen dataclass
        self.start()

    def __enter__(self) -> "Machine":
        if self._proc is None:
            self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # -- accessors ---------------------------------------------------------

    @property
    def rsp(self) -> RspClient:
        if self._rsp is None:
            raise MachineError("machine is not running")
        return self._rsp

    @property
    def qmp(self) -> QmpClient:
        if self._qmp is None:
            raise MachineError("machine is not running")
        return self._qmp

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # -- serial ------------------------------------------------------------

    def serial_bytes(self) -> bytes:
        """Everything the machine has written to its UART so far."""
        try:
            with open(self.serial_path, "rb") as fh:
                return fh.read()
        except FileNotFoundError:
            return b""

    def serial_text(self) -> str:
        return self.serial_bytes().decode("utf-8", "replace")

    def serial_since(self, mark: int) -> tuple[str, int]:
        """Text written since byte offset `mark`, and the new offset.

        Byte offsets rather than "lines since last time" because the workload
        may print a partial line and the caller must be able to see it without
        the rig deciding when a line is finished.
        """
        try:
            with open(self.serial_path, "rb") as fh:
                fh.seek(mark)
                data = fh.read()
        except FileNotFoundError:
            return "", mark
        return data.decode("utf-8", "replace"), mark + len(data)

    def wait_serial(self, needle: str, timeout: float = 5.0,
                    mark: int = 0) -> tuple[bool, str, int]:
        """Poll the serial log until `needle` appears or the deadline passes."""
        deadline = time.monotonic() + timeout
        seen = ""
        while True:
            text, mark = self.serial_since(mark)
            seen += text
            if needle in seen:
                return True, seen, mark
            if time.monotonic() >= deadline:
                return False, seen, mark
            time.sleep(0.02)

    def log_tail(self, limit: int = 2000) -> str:
        try:
            with open(self.log_path, "rb") as fh:
                return fh.read()[-limit:].decode("utf-8", "replace")
        except FileNotFoundError:
            return ""

    # -- the device tree ---------------------------------------------------

    def dump_dtb(self) -> bytes:
        """Obtain the machine's device tree blob via a throwaway QEMU.

        DESIGN.md §3: the DTB is what the mind parses to learn what the machine
        *is*.  It is produced with the same `-M`/`-cpu`/`-m`/`-smp` as the live
        machine, because a device tree that describes a different machine than
        the one running would be worse than none at all.
        """
        exe = shutil.which(self.cfg.qemu) or self.cfg.qemu
        os.makedirs(self.workdir, exist_ok=True)
        out = os.path.join(self.workdir, "machine.dtb")
        try:
            os.unlink(out)
        except FileNotFoundError:
            pass
        args = self.cfg.base_args()
        # dumpdtb rides on the -M option itself, so patch it in place.
        args[1] = f"{self.cfg.machine},dumpdtb={out}"
        argv = [exe] + args + ["-serial", "null"] + list(self.cfg.extra_args)
        proc = subprocess.run(argv, cwd=self.workdir, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=30)
        if not os.path.exists(out):
            raise MachineError(
                "dumpdtb produced no blob: "
                + proc.stderr.decode("utf-8", "replace")[-800:])
        with open(out, "rb") as fh:
            blob = fh.read()
        if blob[:4] != b"\xd0\x0d\xfe\xed":
            raise MachineError("dumpdtb output is not an FDT blob")
        return blob


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _free_port() -> int:
    """Ask the kernel for an unused TCP port and immediately give it back."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_port(port: int, deadline: float,
               proc: subprocess.Popen[bytes] | None = None) -> None:
    """Poll until something accepts on `port`, or the deadline passes."""
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise MachineError("QEMU exited before the gdb socket accepted")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.02)
    raise MachineError(f"gdb socket on port {port} never accepted")


@atexit.register
def _stop_all() -> None:
    """Last-resort cleanup: no test run may leave an emulator behind."""
    for machine in list(_LIVE):
        try:
            machine.stop(grace=0.5)
        except Exception:
            pass
