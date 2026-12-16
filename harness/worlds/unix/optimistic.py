"""Optimistic fulfillment. Suspend a guest boundary, never replay a shell line."""
from __future__ import annotations

import base64
from collections import Counter, deque
from dataclasses import dataclass
import errno
import hashlib
import os
import posixpath
import re
import secrets
import stat
import time

from . import abi
from .workshop import Reply


@dataclass
class Request:
    id: str
    pid: int
    kind: str
    started: float
    result: int
    path: str = ""
    argv: tuple = ()


class Optimistic:
    """Local, opt-in intent stream and short-lived publication authority."""

    def __init__(self, patience):
        self.patience = patience
        self.armed = False
        self.pending = {}
        self.resolved = {}
        self.promised = set()
        self.serial = 0
        self.lines = deque(maxlen=6)
        self.buffer = bytearray()
        self.output = bytearray()
        self.events = deque(maxlen=12)
        self.counts = Counter()
        # These have ordinary libc / BusyBox fallbacks in this userland.
        self.optional = {71, 167, 258, 291, 293}

    @staticmethod
    def prepare_shell(world, env):
        """Route external applets through the guest namespace, leaving builtins alone."""
        listing = world.tree.node(stat.S_IFREG | 0o600)
        world.launch(["/bin/sh", "-c", 'for p in /bin/*; do type "${p##*/}"; done'],
                     env, stdout=listing)
        if world.run() != 0:
            raise RuntimeError("could not discover shell applets")
        # Standalone ash otherwise runs some applets without consulting /bin.
        # Ask this shell which names are external rather than maintaining a list.
        names = re.findall(rb"^([a-zA-Z0-9_][a-zA-Z0-9_.+-]*) is \1$",
                           listing.read(0, listing.size), re.MULTILINE)
        script = b"".join(b"alias " + n + b"=/bin/" + n + b"\n" for n in names)
        path = "/etc/ashrc"
        world.tree.add(path, stat.S_IFREG | 0o444).write(0, script)
        env.append("ENV=" + path)

    def capture(self, data):
        """Keep submitted lines locally. Editing and screen rendering belong to ash."""
        submitted = False
        for b in data:
            if b in (10, 13):
                # Some terminals answer ash's cursor position query on stdin.
                line = re.sub(rb"\x1b\[[0-9]+;[0-9]+R", b"", self.buffer)
                self.lines.append(line.decode(errors="replace"))
                self.buffer.clear()
                self.serial += 1
                submitted = True
            elif b in (8, 127):
                del self.buffer[-1:]
            elif b == 21:
                self.buffer.clear()
            elif len(self.buffer) < 2048:
                self.buffer.append(b)
        return submitted

    def hold(self, world, task, kind, result, path="", argv=()):
        req = Request(secrets.token_hex(8), task.pid, kind, time.monotonic(), result, path, argv)
        self.pending[task.pid] = req
        self.serial += 1
        self.counts["held"] += 1
        world.log.note("fulfillment pending", id=req.id, kind=kind, pid=task.pid,
                       nr=task.frame[20])
        return None

    def finish(self, world, req, outcome, retry=False):
        del self.pending[req.pid]
        if req.pid in world.tasks:
            # None means repeat a side-effect-free miss once. A completed
            # terminal read always returns its original count without rereading.
            self.resolved[req.pid] = None if retry else req.result
        event = dict(id=req.id, kind=req.kind, outcome=outcome,
                     elapsed_us=int((time.monotonic() - req.started) * 1e6))
        self.events.append(event)
        self.serial += 1
        self.counts[outcome] += 1
        world.log.note("fulfillment resolved", **event)

    def tick(self, world):
        now = time.monotonic()
        for req in tuple(self.pending.values()):
            if req.pid not in world.tasks:
                self.finish(world, req, "caller gone")
            elif now - req.started >= self.patience:
                self.finish(world, req, "expired")
        for pid in tuple(self.resolved):
            if pid not in world.tasks:
                del self.resolved[pid]

    def interrupt(self, world):
        self.buffer.clear()
        self.armed = False
        for req in tuple(self.pending.values()):
            if req.pid not in world.tasks or world.tasks[req.pid].group != world.foreground:
                continue
            if req.kind == "input" and req.pid == 1:
                # Replace the pending Enter with ash's erase-line character.
                task = world.tasks[req.pid]
                task.mem.write(task.frame[14], b"\x15")
                req.result = 1
            self.finish(world, req, "interrupted")

    def missing(self, world, task, result):
        nr = task.frame[20]
        a, b, flags = task.frame[13:16]
        if nr == 221:
            path = task.mem.string(a)
            args = tuple(s[:256] for s in task.mem.strings(b)[:12])
            return self.hold(world, task, "exec", result, path, args)
        if nr in (48, 79, 439) or (nr == 56 and not flags & (abi.O_CREAT | abi.O_TRUNC | abi.O_ACCMODE)):
            path = task.mem.string(b)
            # The last search directory is an alias of /bin. Leave earlier
            # unsuccessful checks alone so normal PATH resolution can proceed.
            if nr in (48, 79, 439) and posixpath.dirname(path) == "/usr/bin":
                return self.hold(world, task, "lookup", result, path)
            try:
                absolute = posixpath.normpath(posixpath.join(task.base(a, path).path(), path))
            except OSError:
                return result
            if absolute in self.promised:
                return self.hold(world, task, "promised", result, absolute)
            # The machine owns the virtual namespace. A read can be the
            # first indication that a program expects another system view.
            # Leave ordinary missing user files and metadata probes alone.
            if nr == 56 and absolute.startswith("/proc/"):
                return self.hold(world, task, "virtual", result, absolute)
        return result

    def syscall(self, world, task, provide):
        pid, nr = task.pid, task.frame[20]
        if pid in self.pending:
            return None
        if pid in self.resolved:
            result = self.resolved.pop(pid)
            return provide(world, task) if result is None else result
        try:
            result = provide(world, task)
        except OSError as exc:
            # The exception carries a host number. The held result is the guest's.
            if exc.errno == errno.ENOENT:
                return self.missing(world, task, -abi.ENOENT)
            raise
        if result == -abi.ENOSYS and nr not in self.optional:
            return self.hold(world, task, "syscall", result)
        if (nr == 63 and result and 0 < result <= task.frame[15]
                and task.get(task.frame[13]).node is world.tree.tty):
            data = task.mem.read(task.frame[14], result)
            if self.capture(data) and self.armed:
                self.armed = False
                return self.hold(world, task, "input", result)
        return result

    def wrote(self, data):
        self.output.extend(data[-4096:])
        del self.output[:-4096]

    def scene(self, world):
        def describe(req):
            task = world.tasks[req.pid]
            try:
                cwd = task.cwd.path()
            except OSError:
                cwd = None
            return dict(id=req.id, kind=req.kind, pid=req.pid, path=req.path, argv=req.argv,
                        cwd=cwd, nr=task.frame[20], args=task.frame[13:19],
                        remaining_ms=max(0, int(1000 * (self.patience - time.monotonic() + req.started))))

        return dict(serial=self.serial, armed=self.armed, lines=list(self.lines),
                    screen=self.output.decode(errors="replace"),
                    pending=[describe(r) for r in self.pending.values()],
                    promised=sorted(self.promised), events=list(self.events),
                    tasks={pid: t.command[0][:256] for pid, t in world.tasks.items()})

    def ticket(self, token):
        req = next((r for r in self.pending.values() if r.id == token), None)
        if req is None:
            raise ValueError("stale fulfillment request")
        return req

    def publish(self, world, req, kind, path, encoded):
        """Install one complete guest inode in one dispatch pass."""
        tree = world.tree
        if not path.startswith("/") or "\0" in path or len(os.fsencode(path)) > 4095:
            raise ValueError("expected an absolute guest path")
        parent, name = tree.parent(tree.root, path)
        old = parent.children.get(name)
        if old is not None:
            if (kind != "replace" or parent is not tree.root.children["bin"]
                    or old.owner != 0 or old is tree.executable or old.directory()):
                raise ValueError("occupied guest path")
        data = base64.b64decode(encoded, validate=True)
        if len(data) > 65536:
            raise ValueError("maximum guest publication is 64 KiB")
        if kind == "dir" and not data:
            node = tree.node(stat.S_IFDIR | 0o755, owner=1000)
            node.parent = parent
        elif kind in ("file", "program", "replace"):
            executable = kind != "file"
            if executable and not data.startswith((b"#!", b"\x7fELF")):
                raise ValueError("a guest program needs a shebang or ELF header")
            node = tree.node(stat.S_IFREG | (0o755 if executable else 0o644),
                             owner=0 if executable else 1000)
            node.write(0, data)
            if executable and data.startswith(b"\x7fELF"):
                world.program(node)
        else:
            raise ValueError("expected file, program, replace or empty dir")
        parent.children[name] = node
        if old is not None:
            old.links -= 1
        self.promised.discard(path)
        self.serial += 1
        self.counts["published"] += 1
        world.log.note("guest publication", id=req.id, kind=kind, inode=node.ino,
                       size=len(data), digest=hashlib.sha256(data).hexdigest())

    def request(self, world, args, workshop):
        """Only this local endpoint exposes the guest's terminal or files."""
        self.tick(world)
        if args == ["scene"]:
            return self.scene(world)
        if args == ["arm"]:
            self.armed = True
        elif args == ["disarm"]:
            self.armed = False
        elif len(args) == 2 and args[0] == "read":
            node = world.tree.resolve(world.tree.root, args[1])
            if node.directory():
                return {"entries": sorted(node.children)[:512]}
            if not stat.S_ISREG(node.mode):
                raise ValueError("expected a regular guest file")
            return {"data": base64.b64encode(node.read(0, 65536)).decode(), "size": node.size}
        elif len(args) >= 2:
            op, token, *params = args
            req = self.ticket(token)
            if op in ("put", "supply") and len(params) == 3:
                self.publish(world, req, *params)
                if op == "supply":
                    self.finish(world, req, "supplied", retry=req.kind != "input")
            elif op == "answer" and req.kind == "syscall" and len(params) in (1, 3):
                task = world.tasks[req.pid]
                reply = (Reply(int(params[0])) if len(params) == 1 else
                         Reply(int(params[0]), int(params[1]), bytes.fromhex(params[2])))
                workshop.check(task.frame[20], reply)
                req.result = reply.apply(task)
                self.finish(world, req, "answered")
            elif op == "promise" and len(params) == 1 and params[0].startswith("/"):
                if (len(self.promised) >= 32 or "\0" in params[0]
                        or len(os.fsencode(params[0])) > 256):
                    raise ValueError("too many promises or path too long")
                self.promised.add(posixpath.normpath(params[0]))
                self.serial += 1
            elif op in ("resume", "pass") and not params:
                self.finish(world, req, op, retry=op == "resume" and req.kind != "input")
            else:
                raise ValueError("unknown fulfillment action")
        else:
            raise ValueError("unknown fulfillment action")
        return {"serial": self.serial, "armed": self.armed}
