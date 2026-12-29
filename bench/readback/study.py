"""Controlled comparisons. Only the adapter sees the calibration and note bytes."""

import mmap
import os
import subprocess
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.portable_keep.service import Frame, Service
from bench.reflex_lab.guest import require

from . import audit, linux, workshop

# Both sides of every 512-byte boundary and the workspace example.
SIZES = sorted(
    {1, 3, *(n for k in range(512, 4097, 512) for n in (k - 1, k, k + 1) if n <= 4096)}
)


def modeled(fresh):
    rows = []
    for size in range(1, 4097, 512):
        for model in range(9):
            r = fresh()
            plan, code = workshop.learn(
                r, size, audit.ALL, partial(audit.predict, model)
            )
            require(plan["live"] & 1 << model, "Excluded the actual model")
            row = {"model": model, "plan": plan}
            if code:
                with workshop.installed(r.port, code, size, plan["unit"]) as (
                    span,
                    forward,
                ):
                    require(
                        model < 4
                        and span == audit.rounded(size, audit.QUESTIONS[model]),
                        "Wrong request for model",
                    )
                    row["requested"] = span
                    row["forward"] = [
                        forward(size, span),
                        forward(size - 1, span),
                        forward(size, 0),
                        forward(size, span + 512),
                    ]
                    require(
                        row["forward"] == [True, False, False, False], "Bad decision"
                    )
            else:
                require(model >= 4, "Unnecessary refusal")
            rows.append(row)
    for replies in ((audit.UNKNOWN,), (audit.CHARGED, audit.QUIET)):
        answers = iter(replies)
        plan, code = workshop.learn(
            fresh(), 3, audit.ALL, lambda q, xs=answers: next(xs)
        )
        require(not code and not plan["live"], "Incomplete refusal")
        rows.append({"invalid": list(replies), "plan": plan})
    return rows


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


def controls(folder, data, binary):
    size = len(data)
    name = folder.filename(1)
    with open(folder.path / name, "rb") as f:
        mem, length = map(int, subprocess.check_output([binary], stdin=f).split())
    spans = {
        "buffered": size,
        "exact": size,
        "sector": audit.rounded(size, 1),
        "page": 4096,
    }
    if mem and not mmap.PAGESIZE % mem and length and not 4096 % length:
        spans["declared"] = ((size + length - 1) // length) * length
    reads = {}
    for method, span in spans.items():
        try:
            sample = linux.revision(
                folder.fd, name, size, span, direct=method != "buffered"
            )
        except OSError as exc:
            sample = linux.Sample(error=exc.errno)
        reads[method] = {**sample.summary(span), "same": sample.data == data}
    return {"memory_alignment": mem, "read_alignment": length, "controls": reads}


def files(fresh, root, binary):
    rows = []
    for size in SIZES:
        with (
            TemporaryDirectory(dir=root) as tmp,
            closing(linux.ReadbackFolder(Path(tmp), fresh)) as folder,
        ):
            data = (b"sun" * 1366)[:size]
            peer = Service(folder)
            require(peer.reply(Frame(b"Q", peer.binding)).op == b"O", "No offer")
            require(
                peer.reply(Frame(b"W", peer.binding, data=data)).op == b"A", "No write"
            )
            for n in (1, 2):
                reply = peer.reply(Frame(b"R", peer.binding, number=n))
                require(
                    reply.op == b"N" or reply.op == b"D" and reply.data == data,
                    "Wrong held-out bytes",
                )
            require(folder.puts == [1] and folder.reads == [1, 1], "Wrong effects")
            rows.append(
                {
                    "size": size,
                    "attempts": folder.attempts,
                    **controls(folder, data, binary),
                }
            )
    return rows


def describe(root):
    dev = root.stat().st_dev
    number = f"{os.major(dev)}:{os.minor(dev)}"
    # Keep mount points and device identifiers out of the published data.
    types = {
        row.split(" - ", 1)[1].split()[0]
        for row in Path("/proc/self/mountinfo").read_text().splitlines()
        if row.split()[2] == number
    }
    path = Path("/sys/dev/block") / number
    return {
        "filesystems": sorted(types),
        "block_counters": (path / "stat").exists(),
        "nvme": path.resolve().name.startswith("nvme"),
    }
