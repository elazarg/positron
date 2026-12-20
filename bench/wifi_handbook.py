"""A fixed 1 MiB tar archive of public POSITRON guides for the Predator."""

import argparse
import asyncio
import io
import json
import re
import secrets
import struct
import subprocess
import tarfile
import time
from hashlib import sha256
from pathlib import Path

from bench import wifi_receipts as journal
from bench import wifi_service as service
from bench.operator.progress import Progress
from bench.x86_ble import check
from harness.cockpit import render

ROOT = Path(__file__).resolve().parents[1]
SIZE = 1 << 20
HANDBOOK_SENDS = 2
LIBRARY_SENDS = 3
PROBES = (0, 4, 4095, 4096, SIZE // 128 - 1)
TIP = b"Tab switches views. 6 shows Wi-Fi."
PAD = b"Esc toggles the local pad."
CATALOG = "bench/handbook.json"
# Pre-catalogue snapshots must continue to reproduce the original payloads.
LEGACY_HANDBOOK = (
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
LEGACY_REFERENCE = (
    "protocols/progress.md",
    "protocols/media.md",
    "harness/dashboard/README.md",
    "harness/monitor/README.md",
    "gate/README.md",
    "gate/PLATFORM.md",
    "gate/x86/OPERATOR.md",
    "gate/x86/windows/HANDOFF.md",
    "gate/x86/touch/README.md",
    "bench/operator/README.md",
    "bench/operator/OVERSIGHT.md",
    "bench/operator/FAIRNESS.md",
    "bench/operator/MEDIATED.md",
    "bench/operator/RESIDENT.md",
    "bench/operator/GANGLION.md",
    "bench/operator/TRIGGER.md",
    "bench/results/OPERATOR-SMOKE.md",
    "bench/results/OPERATOR-E0-E1.md",
    "bench/results/OPERATOR-E2.md",
    "bench/results/OPERATOR-E3.md",
    "bench/results/OPERATOR-E4-RESIDENT.md",
    "bench/results/GANGLION.md",
    "bench/results/X86-LIVE.md",
    "bench/results/X86-WORLD.md",
    "bench/results/X86-LINK.md",
    "bench/results/X86-BLE.md",
)
LEGACY = {"handbook": LEGACY_HANDBOOK, "reference": LEGACY_REFERENCE}


def _tar(chapters):
    """Keep offsets, timestamps, permissions and zero padding reproducible."""
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, content in chapters:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return output.getvalue()


def pack(chapters):
    raw = _tar(chapters)
    check(
        len(raw) <= SIZE, f"Public handbook no longer fits in 1 MiB ({len(raw)} bytes)"
    )
    return raw.ljust(SIZE, b"\0")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def current():
    """Both operators take the same committed snapshot for this session."""
    return archive(git("rev-parse", "--verify", "HEAD").decode("ascii").strip())


def paths(revision, *, reference=False):
    """Read only public guide names from the same Git tree as the guides."""
    check(re.fullmatch("[0-9a-f]{40}", revision), "Expected a full Git commit ID")
    key = "reference" if reference else "handbook"
    if not git("ls-tree", "--name-only", revision, "--", CATALOG):
        return LEGACY[key]
    names = json.loads(git("cat-file", "blob", f"{revision}:{CATALOG}"))[key]
    check(
        isinstance(names, list)
        and len(names) == len(LEGACY[key])
        and all(
            isinstance(p, str)
            and re.fullmatch(r"[\w/-]+\.md", p)
            and not p.startswith("/")
            for p in names
        )
        and len(set(names)) == len(names),
        f"Invalid {key} guide list",
    )
    return tuple(names)


def chapters_for(revision, *, reference=False):
    names = paths(revision, reference=reference)
    tips = (PAD, TIP) if reference else (TIP, PAD)
    chapters = [("SHORTCUTS.txt", b"\n".join(tips) + b"\n")]
    chapters.extend(
        (path, git("cat-file", "blob", f"{revision}:{path}")) for path in names
    )
    return chapters


def archive(revision, *, reference=False):
    """Rebuild a recorded snapshot without changing the working tree."""
    chapters = chapters_for(revision, reference=reference)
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


async def request(op, command, number, *, serial=1):
    """Serialize an operation or a receipt retry with its original identity."""
    await op.request(12, 32768, command)
    deadline = time.monotonic() + 25
    while True:
        state = await service.status(op)
        if state["phase"] == service.CLOSED:
            return None
        check(
            state["requested"] == serial
            and state["commands"] == number
            and state["completed"] in (serial - 1, serial)
            and service.IDLE <= state["phase"] < service.CLOSED,
            "Unexpected handbook operation",
        )
        if state["phase"] == service.IDLE:
            check(
                state["completed"] == serial and state["tx"] == state["done"],
                "Handbook incomplete",
            )
            return state
        check(time.monotonic() < deadline, "Handbook deadline")
        await asyncio.sleep(0.05)


async def receive(op, image, metadata, result, *, volume=None, before=None):
    digest = sha256(image).digest()
    check(len(image) == SIZE and digest.hex() == metadata["sha256"], "Wrong archive")
    if volume is None:
        serial, commands = 1, 0
        command = secrets.token_bytes(32) + digest
    else:
        serial, commands = before["completed"] + 1, before["commands"]
        command = struct.pack("<IB", serial, volume) + secrets.token_bytes(27) + digest
        result.update(serial=serial, volume=volume)
    result["archive"] = metadata
    attempts = result["attempts"] = []
    started = time.monotonic_ns()
    limit = HANDBOOK_SENDS if volume is None else LIBRARY_SENDS
    for number in range(1, limit + 1):
        journal.intent("publication", serial=serial, volume=volume, attempt=number)
        state = await request(op, command, commands + number, serial=serial)
        if state is None:
            return
        book = await counters(op)
        check(
            book["commits"] == 1
            and book["sends"] == number
            and book["missed"] + book["seen"] == number,
            "Unresolved receipt",
        )
        journal.observed(
            "committed",
            serial=serial,
            volume=volume,
            attempt=number,
            commits=book["commits"],
            seen=book["seen"],
            missed=book["missed"],
        )
        # Page 53 is a read-only recovery path. The Bluetooth operator
        # authenticates the response. Only the paired Wi-Fi owner sees
        # the group key needed to verify the independent receipt tag.
        start = time.monotonic_ns()
        raw = (await op.request(offset=53)).data
        ms = round((time.monotonic_ns() - start) / 1e6, 3)
        check(
            len(raw) == 112
            and raw[:80] == b"POS1SAVE" + command + struct.pack("<II", SIZE, serial),
            "Wrong handbook receipt",
        )
        fingerprint = sha256(raw).hexdigest()
        if attempts:
            check(
                attempts[0]["receipt_sha256"] == fingerprint
                and state["tx"] == attempts[-1]["tx"] + 1,
                "Replay changed the delivery",
            )
        attempt = {
            "tx": state["tx"],
            "book": book,
            "receipt_sha256": fingerprint,
            "bluetooth_ms": ms,
            "recovery": not book["seen"],
        }
        if volume is not None:
            attempt["request_ms"] = round((time.monotonic_ns() - started) / 1e6, 3)
        attempts.append(attempt)
        journal.receipt(
            "publication",
            serial=serial,
            volume=volume,
            attempt=number,
            seen=book["seen"],
        )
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
            check(line == (PAD if volume == 1 else TIP), "Missing keyboard reference")
            result["tip"] = line.decode("ascii")
    journal.observed(
        "readback", serial=serial, volume=volume, probes=len(result["probes"])
    )
    return state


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
    s, t = row["service"], row["transfer"]
    return (
        delivery_ok(row, s["batch_us"], row["elapsed_us"])
        and s["completed"] == s["requested"] == 1
        and s["commands"] == s["polls"]
        and all(
            s[k] == t[k] for k in ("reads", "writes", "polls", "timeouts", "duplicates")
        )
        and t["clear"] == 1
        and row["attempts"][-1]["tx"] == s["tx"]
    )


def publication_ok(row, batch_us, elapsed_us, *, volume=0):
    """Check one whole archive, including every attempt if the ACK never came."""
    t, book = row["transfer"], row["book"]
    seen = book["seen"]
    limit = LIBRARY_SENDS if "serial" in row else HANDBOOK_SENDS
    meta = row.get("archive", {})
    attempts = row.get("attempts", [])
    if not (
        meta.get("bytes") == SIZE
        and re.fullmatch("[0-9a-f]{40}", meta["revision"])
        and re.fullmatch("[0-9a-f]{64}", meta["sha256"])
        and meta["chapters"] == 1 + len(LEGACY_REFERENCE if volume else LEGACY_HANDBOOK)
        and 0 < meta["content_bytes"] < SIZE
        and row.get("probes") == list(PROBES)
        and row.get("tip") == (PAD if volume else TIP).decode("ascii")
        and 1 <= len(attempts) == book["sends"] == t["polls"] <= limit
        and book["commits"] == 1
        and seen in (0, 1)
        and (seen or len(attempts) >= 2)
        and book["missed"] == len(attempts) - seen
        and book["blocks"] == 1024
        and book["windows"] == 64
        and 0 < book["hash_us"] <= t["down_us"] <= batch_us <= elapsed_us
        and row["message"]["elapsed_us"] + t["down_us"] <= batch_us
        and 0 < book["receipt_us"] <= elapsed_us - batch_us
        and 256 <= t["reads"] <= 384
        and t["writes"] == t["error"] == t["rejected"] == 0
        and t["checked"] == SIZE
        and t["confirmed"] == SIZE * seen
        and t["up"] == t["up_us"] == t["batches"] == t["largest"] == 0
        and t["status"] & 0xFCF == 0xA4F
        and t["down"] == 65535
        and attempts[-1]["book"] == book
    ):
        return False
    for i, a in enumerate(attempts):
        previous = a["book"]
        if not (
            previous["commits"] == 1
            and previous["blocks"] == 1024
            and previous["windows"] == 64
            and previous["sends"] == i + 1
            and previous["seen"] == (seen if i == len(attempts) - 1 else 0)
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


def delivery_ok(row, batch_us, elapsed_us, *, volume=0):
    return row["book"]["seen"] == 1 and publication_ok(
        row, batch_us, elapsed_us, volume=volume
    )


def check_sizes(*, staged):
    """Measure the actual tar records, including headers and end padding."""
    tree = git("write-tree") if staged else git("rev-parse", "--verify", "HEAD^{tree}")
    revision = tree.decode("ascii").strip()
    sizes = {}
    for name in LEGACY:
        items = chapters_for(revision, reference=name == "reference")
        sizes[name] = len(_tar(items))
    return sizes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check both public guides offline")
    parser.add_argument(
        "--staged", action="store_true", help="pack the index instead of HEAD"
    )
    sizes = check_sizes(staged=parser.parse_args().staged)
    for volume, size in sizes.items():
        print(f"{volume}: {size:,} bytes including tar padding, limit {SIZE:,}")
    if max(sizes.values()) > SIZE:
        raise SystemExit("A public guide exceeds 1 MiB")
