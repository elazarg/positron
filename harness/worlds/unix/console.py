"""Local owner consoles. The world outlives its terminal clients."""
from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import struct
import termios
import time
import tty

from harness.contract import encode
from harness.history import parse
from . import abi
from .access import Access, expected, identifier, proof_digest

# No client text interpolated. The shell waits for the receiver to check
# its output. The actual command remains a separate argv element.
PROBE = r'''IFS= read -r boot < /proc/sys/kernel/random/boot_id || exit 125
printf '%s %s %s %s\n' "$1" "$boot" "$(id -u)" "$(id -g)"
IFS= read -r go && [ "$go" = ok ] || exit 125
shift
exec "$@"'''
LIMIT = 65536
IDLE_NS = 30_000_000_000


MARKER = "/proc/sys/kernel/random/boot_id"


def peer_uid(sock):
    """The kernel's record of who connected. None if it cannot be read."""
    try:
        _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    except OSError:
        return None
    return uid


def peer_allowed(sock):
    return peer_uid(sock) == os.geteuid()


def mark(tree, world):
    """Write the boot identity once at launch. Each later console must still find it."""
    for path in ("/proc/sys", "/proc/sys/kernel", "/proc/sys/kernel/random"):
        tree.add(path, stat.S_IFDIR | 0o555)
    tree.add(MARKER, stat.S_IFREG | 0o444).write(0, (world+"\n").encode())


def namespace(provider, pid):
    """Read the launch marker through the process that answered the challenge.

    Walk up from that process's own working directory, not down from the
    provider's current tree. A rebuilt or substituted tree yields another
    value or none. None means the witness could not read it. This identifies
    the namespace. It says nothing about the content of other files.
    """
    task = provider.tasks.get(pid)
    node = task.cwd if task else None
    for _ in range(4096):
        if node is None or node.parent is node:
            break
        node = node.parent
    else:
        return None
    try:
        for name in MARKER.split("/")[1:]:
            node = node.children[name]
        return node.read(0, 65).decode("ascii").removesuffix("\n")
    except (AttributeError, KeyError, OSError, ValueError):
        return None


def endpoint(directory, operation, *, rescue=False):
    # Stay within the Unix socket path limit even in a deep checkout.
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("The owner workdir must be private to its launcher")
        name = "rescue.sock" if rescue else "owner.sock"
        operation(f"/proc/self/fd/{fd}/{name}")
    finally:
        os.close(fd)


def send(sock, data):
    if sock.send(data) != len(data):
        raise ConnectionError("Short console packet")


def receive(sock):
    data = sock.recv(LIMIT+1)
    if not data or len(data) > LIMIT:
        raise ConnectionError("Missing or oversized console packet")
    return data


class Console:
    """Keep all I/O nonblocking on the scheduler side, including a stalled PTY."""

    def __init__(self, sock, terminal_type, rescue=False):
        self.rescue = rescue
        self.sock = sock
        self.tty = terminal_type(True)
        self.pid = self.request = self.status = None
        # This console's foreground process group. The guest shell moves it
        # with TIOCSPGRP. Ctrl-C ends the group it names at that moment.
        self.foreground = None
        self.created = time.monotonic_ns()
        self.confirmed = self.interactive = False
        self.proof = bytearray()
        self.pending = self.input = self.go = b""

    def read(self, count):
        if self.go:
            data, self.go = self.go[:count], self.go[count:]
            return data
        if not self.confirmed:
            return None
        return self.tty.read(count) if self.interactive else b""

    def ready(self):
        return bool(self.go) or self.confirmed and (not self.interactive or self.tty.ready())

    def ioctl(self, mem, op, ptr):
        return self.tty.ioctl(mem, op, ptr)

    def write(self, data, stderr):
        if not self.confirmed:
            self.proof.extend(data[:256])
            if len(self.proof) > 256 or stderr:
                self.status = 125
            elif self.proof.endswith(b"\n"):
                self.pending = b"p" + self.proof
            return min(256, len(data))
        if self.interactive:
            try:
                return self.tty.write(data, stderr)
            except BlockingIOError:
                return None
        if self.pending:
            return None
        self.pending = (b"e" if stderr else b"o") + data[:16384]
        return len(self.pending)-1

    def start(self, data, access, provider, env):
        hello = parse(data)
        if not isinstance(hello, dict) or hello.get("world") != access.world:
            raise ValueError("World changed")
        if hello.get("action") == "stop":
            return False
        request, start, command = hello.get("request"), hello.get("start"), hello.get("command")
        now = time.monotonic_ns()
        if (hello.get("action") != "open" or not identifier(request) or type(start) is not int
                or not 0 < start <= now or start < now-IDLE_NS
                or command is not None and (not isinstance(command, str) or "\0" in command)):
            raise ValueError("Invalid request")
        if command is not None:
            command.encode()
        if request in access.requests:
            raise ValueError("Duplicate request")
        self.request, self.received = request, now
        if not access.begin(request, start, now, peer_uid(self.sock)):
            raise ValueError("Console offer not granted")
        self.want_tty = command is None
        argv = ["/bin/sh", "-c", PROBE, "owner", request, "/bin/sh"]
        argv.extend(["-i"] if self.want_tty else ["-c", command])
        if provider.reserve_hart:
            provider.log.note("Owner capacity", request=request, reserve=self.rescue,
                              occupied=len(provider.tasks), reserved_hart=provider.reserve_hart)
        provider.launch(argv, env, console=self)
        return True

    def acknowledge(self, data, access, provider):
        ack = parse(data)
        now = time.monotonic_ns()
        if (not isinstance(ack, dict) or type(ack.get("client_ns")) is not int
                or not self.received <= ack["client_ns"] <= now or self.pending):
            raise ValueError("Invalid control acknowledgement")
        if self.want_tty:
            size = ack.get("size")
            if not isinstance(size, list) or len(size) != 2 or not all(
                    type(v) is int and 0 <= v <= 65535 for v in size):
                raise ValueError("Invalid terminal size")
            master, slave = os.openpty()
            self.tty.master, self.tty.input, self.tty.output = master, slave, slave
            os.set_blocking(master, False)
            os.set_blocking(slave, False)
            termios.tcsetwinsize(slave, size)
        # Hand each witness's reading to the journal. It derives the terms.
        # The command stays held unless every term was measured and held.
        receipt = ack.get("proof")
        if not (isinstance(receipt, str) and re.fullmatch("[0-9a-f]{64}", receipt)):
            receipt = None
        if not access.confirm(self.request, bytes(self.proof), ack["client_ns"], time.monotonic_ns(),
                              receipt=receipt, peer_uid=peer_uid(self.sock),
                              namespace=namespace(provider, self.pid)):
            raise ValueError("Control not confirmed")
        self.confirmed = True
        self.interactive = self.want_tty
        self.go = b"ok\n"

    def pump(self, provider):
        if self.interactive and not self.pending and select.select([self.tty.master], [], [], 0)[0]:
            self.pending = b"o" + os.read(self.tty.master, 16384)
        if self.pending:
            try:
                send(self.sock, self.pending)
                self.pending = b""
            except BlockingIOError:
                pass
        elif self.status is not None:
            send(self.sock, b"x" + str(self.status).encode())
            return False
        if self.input:
            # Detect a vanished writer even if its PTY input queue is full.
            poll = select.poll()
            poll.register(self.sock, select.POLLHUP | select.POLLERR)
            if poll.poll(0):
                raise ConnectionError("Detached while writing")
            try:
                self.input = self.input[os.write(self.tty.master, self.input):]
            except BlockingIOError:
                pass
        if not self.input and select.select([self.sock], [], [], 0)[0]:
            data = receive(self.sock)
            if not self.interactive or data[:1] != b"i":
                raise ValueError("Unexpected input")
            self.input = data[1:]
            if b"\x03" in self.input:
                self.input = self.input.rsplit(b"\x03", 1)[1]
                termios.tcflush(self.tty.input, termios.TCIFLUSH)
                self.interrupt(provider)
        return True

    def interrupt(self, provider):
        """Deliver Ctrl-C to this console's foreground job, never to its shell."""
        for p in list(provider.tasks.values()):
            if p.console is self and p.group == self.foreground and p.pid != self.pid:
                provider.finish(p, abi.SIGINT)
        self.tty.cancel_line(self.foreground == self.pid)

    def close(self, provider, access):
        status = self.status if self.status is not None else -1
        self.sock.close()
        if self.tty.master is not None:
            os.close(self.tty.master)
            os.close(self.tty.input)
        for p in list(provider.tasks.values()):
            if p.console is self:
                provider.finish(p, 1)
        if self.request is not None:
            access.disconnect(self.request, status, time.monotonic_ns())


def serve(directory, spec, budget_ms, provider, env, *, boot=None):
    world = boot.world if boot else secrets.token_hex(16)
    mark(provider.tree, world)
    terminal_type = type(provider.terminal)
    access = Access(directory, provider.log, spec, world, budget_ms, os.geteuid())
    consoles = set()
    (directory / "receipts").mkdir(mode=0o700)
    with ExitStack() as stack:
        listeners = {}
        for rescue in ([False, True] if boot else [False]):
            listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
            endpoint(directory, listener.bind, rescue=rescue)
            path = directory / ("rescue.sock" if rescue else "owner.sock")
            stack.callback(path.unlink, missing_ok=True)
            path.chmod(0o600)
            listener.listen(8)
            listener.setblocking(False)
            listeners[listener] = rescue
        descriptor = directory / "owner.tmp"
        descriptor.write_text(encode(dict(world=world, budget_ms=budget_ms))+"\n")
        descriptor.replace(directory / "owner.json")
        if boot:
            boot.publish()
            print(f"Machine {boot.profile['machine']} boot {boot.epoch}.", flush=True)
        print(f"World {world} ready. Use ./positron world unix --attach {boot.root if boot else directory}",
              flush=True)
        stopping = False
        try:
            while not stopping:
                now = time.monotonic_ns()
                access.tick(now)
                for listener in select.select(list(listeners), [], [], 0)[0]:
                    rescue = listeners[listener]
                    sock, _ = listener.accept()
                    sock.setblocking(False)
                    count = sum(c.rescue == rescue for c in consoles)
                    if peer_allowed(sock) and count < (3 if rescue else 32):
                        consoles.add(Console(sock, terminal_type, rescue))
                    else:
                        sock.close()
                for c in list(consoles):
                    try:
                        if not c.confirmed:
                            limit = max(IDLE_NS, budget_ms*1_000_000) if c.request else IDLE_NS
                            if now-c.created > limit:
                                raise TimeoutError("Expired attachment")
                            if c.pending:
                                send(c.sock, c.pending)
                                c.pending = b""
                            if not select.select([c.sock], [], [], 0)[0]:
                                if c.status is not None:
                                    raise ConnectionError("Guest probe failed")
                                continue
                            data = receive(c.sock)
                            if c.request is None:
                                if c.start(data, access, provider, env):
                                    continue
                                if any(other.request for other in consoles):
                                    raise ValueError("Close active consoles before stopping")
                                send(c.sock, b"x0")
                                stopping = True
                                break
                            c.acknowledge(data, access, provider)
                            continue
                        if c.pump(provider):
                            continue
                    except (ValueError, OSError, RecursionError) as exc:
                        try:
                            send(c.sock, b"!" + str(exc).encode()[:256])
                        except OSError:
                            pass
                    consoles.remove(c)
                    c.close(provider, access)
                if not provider.advance():
                    time.sleep(.0005 if consoles else .005)
        finally:
            for c in consoles:
                c.close(provider, access)
    return access.finish()


def client(directory: Path, command, *, stop=False, pin=None, rescue=False):
    descriptor = parse((directory / "owner.json").read_text())
    world = descriptor.get("world") if isinstance(descriptor, dict) else None
    if not identifier(world) or pin is not None and pin != world:
        raise ValueError("Unexpected world identity")
    budget = descriptor.get("budget_ms")
    if type(budget) is not int or not 1 <= budget <= 300_000:
        raise ValueError("Invalid owner budget")
    started = time.monotonic_ns()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        sock.settimeout(max(32, budget/1000+2))
        endpoint(directory, sock.connect, rescue=rescue)
        if not peer_allowed(sock):
            raise ValueError("Unexpected world owner")
        interactive = not stop and command is None
        if interactive and not os.isatty(0):
            raise ValueError("Use a terminal or --command")
        if stop:
            send(sock, encode(dict(action="stop", world=world)).encode())
        else:
            request = secrets.token_hex(16)
            packet = encode(dict(action="open", world=world, start=started,
                                 request=request, command=command)).encode()
            if len(packet) > LIMIT:
                raise ValueError("Console request exceeds 64 KiB")
            send(sock, packet)
            data = receive(sock)
            observed = time.monotonic_ns()
            if data != b"p" + expected(world, request):
                raise ValueError("Fresh owner control could not be verified")
            # Store receiver evidence before releasing the guest command.
            # The recorder intentionally excludes command and terminal bytes.
            with (directory / "receipts" / (request+".json")).open("x") as out:
                print(encode(dict(world=world, request=request, started_ns=started,
                                  client_ns=observed, reply=data[1:].decode("ascii"))), file=out)
                out.flush()
                os.fsync(out.fileno())
            send(sock, encode(dict(proof=proof_digest(data[1:]), client_ns=observed,
                                   size=termios.tcgetwinsize(0) if interactive else None)).encode())
        saved = termios.tcgetattr(0) if interactive else None
        try:
            if interactive:
                tty.setraw(0)
            sock.settimeout(None)
            while True:
                ready = select.select([sock, 0] if interactive else [sock], [], [])[0]
                if sock in ready:
                    packet = receive(sock)
                    tag, data = packet[:1], packet[1:]
                    if tag == b"x":
                        return int(data)
                    if tag not in (b"o", b"e"):
                        raise ValueError(data.decode(errors="replace"))
                    while data:
                        data = data[os.write(2 if tag == b"e" else 1, data):]
                if 0 in ready:
                    data = os.read(0, 4096)
                    if not data or b"\x1d" in data:
                        return 0
                    send(sock, b"i"+data)
        finally:
            if interactive:
                termios.tcsetattr(0, termios.TCSADRAIN, saved)
