"""Linux FUSE 7.31 endpoint. Expose just one fixed-size disk image (linux/fuse.h)."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import socket
import stat
from struct import pack, unpack_from
import subprocess

MAX_IO = 128 * 1024


def attrs(node, fd):
    st = os.fstat(fd)
    return pack("<6Q10I", node, st.st_size, st.st_blocks, int(st.st_atime) % (1 << 64),
                int(st.st_mtime) % (1 << 64), int(st.st_ctime) % (1 << 64),
                st.st_atime_ns % 10**9, st.st_mtime_ns % 10**9, st.st_ctime_ns % 10**9,
                st.st_mode, st.st_nlink, st.st_uid, st.st_gid, 0, st.st_blksize, 0)


class Image:
    def __init__(self, path, disk, trial=None):
        self.trial = trial
        self.offered = False
        self.disk = disk
        self.root = os.open(path.parent, os.O_PATH | os.O_DIRECTORY)
        self.file = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
        st = os.fstat(self.file)
        self.size = st.st_size
        self.ready = False
        self.power = None
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            self.close()
            raise ValueError("Expected a private disk image")

    def close(self):
        os.close(self.file)
        os.close(self.root)

    def dispatch(self, op, node, body):
        if op == 26:  # INIT
            major, minor, ahead, flags = unpack_from("<4I", body)
            if major != 7 or minor < 31:
                raise OSError(errno.EPROTO, "FUSE 7.31 required")
            self.ready = True
            return pack("<4I2H2I2H8I", 7, 31, min(ahead, MAX_IO), flags & 32, 12, 9,
                        MAX_IO, 1, 0, 0, *([0]*8))
        if op in (2, 42):  # FORGET / BATCH_FORGET, both inodes live until unmount
            return None
        if op == 38:
            return b""
        if op == 36:
            raise OSError(errno.EAGAIN, "Request already completed")
        if op == 1:  # LOOKUP
            if node != 1 or body.split(b"\0", 1)[0] != b"C.IMG":
                raise OSError(errno.ENOENT, "No such file")
            return pack("<4Q2I", 2, 1, 1, 1, 0, 0) + attrs(2, self.file)
        if op == 3:  # GETATTR
            return bytes(16) + attrs(node, self.root if node == 1 else self.file)
        if op == 14 and node == 2:  # OPEN with FOPEN_DIRECT_IO so the hart sees reads
            self.disk.opens += 1
            return pack("<QII", node, 1, 0)
        if op in (15, 16) and node == 2:
            _, offset, n = unpack_from("<QQI", body)
            # Track zero is outside FAT. Never persist a live command sector.
            if self.trial and op == 15 and offset == 24576 and not self.offered:
                self.offered = True
                return b"PXL1"[:n] + bytes(max(0, n-4))
            if self.trial and op == 16 and offset == 4096 and n == 512 and body[40:43] == b"PX1":
                self.trial.message(body[40:552])
                return pack("<II", n, 0)
            if self.trial and op == 15 and offset in (8192, 16384):
                return self.trial.receive()[:n] + bytes(max(0, n-512))
            if op == 15:
                return self.disk.read(node, self.file, offset, n)
            if offset + n > self.size:
                raise OSError(errno.ENOSPC, "Past the end of the disk")
            data = body[40:40+n]
            count = self.disk.write(node, self.file, offset, data)
            if offset <= 512 and offset + count >= 1024:
                marker = data[512-offset:1024-offset]
                for action in ("OFF", "LOAD"):
                    if marker == ("POSITRON:" + action).encode().ljust(512, b"\0"):
                        os.fsync(self.file)
                        self.power = action
            return pack("<II", count, 0)
        if op == 20:  # FSYNC
            os.fsync(self.file)
            return b""
        if op in (18, 25):  # RELEASE / FLUSH
            return b""
        raise OSError(errno.ENOSYS, "Unsupported filesystem operation")

    def serve(self, fd):
        request = os.read(fd, MAX_IO + 4096)
        _, op, unique, node = unpack_from("<IIQQ", request)
        try:
            result = self.dispatch(op, node, request[40:])
            if result is None:
                return
            reply = pack("<IiQ", 16 + len(result), 0, unique) + result
        except OSError as error:
            reply = pack("<IiQ", 16, -(error.errno or errno.EIO), unique)
        try:
            os.write(fd, reply)
        except FileNotFoundError:
            pass  # An interrupted request can disappear before its response.


@contextmanager
def mounted(folder: Path, path, disk, trial=None):
    """Pass the /dev/fuse descriptor from the standard unprivileged mount helper."""
    folder.mkdir(mode=0o700)
    with _mount_socket(folder) as fd:
        tree = Image(path, disk, trial)
        try:
            tree.serve(fd)  # INIT, before starting the DOS process
            if not tree.ready:
                raise OSError("Could not initialize the POSITRON drive")
            yield tree, fd
        finally:
            tree.close()


@contextmanager
def _mount_socket(folder):
    client, helper = socket.socketpair()
    try:
        with helper:
            subprocess.run(["fusermount3", "-o", "fsname=positron,nosuid,nodev,noexec,default_permissions",
                            "--", str(folder)], check=True, pass_fds=(helper.fileno(),),
                           env={**os.environ, "_FUSE_COMMFD": str(helper.fileno())})
        try:
            _, fds, *_ = socket.recv_fds(client, 1, 1)
            if not fds:
                raise OSError("No FUSE descriptor received")
            try:
                yield fds[0]
            finally:
                os.close(fds[0])
        finally:
            subprocess.run(["fusermount3", "-uz", "--", str(folder)], check=True)
    finally:
        client.close()
