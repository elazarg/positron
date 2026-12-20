"""Optional operator provider for bulk I/O and task affinity."""
import errno
import stat
import struct

from harness.worlds.unix import abi
from harness.worlds.unix.files import require

ABI = 1
PROVIDES = (71,)


def place(world, ready, free):
    """Prefer a warm hart, then assign any tasks that still need a grant."""
    available = list(free)
    pending = []
    for pid in ready:
        hart = world.tasks[pid].last_hart
        if hart in available:
            available.remove(hart)
            yield pid, hart
        else:
            pending.append(pid)
    yield from zip(pending, available)


def syscall(world, task):
    """Implement Linux sendfile for regular sources in the virtual namespace."""
    if task.frame[20] != 71:
        return world.syscall(task)
    out_fd, in_fd, position, count = task.frame[13:17]
    source = task.get(in_fd)
    dest = task.get(out_fd)
    require(stat.S_ISREG(source.node.mode), errno.EINVAL)
    require(source.flags & abi.O_ACCMODE != abi.O_WRONLY, errno.EBADF)
    require(not dest.flags & abi.O_APPEND, errno.EINVAL)
    offset = source.offset
    if position:
        task.mem.guard(position, 8)
        offset, = struct.unpack("<q", task.mem.read(position, 8))
        require(offset >= 0, errno.EINVAL)
    if offset >= source.node.size or not count:
        return 0
    data = source.node.read(offset, min(count, 65536))
    written = world.write(dest, data)
    if written is None:
        return None
    if position:
        task.mem.write(position, struct.pack("<q", offset + written))
    else:
        source.offset += written
    world.provider_counts["sendfile_bytes"] += written
    return written
