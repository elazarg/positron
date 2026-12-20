"""Read-only radio and VT-d survey on the measured touch receivers."""

import argparse
import asyncio
import json
import struct
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from bench import touch_startup, wifi_receipts
from bench.cockpit_focus import inspect
from bench.predator_inventory import compile_trial, dashboard_report, state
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


class TrialEnded(ValueError):
    """The receipt belongs to an earlier program. Retain it for the caller."""

    def __init__(self, page, reply, resident):
        super().__init__(f"Recovered report {page}, driver no longer confirmed")
        self.page = page
        self.reply = reply
        self.resident = resident


class TrialReports:
    """Check the owner after a sequenced report crossed a reconnect."""

    def __init__(self, operator, owner):
        self.operator = operator
        self.owner = owner
        self.active = True

    def __getattr__(self, name):
        return getattr(self.operator, name)

    async def request(self, *args, **kwargs):
        if not self.active:
            raise ValueError("Driver no longer confirmed")
        reply = await self.operator.request(*args, **kwargs)
        if getattr(reply, "retried_report", False) is not True:
            return reply
        page = kwargs.get("offset", args[1] if len(args) > 1 else 0)
        self.active = False
        wifi_receipts.observed(
            "recovered_report",
            page=page,
            sequence=reply.next,
            generation=int.from_bytes(self.owner[:4], "little"),
        )
        # Page 13 is resident on PAD2. Reading it cannot call the driver
        # again. Leave a successor alone if we cannot confirm the owner.
        resident = await self.operator.request(offset=13)
        self.active = touch.same_report_owner(self.owner, reply, resident)
        wifi_receipts.observed("report_owner", confirmed=self.active)
        if not self.active:
            raise TrialEnded(page, reply, resident)
        return reply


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
    channel = None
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
        owner = (await op.request(offset=13)).data
        version, active, staging, enabled, digest = struct.unpack("<4I32s", owner)
        check(
            active == (COMPANION_STATE if companion else 1)
            and staging == 0
            and enabled == 1
            and version == int.from_bytes(release[8:12], "little")
            and digest == release[24:56],
            "Unexpected trial",
        )
        # A trial with several steps reads its own pages while it is live.
        channel = TrialReports(op, owner)
        if collect:
            report = await collect(channel)
        else:
            report = (await channel.request(offset=page)).data
        check(channel.active, "Driver no longer confirmed")
    finally:
        if channel is None or channel.active:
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
        **dashboard_report(before, await state(op)),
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
