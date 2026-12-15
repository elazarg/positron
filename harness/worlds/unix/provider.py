"""External Linux/RV64 personality. All numbers below belong to guest ABIs."""
from __future__ import annotations

import errno
import fcntl
import os
import select
import stat
import struct
import time
from collections import Counter
from dataclasses import dataclass, field

from harness.elf import ElfError, ElfImage

from .control import Services
from .files import Handle, MAX_FDS, Node, Tree, require, signed
from .machine import BANK, MASK, SLOTS, Memory, enter, returned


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
        fds = {i: Handle(self.tree.tty, os.O_RDWR) for i in range(3)}
        if stdout is not None:
            fds[1] = Handle(stdout, os.O_WRONLY)
        proc = Task(pid, 0, self.allocate(console), self.tree.home, fds, [], group=pid, console=console)
        if console is not None:
            console.stderr = fds[2]
        self.execute(proc, "/bin/busybox", argv, env, phase="catalog" if stdout is not None else "shell")
        self.tasks[pid] = proc

    def publish_process(self, p):
        # The process table is also an ordinary view in the virtual tree.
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
            node.write(0, data, internal=self.home_store is not None)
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
            action = self.contract.admission(node, proc.pid, phase)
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
        proc.frame = proc.mem.load(image, argv or [path], env)
        if self.contract:
            self.contract.record(**action)
            if previous is not None:
                self.contract.retire(proc, previous)
            proc.instance = action["instance"]
            proc.awaiting_dispatch = True
        proc.command = argv or [path]
        proc.executable = "/bin/busybox" if node is self.tree.executable else os.path.join(proc.cwd.path(), path)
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
        require(not flags & 0x10000, errno.ENOSYS)
        memory = self.allocate(proc.console)
        memory.copy_from(proc.mem)
        frame = proc.frame.copy()
        frame[0] += 4
        frame[2] = memory.satp
        frame[13] = 0
        if stack:
            frame[5] = stack
        child = Task(self.next_pid, proc.pid, memory, proc.cwd, proc.fds.copy(), frame,
                     cloexec=proc.cloexec.copy(), mask=proc.mask, group=proc.group,
                     heap=proc.heap, heap_base=proc.heap_base, mappings=proc.mappings.copy(),
                     command=proc.command, executable=proc.executable, sigmask=proc.sigmask,
                     dispositions=proc.dispositions.copy(), console=proc.console)
        self.tasks[child.pid] = child
        if self.contract:
            child.instance = self.contract.history.seq + 1
            self.contract.record(kind="fork", pid=child.pid, parent=proc.pid, instance=child.instance)
        self.publish_process(child)
        self.next_pid += 1
        self.forks += 1
        return child.pid

    def finish(self, proc, status):
        if proc.hart is not None:
            self.interrupt(proc.hart)
        if self.contract:
            self.contract.retire(proc, proc.mem.text_digest())
        del self.tasks[proc.pid]
        self.tree.proc.children.pop(str(proc.pid))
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
        return 0 if options & 1 else None

    def pipe(self, proc, addr, flags):
        proc.mem.check(addr, 8)
        require(len(proc.fds) <= MAX_FDS - 2, errno.EMFILE)
        node = self.tree.node(stat.S_IFIFO | 0o600, device="pipe")
        node.buffer = bytearray()
        fds = [proc.put(Handle(node, mode | (flags & os.O_NONBLOCK)),
                        cloexec=flags & os.O_CLOEXEC) for mode in (os.O_RDONLY, os.O_WRONLY)]
        proc.mem.write(addr, struct.pack("<ii", *fds))
        return 0

    def pipe_peer(self, handle):
        return any(h.node is handle.node and h is not handle
                   for t in self.tasks.values() for h in t.fds.values())

    def read(self, handle, count, offset=None):
        node = handle.node
        require(handle.flags & os.O_ACCMODE != os.O_WRONLY, errno.EBADF)
        if count == 0 or node.device == "null":
            return b""
        if node.device == "tty":
            return self.terminal.read(count)
        if node.device == "pipe":
            if not node.buffer and self.pipe_peer(handle):
                require(not handle.flags & os.O_NONBLOCK, errno.EAGAIN)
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
        require(handle.flags & os.O_ACCMODE != os.O_RDONLY, errno.EBADF)
        if node.device == "tty":
            return self.terminal.write(data, handle is self.stderr)
        if node.device == "pipe":
            require(self.pipe_peer(handle), errno.EPIPE)
            space = 65536 - len(node.buffer)
            if space < min(4096, len(data)):
                require(not handle.flags & os.O_NONBLOCK, errno.EAGAIN)
                return None
            node.buffer.extend(data[:space])
            return min(len(data), space)
        if node.device:
            return len(data)
        start = handle.offset if offset is None else offset
        if handle.flags & os.O_APPEND:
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
        offset = off if nr in (67, 68) else None
        if nr in (65, 66):
            require(count <= 1024, errno.EINVAL)
            vectors = struct.iter_unpack("<QQ", mem.read(addr, count * 16))
        else:
            vectors = [(addr, count)]
        total = 0
        for ptr, size in vectors:
            if not size:
                continue
            mem.check(ptr, size)
            if nr in (63, 65, 67):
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
        handle = p.get(fd)
        if nr == 23:
            return p.put(handle)
        if nr == 24:
            require(fd != arg, errno.EINVAL)
            return p.put(handle, fd=arg, cloexec=value & os.O_CLOEXEC)
        if nr == 57:
            del p.fds[fd]
            p.cloexec.discard(fd)
            return 0
        if arg in (fcntl.F_DUPFD, fcntl.F_DUPFD_CLOEXEC):
            return p.put(handle, minimum=value, cloexec=arg == fcntl.F_DUPFD_CLOEXEC)
        if arg == fcntl.F_GETFD:
            return int(fd in p.cloexec)
        if arg == fcntl.F_SETFD:
            p.put(handle, fd=fd, cloexec=value & 1)
            return 0
        if arg == fcntl.F_GETFL:
            return handle.flags
        if arg == fcntl.F_SETFL:
            mask = os.O_NONBLOCK | os.O_APPEND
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
            node = tree.resolve(p.cwd, mem.string(a)) if nr == 45 else p.get(a).node
            tree.writable(node)
            node.truncate(b)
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
                handle = tree.open(start, path, c, d & 0o777 & ~p.mask)
                return p.put(handle, cloexec=c & os.O_CLOEXEC)
            if nr == 34:
                tree.create(*tree.parent(start, path), stat.S_IFDIR | (c & 0o777 & ~p.mask))
                return 0
            if nr == 35:
                tree.remove(*tree.parent(start, path), bool(c & 0x200))
                return 0
            if nr in (38, 276, 37):
                dest = mem.string(d)
                target = tree.parent(p.base(c, dest), dest)
                if nr == 37:
                    node = tree.resolve(start, path, follow=bool(e & 0x400))
                    tree.link(node, target)
                else:
                    tree.rename(tree.parent(start, path), target, e if nr == 276 else 0)
                return 0
            follow = nr != 78 and not (nr in (79, 88) and d & 0x100)
            node = start if nr == 79 and d & 0x1000 and not path else tree.resolve(start, path, follow=follow)
        if nr in (48, 439):
            if c & 2:
                tree.writable(node)
            if c & 1:
                require(node.mode & 0o111, errno.EACCES)
        elif nr in (52, 53):
            require(node.owner == 1000, errno.EPERM)
            node.mode = stat.S_IFMT(node.mode) | ((b if nr == 52 else c) & 0o777)
        elif nr == 78:
            require(node.target, errno.EINVAL)
            data = os.fsencode(node.target)[:d]
            mem.write(c, data)
            return len(data)
        elif nr in (79, 80):
            mem.write(b if nr == 80 else c, node.attributes())
        elif nr == 88:
            tree.writable(node)
            node.modified = time.time_ns()
        return 0

    def poll(self, proc, addr, count, timeout):
        require(count <= MAX_FDS, errno.EINVAL)
        ready = 0
        for i in range(count):
            ptr = addr + i * 8
            fd, events, _ = struct.unpack("<ihh", proc.mem.read(ptr, 8))
            handle = proc.fds.get(fd)
            if handle is None:
                result = select.POLLNVAL if fd >= 0 else 0
            elif handle.node.device == "tty":
                result = events & (select.POLLOUT | (select.POLLIN if self.terminal.ready() else 0))
            elif handle.node.device == "pipe":
                result = 0
                if handle.node.buffer:
                    result |= events & select.POLLIN
                if len(handle.node.buffer) < 65536:
                    result |= events & select.POLLOUT
                if not self.pipe_peer(handle):
                    result |= select.POLLHUP
            else:
                result = events & (select.POLLIN | select.POLLOUT)
            proc.mem.write(ptr + 6, struct.pack("<h", result))
            ready += int(bool(result))
        if ready:
            return ready
        return self.sleep(proc, timeout) if timeout else None

    def sleep(self, p, address):
        if p.deadline is None:
            sec, ns = struct.unpack("<qq", p.mem.read(address, 16))
            require(sec >= 0 and 0 <= ns < 10**9, errno.EINVAL)
            p.deadline = time.monotonic() + sec + ns / 1e9
        return 0 if time.monotonic() >= p.deadline else None

    def syscall(self, p):
        mem = p.mem
        nr = p.frame[20]
        a, b, c, d, e, f = p.frame[13:19]
        if nr in (17, 34, 35, 36, 37, 38, 43, 44, 45, 46, 48, 49, 50, 52, 53, 56, 78, 79, 80, 88, 276, 439):
            return self.filesystem(p, nr, a, b, c, d, e)
        if nr in (23, 24, 25, 57):
            return self.descriptor(p, nr, a, b, c)
        if nr == 29:  # ioctl
            require(p.get(a).node.device == "tty" and self.terminal.interactive, errno.ENOTTY)
            session = p.console or self
            if b == 0x540f:
                mem.write(c, struct.pack("<i", session.foreground))
                return 0
            if b == 0x5410:
                self.foreground, = struct.unpack("<i", mem.read(c, 4))
                return 0
            return self.terminal.ioctl(mem, b, c)
        if nr == 59:
            return self.pipe(p, a, b)
        if nr == 61:
            data = p.get(a).entries(c)
            mem.write(b, data)
            return len(data)
        if nr == 62:
            handle = p.get(a)
            require(not handle.node.device, errno.ESPIPE)
            require(c in (0, 1, 2), errno.EINVAL)
            displacement = b - (1 << 64) if b >> 63 else b
            new = (0, handle.offset, handle.node.size)[c] + displacement
            require(0 <= new < 1 << 63, errno.EINVAL)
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
            require(b >= 8, errno.EINVAL)
            mem.write(c, struct.pack("<Q", (1 << len(self.harts)) - 1))
            return 8
        if nr == 129:
            target = self.tasks.get(a)
            require(target is not None, errno.ESRCH)
            if b:
                require(b in (2, 9, 15), errno.EINVAL)
                self.finish(target, b)
                if target is p:
                    return None
            return 0
        if nr == 133:  # rt_sigsuspend while waiting for a background child
            if not p.children:
                return None
            handler, = struct.unpack_from("<Q", p.dispositions.get(17, bytes(8)))
            if handler <= 1:
                return -errno.EINTR
            require(p.suspended is None, errno.EINTR)
            p.suspended = p.frame.copy()
            p.suspended[0] += 4
            p.suspended[13] = -errno.EINTR & MASK
            # A sealed task returns to the first unmapped address above
            # its window. The provider completes the return on that trap.
            restorer = BANK
            if not self.contract:
                restorer = BANK - 16
                mem.write(restorer, struct.pack("<II", 0x08b00893, 0x73))
            p.frame = p.frame.copy()
            p.frame[0] = handler
            p.frame[4] = restorer
            p.frame[13] = 17
            return 0
        if nr == 139:
            require(p.suspended is not None, errno.EINVAL)
            p.frame, p.suspended = p.suspended, None
            return 0
        if nr == 134:
            if c:
                mem.write(c, p.dispositions.get(a, bytes(24)))
            if b:
                p.dispositions[a] = mem.read(b, 24)
            return 0
        if nr == 135:
            if c:
                mem.write(c, struct.pack("<Q", p.sigmask))
            if b:
                mask, = struct.unpack("<Q", mem.read(b, 8))
                require(a <= 2, errno.EINVAL)
                p.sigmask = (p.sigmask | mask, p.sigmask & ~mask, mask)[a]
            return 0
        if nr in (144, 146):
            require(a == 1000, errno.EPERM)
            return 0
        if nr in (154, 155, 156):
            target = self.tasks.get(a or p.pid)
            require(target is not None, errno.ESRCH)
            if nr == 154:
                target.group = b or target.pid
                self.publish_process(target)
                return 0
            return target.group if nr == 155 else (target.console.pid if target.console else 1)
        if nr == 158:
            if a:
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
        if self.contract and nr in (222, 226) and c & 4:  # PROT_EXEC
            raise OSError(errno.EACCES, "Executable mappings are fixed")
        if nr == 222:
            size = (b + 4095) & ~4095
            require(not d & 0x10 and size <= BANK, errno.ENOMEM)
            data = b"" if d & 0x20 else p.get(e).node.read(f, b)
            address = p.reserve(size)
            mem.write(address, data.ljust(size, b"\0"))
            return address
        if nr == 215:
            p.unmap(a, (b + 4095) & ~4095)
            return 0
        if nr == 216:  # mremap, movable private allocation
            require(p.mappings.get(a) == b and d == 1 and 0 < c <= BANK, errno.EINVAL)
            address = p.reserve((c + 4095) & ~4095)
            mem.write(address, mem.read(a, min(b, c)).ljust(c, b"\0"))
            p.unmap(a, b)
            return address
        if nr == 260:
            return self.wait(p, signed(a), b, c)
        if nr == 261:
            require(not c, errno.EPERM)
            limit = {3: 1 << 20, 7: MAX_FDS}.get(b, MASK)
            if d:
                mem.write(d, struct.pack("<QQ", limit, limit))
            return 0
        if nr == 278:
            mem.check(a, b)
            mem.write(a, os.urandom(b))
            return b
        if nr in (99, 124, 226, 233, 259):  # single-threaded compatibility hints
            return 0
        self.unimplemented[nr] += 1
        return -errno.ENOSYS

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
                    self.contract.record(kind="fault", pid=p.pid, cause=frame[1])
                self.finish(p, 4 if frame[1] == 2 else 11)
                return True
            self.syscalls[frame[20]] += 1
            p.pending = True
            services.observe(self, p)
        if p.pending:
            old = p.frame
            try:
                result = services.syscall(self, p)
            except OSError as exc:
                if exc.errno == errno.EPIPE and not p.dispositions.get(13, bytes(8))[:8].strip(b"\0"):
                    self.finish(p, 13)
                    return True
                result = -(exc.errno or errno.EIO)
            # A changed namespace can survive a failed syscall (e.g. O_TRUNC
            # before fd allocation). Never report a storage failure as a
            # successful guest return or resume another task over a dirty tree.
            if self.home_store and (self.tree.changed or old[20] in
                                    (34, 35, 36, 37, 38, 45, 46, 52, 53, 88, 276)
                                    or old[20] == 56 and old[15] & (os.O_CREAT | os.O_TRUNC)):
                self.home_store.save(self.tree)
            if result is None:
                return p.pid not in self.tasks
            if self.trace:
                print(p.pid, old[20], *(hex(v) for v in old[13:17]), "=", result, file=self.trace)
            if p.frame is old:
                p.frame[13] = result & MASK
                p.frame[0] += 4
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
                        self.finish(p, 2)
                self.terminal.cancel_line(self.foreground == 1)
            progress = self.advance(services)
            if not progress:
                time.sleep(.0002)
        if self.contract:
            for task in self.tasks.values():
                self.contract.retire(task, task.mem.text_digest())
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
                self.contract.record(kind="dispatch", instance=p.instance, pid=p.pid)
                p.awaiting_dispatch = False
            progress = True
        return progress
