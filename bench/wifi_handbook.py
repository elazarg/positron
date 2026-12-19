"""A fixed 1 MiB tar archive of public POSITRON guides for the Predator."""

import asyncio
import io
import re
import secrets
import struct
import subprocess
import tarfile
import time
from hashlib import sha256
from pathlib import Path

from bench import wifi_service as service
from bench.operator.progress import Progress
from bench.x86_ble import check
from harness.cockpit import render

ROOT = Path(__file__).resolve().parents[1]
SIZE = 1 << 20
PROBES = (0, 4, 4095, 4096, SIZE // 128 - 1)
TIP = b"Tab switches views. 6 shows Wi-Fi."
CHAPTERS = (
    "README.md",
    "gate/x86/README.md",
    "gate/x86/touch/README.md",
    "gate/x86/ble/README.md",
    "gate/x86/OPERATOR.md",
    "gate/x86/ROADMAP.md",
    "protocols/progress.md",
    "bench/operator/GANGLION.md",
    "bench/operator/RESIDENT.md",
    "bench/WIFI.md",
    "bench/results/WIFI-INIT.md",
    "bench/results/DISPLAYS.md",
    "bench/results/X86-BLE.md",
    "bench/results/X86-LINK.md",
    "bench/results/X86-LIVE.md",
    "bench/results/GANGLION.md",
    "bench/results/OPERATOR-E4-RESIDENT.md",
    "bench/results/TRUSTED-BASE.md",
    "DESIGN.md",
    "PLAN.md",
)


def pack(chapters):
    """Keep offsets, timestamps, permissions and zero padding reproducible."""
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, content in chapters:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    raw = output.getvalue()
    check(len(raw) <= SIZE, "Public handbook no longer fits in 1 MiB")
    return raw.ljust(SIZE, b"\0")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def current():
    """Both operators take the same committed snapshot for this session."""
    return archive(git("rev-parse", "--verify", "HEAD").decode("ascii").strip())


def archive(revision):
    """Rebuild a recorded snapshot without changing the working tree."""
    check(re.fullmatch("[0-9a-f]{40}", revision), "Expected a full Git commit ID")
    chapters = [("SHORTCUTS.txt", TIP + b"\nEsc toggles the local pad.\n")]
    chapters.extend(
        (path, git("cat-file", "blob", f"{revision}:{path}")) for path in CHAPTERS
    )
    image = pack(chapters)
    return image, {
        "revision": revision,
        "sha256": sha256(image).hexdigest(),
        "bytes": len(image),
        "content_bytes": sum(len(data) for _, data in chapters),
        "chapters": len(chapters),
    }


async def counters(op):
    fields = (
        "windows",
        "blocks",
        "commits",
        "sends",
        "seen",
        "missed",
        "hash_us",
        "receipt_us",
    )
    return dict(
        zip(
            fields,
            struct.unpack("<8I", (await op.request(offset=54)).data),
            strict=True,
        )
    )


async def request(op, command, number):
    """Serialize an operation or the single allowed retry with its original identity."""
    await op.request(12, 32768, command)
    deadline = time.monotonic() + 25
    while True:
        state = await service.status(op)
        if state["phase"] == service.CLOSED:
            return None
        check(
            state["requested"] == 1
            and state["commands"] == number
            and state["completed"] in (0, 1)
            and service.IDLE <= state["phase"] < service.CLOSED,
            "Unexpected handbook operation",
        )
        if state["phase"] == service.IDLE:
            check(
                state["completed"] == 1 and state["tx"] == state["done"],
                "Handbook incomplete",
            )
            return state
        check(time.monotonic() < deadline, "Handbook deadline")
        await asyncio.sleep(0.05)


async def receive(op, image, metadata, result):
    digest = sha256(image).digest()
    check(len(image) == SIZE and digest.hex() == metadata["sha256"], "Wrong archive")
    command = secrets.token_bytes(32) + digest
    result["archive"] = metadata
    attempts = result["attempts"] = []
    for number in (1, 2):
        state = await request(op, command, number)
        if state is None:
            return
        book = await counters(op)
        check(
            book["commits"] == 1
            and book["sends"] == number
            and book["missed"] + book["seen"] == number,
            "Unresolved receipt",
        )
        # Page 53 is a read-only recovery path. The Bluetooth operator
        # authenticates the response. Only the paired Wi-Fi owner sees
        # the group key needed to verify the independent receipt tag.
        start = time.monotonic_ns()
        raw = (await op.request(offset=53)).data
        ms = round((time.monotonic_ns() - start) / 1e6, 3)
        check(
            len(raw) == 112
            and raw[:80] == b"POS1SAVE" + command + struct.pack("<II", SIZE, 1),
            "Wrong handbook receipt",
        )
        fingerprint = sha256(raw).hexdigest()
        if attempts:
            check(
                attempts[0]["receipt_sha256"] == fingerprint
                and state["tx"] == attempts[0]["tx"] + 1,
                "Replay changed the delivery",
            )
        attempt = {
            "tx": state["tx"],
            "book": book,
            "receipt_sha256": fingerprint,
            "bluetooth_ms": ms,
            "recovery": not book["seen"],
        }
        attempts.append(attempt)
        service.emit({"handbook": attempt})
        if book["seen"]:
            break

    result["probes"] = []
    for page in PROBES:
        data = (await op.request(offset=64 + page)).data
        check(
            data == image[page * 128 : (page + 1) * 128], "Handbook readback mismatch"
        )
        result["probes"].append(page)
        if page == 4:
            line = data.split(b"\n", 1)[0]
            check(line == TIP, "Missing keyboard reference")
            result["tip"] = line.decode("ascii")


async def exercise(op, identity, payload, progress, result):
    initial = await service.open_station(op, result)
    if result["opened"]["phase"] == service.IDLE:
        await receive(op, *payload, result)
        if progress and "tip" in result and await render.keyboard(op) == "dashboard":
            result["live_edit"] = await Progress(op, companion=identity).report(
                "Wi-Fi", "running", "Handbook ready", result["tip"], "Check stop"
            )
            service.emit({"live_card": result["live_edit"]["wifi_card"]})
    await service.close_station(op, "handbook", initial, result)
    result["book"] = await counters(op)


def passed(row):
    if not service.station_ok(row):
        return False
    s, t, book = row["service"], row["transfer"], row["book"]
    meta = row.get("archive", {})
    attempts = row.get("attempts", [])
    if not (
        meta.get("bytes") == SIZE
        and re.fullmatch("[0-9a-f]{40}", meta["revision"])
        and re.fullmatch("[0-9a-f]{64}", meta["sha256"])
        and meta["chapters"] == 1 + len(CHAPTERS)
        and 0 < meta["content_bytes"] < SIZE
        and row.get("probes") == list(PROBES)
        and row.get("tip") == TIP.decode("ascii")
        and 1 <= len(attempts) == book["sends"] == s["commands"] == s["polls"] <= 2
        and s["completed"] == s["requested"] == book["commits"] == book["seen"] == 1
        and book["missed"] == len(attempts) - 1
        and book["blocks"] == 1024
        and book["windows"] == 64
        and 0 < book["hash_us"] <= t["down_us"] <= s["batch_us"] <= row["elapsed_us"]
        and row["message"]["elapsed_us"] + t["down_us"] <= s["batch_us"]
        and 0 < book["receipt_us"] <= row["elapsed_us"] - s["batch_us"]
        and 256 <= s["reads"] == t["reads"] <= 384
        and s["writes"] == t["writes"] == t["error"] == t["rejected"] == 0
        and t["checked"] == t["confirmed"] == SIZE
        and t["up"] == t["up_us"] == t["batches"] == t["largest"] == 0
        and t["status"] & 0xFCF == 0xA4F
        and t["clear"] == 1
        and t["down"] == 65535
        and t["polls"] == s["polls"]
        and t["timeouts"] == s["timeouts"]
        and t["duplicates"] == s["duplicates"]
        and attempts[-1]["book"] == book
        and attempts[-1]["tx"] == s["tx"]
    ):
        return False
    for i, a in enumerate(attempts):
        previous = a["book"]
        if not (
            previous["commits"] == 1
            and previous["blocks"] == 1024
            and previous["windows"] == 64
            and previous["sends"] == i + 1
            and previous["seen"] == int(i == len(attempts) - 1)
            and previous["missed"] == i + 1 - previous["seen"]
            and previous["missed"] * 750000
            <= previous["receipt_us"]
            <= book["receipt_us"]
            and (
                not i or previous["receipt_us"] > attempts[i - 1]["book"]["receipt_us"]
            )
            and previous["hash_us"] == book["hash_us"]
            and 0 <= a["bluetooth_ms"] < float("inf")
            and a["recovery"] == (not previous["seen"])
            and a["tx"] == attempts[0]["tx"] + i
            and a["receipt_sha256"] == attempts[0]["receipt_sha256"]
            and re.fullmatch("[0-9a-f]{64}", a["receipt_sha256"])
        ):
            return False
    return True
