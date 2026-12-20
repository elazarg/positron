"""Display a verified, native POSITRON hardware observer on the running Predator."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from harness import x86_ble as ble
from harness import x86_touch as touch
from harness.cockpit import render, state
from harness.cockpit.mouse import inspect
from tools import touch_observer


def event(text):
    return {"at": time.time(), "text": text, "state": "active"}


async def prepare(op, key, version, device):
    """Start the measured Synaptics path after a new boot of this receiver."""
    if (
        device["controllers"][:2] != ["8086:A368", "8086:A369"]
        or "SYNA7DB5" not in device["names"]
    ):
        raise ValueError("Different hardware inventory. Inspect the touchpad first.")
    if version["generation"] > 6:
        raise ValueError(
            "A newer runtime is active. Inspect it before configuring hardware."
        )
    driver, metadata = touch_observer.package(key, 6)
    version = await touch.connect(op, driver)
    if version["digest"] != metadata["sha256"]:
        raise ValueError("Unexpected control runtime")
    found = await touch.operate(op, "probe", [1, 1])
    if not found["ready"]:
        raise ValueError(f"Unable to identify I2C pad, error {found['error']}")
    if (await op.request(offset=3)).data[20:24] != bytes.fromhex("cb0641cd"):
        raise ValueError("Unexpected product on I2C 1")
    for command in ("wake", "reset"):
        result = await touch.operate(op, command, [])
        if result["error"]:
            raise ValueError(f"HID {command} failed")
        await asyncio.sleep(0.25)
    return await touch.sample(op)


async def redraw_desktop(op, receiver, next_step, events, note, sleep):
    """The USB edition already owns both input paths. Only replace its drawing."""
    version, digest = touch_observer.DESKTOP_BUILDS[receiver]
    revision = await touch.revision(op)
    if (
        revision["generation"] != 13
        or revision["digest"] != digest
        or not revision["enabled"]
        or revision["trial"]
        or revision["staged"]
        or await render.keyboard(op) != "dashboard"
        or (await render.status(op))["received"]
    ):
        raise ValueError(
            f"Need the confirmed {version} dashboard without another update"
        )
    ident, source, _, *words = ble.DIAGNOSTICS.unpack_from(
        (await op.request(offset=1)).data
    )
    if (
        ident.to_bytes(4, "little") not in ble.PAD_VERSIONS
        or source.decode("ascii") != receiver
        or words[6] not in (0x33, 0xAAA)
    ):
        raise ValueError("Unexpected desktop profile")
    pad = await touch.sample(op)
    view = state.desktop(bool(pad["mode"]), thinkpad=words[6] == 0x33, version=version)
    if note:
        events.insert(0, event(note))
    view.update(events=events[:4], next=next_step)
    if sleep:
        from harness.cockpit.screen import control

        await control(op, "sleep")
    result = await render.render(op, view)
    result.update(
        mouse=await inspect(op),
        focus=await render.focus(op),
        input=await render.details(op),
    )
    return {
        "build": {"generation": 13, "sha256": digest},
        "display": result,
        "state": view,
        "retries": op.retries,
        "pointer_active": bool(pad["mode"] or result["mouse"]["phase"] == 2),
        "changed_reports": pad["packets"],
    }


async def display(
    op,
    key,
    *,
    next_step=None,
    events=None,
    note=None,
    release=None,
    sleep=False,
):
    events = [] if events is None else events
    receiver = await touch.identify(op)
    if receiver in touch_observer.DESKTOP_BUILDS:
        if release is not None:
            raise ValueError("The desktop is installed at boot")
        return await redraw_desktop(op, receiver, next_step, events, note, sleep)
    if receiver not in touch_observer.DASHBOARD_RECEIVERS:
        raise ValueError("Display requires a verified Predator receiver layout")
    if release is None:
        current = await touch.revision(op)
        # The measured handoff to 13 starts from a confirmed 12.
        release = touch_observer.package(key, 13 if current["generation"] >= 12 else 12)
    signed, build = release
    if sleep and (
        build["sha256"] != touch_observer.BACKLIGHT_BUILDS.get(build["generation"])
    ):
        raise ValueError(
            "Panel sleep requires the measured generation 11, 12 or 13 build"
        )
    first = await touch.revision(op)
    if first["trial"] or first["staged"] or first["generation"] > build["generation"]:
        raise ValueError("Existing update or newer runtime. Inspect before drawing.")
    if build["generation"] == 13 and (
        build["sha256"] != touch_observer.GEN13_SHA
        or first["generation"] not in (12, 13)
        or first["digest"] != touch_observer.BACKLIGHT_BUILDS[first["generation"]]
        or await render.keyboard(op) != "dashboard"
        or (await render.status(op))["received"]
    ):
        raise ValueError(
            "Need the measured dashboard without local typing or a pending layout"
        )
    device = await touch.sample(op)
    if first["generation"] < 6 or (
        first["generation"] == 6 and (not device["ready"] or device["mode"] != 4)
    ):
        device = await prepare(op, key, first, device)
    descriptor = await state.pad_descriptor(op, device)
    events.insert(0, event("Synaptics 06CB:CD41 on I2C 1"))

    prior_mouse = None

    async def release_mouse():
        if first["generation"] >= 12 and await render.keyboard(op) != "dashboard":
            raise ValueError("Local typing during upload. Keep the current runtime.")
        if prior_mouse and prior_mouse["phase"] in (1, 2):
            await op.request(12, 13)
            if (await inspect(op))["phase"] != 0:
                raise ValueError("USB slot did not release. Keep the current runtime.")

    if first["generation"] < build["generation"]:
        if first["generation"] >= 9:
            known = {
                9: "63f2e4c6c009c181c0732aff03f89a4b838d76e06ac55b3fb4b29f97c07f654d",
                10: touch_observer.GEN10_SHA,
                11: touch_observer.GEN11_SHA,
                12: touch_observer.GEN12_SHA,
            }
            if first["digest"] != known.get(first["generation"]):
                raise ValueError("Unknown previous USB extension")
            if first["generation"] >= 11:
                from harness.cockpit.screen import reading

                panel = await reading(op)
                if panel["asleep"] or panel["idle"]:
                    raise ValueError("Wake the dashboard before upgrading")
            prior_mouse = await inspect(op)
            if prior_mouse["phase"] >= 13:
                raise ValueError("USB slot state uncertain. Keep the current runtime.")
        await touch.connect(op, signed, before_activate=release_mouse)
    version = await touch.revision(op)
    if version["trial"] or version["digest"] != build["sha256"]:
        raise ValueError("No confirmed matching display runtime")
    events.insert(0, event(f"Runtime {version['generation']} verified in RAM"))
    await state.bind_pad(op, descriptor, version["generation"])
    if sleep:
        from harness.cockpit.screen import control

        await control(op, "sleep")
    measured = await state.snapshot(op)
    events.insert(0, event("Hardware inventory refreshed"))
    if note:
        events.insert(0, event(note))
    measured.update(
        target="Predator",
        model="Acer PH315-52",
        operator="ThinkPad",
        link="online",
        events=events[:4],
        next=next_step or "Click or press 1-8",
    )
    start = time.monotonic()
    result = await render.render(op, measured)
    result["draw_and_verify_s"] = round(time.monotonic() - start, 3)
    if prior_mouse and prior_mouse["phase"] in (1, 2):
        await op.request(12, 12)
        await asyncio.sleep(0.6)
    if version["generation"] >= 10:
        result["input"] = await render.details(op)
        result["mouse"] = await inspect(op)
        if version["generation"] >= 11:
            result["focus"] = await render.focus(op)
        if result["mouse"]["phase"] == 2:
            label = "Pad 06CB:CD41 / Mouse " + result["mouse"]["device"]
            await render.text(
                op,
                render.belief(
                    2,
                    {
                        "state": "confirmed",
                        "title": "Two pointing devices",
                        "detail": label,
                    },
                ),
            )
    after = await touch.sample(op)
    if sleep:
        result["backlight"] = await control(op, "status")
    if after["mode"] != 4 or after["error"]:
        raise ValueError(f"Pointer error {after['error']}")
    return {
        "build": build,
        "display": result,
        "state": measured,
        "retries": op.retries,
        "pointer_active": True,
        "changed_reports": after["packets"],
    }


async def run(args):
    with ble.key_session(args.session) as key:
        link = ble.Bluetooth(None)
        try:
            await link.reconnect()
            op = ble.Operator(link, key)
            if (
                args.partial
                or args.metrics
                or args.stream
                or args.details
                or args.focus
                or args.view
                or args.input_mode
            ):
                current = await render.status(op)
                if not current["frames"]:
                    raise ValueError("Load the dashboard first")
                if args.details or args.view or args.input_mode or args.focus:
                    version = await touch.revision(op)
                    if (
                        await touch.identify(op)
                        not in touch_observer.DASHBOARD_RECEIVERS
                        or version["trial"]
                        or version["generation"] not in (10, 11, 12, 13)
                    ):
                        raise ValueError(
                            "These controls require confirmed generation 10, 11, 12 or 13"
                        )
                    if args.focus and version["generation"] < 11:
                        raise ValueError("Local traces require generation 11 or later")
                    if args.view and bool(current["performance"]) != (
                        args.view == "performance"
                    ):
                        await op.request(12, 14)
                    if args.input_mode:
                        await op.request(
                            12, 15, bytes([3 if args.input_mode == "precision" else 0])
                        )
                    if args.details or args.view or args.input_mode:
                        print(json.dumps(await render.details(op), indent=2))
                    if args.focus:
                        print(json.dumps(await render.focus(op), indent=2))
                if args.metrics:
                    if args.view:
                        current = await render.status(op)
                    generation = (await touch.revision(op))["generation"]
                    if generation == 13:
                        current["wifi"] = await render.wifi_report(op)
                    if generation in (12, 13):
                        current["keyboard"] = await render.keyboard(op)
                    print(json.dumps(current, indent=2))
                if args.partial:
                    data = render.update(
                        now=args.now, next_step=args.next, note=args.note
                    )
                    print(json.dumps(await render.text(op, data)))
                if args.stream:
                    while True:
                        try:
                            line = await asyncio.to_thread(input)
                        except EOFError:
                            break
                        if line:
                            print(
                                json.dumps(
                                    await render.text(
                                        op, render.update(**json.loads(line))
                                    )
                                ),
                                flush=True,
                            )
            else:
                data = await display(
                    op,
                    touch.key_path(),
                    next_step=args.next,
                    note=args.note,
                    sleep=args.sleep,
                )
                print(json.dumps(data, indent=2), flush=True)
            while args.watch:
                await asyncio.sleep(15)
                print(json.dumps(await render.status(op)), flush=True)
        finally:
            await link.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument(
        "--sleep", action="store_true", help="Darken the panel before the full draw"
    )
    parser.add_argument("--note", help="Public operator event for the screen")
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Keep the link and resample every 15 seconds",
    )
    parser.add_argument("--next")
    parser.add_argument("--now")
    parser.add_argument(
        "--stream", action="store_true", help="Send one JSON text update per line"
    )
    parser.add_argument(
        "--metrics", action="store_true", help="Read local dashboard counters"
    )
    parser.add_argument(
        "--details", action="store_true", help="Read switch timing and touch counters"
    )
    parser.add_argument("--view", choices=("map", "performance"))
    parser.add_argument(
        "--focus", action="store_true", help="Read local selection and trace counters"
    )
    parser.add_argument("--input-mode", choices=("precision", "mouse"))
    args = parser.parse_args()
    if args.now or args.next or args.note:
        args.partial = True
    if args.sleep and (
        args.partial
        or args.metrics
        or args.stream
        or args.details
        or args.focus
        or args.view
        or args.input_mode
    ):
        parser.error(
            "--sleep is for full installs. Use harness.cockpit.screen for later changes."
        )
    asyncio.run(run(args))
