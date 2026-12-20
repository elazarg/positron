"""Read-only radio and VT-d survey on the measured touch receivers."""

import argparse
import asyncio
import json
import struct
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from bench import touch_startup
from bench.cockpit_focus import inspect
from bench.predator_inventory import compile_trial, state
from bench.touch_observer import dashboard
from bench.x86_ble import check
from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render
from tools import live_x86, touch_observer, usb_programs

HEADER_SHA = "491f388e161fbe59142d273a80bea8b4ea66d9e6e6fd230914ad55af2b840508"
FIELDS = [
    "board",
    "command",
    "power",
    "sampled",
    "revision",
    "radio",
    "reset",
    "control",
    "usb_pages",
    "staging_bytes",
    "tables",
    "malformed",
    "units",
    "wifi",
    "usb",
    "reservations",
    "wifi_reserved",
    "usb_reserved",
    "version",
    "translation",
    "scope_unknown",
    "bar_flags",
    "aperture",
    "pass_through",
    "address_widths",
    "superpages",
]


def template(tmp, source, version, expected, *, prior=None, includes=()):
    # Offline callers can still reproduce the original generation 12 builds.
    # Every live trial passes the authenticated predecessor from ready().
    if prior is None:
        prior = {"generation": 12, "digest": touch_observer.GEN12_SHA}
    receiver = prior.get("receiver", touch_observer.SOURCE)
    raw, lines = compile_trial(
        tmp,
        source,
        version,
        includes=includes,
        dashboard_generation=prior["generation"],
        wifi_receiver=receiver,
    )
    h = raw[: live_x86.HEADER.size]
    check(
        sha256(h).hexdigest() == expected,
        "Unrecognized trial header " + sha256(h).hexdigest(),
    )
    return raw, {
        "receiver": receiver,
        "dashboard_sha256": prior["digest"],
        "trial": version,
        "header_sha256": expected,
        "handoff_lines": lines,
    }


def signed(key, raw):
    h = raw[: live_x86.HEADER.size]
    return h + live_x86.sign(key, h) + raw[len(h) :]


async def ready(op):
    receiver = await touch.identify(op)
    check(receiver in touch_observer.DASHBOARD_RECEIVERS, "Wrong receiver")
    prior = await touch.revision(op)
    check(
        prior["generation"] in (12, 13)
        and (receiver == touch_observer.SOURCE or prior["generation"] == 13)
        and prior["digest"]
        == touch_observer.dashboard_digest(receiver, prior["generation"])
        and prior["enabled"]
        and not (prior["trial"] or prior["staged"]),
        "Need confirmed generation 12 or 13",
    )
    # db35776 has a 512-byte update buffer and accepts ATT commands for
    # non-final fragments. Never infer this from a cached characteristic.
    if getattr(op.transport, "can_stream", False):
        op.transport.stream = True
    return {**prior, "receiver": receiver}


COMPANION_START = 65531
COMPANION_STATE = 2


async def trial(op, release, prior, page=24, collect=None, *, companion=False):
    if companion:
        check(
            prior.get("receiver") in touch_observer.SERVICE_RECEIVERS
            and prior["generation"] == 13
            and prior["digest"]
            == touch_observer.dashboard_digest(prior["receiver"], 13),
            "Need the service receiver and confirmed dashboard",
        )
    check(await render.keyboard(op) == "dashboard", "Dashboard not in focus")
    start = time.monotonic()
    compact = usb_programs.compact(release, prior.get("receiver"))
    try:
        if compact:
            await op.request(ble.PAD_UPDATE, usb_programs.STAGE, compact)
        else:
            for i in range(0, len(release), ble.UPLOAD):
                await op.request(ble.PAD_UPDATE, i, release[i : i + ble.UPLOAD])
        staged = time.monotonic()
        check(await render.keyboard(op) == "dashboard", "Local typing in progress")
        activated = time.monotonic()
        await op.request(ble.PAD_UPDATE, COMPANION_START if companion else 65535)
        # Read the live record directly to keep the candidate interval short.
        version, active, _, _, digest = struct.unpack(
            "<4I32s", (await op.request(offset=13)).data
        )
        check(
            active == (COMPANION_STATE if companion else 1)
            and version == int.from_bytes(release[8:12], "little")
            and digest == release[24:56],
            "Unexpected trial",
        )
        # A trial with several steps reads its own pages while it is live.
        if collect:
            report = await collect(op)
        else:
            report = (await op.request(offset=page)).data
    finally:
        if op.state is None:
            await op.request()
        await op.request(ble.PAD_UPDATE, 65533)
    elapsed = time.monotonic() - activated
    check(
        (await op.request(offset=13)).data
        == struct.pack(
            "<4I32s", prior["generation"], 0, 0, 1, bytes.fromhex(prior["digest"])
        ),
        "Dashboard did not return",
    )
    return report, {
        "bytes": len(release),
        "upload_bytes": len(compact or release),
        "staging": "usb" if compact else "full",
        "upload_s": round(staged - start, 3),
        "trial_s": round(elapsed, 3),
    }


def program(tmp, prior):
    return template(tmp, Path(__file__).with_suffix(".c"), 14, HEADER_SHA, prior=prior)


async def observe(tmp, op, key, platform):
    prior = await ready(op)
    raw, meta = program(tmp, prior)
    before = await state(op)
    data, times = await trial(op, signed(key, raw), prior)
    survey = dict(zip(FIELDS, struct.unpack("<26I", data), strict=True))
    check(
        survey["board"] == (1 if platform == "physical" else 2), "Unexpected platform"
    )
    check(await ready(op) == prior, "Unexpected live state")
    return {
        "platform": platform,
        "build": meta,
        "survey": survey,
        **times,
        "restored": True,
        "view_selection_and_mouse_preserved": before == await state(op),
        "retries": op.retries,
        "stream": getattr(op.transport, "stream", False),
    }


async def run(args, experiment=observe):
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        if args.session:
            with ble.key_session(args.session) as key:
                link = ble.Bluetooth(None)
                try:
                    await link.reconnect()
                    return await experiment(
                        tmp, ble.Operator(link, key), touch.key_path(), "physical"
                    )
                finally:
                    await link.close()
        generation = getattr(args, "dashboard", 12)
        guest = (
            touch_startup.dashboard(tmp, args.accel, preload=generation == "preload")
            if generation in ("boot", "preload")
            else dashboard(tmp, args.accel, generation)
        )
        async with guest as (_, op, capture, press, *_):
            press("2")
            press("tab")
            result = await experiment(tmp, op, tmp / "test.pem", args.accel)
            view = inspect(capture())
            check(
                view["view"] == "performance" and view["pin"] == "2",
                "Lost foreground state",
            )
            press("tab")
            check(inspect(capture())["outlines"] == [2], "Lost map")
            return {**result, "screen_checked": True}


def parser(description):
    p = argparse.ArgumentParser(description=description)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--accel", choices=("kvm", "tcg"), default="kvm")
    group.add_argument("--session", type=Path)
    p.add_argument(
        "--dashboard",
        type=lambda value: value if value in ("boot", "preload") else int(value),
        choices=(12, 13, "boot", "preload"),
        default=13,
        help="guest dashboard generation, pairing build or dual-laptop USB build",
    )
    return p


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run(parser(__doc__).parse_args())), indent=2))
