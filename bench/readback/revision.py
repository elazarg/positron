"""Treat a permitted read of the revision itself as a bounded experiment."""

import errno
import mmap
import subprocess
from hashlib import sha256

from harness.verbs.api import RigClosed, VerbError
from harness.worlds.native.linux import Folder

from . import audit, linux, workshop


def candidates(memory, length):
    if not memory and not length:
        return audit.ALL
    if not memory or mmap.PAGESIZE % memory or length not in (512, 1024, 2048, 4096):
        raise ValueError("Unsupported direct read alignment")
    bit = 1 << audit.QUESTIONS.index(length // audit.BLOCK)
    # Alignment says nothing about whether the read will be charged.
    return bit | (bit << 4)


def read(fresh, size, prior, transfer, history):
    """Only a rejected span can justify trying a strictly larger one."""
    mask = prior
    for _ in audit.QUESTIONS:
        if not mask & 15:
            break
        resident = fresh()
        unit, groups, code = workshop.attempt(resident, size, mask)
        with workshop.installed(resident.port, code, size, unit) as (span, forward):
            sample = transfer(span)
            row = {
                "prior": mask,
                "unit": unit,
                "sha256": sha256(code).hexdigest(),
                "groups": groups,
                **sample.summary(span),
            }
            history.append(row)
            if sample.error == errno.EINVAL:
                mask = groups[audit.REJECT]
                continue
            if sample.error is not None or sample.charge is None:
                break
            if forward(len(sample.data), sample.charge):
                return sample.data, groups[audit.CHARGED]
            break
    raise OSError("Storage read unavailable")


class CheckedFolder(Folder):
    """Keep only a method for this publication. Always obtain fresh bytes."""

    def __init__(self, path, fresh, binary):
        super().__init__(path, create=False)
        self.fresh = fresh
        self.binary = binary
        self.prior = None
        self.size = 0
        self.last = None

    def put(self, number, data):
        self.size = len(data)
        self.prior = None
        super().put(number, data)

    def _read(self, number, span):
        return linux.revision(self.fd, self.filename(number), self.size, span)

    def read(self, number):
        prior, self.prior = self.prior, None
        self.last = {"reads": [], "forwarded": False, "source": "retained"}
        try:
            if prior is None:
                mem, length = linux.declared(
                    self.binary, self.fd, self.filename(number)
                )
                self.last.update(
                    source="declared" if length else "unknown", alignment=[mem, length]
                )
                prior = candidates(mem, length)
            data, live = read(
                self.fresh,
                self.size,
                prior,
                lambda span: self._read(number, span),
                self.last["reads"],
            )
        except (
            RigClosed,
            TimeoutError,
            subprocess.SubprocessError,
            RuntimeError,
            VerbError,
        ) as exc:
            # A successful transfer can still lose the decision that follows it.
            self.last["worker_error"] = type(exc).__name__
            if isinstance(exc, (RigClosed, TimeoutError)):
                self.fresh.retire()
            raise OSError("Read worker unavailable") from exc
        self.last["forwarded"] = True
        self.prior = live
        return data
