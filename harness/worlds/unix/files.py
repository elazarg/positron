"""A session-local inode tree. Guest names are never resolved by the host."""
from __future__ import annotations

import errno
import itertools
import os
import stat
import struct
import tempfile
import time
import weakref
from collections import deque
from dataclasses import dataclass

from . import abi
from .abi import s32 as signed  # Kept under its earlier name for trusted providers.

MAX_FILE = 32 << 20
VOLUME_SIZE = 128 << 20
INLINE = 64 << 10
MAX_FDS = 256
BLOCK = 64 << 10


def require(condition, error):
    if not condition:
        raise OSError(error, os.strerror(error))


class Node:
    def __init__(self, ino, mode, owner, volume, *, target="", device=None, generated=False):
        self.ino = ino
        self.mode = mode
        self.owner = owner
        self.target = target
        self.device = device
        self.generated = generated
        self.children = {}
        self.parent = self if self.directory() else None
        self.volume = volume
        self.links = 1
        self.modified = time.time_ns()
        self.size = len(os.fsencode(target))
        self.data = None
        self.spilled = False
        self.dirty = None

    def __del__(self):
        if self.data is not None:
            self.data.close()

    def directory(self):
        return stat.S_ISDIR(self.mode)

    def path(self):
        parts = []
        node = self
        while node.parent is not node:
            name = next((k for k, v in node.parent.children.items() if v is node), None)
            require(name is not None, errno.ENOENT)
            parts.append(name)
            node = node.parent
        return "/" + "/".join(reversed(parts))

    def read(self, offset, count):
        require(not self.directory(), errno.EISDIR)
        require(offset >= 0 and count >= 0, errno.EINVAL)
        # Never hand the backing object a position it cannot represent. Past
        # the end is an ordinary empty read at any 64-bit offset.
        if self.data is None or offset >= self.size:
            return b""
        self.data.seek(offset)
        return self.data.read(min(count, self.size - offset))

    def changed(self, first, last):
        """Include the old partial block and zero-filled gap on extension."""
        if self.volume.tracking:
            self.volume.changed = True
            if self.dirty is None:
                self.dirty = set()
            self.dirty.update(range(first//BLOCK, (last+BLOCK-1)//BLOCK))

    def write(self, offset, data, *, internal=False):
        require(stat.S_ISREG(self.mode), errno.EISDIR)
        require(0 <= offset <= MAX_FILE - len(data), errno.EFBIG)
        if not data:
            return 0
        end = offset + len(data)
        if end > self.size and not internal:
            require(end - self.size <= self.volume.free(), errno.ENOSPC)
        if self.data is None:
            self.data = tempfile.SpooledTemporaryFile(max_size=INLINE)
        if end > INLINE and not self.spilled:
            self.data.rollover()
            self.spilled = True
        self.data.seek(offset)
        n = self.data.write(data)
        if not internal:
            self.changed(min(offset, self.size), offset+n)
        self.size = max(self.size, offset + n)
        self.modified = time.time_ns()
        return n

    def truncate(self, size):
        require(stat.S_ISREG(self.mode), errno.EINVAL)
        require(0 <= size <= MAX_FILE, errno.EFBIG)
        if size > self.size:
            self.write(size - 1, b"\0")
        elif self.data is not None:
            self.data.truncate(size)
            self.changed(size, self.size)
        self.size = size
        self.modified = time.time_ns()

    def attributes(self):
        size = 4096 if self.directory() else self.size
        links = self.links + int(self.directory()) + sum(n.directory() for n in self.children.values())
        result = bytearray(128)
        struct.pack_into("<QQIIIIQQqi4xq", result, 0, 1, self.ino, self.mode, links,
                         self.owner, self.owner, 0, 0, size, 4096, (size + 511) // 512)
        for offset in (72, 88, 104):
            struct.pack_into("<QQ", result, offset, *divmod(self.modified, 10**9))
        return result


@dataclass
class Handle:
    """Shared across dup and fork. Descriptor flags live with the process."""
    node: Node
    flags: int  # Guest ABI numbers. See abi.OPEN.
    offset: int = 0

    def entries(self, count):
        require(self.node.directory(), errno.ENOTDIR)
        entries = [(".", self.node), ("..", self.node.parent), *self.node.children.items()]
        data = bytearray()
        for name, node in entries[self.offset:]:
            encoded = os.fsencode(name)
            length = (20 + len(encoded) + 7) & ~7
            if len(data) + length > count:
                require(data, errno.EINVAL)
                break
            self.offset += 1
            header = struct.pack("<QqHB", node.ino, self.offset, length, node.mode >> 12)
            data.extend((header + encoded).ljust(length, b"\0"))
        return data


class Tree:
    def __init__(self, binary, user="guest"):
        self.tracking = self.changed = False
        self.ids = itertools.count(1)
        self.nodes = weakref.WeakValueDictionary()
        self.root = self.node(stat.S_IFDIR | 0o755, 0)
        for name in ("/bin", "/usr", "/etc", "/dev", "/proc",
                     "/home", "/tmp", "/var", "/var/tmp"):
            self.add(name, stat.S_IFDIR | (0o777 if name.endswith("tmp") else 0o755))
        self.home = self.add("/home/" + user, stat.S_IFDIR | 0o755, owner=1000)
        self.executable = self.add("/bin/busybox", stat.S_IFREG | 0o755)
        self.executable.write(0, binary)
        self.add("/usr/bin", stat.S_IFLNK | 0o777, target="/bin")
        self.proc = self.resolve(self.root, "/proc")
        self.current = self.add("/proc/self", stat.S_IFLNK | 0o777, target="1")
        self.add("/proc/mounts", stat.S_IFREG | 0o444).write(0, b"positron / tmpfs rw 0 0\n")
        self.add("/etc/mtab", stat.S_IFLNK | 0o777, target="/proc/mounts")
        for name, data in {
            "passwd": f"{user}:x:1000:1000:{user}:/home/{user}:/bin/sh\n".encode(),
            "group": f"{user}:x:1000:{user}\n".encode(),
            "hostname": b"positron\n",
            "os-release": b'NAME=POSITRON\nID=positron\nPRETTY_NAME="POSITRON Unix world"\n',
        }.items():
            self.add("/etc/" + name, stat.S_IFREG | 0o644).write(0, data)
        for name in ("null", "tty", "zero", "urandom", "random"):
            self.add("/dev/" + name, stat.S_IFCHR | 0o666, device=name)
        self.tty = self.resolve(self.root, "/dev/tty")

    def node(self, mode, owner=1000, **kwargs):
        node = Node(next(self.ids), mode, owner, weakref.proxy(self), **kwargs)
        self.nodes[node.ino] = node
        return node

    def free(self):
        return max(0, VOLUME_SIZE - sum(n.size for n in self.nodes.values() if stat.S_ISREG(n.mode)))

    def usage(self):
        available = self.free() // 4096
        return struct.pack("<15Q", 0x01021994, 4096, VOLUME_SIZE // 4096, available,
                           available, 0, 0, 1, 255, 4096, 0, 0, 0, 0, 0)

    def add(self, path, mode, owner=0, **kwargs):
        """Install a system entry that the provider rebuilds on every boot."""
        parent, name = self.parent(self.root, path)
        node = self.node(mode, owner, generated=True, **kwargs)
        parent.children[name] = node
        if node.directory():
            node.parent = parent
        return node

    def install(self, listing):
        for name in listing.splitlines():
            if name != "busybox" and name and "/" not in name and name not in (".", ".."):
                self.add("/bin/" + name, stat.S_IFLNK | 0o777, target="busybox")

    def resolve(self, start, path, *, follow=True, create=None):
        require(path, errno.ENOENT)
        node = self.root if path.startswith("/") else start
        remaining = deque(p for p in path.split("/") if p)
        hops = 0
        while remaining:
            require(node.directory(), errno.ENOTDIR)
            name = remaining.popleft()
            if name == ".":
                continue
            if name == "..":
                node = node.parent
                continue
            child = node.children.get(name)
            if child is None and create is not None and not remaining:
                require(not path.endswith("/"), errno.EISDIR)
                child = self.create(node, name, stat.S_IFREG | create)
            require(child is not None, errno.ENOENT)
            if child.target and (remaining or follow):
                hops += 1
                require(hops <= 40, errno.ELOOP)
                if child.target.startswith("/"):
                    node = self.root
                remaining.extendleft(reversed([p for p in child.target.split("/") if p]))
            else:
                node = child
        require(not path.endswith("/") or node.directory(), errno.ENOTDIR)
        return node

    def parent(self, start, path):
        clean = path.rstrip("/")
        require(clean, errno.EBUSY if path else errno.ENOENT)
        prefix, name = os.path.split(clean)
        require(name not in ("..", "."), errno.EINVAL)
        require(len(os.fsencode(name)) <= 255, errno.ENAMETOOLONG)
        parent = self.resolve(start, prefix or ".")
        require(parent.directory(), errno.ENOTDIR)
        return parent, name

    def writable(self, node):
        require(node.mode & (0o200 if node.owner == 1000 else 0o002), errno.EACCES)

    def create(self, parent, name, mode, **kwargs):
        self.writable(parent)
        require(name not in parent.children, errno.EEXIST)
        require(len(os.fsencode(name)) <= 255, errno.ENAMETOOLONG)
        node = self.node(mode, **kwargs)
        parent.children[name] = node
        if node.directory():
            node.parent = parent
        return node

    def open(self, start, path, flags, mode):
        creating = bool(flags & abi.O_CREAT)
        if creating and flags & abi.O_EXCL:
            parent, name = self.parent(start, path)
            node = self.create(parent, name, stat.S_IFREG | mode)
        else:
            node = self.resolve(start, path, follow=not flags & abi.O_NOFOLLOW,
                                create=mode if creating else None)
        require(not node.target or flags & abi.O_PATH, errno.ELOOP)
        require(node.directory() or not flags & abi.O_DIRECTORY, errno.ENOTDIR)
        if flags & (abi.O_ACCMODE | abi.O_TRUNC):
            require(not node.directory(), errno.EISDIR)
            self.writable(node)
            if flags & abi.O_TRUNC and stat.S_ISREG(node.mode):
                node.truncate(0)
        return Handle(node, flags & ~abi.O_CLOEXEC)

    def remove(self, parent, name, directory):
        self.writable(parent)
        node = parent.children.get(name)
        require(node is not None, errno.ENOENT)
        require(node.directory() == directory, errno.ENOTDIR if directory else errno.EISDIR)
        require(not node.children, errno.ENOTEMPTY)
        del parent.children[name]
        node.links -= 1

    def link(self, node, target):
        require(not node.directory(), errno.EPERM)
        require(not self.tracking or not node.generated, errno.EXDEV)
        parent, name = target
        self.writable(parent)
        require(name not in parent.children, errno.EEXIST)
        parent.children[name] = node
        node.links += 1

    def rename(self, old, new, flags):
        require(flags in (0, 1), errno.EINVAL)
        source, name = old
        dest, target = new
        self.writable(source)
        self.writable(dest)
        node = source.children.get(name)
        require(node is not None, errno.ENOENT)
        require(not self.tracking or not node.generated, errno.EXDEV)
        if node.directory():
            ancestor = dest
            while ancestor is not self.root:
                require(ancestor is not node, errno.EINVAL)
                ancestor = ancestor.parent
        if target in dest.children:
            require(not flags, errno.EEXIST)
            if dest.children[target] is node:
                return
            self.remove(dest, target, node.directory())
        del source.children[name]
        dest.children[target] = node
        if node.directory():
            node.parent = dest
