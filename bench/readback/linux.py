"""One open store. Probe an anonymous regular file, then read the numbered file."""

import errno
import mmap
import os
import stat
import subprocess
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from bench.operator.note_folder import ObservedFolder
from bench.portable_keep.service import MAX_TEXT

from . import audit, workshop

SAMPLE = bytes(range(256)) * 16
FLAGS = os.O_RDONLY | os.O_NONBLOCK


def alignment(work):
    binary = work / "alignment"
    subprocess.run(
        [
            "cc",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            Path(__file__).with_name("alignment.c"),
            "-o",
            binary,
        ],
        check=True,
    )
    return binary


def declared(binary, directory, name):
    # The helper gets only an O_PATH descriptor. It cannot read the text.
    fd = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=directory)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Expected a regular revision")
        mem, length = map(
            int, subprocess.check_output([binary], stdin=fd, timeout=2).split()
        )
        return mem, length
    finally:
        os.close(fd)


def charged():
    with open("/proc/thread-self/io", "rb") as counters:
        for line in counters:
            if line.startswith(b"read_bytes:"):
                return int(line.split()[1])
    raise OSError("No per-thread read counter")


def device(fd):
    number = os.fstat(fd).st_dev
    return Path("/sys/dev/block") / f"{os.major(number)}:{os.minor(number)}"


def counters(path):
    # Diagnostic only. Other readers may contribute to the device totals.
    try:
        fields = (path / "stat").read_bytes().split()
        return int(fields[0]), int(fields[2]) * audit.BLOCK
    except (OSError, ValueError, IndexError):
        return None


@dataclass(frozen=True)
class Sample:
    data: bytes = b""
    charge: int | None = None
    error: int | None = None
    device_reads: int | None = None
    device_bytes: int | None = None

    def summary(self, span):
        return {
            "requested": span,
            "returned": len(self.data),
            "charged": self.charge,
            "errno": self.error,
            "device_reads": self.device_reads,
            "device_bytes": self.device_bytes,
        }

    def observation(self, span):
        if self.error in (errno.EINVAL, errno.EOPNOTSUPP):
            return audit.REJECT
        if not self.error and self.data == SAMPLE[:span]:
            if self.charge == span:
                return audit.CHARGED
            if self.charge == 0:
                return audit.QUIET
        return audit.UNKNOWN


def transfer(fd, span):
    """Bracket just the offset-zero read on the thread that requested it."""
    if not 0 < span <= MAX_TEXT:
        raise ValueError("Read exceeds the grant")
    with mmap.mmap(-1, MAX_TEXT) as page, memoryview(page)[:span] as buf:
        page[:] = bytes(MAX_TEXT)
        path = device(fd)
        start = counters(path)
        before = charged()
        try:
            n = os.preadv(fd, [buf], 0)
        except OSError as exc:
            return Sample(error=exc.errno)
        delta = charged() - before
        end = counters(path)
        if start is None or end is None:
            return Sample(page[:n], delta)
        return Sample(page[:n], delta, None, end[0] - start[0], end[1] - start[1])


@contextmanager
def calibration(directory):
    # Allocate only on the first probe. Never ask the planner for a filename.
    with tempfile.TemporaryFile(
        dir=f"/proc/self/fd/{directory}", buffering=0
    ) as sample:
        if sample.write(SAMPLE) != len(SAMPLE):
            raise OSError("Short scratch write")
        os.fsync(sample.fileno())
        yield sample


def probe(sample, blocks):
    if blocks not in audit.QUESTIONS:
        raise ValueError("Invalid probe")
    try:
        fd = os.open(f"/proc/self/fd/{sample.fileno()}", FLAGS | os.O_DIRECT)
    except OSError as exc:
        return Sample(error=exc.errno)
    try:
        return transfer(fd, audit.BLOCK * blocks)
    finally:
        os.close(fd)


def revision(directory, name, size, span, *, direct=True):
    if not (1 <= size <= span <= MAX_TEXT):
        raise ValueError("Invalid read span")
    flags = FLAGS | os.O_NOFOLLOW | (os.O_DIRECT if direct else 0)
    fd = os.open(name, flags, dir_fd=directory)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size != size:
            raise ValueError("Revision changed")
        result = transfer(fd, span)
        after = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (
            not os.path.samestat(before, after)
            or before.st_ctime_ns != after.st_ctime_ns
            or after.st_size != size
        ):
            raise ValueError("Revision changed during read")
        return result
    finally:
        os.close(fd)


class ReadbackFolder(ObservedFolder):
    """The service still owns the binding and the single publication grant."""

    def __init__(self, path, fresh):
        super().__init__(path)
        self.fresh = fresh
        self.prior = audit.ALL
        self.size = 0
        self.attempts = []
        self.sample = None
        self.stack = ExitStack()

    def close(self):
        try:
            self.stack.close()
        finally:
            super().close()

    def put(self, number, data):
        self.size = len(data)
        self.prior = audit.ALL
        super().put(number, data)

    def _probe(self, blocks):
        if self.sample is None:
            self.sample = self.stack.enter_context(calibration(self.fd))
        return probe(self.sample, blocks)

    def _read(self, number, span):
        return revision(self.fd, self.filename(number), self.size, span)

    def read(self, number):
        self.reads.append(number)
        prior, self.prior = self.prior, audit.ALL
        row = {"calibration": [], "forwarded": False}
        self.attempts.append(row)

        def observe(blocks):
            span = blocks * audit.BLOCK
            result = self._probe(blocks)
            row["calibration"].append(result.summary(span))
            return result.observation(span)

        resident = self.fresh()
        plan, code = workshop.learn(resident, self.size, prior, observe)
        row["plan"] = plan
        if code is None:
            raise OSError("No supported read")
        with workshop.installed(resident.port, code, self.size, plan["unit"]) as (
            span,
            forward,
        ):
            result = self._read(number, span)
            row["read"] = result.summary(span)
            if result.charge is None or not forward(len(result.data), result.charge):
                raise OSError("Unconfirmed storage read")
        # Retain a belief only after a successful live check and withdrawal.
        # Neither this object nor the RV64 program decides that the text matches.
        row["forwarded"] = True
        self.prior = plan["live"]
        return result.data
