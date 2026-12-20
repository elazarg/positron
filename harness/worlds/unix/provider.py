"""External Linux/RV64 personality. All numbers below belong to guest ABIs.

Named guest constants come from abi.py. A Python OSError carries a host errno
and is translated once, where a call returns to the guest.
"""
from __future__ import annotations

import errno
import os
import stat
import struct
import time
import traceback
from collections import Counter, deque
from dataclasses import dataclass, field

from harness.elf import ElfError, ElfImage

from . import abi
from .abi import s64, u32
from .control import Services
from .files import Handle, MAX_FDS, Node, Tree, require, signed
from .machine import BANK, MASK, SLOTS, Memory, enter, returned

FAULT_NOTES = 32  # Transcript entries for provider faults. The counts stay complete.


class Halt(ValueError):
    """Stop the supervisor. No guest return is trustworthy after a lost journal entry."""


@dataclass
class Task:
    pid: int
    parent: int
    mem: Memory
    cwd: Node
    fds: dict
    frame: list
    cloexec: set = field(default_factory=set)
    mask: int = 0o022
    group: int = 1
    heap: int = 0
    heap_base: int = 0
    mappings: dict = field(default_factory=dict)
    command: list = field(default_factory=list)
    executable: str = ""
    deadline: float | None = None
    pending: bool = False
    hart: int | None = None
    last_hart: int | None = None
    children: dict = field(default_factory=dict)
    dispositions: dict = field(default_factory=dict)
    sigmask: int = 0
    suspended: list | None = None
    instance: int | None = None
    awaiting_dispatch: bool = False
    console: object | None = None

    def mapping_base(self):
        return min(self.mappings, default=BANK - (1 << 20))

    def reserve(self, length):
        ceiling = BANK - (1 << 20)
        for base, size in sorted(self.mappings.items(), reverse=True):
            if ceiling - length >= base + size:
                break
            ceiling = base
        start = ceiling - length
        require(length and start >= self.heap, errno.ENOMEM)
        self.mappings[start] = length
        return start

    def unmap(self, start, length):
        end = start + length
        for base, size in list(self.mappings.items()):
            if end <= base or start >= base + size:
                continue
            del self.mappings[base]
            if base < start:
                self.mappings[base] = start - base
            if end < base + size:
                self.mappings[end] = base + size - end

    def get(self, fd):
        fd = signed(fd)
        require(fd in self.fds, errno.EBADF)
        return self.fds[fd]

    def put(self, handle, *, minimum=0, fd=None, cloexec=False):
        if fd is None:
            fd = next((i for i in range(minimum, MAX_FDS) if i not in self.fds), None)
            require(fd is not None, errno.EMFILE)
        require(0 <= fd < MAX_FDS, errno.EBADF)
        self.fds[fd] = handle
        self.cloexec.discard(fd)
        if cloexec:
            self.cloexec.add(fd)
        return fd

    def base(self, fd, path):
        if path.startswith("/") or signed(fd) == -100:
            return self.cwd
        return self.get(fd).node


class Provider:
    def __init__(self, ram, harts, binary, image, terminal, log, interrupt, user="guest", contract=None):
        self.ram = ram
        self.harts = harts
        self.tree = Tree(binary, user)
        self.home_store = None
        self.reserve_hart = None
        self.image = image
        self.contract = contract
        self.code = contract.pages if contract else None
        self.terminal = terminal
        self.interrupt = interrupt
        self.log = log
        self.tasks = {}
        self.next_pid = 2
        self.foreground = 1
        self.syscalls = Counter()
        self.unimplemented = Counter()
        self.dispatches = Counter()
        self.provider_counts = Counter()
        self.migrations = 0
        self.spills = 0
        self.forks = 0
        self.fault_counts = Counter()
        self.faults = deque(maxlen=16)
        self.trace = self.stderr = None
        self.status = None
        self.start_time = time.monotonic()

    def allocate(self, console=None):
        if self.reserve_hart:
            used = sum(p.console.rescue == console.rescue for p in self.tasks.values())
            require(used < (5 if console.rescue else SLOTS - 5), errno.EAGAIN)
        used = {p.mem.slot for p in self.tasks.values()}
        slot = next((i for i in range(SLOTS) if i not in used), None)
        require(slot is not None, errno.EAGAIN)
        return Memory(self.ram, slot, code=self.code)

    def launch(self, argv, env, stdout=None, *, console=None):
        if console is None:
            self.status = None
            pid = 1
        else:
            pid = self.next_pid
            self.next_pid += 1
            console.pid = console.foreground = pid
        fds = {i: Handle(self.tree.tty, abi.O_RDWR) for i in range(3)}
        if stdout is not None:
            fds[1] = Handle(stdout, abi.O_WRONLY)
        proc = Task(pid, 0, self.allocate(console), self.tree.home, fds, [], group=pid, console=console)
        if console is not None:
            console.stderr = fds[2]
        self.execute(proc, "/bin/busybox", argv, env, phase="catalog" if stdout is not None else "shell")
        self.tasks[pid] = proc

    def journal(self, operation, *args, **kwargs):
        """Use the image contract. A refusal is a guest error, any other failure stops the session."""
        try:
            return getattr(self.contract, operation)(*args, **kwargs)
        except OSError:
            raise
        except Exception as exc:
            raise Halt(str(exc)) from exc

    def publish_process(self, p):
        # The process table is also an ordinary view in the virtual tree. Its
        # bytes belong to the system, so a full guest volume cannot fail a
        # fork, an exec or a process group change part of the way through.
        prefix = f"/proc/{p.pid}"
        if str(p.pid) not in self.tree.proc.children:
            self.tree.add(prefix, stat.S_IFDIR | 0o555, owner=1000)
        name = os.path.basename(p.command[0])
        leader = p.console.pid if p.console else 1
        foreground = p.console.foreground if p.console else self.foreground
        fields = [p.parent, p.group, leader, 0, foreground] + [0] * 44
        line = f"{p.pid} ({name}) R " + " ".join(map(str, fields)) + "\n"
        contents = {
            "stat": os.fsencode(line),
            "comm": os.fsencode(name + "\n"),
            "cmdline": b"".join(os.fsencode(arg) + b"\0" for arg in p.command),
        }
        for leaf, data in contents.items():
            node = self.tree.add(f"{prefix}/{leaf}", stat.S_IFREG | 0o444, owner=1000)
            node.write(0, data, internal=True)
        self.tree.add(prefix + "/exe", stat.S_IFLNK | 0o777, target=p.executable)

    def program(self, node):
        if node is self.tree.executable:
            return self.image
        require(node.size <= BANK, errno.ENOEXEC)
        binary = node.read(0, node.size)
        try:
            image = ElfImage.parse(binary)
        except ElfError as exc:
            raise OSError(errno.ENOEXEC, "invalid program") from exc
        require(binary[16:18] == b"\x02\x00" and not image.relocated, errno.ENOEXEC)
        require(image.entry_loaded and 4096 <= image.load_addr and image.end_addr < BANK - (2 << 20),
                errno.ENOEXEC)
        return image

    def execute(self, proc, path, argv, env, phase="exec"):
        # execve can use /proc/self/exe before this task has issued any
        # filesystem calls. The previous caller may already have exited.
        self.tree.current.target = str(proc.pid)
        self.tree.current.size = len(self.tree.current.target)
        node = self.tree.resolve(proc.cwd, path)
        require(stat.S_ISREG(node.mode) and node.mode & 0o111, errno.EACCES)
        if self.contract:
            # Resolve once. Even a matching copy loads from the immutable,
            # already parsed image. No interpreter redirection in this mode.
            action = self.journal("admission", node, proc.pid, phase)
            image = self.image
            previous = proc.mem.text_digest() if proc.instance is not None else None
        elif node.read(0, 2) == b"#!":
            line = node.read(0, 256).split(b"\n", 1)[0]
            interp = os.fsdecode(line[2:]).split(None, 1)
            require(interp, errno.ENOEXEC)
            node = self.tree.resolve(proc.cwd, interp[0])
            require(node.mode & 0o111, errno.EACCES)
            argv = [*interp, path, *argv[1:]]
            path = interp[0]
        if not self.contract:
            image = self.program(node)
        # Looking up a removed working directory can fail. Do it before
        # loading anything, and only for paths that actually depend on it.
        executable = "/bin/busybox" if node is self.tree.executable else path
        if not executable.startswith("/"):
            executable = os.path.join(proc.cwd.path(), executable)
        proc.frame = proc.mem.load(image, argv or [path], env)
        if self.contract:
            self.journal("record", **action)
            if previous is not None:
                self.journal("retire", proc, previous)
            proc.instance = action["instance"]
            proc.awaiting_dispatch = True
        proc.command = argv or [path]
        proc.executable = executable
        proc.heap_base = proc.heap = (image.end_addr + 4095) & ~4095
        proc.mappings.clear()
        for fd in proc.cloexec:
            proc.fds.pop(fd, None)
        proc.cloexec.clear()
        proc.dispositions.clear()
        proc.suspended = None
        self.publish_process(proc)

    def fork(self, proc, flags, stack):
        # fork and vfork are both private copies. Refuse shared thread state.
        require(not flags & abi.CLONE_THREAD, errno.ENOSYS)
        pid = self.next_pid
        # A free slot stays free until the child enters the table below. An
        # abandoned copy is overwritten by the next load or fork of that slot.
        memory = self.allocate(proc.console)
        memory.copy_from(proc.mem)
        frame = proc.frame.copy()
        frame[0] += 4
        frame[2] = memory.satp
        frame[13] = 0
        if stack:
            frame[5] = stack
        child = Task(pid, proc.pid, memory, proc.cwd, proc.fds.copy(), frame,
                     cloexec=proc.cloexec.copy(), mask=proc.mask, group=proc.group,
                     heap=proc.heap, heap_base=proc.heap_base, mappings=proc.mappings.copy(),
                     command=proc.command, executable=proc.executable, sigmask=proc.sigmask,
                     dispositions=proc.dispositions.copy(), console=proc.console)
        try:
            self.publish_process(child)
            if self.contract:
                # The journal entry cannot be withdrawn, so it is the last step that can fail.
                child.instance = self.contract.history.seq + 1
                self.journal("record", kind="fork", pid=pid, parent=proc.pid, instance=child.instance)
        except BaseException:
            # Nothing else refers to the child yet. Remove its only visible trace.
            self.tree.proc.children.pop(str(pid), None)
            raise
        self.tasks[pid] = child
        self.next_pid += 1
        self.forks += 1
        return pid

    def finish(self, proc, status):
        if proc.hart is not None:
            self.interrupt(proc.hart)
        if self.contract:
            self.journal("retire", proc, proc.mem.text_digest())
        del self.tasks[proc.pid]
        self.tree.proc.children.pop(str(proc.pid), None)
        leader = proc.console.pid if proc.console else 1
        if proc.pid == leader:
            owner = proc.console or self
            owner.status = (status >> 8) if not status & 127 else 128 + (status & 127)
        elif proc.parent in self.tasks:
            self.tasks[proc.parent].children[proc.pid] = (proc.group, status)
        for task in self.tasks.values():
            if task.parent == proc.pid:
                task.parent = leader

    def wait(self, proc, pid, addr, options):
        def matches(child, group):
            return (pid == -1 or pid == child or
                    (pid == 0 and proc.group == group) or (pid < -1 and -pid == group))

        for child, (group, status) in proc.children.items():
            if matches(child, group):
                if addr:
                    proc.mem.write(addr, struct.pack("<I", status))
                del proc.children[child]
                return child
        require(any(t.parent == proc.pid and matches(t.pid, t.group)
                    for t in self.tasks.values()), errno.ECHILD)
        return 0 if options & abi.WNOHANG else None

    def pipe(self, proc, addr, flags):
        flags = u32(flags)
        require(not flags & ~(abi.O_CLOEXEC | abi.O_NONBLOCK | abi.O_DIRECT), errno.EINVAL)
        proc.mem.guard(addr, 8)
        require(len(proc.fds) <= MAX_FDS - 2, errno.EMFILE)
        node = self.tree.node(stat.S_IFIFO | 0o600, device="pipe")
        node.buffer = bytearray()
        fds = [proc.put(Handle(node, mode | (flags & abi.O_NONBLOCK)),
                        cloexec=flags & abi.O_CLOEXEC) for mode in (abi.O_RDONLY, abi.O_WRONLY)]
        proc.mem.write(addr, struct.pack("<ii", *fds))
        return 0

    def pipe_peer(self, handle):
        return any(h.node is handle.node and h is not handle
                   for t in self.tasks.values() for h in t.fds.values())

    def read(self, handle, count, offset=None):
        node = handle.node
        require(handle.flags & abi.O_ACCMODE != abi.O_WRONLY, errno.EBADF)
        if count == 0 or node.device == "null":
            return b""
        if node.device == "tty":
            return self.terminal.read(count)
        if node.device == "pipe":
            if not node.buffer and self.pipe_peer(handle):
                require(not handle.flags & abi.O_NONBLOCK, errno.EAGAIN)
                return None
            data = node.buffer[:count]
            del node.buffer[:count]
            return data
        if node.device in ("random", "urandom"):
            return os.urandom(count)
        if node.device == "zero":
            return bytes(count)
        data = node.read(handle.offset if offset is None else offset, count)
        if offset is None:
            handle.offset += len(data)
        return data

    def write(self, handle, data, offset=None):
        node = handle.node
        require(handle.flags & abi.O_ACCMODE != abi.O_RDONLY, errno.EBADF)
        if node.device == "tty":
            return self.terminal.write(data, handle is self.stderr)
        if node.device == "pipe":
            require(self.pipe_peer(handle), errno.EPIPE)
            space = 65536 - len(node.buffer)
            if space < min(4096, len(data)):
                require(not handle.flags & abi.O_NONBLOCK, errno.EAGAIN)
                return None
            node.buffer.extend(data[:space])
            return min(len(data), space)
        if node.device:
            return len(data)
        start = handle.offset if offset is None else offset
        if handle.flags & abi.O_APPEND:
            start = node.size
        spilled = node.spilled
        count = node.write(start, data)
        if node.spilled and not spilled:
            self.spills += 1
            self.log.note("inode moved to temporary backing", inode=node.ino, size=node.size)
        if offset is None:
            handle.offset = start + count
        return count

    def transfer(self, proc, nr, fd, addr, count, off):
        handle = proc.get(fd)
        mem = proc.mem
        reading = nr in (63, 65, 67)
        offset = None
        if nr in (67, 68):  # pread64 and pwrite64 take a signed loff_t.
            offset = s64(off)
            require(offset >= 0, errno.EINVAL)
            require(handle.node.device not in ("pipe", "tty"), errno.ESPIPE)
        if nr in (65, 66):
            require(count <= abi.IOV_MAX, errno.EINVAL)
            vectors = list(struct.iter_unpack("<QQ", mem.read(addr, count * 16))) if count else []
            require(sum(size for _, size in vectors) <= abi.OFFSET_MAX, errno.EINVAL)
        else:
            vectors = [(addr, count)]
        # Refuse every bad range before the first byte moves or an offset advances.
        for ptr, size in vectors:
            if size:
                (mem.guard if reading else mem.check)(ptr, size)
        total = 0
        for ptr, size in vectors:
            if not size:
                continue
            if reading:
                data = self.read(handle, size, offset)
                if data is None:
                    return total or None
                mem.write(ptr, data)
                n = len(data)
            else:
                n = self.write(handle, mem.read(ptr, size), offset)
                if n is None:
                    return total or None
            total += n
            if n < size:
                break
        return total

    def descriptor(self, p, nr, fd, arg, value):
        fd = signed(fd)
        handle = p.get(fd)
        if nr == 23:
            return p.put(handle)
        if nr == 24:
            target = signed(arg)
            require(fd != target and not u32(value) & ~abi.O_CLOEXEC, errno.EINVAL)
            return p.put(handle, fd=target, cloexec=value & abi.O_CLOEXEC)
        if nr == 57:
            del p.fds[fd]
            p.cloexec.discard(fd)
            return 0
        command = u32(arg)
        if command in (abi.F_DUPFD, abi.F_DUPFD_CLOEXEC):
            require(value < MAX_FDS, errno.EINVAL)
            return p.put(handle, minimum=value, cloexec=command == abi.F_DUPFD_CLOEXEC)
        if command == abi.F_GETFD:
            return int(fd in p.cloexec)
        if command == abi.F_SETFD:
            p.put(handle, fd=fd, cloexec=value & abi.FD_CLOEXEC)
            return 0
        if command == abi.F_GETFL:
            return handle.flags
        if command == abi.F_SETFL:
            mask = abi.O_NONBLOCK | abi.O_APPEND
            handle.flags = (handle.flags & ~mask) | (value & mask)
            return 0
        raise OSError(errno.EINVAL, "fcntl")

    def filesystem(self, p, nr, a, b, c, d, e):
        tree, mem = self.tree, p.mem
        tree.current.target = str(p.pid)
        tree.current.size = len(tree.current.target)
        if nr == 17:
            path = os.fsencode(p.cwd.path()) + b"\0"
            require(len(path) <= b, errno.ERANGE)
            mem.write(a, path)
            return len(path)
        if nr in (49, 50):
            node = tree.resolve(p.cwd, mem.string(a)) if nr == 49 else p.get(a).node
            require(node.directory(), errno.ENOTDIR)
            p.cwd = node
            return 0
        if nr in (43, 44):
            if nr == 43:
                tree.resolve(p.cwd, mem.string(a))
            else:
                p.get(a)
            mem.write(b, tree.usage())
            return 0
        if nr in (45, 46):
            length = s64(b)
            require(length >= 0, errno.EINVAL)
            node = tree.resolve(p.cwd, mem.string(a)) if nr == 45 else p.get(a).node
            tree.writable(node)
            node.truncate(length)
            return 0
        if nr == 36:
            path = mem.string(c)
            parent, name = tree.parent(p.base(b, path), path)
            target = mem.string(a)
            require(target, errno.ENOENT)
            tree.create(parent, name, stat.S_IFLNK | 0o777, target=target)
            return 0
        if nr in (52, 80) or (nr == 88 and not b):
            node = p.get(a).node
        else:
            path = mem.string(b)
            start = p.base(a, path)
            if nr == 56:
                flags = u32(c)
                # Find the descriptor first. A refused open must not create or truncate.
                require(len(p.fds) < MAX_FDS, errno.EMFILE)
                handle = tree.open(start, path, flags, d & 0o777 & ~p.mask)
                return p.put(handle, cloexec=flags & abi.O_CLOEXEC)
            if nr == 34:
                tree.create(*tree.parent(start, path), stat.S_IFDIR | (c & 0o777 & ~p.mask))
                return 0
            if nr == 35:
                require(not u32(c) & ~abi.AT_REMOVEDIR, errno.EINVAL)
                tree.remove(*tree.parent(start, path), bool(c & abi.AT_REMOVEDIR))
                return 0
            if nr in (38, 276, 37):
                dest = mem.string(d)
                target = tree.parent(p.base(c, dest), dest)
                if nr == 37:
                    require(not u32(e) & ~(abi.AT_SYMLINK_FOLLOW | abi.AT_EMPTY_PATH), errno.EINVAL)
                    node = tree.resolve(start, path, follow=bool(e & abi.AT_SYMLINK_FOLLOW))
                    tree.link(node, target)
                else:
                    tree.rename(tree.parent(start, path), target, u32(e) if nr == 276 else 0)
                return 0
            follow = nr != 78 and not (nr in (79, 88) and d & abi.AT_SYMLINK_NOFOLLOW)
            node = (start if nr == 79 and d & abi.AT_EMPTY_PATH and not path
                    else tree.resolve(start, path, follow=follow))
        if nr in (48, 439):
            require(not u32(c) & ~7, errno.EINVAL)
            if c & 2:
                tree.writable(node)
            if c & 1:
                require(node.mode & 0o111, errno.EACCES)
        elif nr in (52, 53):
            require(node.owner == 1000, errno.EPERM)
            node.mode = stat.S_IFMT(node.mode) | ((b if nr == 52 else c) & 0o777)
        elif nr == 78:
            require(node.target and signed(d) > 0, errno.EINVAL)
            data = os.fsencode(node.target)[:signed(d)]
            mem.write(c, data)
            return len(data)
        elif nr in (79, 80):
            mem.write(b if nr == 80 else c, node.attributes())
        elif nr == 88:
            tree.writable(node)
            node.modified = time.time_ns()
        return 0

    def poll(self, proc, addr, count, timeout):
        count = u32(count)
        require(count <= MAX_FDS, errno.EINVAL)
        # Read every request and check the reply range before reporting anything.
        fds = bytearray(proc.mem.read(addr, count * 8)) if count else bytearray()
        if count:
            proc.mem.guard(addr, len(fds))
        expired = bool(timeout) and self.sleep(proc, timeout) == 0
        ready = 0
        for i in range(count):
            fd, events, _ = struct.unpack_from("<ihh", fds, i * 8)
            handle = proc.fds.get(fd)
            if handle is None:
                result = abi.POLLNVAL if fd >= 0 else 0
            elif handle.node.device == "tty":
                result = events & (abi.POLLOUT | (abi.POLLIN if self.terminal.ready() else 0))
            elif handle.node.device == "pipe":
                result = 0
                if handle.node.buffer:
                    result |= events & abi.POLLIN
                if len(handle.node.buffer) < 65536:
                    result |= events & abi.POLLOUT
                if not self.pipe_peer(handle):
                    result |= abi.POLLHUP
            else:
                result = events & (abi.POLLIN | abi.POLLOUT)
            struct.pack_into("<h", fds, i * 8 + 6, result)
            ready += int(bool(result))
        if not ready and not expired:
            return None
        if count:
            proc.mem.write(addr, fds)
        return ready

    def sleep(self, p, address):
        if p.deadline is None:
            sec, ns = struct.unpack("<qq", p.mem.read(address, 16))
            require(sec >= 0 and 0 <= ns < 10**9, errno.EINVAL)
            p.deadline = time.monotonic() + sec + ns / 1e9
        return 0 if time.monotonic() >= p.deadline else None

    def syscall(self, p):
        # Registers arrive as unsigned 64-bit values. Each call narrows its
        # arguments to the Linux type and range before using them.
        mem = p.mem
        nr = p.frame[20]
        a, b, c, d, e, f = p.frame[13:19]
        if nr in (17, 34, 35, 36, 37, 38, 43, 44, 45, 46, 48, 49, 50, 52, 53, 56, 78, 79, 80, 88, 276, 439):
            return self.filesystem(p, nr, a, b, c, d, e)
        if nr in (23, 24, 25, 57):
            return self.descriptor(p, nr, a, b, c)
        if nr == 29:  # ioctl
            require(p.get(a).node.device == "tty" and self.terminal.interactive, errno.ENOTTY)
            # Each console is its own session. The local terminal belongs to the provider.
            session = p.console or self
            request = u32(b)
            if request == abi.TIOCGPGRP:
                mem.write(c, struct.pack("<i", session.foreground))
                return 0
            if request == abi.TIOCSPGRP:
                group, = struct.unpack("<i", mem.read(c, 4))
                require(group >= 0, errno.EINVAL)
                require(group, errno.ESRCH)
                session.foreground = group
                return 0
            return self.terminal.ioctl(mem, request, c)
        if nr == 59:
            return self.pipe(p, a, b)
        if nr == 61:
            handle = p.get(a)
            mem.guard(b, u32(c))
            data = handle.entries(u32(c))
            mem.write(b, data)
            return len(data)
        if nr == 62:
            handle = p.get(a)
            require(not handle.node.device, errno.ESPIPE)
            whence = u32(c)
            require(whence in (0, 1, 2), errno.EINVAL)
            new = (0, handle.offset, handle.node.size)[whence] + s64(b)
            require(new >= 0, errno.EINVAL)
            require(new <= abi.OFFSET_MAX, errno.EOVERFLOW)
            handle.offset = new
            return new
        if 63 <= nr <= 68:
            return self.transfer(p, nr, a, b, c, d)
        if nr == 73:
            return self.poll(p, a, b, c)
        if nr in (93, 94):
            self.finish(p, (a & 255) << 8)
            return None
        if nr in (96, 172, 178):
            return p.pid
        if nr in (101, 115):
            return self.sleep(p, a if nr == 101 else c)
        if nr in (113, 114):
            ns = time.time_ns() if a in (0, 5) else time.monotonic_ns()
            if b:
                mem.write(b, struct.pack("<QQ", *divmod(1 if nr == 114 else ns, 10**9)))
            return 0
        if nr == 123:
            require(u32(b) >= 8, errno.EINVAL)
            mem.write(c, struct.pack("<Q", (1 << len(self.harts)) - 1))
            return 8
        if nr == 129:
            target = self.tasks.get(signed(a))
            require(target is not None, errno.ESRCH)
            signal = signed(b)
            if signal:
                require(signal in (abi.SIGINT, abi.SIGKILL, abi.SIGTERM), errno.EINVAL)
                self.finish(target, signal)
                if target is p:
                    return None
            return 0
        if nr == 133:  # rt_sigsuspend while waiting for a background child
            if not p.children:
                return None
            handler, = struct.unpack_from("<Q", p.dispositions.get(abi.SIGCHLD, bytes(8)))
            if handler <= 1:
                return -abi.EINTR
            require(p.suspended is None, errno.EINTR)
            p.suspended = p.frame.copy()
            p.suspended[0] += 4
            p.suspended[13] = -abi.EINTR & MASK
            # A sealed task returns to the first unmapped address above
            # its window. The provider completes the return on that trap.
            restorer = BANK
            if not self.contract:
                restorer = BANK - 16
                mem.write(restorer, struct.pack("<II", 0x08b00893, 0x73))
            p.frame = p.frame.copy()
            p.frame[0] = handler
            p.frame[4] = restorer
            p.frame[13] = abi.SIGCHLD
            return 0
        if nr == 139:
            require(p.suspended is not None, errno.EINVAL)
            p.frame, p.suspended = p.suspended, None
            return 0
        if nr == 134:
            # Only real signal numbers become table keys. Read the new action
            # before reporting the old one, so a bad pointer changes nothing.
            number = signed(a)
            require(1 <= number <= abi.SIGRTMAX, errno.EINVAL)
            action = mem.read(b, 24) if b else None
            require(action is None or number not in (abi.SIGKILL, abi.SIGSTOP), errno.EINVAL)
            if c:
                mem.write(c, p.dispositions.get(number, bytes(24)))
            if action is not None:
                p.dispositions[number] = action
            return 0
        if nr == 135:
            how, mask = signed(a), None
            if b:
                mask, = struct.unpack("<Q", mem.read(b, 8))
                require(0 <= how <= 2, errno.EINVAL)
            if c:
                mem.write(c, struct.pack("<Q", p.sigmask))
            if mask is not None:
                p.sigmask = (p.sigmask | mask, p.sigmask & ~mask, mask)[how]
            return 0
        if nr in (144, 146):
            require(u32(a) == 1000, errno.EPERM)
            return 0
        if nr in (154, 155, 156):
            target = self.tasks.get(signed(a) or p.pid)
            require(target is not None, errno.ESRCH)
            if nr == 154:
                group = signed(b)
                require(group >= 0, errno.EINVAL)
                previous, target.group = target.group, group or target.pid
                try:
                    self.publish_process(target)
                except BaseException:
                    target.group = previous
                    raise
                return 0
            return target.group if nr == 155 else (target.console.pid if target.console else 1)
        if nr == 158:
            require(signed(a) >= 0, errno.EINVAL)
            if signed(a):
                mem.write(b, struct.pack("<I", 1000))
            return 1
        if nr == 160:
            fields = ("Linux", "positron", "6.0-positron", "#1 POSITRON", "riscv64", "local")
            mem.write(a, b"".join(field.encode().ljust(65, b"\0") for field in fields))
            return 0
        if nr == 166:
            old, p.mask = p.mask, a & 0o777
            return old
        if nr == 169:
            seconds, ns = divmod(time.time_ns(), 10**9)
            mem.write(a, struct.pack("<QQ", seconds, ns // 1000))
            return 0
        if nr == 173:
            return p.parent
        if nr in (174, 175, 176, 177):
            return 1000
        if nr == 179:
            data = bytearray(112)
            struct.pack_into("<q", data, 0, int(time.monotonic() - self.start_time))
            struct.pack_into("<QQ", data, 32, BANK * SLOTS, BANK * (SLOTS - len(self.tasks)))
            struct.pack_into("<H", data, 80, len(self.tasks))
            struct.pack_into("<I", data, 104, 1)
            mem.write(a, data)
            return 0
        if nr == 214:
            if p.heap_base <= a < p.mapping_base():
                p.heap = a
            return p.heap
        if nr == 220:
            return self.fork(p, a, b)
        if nr == 221:
            self.execute(p, mem.string(a), mem.strings(b), mem.strings(c))
            return 0
        if self.contract and nr in (222, 226) and c & abi.PROT_EXEC:
            raise OSError(errno.EACCES, "Executable mappings are fixed")
        if nr == 222:
            require(b, errno.EINVAL)
            size = (b + 4095) & ~4095
            require(not d & abi.MAP_FIXED and size <= BANK, errno.ENOMEM)
            data = b""
            if not d & abi.MAP_ANONYMOUS:
                # The offset is a page-aligned file position that must stay
                # representable together with the length.
                node = p.get(e).node
                require(not f % 4096, errno.EINVAL)
                require(f + size <= abi.OFFSET_MAX, errno.EOVERFLOW)
                data = node.read(f, b)
            address = p.reserve(size)
            mem.write(address, data.ljust(size, b"\0"))
            return address
        if nr == 215:
            require(not a % 4096 and 0 < b <= BANK and a <= BANK - b, errno.EINVAL)
            p.unmap(a, (b + 4095) & ~4095)
            return 0
        if nr == 216:  # mremap, movable private allocation
            require(p.mappings.get(a) == b and d == 1 and 0 < c <= BANK, errno.EINVAL)
            address = p.reserve((c + 4095) & ~4095)
            mem.write(address, mem.read(a, min(b, c)).ljust(c, b"\0"))
            p.unmap(a, b)
            return address
        if nr == 260:
            return self.wait(p, signed(a), b, u32(c))
        if nr == 261:
            require(not c, errno.EPERM)
            limit = {3: 1 << 20, 7: MAX_FDS}.get(u32(b), MASK)
            if d:
                mem.write(d, struct.pack("<QQ", limit, limit))
            return 0
        if nr == 278:
            mem.guard(a, b)
            mem.write(a, os.urandom(b))
            return b
        if nr in (99, 124, 226, 233, 259):  # single-threaded compatibility hints
            return 0
        self.unimplemented[nr] += 1
        return -abi.ENOSYS

    def fault(self, p, frame, exc, services):
        """Contain a provider defect to the call that met it and keep the evidence.

        The caller receives EIO. Other tasks continue. The transcript gets the
        exception type and source positions, never its text or the arguments.
        """
        nr = frame[20]
        self.fault_counts[nr] += 1
        seq = sum(self.fault_counts.values())
        where = [f"{os.path.basename(entry.filename)}:{entry.lineno} {entry.name}"
                 for entry in traceback.extract_tb(exc.__traceback__)[-4:]]
        record = dict(seq=seq, pid=p.pid, nr=nr, error=type(exc).__name__, where=where,
                      provider=getattr(services, "active", "initial"))
        self.faults.append(dict(record, detail=str(exc)[:200], args=frame[13:19]))
        if seq <= FAULT_NOTES:
            self.log.note("provider fault", **record, guest_result="EIO",
                          last_note=seq == FAULT_NOTES)
        return -abi.EIO

    def step(self, p, services):
        if p.hart is not None:
            frame = returned(self.ram, p.hart)
            if frame is None:
                return False
            p.hart = None
            p.frame = frame
            if self.contract and p.suspended is not None and frame[:2] == [BANK, 12]:
                p.frame, p.suspended = p.suspended, None
                return True
            if frame[1] != 8:
                self.log.note("user fault", pid=p.pid, pc=frame[0], cause=frame[1])
                if self.contract:
                    self.journal("record", kind="fault", pid=p.pid, cause=frame[1])
                self.finish(p, abi.SIGILL if frame[1] == 2 else abi.SIGSEGV)
                return True
            self.syscalls[frame[20]] += 1
            p.pending = True
            services.observe(self, p)
        if p.pending:
            old = p.frame
            try:
                result = services.syscall(self, p)
            except Halt:
                raise
            except OSError as exc:
                if exc.errno == errno.EPIPE and not p.dispositions.get(
                        abi.SIGPIPE, bytes(8))[:8].strip(b"\0"):
                    self.finish(p, abi.SIGPIPE)
                    return True
                result = -abi.guest_errno(exc.errno)
            except Exception as exc:
                # One call met a provider defect. The session and its other tasks go on.
                result = self.fault(p, old, exc, services)
            # A changed namespace can survive a failed syscall (e.g. O_TRUNC
            # before fd allocation). Never report a storage failure as a
            # successful guest return or resume another task over a dirty tree.
            if self.home_store and (self.tree.changed or old[20] in
                                    (34, 35, 36, 37, 38, 45, 46, 52, 53, 88, 276)
                                    or old[20] == 56 and old[15] & (abi.O_CREAT | abi.O_TRUNC)):
                self.home_store.save(self.tree)
            if result is None:
                return p.pid not in self.tasks
            if self.trace:
                print(p.pid, old[20], *(hex(v) for v in old[13:17]), "=", result, file=self.trace)
            delivered = p.frame is old
            if delivered:
                p.frame[13] = result & MASK
                p.frame[0] += 4
            # The value in a0 is the only fact a guest acts on. Report that one.
            services.settled(self, p, old[20], result if delivered else None)
            p.pending = False
            p.deadline = None
        return True

    def run(self, trace=None, control=None):
        self.trace = trace
        self.stderr = self.tasks[1].fds[2]
        next_sample = 0
        while self.status is None:
            if control and time.monotonic() >= next_sample:
                # Snapshot provider state without recording terminal contents,
                # arguments or environment variables.
                next_sample = time.monotonic() + 1
                self.log.note("Unix provider sample", provider=control.active, revision=control.revision,
                              tasks=[dict(pid=p.pid, hart=p.hart, pending=p.pending,
                                          program=os.path.basename(p.executable))
                                     for p in self.tasks.values()],
                              dispatches=dict(self.dispatches), migrations=self.migrations,
                              calls=sum(self.syscalls.values()), unsupported=sum(self.unimplemented.values()))
            services = control.poll(self) if control else Services
            self.terminal.pump()
            if self.terminal.interrupted:
                self.terminal.interrupted = False
                if control and control.policy:
                    control.policy.interrupt(self)
                for p in list(self.tasks.values()):
                    if p.group == self.foreground and p.pid != 1:
                        self.finish(p, abi.SIGINT)
                self.terminal.cancel_line(self.foreground == 1)
            progress = self.advance(services)
            if not progress:
                time.sleep(.0002)
        if self.contract:
            for task in self.tasks.values():
                self.journal("retire", task, task.mem.text_digest())
        return self.status

    def advance(self, services=Services):
        """Collect completions and dispatch one round across all consoles."""
        progress = False
        for p in list(self.tasks.values()):
            if p.pid in self.tasks and (p.pending or p.hart is not None):
                if p.console is not None:
                    self.terminal, self.stderr = p.console, p.console.stderr
                progress |= self.step(p, services)
        busy = {p.hart for p in self.tasks.values()}
        free = [h for h in self.harts if h not in busy]
        ready = [p.pid for p in self.tasks.values() if p.hart is None and not p.pending]
        if self.reserve_hart:
            ordinary = [pid for pid in ready if not self.tasks[pid].console.rescue]
            reserve = [pid for pid in ready if self.tasks[pid].console.rescue]
            grants = list(zip(ordinary, [h for h in free if h != self.reserve_hart]))
            if reserve and self.reserve_hart in free:
                grants.append((reserve[0], self.reserve_hart))
        else:
            grants = list(services.place(self, tuple(ready), tuple(free)))
        # Validate the whole set before letting a single user context run.
        for pid, hart in grants:
            if pid not in ready or hart not in free:
                raise RuntimeError("provider attempted an invalid or duplicate dispatch")
            ready.remove(pid)
            free.remove(hart)
        for pid, hart in grants:
            p = self.tasks[pid]
            p.hart = hart
            if p.last_hart and p.last_hart != hart:
                self.migrations += 1
                self.log.note("user context moved", pid=pid, previous=p.last_hart,
                              hart=hart, pc=p.frame[0])
            p.last_hart = hart
            self.dispatches[hart] += 1
            enter(p.mem, hart, p.frame)
            if p.console is not None:
                # A continuously ready console must yield its place when
                # there are fewer harts than runnable tasks.
                self.tasks[pid] = self.tasks.pop(pid)
            if p.awaiting_dispatch:
                self.journal("record", kind="dispatch", instance=p.instance, pid=p.pid)
                p.awaiting_dispatch = False
            progress = True
        return progress
