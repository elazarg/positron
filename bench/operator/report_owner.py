"""Compare receipt delivery with the current service in no-radio QEMU guests."""

import argparse
import asyncio
import json
import struct
import tempfile
from pathlib import Path
from unittest.mock import patch

from bench import wifi_board as board
from bench import wifi_programs, wifi_reports
from bench.operator import body_context as context
from bench.operator import desktop_guest as desktop
from bench.operator.body_check import exact, require
from harness import x86_ble as ble
from harness import x86_touch as touch
from tools import touch_observer

PLAN = "3318ce2"
PAGES = (24, 25, 26, 27)
ARCHIVE = Path(__file__).parents[1] / "results/ganglion/report-owner-v1/guests.json"


def loader(tmp):
    """Build the original version 27 body offline. The preview has a different receiver."""
    directory = tmp / "driver"
    directory.mkdir()
    original = {
        "generation": 13,
        "receiver": touch_observer.SOURCE,
        "digest": touch_observer.GEN13_SHA,
    }
    code, meta = wifi_programs.loader(None).build(directory, original)
    require(meta["header_sha256"] == wifi_programs.LOAD_SHA, "Different loader")
    return board.signed(tmp / "guest.pem", code)


async def observe(op, page, lose, rows):
    peer = op.transport
    transfer = peer.transfer
    calls = []

    async def exchange(packet):
        answer = await transfer(packet)
        if len(calls) == 1 + int(lose):
            # A passive check by the trial owner can follow the retry.
            require(
                packet[4] == ble.SYNC and int.from_bytes(packet[5:7], "little") == 13,
                "Unexpected follow-up",
            )
            return answer
        calls.append((packet, answer))
        if lose and len(calls) == 1:
            raise ConnectionError("Withheld report in the lab")
        return answer

    start, connections, retries = op.state.next, peer.connections, op.retries
    failure = None
    try:
        with patch.object(peer, "transfer", exchange):
            report = await op.request(offset=page)
    except board.TrialEnded as ended:
        require(ended.page == page and lose, "Unexpected interruption")
        failure = ended
        report = ended.reply
    first = ble.decode(op.key, *calls[0])
    require(all(call == calls[0] for call in calls), "Transport retries differed")
    require(not first.rejected and first.data == report.data, "Different response")
    # Page 13 belongs to the receiver. Do not dispatch another driver report.
    status = failure.resident if failure else await op.request(offset=13)
    require(status.receipt == report.receipt, "Passive status consumed the receipt")
    rows.append(
        {
            "page": page,
            "start": start,
            "attempts": len(calls),
            "retries": op.retries - retries,
            "reconnects": peer.connections - connections,
            "retrieved": report.retried_report,
            "initial_next": first.next,
            "next": report.next,
            "body_bytes": len(report.data),
            "zero": not any(report.data),
            "stage": wifi_reports.load(report.data)["stage"],
            "status_next": status.next,
            "resident": status.data.hex(),
        }
    )
    if failure:
        raise failure


async def series(op, release, prior, lost):
    rows = []

    async def collect(link):
        for page in PAGES:
            await observe(link, page, page == lost, rows)
            require(page != lost, "A past result reached the live driver loop")
        return rows

    require(await touch.revision(op) == prior, "Unexpected program before staging")
    try:
        _, times = await board.trial(op, release, prior, collect=collect)
        require(
            times["staging"] == "full" and times["bytes"] == times["upload_bytes"],
            "Changed upload",
        )
        stopped = None
    except board.TrialEnded as ended:
        stopped = ended.page
    require(await touch.revision(op) == prior, "Dashboard did not return")
    return {"lost": lost, "reports": rows, "stopped_at": stopped}


async def run(tmp):
    image, files, description = desktop.assemble(tmp)
    release = loader(tmp)
    results = []
    for accel in desktop.ACCELS:
        for profile in desktop.PROFILES:
            async with desktop.guest(
                image, files, description["receiver"], accel, profile
            ) as (op, frame, press, meta):
                require(
                    await touch.identify(op) == description["receiver"],
                    "Preview changed",
                )
                prior = await touch.revision(op)
                require(
                    prior["generation"] == 13
                    and prior["digest"] == touch_observer.DESKTOP_SHA
                    and prior["enabled"] == 1
                    and not (prior["trial"] or prior["staged"]),
                    "Need confirmed guest dashboard",
                )
                press("2")
                before = await context.sample(op, frame, target=meta["title"])
                cases = []
                for lost in (None, *PAGES):
                    case = await series(op, release, prior, lost)
                    case["after"] = await context.sample(
                        op, frame, target=meta["title"]
                    )
                    cases.append(case)
                    print(accel, profile.name, lost, "complete", flush=True)
                results.append({**meta, "before": before, "cases": cases})
    return {
        "plan": PLAN,
        **description,
        "driver": {
            "generation": 27,
            "bytes": len(release),
            "digest": release[24:56].hex(),
        },
        "guests": results,
    }


def expected_status(driver, returning):
    generation, trial, digest = (
        (13, 0, touch_observer.DESKTOP_SHA)
        if returning
        else (driver["generation"], 1, driver["digest"])
    )
    return struct.pack("<4I32s", generation, trial, 0, 1, bytes.fromhex(digest)).hex()


def score(report, *, baseline=False):
    require(report["plan"] == PLAN, "Different test plan")
    desktop.check_build(report)
    driver = report["driver"]
    require(
        exact(
            driver,
            {
                "generation": 27,
                "bytes": 2628,
                "digest": "6f85802e9141e8fedd4db7807b1616b732ba6b592e0fd247c0366b7c39d31309",
            },
        ),
        "Wrong trial",
    )
    blocks = (driver["bytes"] + ble.UPLOAD - 1) // ble.UPLOAD
    totals = {
        "trials": 0,
        "driver_active": 0,
        "recovered_after_return": 0,
        "caller_stopped": None if baseline else 0,
    }
    matrix = [(a, p) for a in desktop.ACCELS for p in desktop.PROFILES]
    for guest, (accel, profile) in zip(report["guests"], matrix, strict=True):
        require(
            guest["accel"] == accel
            and guest["title"] == profile.name.upper()
            and guest["height"] == profile.height
            and guest["generation"] == 13
            and guest["protocol"] == "PAD2"
            and guest["runtime"] == touch_observer.DESKTOP_SHA,
            "Unexpected guest",
        )
        selection = {"view": "map", "pin": 2, "held": 0, "label": "P HOLD"}
        seq = 4
        require(
            exact(guest["before"], {**selection, "sequence": seq}),
            "Wrong starting view",
        )
        for case, lost in zip(guest["cases"], (None, *PAGES), strict=True):
            require(exact(case["lost"], lost), "Unexpected interruption")
            if baseline:
                require("stopped_at" not in case, "Expected the original controller")
            else:
                require(exact(case["stopped_at"], lost), "Wrong stopping point")
            # Version check, keyboard, full upload, keyboard, activation.
            seq += blocks + 4
            prefix = PAGES if lost is None else PAGES[: PAGES.index(lost) + 1]
            for page, row in zip(prefix, case["reports"], strict=True):
                retried = page == lost
                require(
                    exact(
                        row,
                        {
                            "page": page,
                            "start": seq,
                            "attempts": 1 + int(retried),
                            "retries": int(retried),
                            "reconnects": int(retried),
                            "retrieved": retried,
                            "initial_next": seq + 1,
                            "next": seq + 1,
                            "body_bytes": 128,
                            "zero": True,
                            "stage": 0,
                            "status_next": seq + 1,
                            "resident": expected_status(driver, retried),
                        },
                    ),
                    "Wrong receipt, driver state or owner",
                )
                seq += 1
                totals["recovered_after_return" if retried else "driver_active"] += 1
            # Only cancel if the trial is still ours. Then recheck the
            # foreground program and take a fresh dashboard sample.
            seq += int(baseline or lost is None) + 2
            require(
                exact(case["after"], {**selection, "sequence": seq}),
                "Wrong final view or command count",
            )
            totals["trials"] += 1
            if not baseline and lost is not None:
                totals["caller_stopped"] += 1
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--record", type=Path)
    choice.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.replay:
        first = json.loads(ARCHIVE.with_name("before.json").read_bytes())
        print("original", score(first, baseline=True))
        report = json.loads(ARCHIVE.read_bytes())
    else:
        with tempfile.TemporaryDirectory() as d:
            report = asyncio.run(run(Path(d)))
    print("current", score(report))
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        with args.record.open("x") as f:
            print(json.dumps(report, indent=2), file=f)
    elif not args.replay:
        require(exact(report, json.loads(ARCHIVE.read_bytes())), "Observations changed")


if __name__ == "__main__":
    main()
