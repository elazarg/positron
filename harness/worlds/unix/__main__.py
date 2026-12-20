"""Start a local POSITRON session with RV64 BusyBox userspace."""
from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
import re
import select
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import termios
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from harness.elf import ElfImage
from harness.history import parse
from harness.transcript.replay import validate
from . import abi, access, console, durable
from .control import Control
from .identity import IMAGE_HASH, ImageContract, check_spec
from .machine import GATE, RELAY, ROOT, machine
from .optimistic import Optimistic
from .provider import Provider
from .terminal import Display, raw_input
from .workshop import HART, Workshop

PACKAGE = "busybox-static_1.37.0-6+b9_riscv64.deb"
URL = "https://deb.debian.org/debian/pool/main/b/busybox/" + PACKAGE
PACKAGE_HASH = "4add476d2b185c5b487c285b38d790f0881a7e4a8e2ddde835f917e770eb8633"


def busybox():
    cache = ROOT / "build/cache"
    image = cache / "busybox-riscv64"
    cache.mkdir(parents=True, exist_ok=True)
    if not image.exists():
        print("Fetching the pinned RISC-V BusyBox package for this world...", file=sys.stderr)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            archive = Path(tmp) / PACKAGE
            with urllib.request.urlopen(URL, timeout=45) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != PACKAGE_HASH:
                raise ValueError("unexpected BusyBox archive digest")
            subprocess.run(["dpkg-deb", "-x", str(archive), tmp], check=True)
            extracted = Path(tmp) / "usr/bin/busybox"
            if hashlib.sha256(extracted.read_bytes()).hexdigest() != IMAGE_HASH:
                raise ValueError("unexpected BusyBox executable digest")
            os.replace(extracted, image)
    data = image.read_bytes()
    if hashlib.sha256(data).hexdigest() != IMAGE_HASH:
        raise ValueError(f"BusyBox hash mismatch in {image}")
    return data


class Terminal:
    """The only external I/O channel. Forward a small set of terminal controls."""
    def __init__(self, interactive, policy=None):
        self.interactive = interactive
        self.policy = policy
        self.master = None
        self.input = 0
        self.output = 1
        self.display = {1: Display(), 2: Display()}
        self.interrupted = False

    def ready(self):
        return bool(select.select([self.input], [], [], 0)[0])

    def pump(self):
        if self.master is not None:
            readable = select.select([0, self.master], [], [], 0)[0]
            if self.master in readable:
                self.display[1].write(1, os.read(self.master, 65536))
            if 0 in readable:
                data = os.read(0, 4096)
                if not data or b"\x1d" in data:
                    raise EOFError
                if b"\x03" in data:
                    self.interrupted = True
                    data = data.rsplit(b"\x03", 1)[-1]
                    termios.tcflush(self.input, termios.TCIFLUSH)
                os.write(self.master, data)

    def read(self, count):
        return os.read(self.input, count) if self.ready() else None

    def cancel_line(self, editing):
        if editing:
            os.write(self.master, b"\x15\r")
        else:
            # Echo through this session's PTY. An attached console reads its
            # own master, so the mark must not go to the supervisor's stdout.
            try:
                os.write(self.output, b"^C\r\n")
            except BlockingIOError:
                pass

    def write(self, data, stderr):
        if self.interactive:
            data = data[:4096]
        fd = 2 if stderr and not self.interactive else self.output
        if not self.interactive and os.isatty(fd):
            written = self.display[fd].write(fd, data)
        else:
            written = os.write(fd, data)
        if self.policy:
            self.policy.wrote(data[:written])
        return written

    def ioctl(self, mem, op, ptr):
        """Forward a guest request to the host PTY under the host's own number."""
        host = abi.HOST_IOCTL.get(op)
        struct_termios = op in (abi.TCGETS, abi.TCSETS, abi.TCSETSW, abi.TCSETSF)
        if host is None or struct_termios and not abi.host_termios_matches():
            # The termios bytes pass through only where both layouts agree.
            raise OSError(errno.ENOTTY, "unsupported ioctl")
        if struct_termios and op != abi.TCGETS:
            fcntl.ioctl(self.input, host, mem.read(ptr, 36))
        else:
            size = {abi.TCGETS: 36, abi.TIOCGWINSZ: 8, abi.FIONREAD: 4}[op]
            mem.guard(ptr, size)
            mem.write(ptr, fcntl.ioctl(self.input, host, bytes(size)))
        return 0

    @contextmanager
    def connect(self):
        if not self.interactive:
            yield
            return
        self.master, slave = os.openpty()
        self.input = self.output = slave
        try:
            termios.tcsetwinsize(slave, termios.tcgetwinsize(0))
            with raw_input(0):
                yield
                while select.select([self.master], [], [], 0)[0]:
                    self.display[1].write(1, os.read(self.master, 65536))
        finally:
            os.close(slave)
            os.close(self.master)
            self.master = None
            self.input, self.output = 0, 1


def session(args, directory, binary, *, boot=None):
    interactive = not args.owner and not args.command and os.isatty(0)
    policy = Optimistic(args.patience) if args.policy == "optimistic" else None
    terminal = Terminal(interactive, policy)
    user = "guest"
    harts = range(1, args.harts + 1)
    relays = [*harts, HART] if args.evolve else harts
    # A prepared console can wait at login without occupying emulated harts.
    if interactive:
        print("POSITRON   local console   (Ctrl-] to disconnect)")
        if policy:
            print("Optimistic Fulfillment   local controller can observe this guest session")
        while True:
            user = input("login: ").strip()
            if user == "guest" or (policy and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}", user)):
                break
            print("Enter a local username." if policy else "This console accepts guest.")
    env = [f"HOME=/home/{user}", "PATH=/bin:/usr/bin", f"USER={user}", f"LOGNAME={user}",
           "SHELL=/bin/sh", "TERM=xterm", "LC_ALL=C", "TZ=UTC0", f"PS1={user}@positron:\\w$ "]
    with machine(directory, relays, durable=bool(boot)) as (ram, log, interrupt):
        image = ElfImage.parse(binary)
        contract = ImageContract(args.contract, binary, image, directory, log) if args.contract and not args.owner else None
        provider = Provider(ram, harts, binary, image, terminal, log, interrupt, user, contract)
        # Discover the command set by executing the package on the machine.
        listing = provider.tree.node(stat.S_IFREG | 0o600)
        provider.launch(["busybox", "--list"], env, stdout=listing)
        if provider.run() != 0:
            raise RuntimeError("guest BusyBox failed to enumerate its applets")
        provider.tree.install(listing.read(0, listing.size).decode("ascii"))
        workshop = Workshop(ram, interrupt, args.guards) if args.evolve else None
        control = Control(directory, args.allow_provider, workshop, policy)
        if args.owner:
            if boot:
                boot.mount(provider)
            outcome = console.serve(directory, args.contract, args.access_ms, provider, env, boot=boot)
            status = 0 if outcome["status"] == "met" else 125
        else:
            argv = ["/bin/sh"]
            if args.command:
                argv.extend(["-c", "\n".join(args.command)])
            elif interactive:
                argv.append("-i")
                if policy:
                    policy.prepare_shell(provider, env)
            provider.launch(argv, env)
            with terminal.connect(), control:
                status = provider.run(sys.stderr if args.trace else None, control)
        result = dict(exit_status=status, image_sha256=IMAGE_HASH, forks=provider.forks,
                      dispatches=provider.dispatches, migrations=provider.migrations,
                      file_spills=provider.spills, syscalls=provider.syscalls,
                      unsupported=provider.unimplemented, changes=control.changes,
                      provider_counts=provider.provider_counts,
                      provider_faults=provider.fault_counts)
        if workshop:
            result["evolution"] = control.evidence()
        if policy:
            result["fulfillment"] = dict(policy=args.policy, counts=policy.counts,
                                         outstanding=len(policy.promised))
        if args.owner:
            result["access"] = outcome
            if boot:
                result["home"] = boot.state()
        if contract:
            result["history"] = contract.finish(status)
        log.note("Unix session ended", **result)
    result["transcript_errors"] = validate(str(directory / "transcript.jsonl"))
    (directory / "session.json").write_text(json.dumps(result, indent=2) + "\n")
    if provider.fault_counts:
        print(f"The provider recorded {sum(provider.fault_counts.values())} internal faults and "
              f"returned EIO for each. See {directory / 'session.json'}", file=sys.stderr)
    if args.owner:
        access.verify(directory, args.contract)
        print(f"Owner access {outcome['status']}. See {directory / 'session.json'}", file=sys.stderr)
    if contract and result["history"]["status"] != "met":
        print(f"Unix contract {result['history']['status']}. See {directory / 'session.json'}", file=sys.stderr)
        return 125
    if result["transcript_errors"]:
        return 125
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--contract", type=Path, help="pinned userspace or owner access contract")
    clients = parser.add_mutually_exclusive_group()
    parser.add_argument("--durable", action="store_true", help="keep the guest home in a private local database")
    parser.add_argument("--recover", type=Path, help="start a fresh boot with the last committed home")
    parser.add_argument("--watch", action="store_true", help="recover a durable world after supervisor death")
    parser.add_argument("--expect-machine", help="require this durable identity across boots")
    clients.add_argument("--backup", type=Path, help="branch a committed home into a fresh --workdir")
    clients.add_argument("--rescue", type=Path, help="use the reserved owner console on a durable machine")
    clients.add_argument("--attach", type=Path, help="open a new shell on a running owner world")
    clients.add_argument("--stop", type=Path, help="close an idle owner world")
    parser.add_argument("--expect-world", help="require this boot ID when attaching or stopping")
    parser.add_argument("--access-ms", type=int, help="owner response budget in milliseconds (default 2000)")
    parser.add_argument("--command", action="append", help="run commands in one guest shell")
    parser.add_argument("--harts", choices=(1, 2, 3), type=int)
    parser.add_argument("--evolve", action="store_true",
                        help="accept live replies and new RV64 code locally, reserving hart 3")
    parser.add_argument("--policy", choices=["optimistic"],
                        help="opt into live terminal observation and on-demand guest behavior")
    parser.add_argument("--patience", type=float, default=45,
                        help="maximum wait for each fulfillment decision in seconds (default 45)")
    parser.add_argument("--guards", type=Path, help="owner constraints on --evolve replies (JSON)")
    parser.add_argument("--allow-provider", type=Path, action="append", default=[],
                        help="load a trusted Python provider and enable the local control socket")
    parser.add_argument("--trace", action="store_true", help="print numeric syscall trace on stderr")
    args = parser.parse_args()
    args.owner = False
    if args.backup:
        if (not args.workdir or args.durable or args.recover or args.watch or args.contract or args.command
                or args.expect_machine or args.expect_world or args.evolve or args.allow_provider
                or args.trace or args.harts or args.policy or args.guards or args.access_ms is not None):
            parser.error("Use --backup DIR --workdir NEW")
        try:
            print(json.dumps(durable.backup(args.backup, args.workdir), indent=2))
            return 0
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
            parser.error(str(exc))
    if args.attach or args.stop or args.rescue:
        if (args.workdir or args.contract or args.evolve or args.policy or args.guards or args.harts
                or args.recover or args.durable or args.watch
                or args.allow_provider or args.trace or args.access_ms is not None or args.stop and args.command):
            parser.error("Client flags cannot configure a world")
        try:
            root = args.attach or args.stop or args.rescue
            target = durable.locate(root, args.expect_machine)
            return console.client(target, "\n".join(args.command) if args.command else None,
                                  stop=bool(args.stop), pin=args.expect_world, rescue=bool(args.rescue))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"Owner console unavailable. {exc}", file=sys.stderr)
            return 125
    if args.expect_world is not None:
        parser.error("--expect-world requires --attach, --rescue or --stop")
    if args.recover and (args.durable or args.workdir or args.contract or args.harts or args.command
                         or args.evolve or args.policy or args.guards or args.allow_provider or args.trace
                         or args.access_ms is not None):
        parser.error("Recovery uses the recorded launch configuration")
    if args.expect_machine and not args.recover:
        parser.error("--expect-machine requires a client or --recover")
    if args.watch and not (args.durable or args.recover):
        parser.error("--watch needs --durable or --recover")
    if args.durable and not args.contract:
        args.contract = ROOT / "contracts/owner-access.json"
    args.contract_path = args.contract
    if args.contract:
        if args.evolve or args.policy or args.allow_provider or args.guards:
            parser.error("This contract mode excludes provider changes and response substitution")
        try:
            spec = parse(args.contract.read_text())
            args.owner = isinstance(spec, dict) and spec.get("boundary") == access.BOUNDARY
            if args.owner:
                access.check_contract(spec)
                if args.command or args.trace:
                    parser.error("Use --attach DIR --command CMD from a separate terminal")
                args.contract = spec
            else:
                args.contract = check_spec(spec)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    if args.access_ms is not None and (not args.owner or not 1 <= args.access_ms <= 300_000):
        parser.error("--access-ms requires owner access and a budget of 1 to 300000")
    args.access_ms = args.access_ms or 2000
    if args.policy:
        args.evolve = True
    if not 0 < args.patience <= 300:
        parser.error("--patience must be positive and at most 300 seconds")
    args.harts = args.harts or (2 if args.evolve else 3)
    if args.durable and (not args.owner or args.harts < 2 or not args.workdir):
        parser.error("--durable needs --workdir, owner access and at least two execution harts")
    if args.evolve and args.harts >= HART:
        parser.error("--evolve leaves at most two harts for user tasks")
    if args.guards and not args.evolve:
        parser.error("--guards requires --evolve")
    args.guards = json.loads(args.guards.read_text()) if args.guards else {}
    if not isinstance(args.guards, dict):
        parser.error("--guards expects a JSON object keyed by syscall number")
    if not (GATE.exists() and RELAY.exists()):
        parser.error("run ./positron build first")
    if args.watch:
        return durable.watch(args, args.recover or args.workdir)
    binary = busybox()
    if args.recover:
        directory = args.recover
    elif args.durable:
        try:
            durable.claim(args.workdir)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        directory = args.workdir
    elif args.workdir:
        args.workdir.mkdir(mode=0o700, parents=True, exist_ok=False)
        directory = args.workdir
    else:
        (ROOT / "run").mkdir(exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="unix-", dir=ROOT / "run"))
    try:
        if args.durable or args.recover:
            return durable.run(args, directory, binary, session)
        return session(args, directory, binary)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        if not (args.contract or args.recover):
            raise
        print(f"Unix session stopped. {exc}", file=sys.stderr)
        return 125
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
