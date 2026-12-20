#!/usr/bin/env python3
"""One trial of the specialization benchmark: one fresh boot of one arm.

A trial starts the emulator through `qemu-pinned`, waits for the service,
times the first reply, makes the warm-up connections and then runs the two
scored workloads on that boot. It writes `trial.json` whatever happens: a
trial that fails is recorded as failed, with what was measured before the
failure. Every per-request sample is kept.

The same client, the same windows and the same host accounting are used for
every arm. Only the bring-up differs: the POSITRON arm is constructed by the
operator in `bench/m2_service.py`; the Linux arms are loaded by QEMU.

This process is started under `taskset` on the client CPU by `run.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.rawnet import RawHttpPeer  # noqa: E402
from bench.specialization import arms as ARMS  # noqa: E402

WRAPPER = Path(__file__).resolve().parent / "qemu-pinned"
QEMU = "qemu-system-riscv64"
READY = "POSITRON_LINUX_READY"
LINUX_FAILED = "POSITRON_LINUX_FAILED"

WARMUPS = 20
SEQUENTIAL = 500
PACED = 200
PACED_PERIOD_NS = 10_000_000

QUIET_BOUND = 0.05
QUIET_SAMPLE_S = 0.5
QUIET_WAIT_S = 120.0

_TICK_NS = 1_000_000_000 // os.sysconf("SC_CLK_TCK")


# -- host accounting --------------------------------------------------------


def cpu_list(spec: str) -> list[int]:
    cpus: list[int] = []
    for part in spec.split(","):
        first, _, last = part.partition("-")
        cpus.extend(range(int(first), int(last or first) + 1))
    return sorted(set(cpus))


def reserved_busy_ns(cpus: list[int]) -> int:
    """Busy time of the given CPUs from /proc/stat: everything but idle and iowait."""
    wanted = {f"cpu{cpu}" for cpu in cpus}
    total = 0
    seen = 0
    with open("/proc/stat", encoding="ascii") as handle:
        for line in handle:
            fields = line.split()
            if fields and fields[0] in wanted:
                ticks = [int(field) for field in fields[1:9]]
                total += sum(ticks) - ticks[3] - ticks[4]
                seen += 1
    if seen != len(wanted):
        raise RuntimeError(f"/proc/stat lacks some of CPUs {cpus}")
    return total * _TICK_NS


def process_sched_ns(pid: int) -> tuple[int, int]:
    """(scheduled, waited-on-run-queue) nanoseconds over a process's threads."""
    ran = 0
    waited = 0
    for path in (Path("/proc") / str(pid) / "task").glob("*/schedstat"):
        try:
            fields = path.read_text(encoding="ascii").split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if len(fields) >= 2:
            ran += int(fields[0])
            waited += int(fields[1])
    return ran, waited


def thread_cpu_ns(pid: int) -> dict[str, int]:
    """Scheduled nanoseconds per thread name, e.g. `CPU 2/TCG` for one hart."""
    out: dict[str, int] = {}
    for task in (Path("/proc") / str(pid) / "task").glob("*"):
        try:
            name = (task / "comm").read_text(encoding="ascii", errors="replace").strip()
            ran = int((task / "schedstat").read_text(encoding="ascii").split()[0])
        except (FileNotFoundError, ProcessLookupError, IndexError, ValueError):
            continue
        out[name] = out.get(name, 0) + ran
    return out


def process_cpu_clock_ns(pid: int) -> int | None:
    """The kernel's CPU clock for a whole process, as a cross-check."""
    try:
        return time.clock_gettime_ns(((~pid) << 3) | 2)
    except OSError:
        return None


class Host:
    """Snapshots of the reserved CPUs, the emulator and this client process."""

    def __init__(self, qemu_cpus: list[int], client_cpus: list[int]):
        self.cpus = sorted(set(qemu_cpus) | set(client_cpus))
        self.me = os.getpid()

    def snapshot(self, qemu_pid: int | None) -> dict:
        qemu_ran = 0
        clock = None
        threads: dict[str, int] = {}
        if qemu_pid is not None:
            qemu_ran, _ = process_sched_ns(qemu_pid)
            clock = process_cpu_clock_ns(qemu_pid)
            threads = thread_cpu_ns(qemu_pid)
        client_ran, client_waited = process_sched_ns(self.me)
        return {
            "t": time.perf_counter_ns(),
            "busy": reserved_busy_ns(self.cpus),
            "qemu": qemu_ran,
            "qemu_clock": clock,
            "qemu_threads": threads,
            "client": client_ran,
            "client_wait": client_waited,
        }

    def window(self, before: dict, after: dict) -> dict:
        qemu = after["qemu"] - before["qemu"]
        client = after["client"] - before["client"]
        clock = None
        if after["qemu_clock"] is not None:
            clock = after["qemu_clock"] - (before["qemu_clock"] or 0)
        return {
            "wall_ns": after["t"] - before["t"],
            "reserved_busy_ns": after["busy"] - before["busy"],
            "own_cpu_ns": qemu + client,
            "qemu_cpu_ns": qemu,
            "qemu_cpu_clock_ns": clock,
            # Reported only: which emulator threads ran. One per hart.
            "qemu_thread_cpu_ns": {
                name: ran - before.get("qemu_threads", {}).get(name, 0)
                for name, ran in sorted(after.get("qemu_threads", {}).items())
            },
            "client_cpu_ns": client,
            "client_wait_ns": after["client_wait"] - before["client_wait"],
            "reserved_cpus": len(self.cpus),
        }

    def wait_until_quiet(self) -> dict:
        """Wait for the reserved CPUs to fall below the quiet bound."""
        started = time.monotonic()
        samples: list[float] = []
        while True:
            before = reserved_busy_ns(self.cpus)
            time.sleep(QUIET_SAMPLE_S)
            busy = (reserved_busy_ns(self.cpus) - before) / (
                QUIET_SAMPLE_S * 1e9 * len(self.cpus)
            )
            samples.append(round(busy, 4))
            waited = time.monotonic() - started
            if busy < QUIET_BOUND:
                return {"wait_s": round(waited, 3), "wait_expired": False,
                        "quiet_samples": samples[-20:]}
            if waited >= QUIET_WAIT_S:
                return {"wait_s": round(waited, 3), "wait_expired": True,
                        "quiet_samples": samples[-20:]}


def affinity_of(pid: int) -> list[str]:
    seen = set()
    for path in (Path("/proc") / str(pid) / "task").glob("*/status"):
        try:
            for line in path.read_text(encoding="ascii", errors="replace").splitlines():
                if line.startswith("Cpus_allowed_list:"):
                    seen.add(line.split(":", 1)[1].strip())
        except (FileNotFoundError, ProcessLookupError):
            continue
    return sorted(seen)


def memory_of(pid: int, guest_mb: int) -> dict:
    """Resident bytes of the guest-RAM mapping, and the process's peak."""
    out: dict = {}
    status = (Path("/proc") / str(pid) / "status").read_text(encoding="ascii")
    for line in status.splitlines():
        if line.startswith("VmHWM:"):
            out["qemu_peak_rss_bytes"] = int(line.split()[1]) * 1024
        elif line.startswith("VmRSS:"):
            out["qemu_rss_bytes"] = int(line.split()[1]) * 1024
    best_size = 0
    size = 0
    with open(Path("/proc") / str(pid) / "smaps", encoding="ascii") as handle:
        for line in handle:
            if line.startswith("Size:"):
                size = int(line.split()[1])
            elif line.startswith("Rss:") and size >= guest_mb * 1024 and size > best_size:
                best_size = size
                out["guest_ram_bytes"] = int(line.split()[1]) * 1024
                out["guest_ram_mapping_bytes"] = size * 1024
    return out


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="ascii").strip()
    except OSError:
        return None


def host_facts() -> dict:
    qemu = shutil.which(QEMU)
    if qemu is None:
        raise RuntimeError(f"{QEMU} is not on PATH")

    def out(*argv: str) -> str:
        return subprocess.run(argv, check=True, capture_output=True, text=True).stdout

    model = None
    for line in (_read("/proc/cpuinfo") or "").splitlines():
        if line.startswith("model name"):
            model = line.split(":", 1)[1].strip()
            break
    return {
        "qemu_version": out(qemu, "--version").splitlines()[0],
        "qemu_accelerators": out(qemu, "-accel", "help").split()[5:],
        "qemu_sha256": _sha256(Path(qemu)),
        "kvm_device_present": os.path.exists("/dev/kvm"),
        "host_machine": platform.machine(),
        "host_kernel": platform.release(),
        "host_cpu": model,
        "host_cpus_online": os.cpu_count(),
        "python": platform.python_version(),
        "transparent_hugepage": _read("/sys/kernel/mm/transparent_hugepage/enabled"),
    }


def _relative(text: str) -> str:
    return text.replace(str(REPO) + "/", "").replace(str(REPO), ".")


# -- the client side, shared by every arm -----------------------------------


class CountingSocket:
    """The cable to QEMU's socket netdev, counting Ethernet frames and bytes."""

    def __init__(self, sock: socket.socket):
        self._sock = sock
        self.tx_frames = 0
        self.tx_bytes = 0
        self.rx_frames = 0
        self.rx_bytes = 0
        self._header = bytearray()
        self._payload_left = 0

    def sendall(self, data: bytes) -> None:
        self._sock.sendall(data)
        self.tx_frames += 1
        self.tx_bytes += len(data) - 4

    def recv(self, length: int) -> bytes:
        part = self._sock.recv(length)
        view = memoryview(part)
        while len(view):
            if self._payload_left:
                take = min(self._payload_left, len(view))
                self._payload_left -= take
            else:
                take = min(4 - len(self._header), len(view))
                self._header += view[:take]
                if len(self._header) == 4:
                    self._payload_left = int.from_bytes(self._header, "big")
                    self.rx_frames += 1
                    self.rx_bytes += self._payload_left
                    self._header.clear()
            view = view[take:]
        return part

    def counts(self) -> dict:
        return {"tx_frames": self.tx_frames, "tx_bytes": self.tx_bytes,
                "rx_frames": self.rx_frames, "rx_bytes": self.rx_bytes}

    def __getattr__(self, name: str):
        return getattr(self._sock, name)


def _delta(after: dict, before: dict) -> dict:
    return {key: after[key] - before[key] for key in after}


def drive(
    client: RawHttpPeer,
    qemu_pid: int,
    *,
    host: Host,
    record: dict,
    launched_ns: int,
    boot_before: dict,
    expected: bytes,
    counts: tuple[int, int, int],
    guest_mb: int,
) -> list:
    """First reply, warm-up, then the two scored windows. Fills `record`.

    `record` is written as each step finishes, so a failure part-way leaves
    what was measured up to that point.
    """
    warmups, sequential, paced = counts
    wire = CountingSocket(client.sock)
    client.sock = wire
    every = []

    before_first = time.perf_counter_ns()
    first = client.get()
    every.append(first)
    record["boot_to_first_reply_ns"] = before_first - launched_ns + first.latency_ns
    record["windows"]["boot"] = host.window(boot_before, host.snapshot(qemu_pid))
    record["qemu_affinity"] = affinity_of(qemu_pid)
    record["first_reply_exact"] = first.response == expected

    warm = [first] + [client.get() for _ in range(warmups - 1)]
    every.extend(warm[1:])
    record["warmup"] = {
        "requests": len(warm),
        "latency_ns": [sample.latency_ns for sample in warm],
        "responses_exact": all(sample.response == expected for sample in warm),
    }

    def scored(name: str, count: int, period_ns: int | None) -> None:
        wire_before = wire.counts()
        before = host.snapshot(qemu_pid)
        samples = []
        late = []
        origin = time.perf_counter_ns() + (period_ns or 0)
        try:
            for index in range(count):
                if period_ns is not None:
                    target = origin + index * period_ns
                    now = time.perf_counter_ns()
                    if now < target:
                        if target - now > 300_000:
                            time.sleep((target - now - 200_000) / 1e9)
                        while time.perf_counter_ns() < target:
                            pass
                        late.append(0)
                    else:
                        late.append(now - target)
                samples.append(client.get())
        except Exception:
            # A window that stops part-way is not a window: it gets no entry
            # under `workloads`. What it did complete is kept here.
            record.setdefault("incomplete_windows", {})[name] = {
                "requests_wanted": count,
                "requests_completed": len(samples),
                "latency_ns": [sample.latency_ns for sample in samples],
                "stopped_after_ns": time.perf_counter_ns() - before["t"],
            }
            raise
        after = host.snapshot(qemu_pid)
        window = host.window(before, after)
        every.extend(samples)
        record["windows"][name] = window
        record["workloads"][name] = {
            "requests": count,
            "period_ns": period_ns,
            "latency_ns": [sample.latency_ns for sample in samples],
            "late_ns": late,
            "wall_ns": window["wall_ns"],
            "qemu_cpu_ns": window["qemu_cpu_ns"],
            "qemu_cpu_clock_ns": window["qemu_cpu_clock_ns"],
            "responses_exact": all(sample.response == expected for sample in samples),
            "wire": _delta(wire.counts(), wire_before),
        }

    scored("sequential", sequential, None)
    scored("paced", paced, PACED_PERIOD_NS)
    record["memory"] = memory_of(qemu_pid, guest_mb)
    record["loadavg_after_windows"] = _read("/proc/loadavg")
    return every


# -- the arms ---------------------------------------------------------------


def run_positron(workdir: Path, record: dict, host: Host, counts) -> None:
    from bench import m2_service
    from harness.rig.machine import MachineConfig

    total = sum(counts)
    boot_before = host.snapshot(None)
    launched = time.perf_counter_ns()

    def window(client: RawHttpPeer, qemu_pid: int) -> list:
        return drive(
            client,
            qemu_pid,
            host=host,
            record=record,
            launched_ns=launched,
            boot_before=boot_before,
            expected=m2_service.OK_RESPONSE,
            counts=counts,
            guest_mb=MachineConfig().memory_mb,
        )

    # The rig's Unix sockets need a path under 108 bytes, which a results
    # directory inside a deep checkout can exceed. Run in a short temporary
    # directory and keep its contents with the trial afterwards.
    short = Path(tempfile.mkdtemp(prefix="spec-"))
    try:
        result = m2_service.run(
            short / "p",
            short / "p" / "ledger.json",
            requests=total,
            warmups=0,
            qemu=str(WRAPPER),
            window=window,
        )
    finally:
        if (short / "p").exists():
            shutil.move(str(short / "p"), str(workdir / "positron"))
        shutil.rmtree(short, ignore_errors=True)
    record["operator_commands_during_windows"] = result[
        "operator_commands_during_window"
    ]
    record["positron"] = {
        "checks": result["verdict"],
        "machine": {key: _relative(str(value)) for key, value in result["machine"].items()},
        "images": {
            name: _sha256(path)
            for name, path in (
                ("gate", m2_service.GATE),
                ("virtio-net", m2_service.DRIVER),
                ("http", m2_service.HTTP),
            )
        },
        "inventory": result["inventory_measured"],
    }
    if not result["ok"]:
        failed = [name for name, passed in result["verdict"].items() if not passed]
        raise RuntimeError(f"POSITRON deployment checks failed: {failed}")


def _console_tail(path: Path, length: int = 8000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-length:]
    except FileNotFoundError:
        return ""


def run_linux(
    arm: str,
    command_line: str,
    workdir: Path,
    record: dict,
    host: Host,
    counts,
    ready_timeout: float,
) -> None:
    from bench.linux import build
    from bench.linux.run import OK_RESPONSE
    from harness.rig.machine import MachineConfig

    initramfs = build.TUNED_INITRAMFS if arm == "linux-tuned" else build.INITRAMFS
    server = build.TUNED_SERVER if arm == "linux-tuned" else build.SERVER
    artifacts = {
        "opensbi": build.OPENSBI,
        "kernel": build.KERNEL,
        "initramfs": initramfs,
        "server": server,
    }
    for path in artifacts.values():
        if not path.is_file():
            raise FileNotFoundError(
                f"missing {path}; run python3 bench/linux/build.py --tuned first"
            )
    for name, pinned in (("opensbi", build.OPENSBI_SHA256), ("kernel", build.KERNEL_SHA256)):
        if _sha256(artifacts[name]) != "sha256:" + pinned:
            raise RuntimeError(f"{artifacts[name]} does not match its pinned digest")

    directory = workdir / "linux"
    directory.mkdir(parents=True, exist_ok=True)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    config = MachineConfig(
        bios=str(build.OPENSBI),
        kernel=str(build.KERNEL),
        paused=False,
        qemu=str(WRAPPER),
        extra_args=(
            "-initrd",
            str(initramfs),
            "-append",
            command_line,
            "-netdev",
            f"socket,id=n0,connect=127.0.0.1:{port}",
            "-device",
            "virtio-net-device,netdev=n0,mac=52:54:00:12:34:56",
        ),
    )
    console = directory / "serial.log"
    argv = (
        [config.qemu]
        + config.base_args()
        + ["-serial", f"file:{console}", "-monitor", "none"]
        + list(config.extra_args)
    )
    record["linux"] = {
        "command_line": command_line,
        "argv": [_relative(item) for item in argv],
        "artifacts": {
            name: {"path": _relative(str(path)), "sha256": _sha256(path)}
            for name, path in artifacts.items()
        },
        "machine": {
            "qemu": _relative(config.qemu),
            "type": config.machine,
            "memory_mb": config.memory_mb,
            "harts": config.harts,
            "cpu": config.cpu,
            "nic": "virtio-net-device/socket",
            "mac": "52:54:00:12:34:56",
            "guest_ip": "10.0.2.15/24",
            "bios": _relative(str(build.OPENSBI)),
        },
    }
    process = None
    peer = None
    log = (directory / "qemu.log").open("wb")
    try:
        boot_before = host.snapshot(None)
        launched = time.perf_counter_ns()
        process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=directory
        )
        listener.settimeout(30.0)
        peer, _address = listener.accept()
        peer.settimeout(3.0)
        deadline = time.monotonic() + ready_timeout
        while True:
            if process.poll() is not None:
                raise RuntimeError("QEMU exited before the Linux server was ready")
            text = _console_tail(console)
            if READY in text:
                break
            if LINUX_FAILED in text:
                raise RuntimeError("Linux PID 1 reported a start-up failure")
            if time.monotonic() >= deadline:
                raise TimeoutError("the Linux server did not become ready")
            time.sleep(0.005)
        drive(
            RawHttpPeer(peer),
            process.pid,
            host=host,
            record=record,
            launched_ns=launched,
            boot_before=boot_before,
            expected=OK_RESPONSE,
            counts=counts,
            guest_mb=config.memory_mb,
        )
        if process.poll() is not None:
            raise RuntimeError("QEMU exited during the measurement")
    finally:
        if peer is not None:
            peer.close()
        listener.close()
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5.0)
        log.close()
        text = _console_tail(console, 200_000).splitlines()
        record["linux"]["console_tune_lines"] = [
            line for line in text if line.startswith("POSITRON_")
        ]
        # The tuned server prints /proc/interrupts once during warm-up. The
        # NIC's row shows which hart took its interrupts.
        record["linux"]["nic_interrupt_row"] = next(
            (" ".join(line.split()) for line in text if line.rstrip().endswith("virtio0")),
            None,
        )


# -- one trial --------------------------------------------------------------


def run_trial(
    arm: str,
    workdir: Path,
    *,
    block: int,
    attempt: int,
    phase: str,
    label: str = "",
    command_line: str | None = None,
    counts: tuple[int, int, int] = (WARMUPS, SEQUENTIAL, PACED),
    qemu_cpus: str = ARMS.QEMU_CPUS,
    client_cpus: str = ARMS.CLIENT_CPUS,
    wait: bool = True,
    ready_timeout: float = 90.0,
) -> dict:
    workdir = workdir.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    out = workdir / "trial.json"
    if out.exists():
        raise FileExistsError(f"{out} already exists")
    os.environ["POSITRON_SPEC_QEMU_CPUS"] = qemu_cpus
    host = Host(cpu_list(qemu_cpus), cpu_list(client_cpus))
    if arm in ARMS.LINUX_COMMAND_LINES and command_line is None:
        command_line = ARMS.LINUX_COMMAND_LINES[arm]
        if command_line is None:
            raise ValueError(f"{arm} has no command line yet; pass --command-line")
    record: dict = {
        "schema": "specialization-trial-v1",
        "arm": arm,
        "block": block,
        "attempt": attempt,
        "phase": phase,
        "label": label,
        "status": "failed",
        "failure": "the trial did not finish",
        "counts": {"warmups": counts[0], "sequential": counts[1], "paced": counts[2]},
        "paced_period_ns": PACED_PERIOD_NS,
        "host": {},
        "windows": {},
        "workloads": {},
        "memory": {},
    }
    try:
        record["host"] = host_facts() | {
            "qemu_cpus": qemu_cpus,
            "client_cpus": client_cpus,
            "client_affinity": sorted(os.sched_getaffinity(0)),
            "translation_log": bool(os.environ.get("POSITRON_SPEC_QEMU_LOG")),
            "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        record["host"] |= (
            host.wait_until_quiet() if wait else {"wait_s": 0.0, "wait_expired": False}
        )
        record["host"]["loadavg_before"] = _read("/proc/loadavg")
        if arm == "positron":
            run_positron(workdir, record, host, counts)
        elif arm in ("linux", "linux-tuned"):
            run_linux(arm, command_line, workdir, record, host, counts, ready_timeout)
        else:
            raise ValueError(f"unknown arm {arm!r}")
        inexact = [
            name
            for name in ("warmup", "sequential", "paced")
            if not (record.get(name) or record["workloads"].get(name) or {}).get(
                "responses_exact"
            )
        ]
        if inexact:
            raise RuntimeError(f"responses were not byte-exact in {inexact}")
        if phase == "instrumented":
            # Record the producer's bytes after QEMU has stopped, before
            # the parent compresses, measures or publishes the log.
            log = Path(os.environ["POSITRON_SPEC_QEMU_LOG"])
            with log.open("rb") as raw:
                digest = hashlib.file_digest(raw, "sha256").hexdigest()
            record["translation_receipt"] = {
                "log_bytes": log.stat().st_size,
                "log_sha256": "sha256:" + digest,
            }
        record["status"] = "ok"
        record["failure"] = None
    except Exception as exc:  # recorded, never swallowed: the trial is failed
        record["status"] = "failed"
        record["failure"] = f"{type(exc).__name__}: {_relative(str(exc))[:2000]}"
        record["traceback"] = _relative(traceback.format_exc())[-6000:]
    finally:
        record["host"]["loadavg_after"] = _read("/proc/loadavg")
        with out.open("w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=1, sort_keys=True)
            handle.write("\n")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--arm", required=True, choices=["positron", "linux", "linux-tuned"])
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--block", type=int, default=-1)
    parser.add_argument("--attempt", type=int, default=0)
    parser.add_argument("--phase", default="calibration",
                        choices=["calibration", "scored", "instrumented"])
    parser.add_argument("--label", default="")
    parser.add_argument("--command-line")
    parser.add_argument("--warmups", type=int, default=WARMUPS)
    parser.add_argument("--sequential", type=int, default=SEQUENTIAL)
    parser.add_argument("--paced", type=int, default=PACED)
    parser.add_argument("--qemu-cpus", default=ARMS.QEMU_CPUS)
    parser.add_argument("--client-cpus", default=ARMS.CLIENT_CPUS)
    parser.add_argument("--no-wait", action="store_true")
    parser.add_argument("--ready-timeout", type=float, default=90.0)
    args = parser.parse_args(argv)
    record = run_trial(
        args.arm,
        args.workdir,
        block=args.block,
        attempt=args.attempt,
        phase=args.phase,
        label=args.label,
        command_line=args.command_line,
        counts=(args.warmups, args.sequential, args.paced),
        qemu_cpus=args.qemu_cpus,
        client_cpus=args.client_cpus,
        wait=not args.no_wait,
        ready_timeout=args.ready_timeout,
    )
    print(f"{record['arm']} block {record['block']} attempt {record['attempt']}: "
          f"{record['status']}" + (f" ({record['failure']})" if record["failure"] else ""))
    return 0 if record["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
