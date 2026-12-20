"""Load the INIT firmware into the Predator's radio and collect its ALIVE message.

One command turns translation on, prepares a receive ring, loads the
firmware cached in RAM, polls for the message, resets the radio and
turns translation off again. With --bare it leaves out the scheduler's
mode and collects the radio's error tables instead. --command requests
the cached NVM version. --no-kick configures the same queue but leaves
the write pointer at zero. --settings continues through the PHY and
regulatory cache reads. --calibrate also requests INIT calibration
and stops the radio locally before reporting its result.
--runtime follows calibration with a fresh ring and a runtime ALIVE check.
--paging sends the paging layout. --phy also applies the calibration records.
--profile configures Bluetooth coexistence and reads current channel flags.
--beacon checks for the current lab router's beacon on channel 36.
--beacon-control uses the same passive request with an impossible match.
--direct and --direct-control use the ThinkPad's group owner on channel 1.
--station adds and removes an unassociated station without sending a frame.
--aux configures and closes an empty auxiliary transmit queue.
--associate and --associate-control test the temporary ThinkPad group.
--authorize uses the paired group for one WPA2 exchange, then resets.
--message also verifies a reply from the paired ThinkPad before reset.
--transfer returns a generated 16 KiB test object to that ThinkPad.
--transfer-24 changes only the requested rate for the return blocks.
--transfer-window also submits up to three return blocks together.
--linked checks eight objects over a single association, with a pause.
--resident serves independent batches alongside the dashboard. Add
--interactive to request batches until stop, EOF, or loss of the link.
Add --progress to enable the input command and its dashboard cues.
--handbook reads the public POSITRON guides with a single receipt.
--library reads multiple guides on one link. Use --interactive to choose each guide.
"""

import asyncio
import functools
import json
import struct
import sys

from bench import wifi_beacon as beacon
from bench import wifi_board as board
from bench import wifi_handbook, wifi_library
from bench import wifi_join as join
from bench import wifi_modes as modes
from bench import wifi_programs as programs
from bench import wifi_receipts as journal
from bench import wifi_reports as reports
from bench import wifi_service as service
from bench import wifi_wake as wake
from bench.operator.progress import Progress
from bench.x86_ble import check

SECTIONS, POLLS, PAUSE = 9, 40, 0.1


class Unfinished(ValueError):
    """A cycle that stopped part of the way, with what it had collected."""

    def __init__(self, message, partial):
        super().__init__(message)
        self.partial = partial


async def prepare(op, physical, bare):
    idle = reports.ring((await op.request(offset=24)).data)
    if not physical:
        check(idle["stage"] == 0, f"Acted without a radio {idle}")
        same = reports.ring((await op.request(offset=25 + bare)).data)
        check(same == idle, f"Acted without a radio {same}")
        return idle
    check(idle["stage"] == 1, f"Radio not adopted {idle}")
    seen = reports.ring((await op.request(offset=25 + bare)).data)
    journal.observed("ring", stage=seen.get("stage"), faults=seen.get("faults"))
    check(
        seen["stage"] == 4 and seen["enabled"] and not seen["faults"],
        f"No receive ring {seen}",
    )
    return seen


async def finish_init(op, physical, mode, trial):
    steps = trial["steps"] = []
    trial["passed"] = False
    if not physical:
        for page in range(24, 30):
            check(
                not any((await reports.init_report(op, page)).values()),
                "Acted without a radio",
            )
        return
    try:
        for page in range(24, 29 if mode == "calibrate" else 27):
            row = await reports.init_report(op, page)
            steps.append(row)
            journal.observed(
                "init_step",
                stage=row.get("stage"),
                faults=row.get("faults"),
                stopped=row.get("stopped"),
            )
            # Only calibration reaches page 28. It stops on the Predator
            # before reporting, including when a command failed earlier.
            if mode == "calibrate" and row["stopped"]:
                trial["stop"] = row
            if (
                row["stage"] != page - 22
                or row["error"]
                or row["faults"]
                or row["stopped"] != int(page == 28)
                or row["next"] != page - 24
            ):
                return
        masks = row["chains"]
        passed = bool(
            masks & 3
            and masks & 0x30
            and 28 <= row["regulatory"] <= 512
            and (
                mode == "settings"
                or (
                    row["complete"] == 1
                    and row["sections"] == 0x36
                    and row["records"] >= 4
                    and 0 < row["stored"] <= 14 * 4096
                )
            )
        )
    finally:
        if "stop" not in trial:
            journal.intent("init_stop")
            trial["stop"] = await reports.init_report(op, 29)
            journal.receipt("init_stop", stopped=trial["stop"].get("stopped"))
        check(
            trial["stop"]["stopped"] == 1, "INIT stop unconfirmed, keep pages reserved"
        )
        journal.observed("stopped", stopped=True)
    trial["passed"] = passed and not trial["stop"]["faults"]


async def feed(op, physical, mode=None, partial=None, *, run_station=None):
    # A caller's dictionary keeps what was collected if the cycle stops.
    result = {} if partial is None else partial
    handoff = False
    runtime = mode in programs.RUNTIME
    continuing = mode in programs.CONTINUE
    if continuing:
        mode = "command"
    idle = reports.load((await op.request(offset=24)).data)
    if not physical:
        check(idle["stage"] == 0, f"Acted without a radio {idle}")
        if mode in join.SERVICES:
            check(
                not any((await service.status(op)).values()),
                "Station acted without radio",
            )
            if mode in join.BOOKS:
                check(
                    not any((await wifi_handbook.counters(op)).values()),
                    "Handbook acted without a radio",
                )
        if mode in join.MODES:
            row = await join.report(op, mode)
            series = row.pop("series", {})
            times = series.pop("times_us", [])
            check(
                not any(series.values())
                and not any(any(v) for v in times)
                and not any(row.pop("wpa", {}).values())
                and not any(row.pop("message", {}).values())
                and not any(row.pop("transfer", {}).values())
                and not any(row.values()),
                "Acted without a radio",
            )
        if mode == "aux":
            check(
                not any((await reports.aux_report(op)).values()),
                "Acted without a radio",
            )
        if mode == "station":
            check(
                not any((await reports.station_report(op)).values()),
                "Acted without a radio",
            )
        if mode in beacon.MODES:
            check(not any((await beacon.report(op)).values()), "Acted without a radio")
        if mode in programs.PROFILE:
            flags = await reports.profile_report(op, mode in programs.CHANNEL_ONE)
            check(not any(flags.values()), "Acted without a radio")
        if mode in programs.APPLY_PHY:
            check(
                not any((await reports.phy_report(op)).values()),
                "Acted without a radio",
            )
        if mode in programs.PAGED:
            check(
                not any((await reports.page_report(op)).values()),
                "Acted without a radio",
            )
        if mode and not runtime:
            for page in (30, 31):
                check(
                    (await op.request(offset=page)).data == bytes(84),
                    "Acted without a radio",
                )
        result["loaded"] = idle
        return result
    try:
        check(idle["stage"] == 2, f"Firmware or radio not ready {idle}")
        loaded = reports.load((await op.request(offset=25)).data)
        journal.observed("firmware", stage=loaded.get("stage"))
        seen, polls, trail = loaded, 0, []
        # The loader took every section. Give the firmware four seconds.
        while loaded["stage"] == 4 and polls < POLLS:
            await asyncio.sleep(PAUSE)
            seen, polls = reports.load((await op.request(offset=26)).data), polls + 1
            if not trail or trail[-1][1] != seen["cause"]:
                trail.append([polls, seen["cause"]])
            if seen["closed"]:
                break
        result |= {"loaded": loaded, "polls": polls, "trail": trail, "seen": seen}
        journal.observed(
            "firmware",
            stage=seen.get("stage"),
            polls=polls,
            closed=seen.get("closed"),
            faults=seen.get("faults"),
        )
        if (not mode or runtime) and loaded["stage"] == 4 and not seen["closed"]:
            result["error"] = reports.why((await op.request(offset=28)).data)
        if seen["closed"] > 1:
            result["second"] = reports.header((await op.request(offset=29)).data)
        if mode in programs.PAGED and reports.alive(seen, True) and seen["closed"] == 1:
            result["paging"] = await reports.page_report(op)
            journal.observed("paging", stage=result["paging"].get("stage"))
            if mode in programs.APPLY_PHY and result["paging"]["stage"] == 4:
                reply = await reports.phy_report(op)
                result["phy"] = reply | {"passed": reports.phy_ack(reply)}
                journal.observed("phy", passed=result["phy"]["passed"])
                if mode in programs.PROFILE and result["phy"]["passed"]:
                    flags = await reports.profile_report(
                        op, mode in programs.CHANNEL_ONE
                    )
                    result["profile"] = flags | {"passed": reports.profile_ack(flags)}
                    journal.observed("profile", passed=result["profile"]["passed"])
                    if mode in beacon.MODES and result["profile"]["passed"]:
                        result["beacon"] = await beacon.report(op)
                        journal.observed("beacon", stage=result["beacon"].get("stage"))
                    if mode in join.MODES and result["profile"]["passed"]:
                        if mode in join.SERVICES:
                            result["join"] = {}
                            await run_station(op, result=result["join"])
                        else:
                            result["join"] = await join.report(op, mode)
                        station = result["join"]
                        journal.observed(
                            "join",
                            stage=station.get("stage"),
                            error=station.get("error"),
                            wpa_error=station.get("wpa", {}).get("error"),
                        )
                    if mode == "station" and result["profile"]["passed"]:
                        reply = await reports.station_report(op)
                        result["station"] = reply | {
                            "passed": reports.station_ack(reply)
                        }
                        journal.observed("station", passed=result["station"]["passed"])
                    if mode == "aux" and result["profile"]["passed"]:
                        reply = await reports.aux_report(op)
                        result["aux"] = reply | {"passed": reports.aux_ack(reply)}
                        journal.observed("aux", passed=result["aux"]["passed"])
        if mode and not runtime and reports.alive(seen) and seen["closed"] == 2:
            page = 30 if mode == "command" else 31
            result["command"] = reports.command_report(
                (await op.request(offset=page)).data, mode
            )
            journal.observed(
                "command",
                passed=result["command"].get("passed"),
                faults=result["command"].get("faults"),
            )
            if result["command"]["faults"]:
                # Keep the record. The off switch will refuse to clear it.
                again = reports.load((await op.request(offset=26)).data)
                result["command"]["fault"] = again.get("fault")
            elif (
                continuing
                and result["command"]["passed"]
                and result["command"]["nvm_version"] == "00001135"
            ):
                handoff = result["handoff"] = True
        return result
    finally:
        if not handoff:
            journal.intent("stop")
            await stop_loader(op, idle)
            journal.receipt("stop", stopped=True)
            if "paging" in result:
                row = await reports.page_report(op)
                result["paging"] = row | {"passed": reports.page_ack(row)}
                journal.observed("paging", passed=result["paging"]["passed"])


async def stop_loader(op, idle):
    last = reports.load((await op.request(offset=27)).data)
    check(last["stage"] != 6, "DMA stop timed out, pages quarantined")
    check(
        last["stage"] == 5 or not (last["stage"] or idle["stage"]),
        f"Radio not reset {last}",
    )


async def observe(
    tmp,
    op,
    key,
    platform,
    bare=False,
    mode=None,
    *,
    interactive=False,
    progress=False,
    compare_edits=False,
):
    # Check the owner before calibration and again at binding. The identity
    # stays local to this job, including across one clean early restart.
    group = join.group() if mode in join.PAIRED and platform == "physical" else None
    run_once = functools.partial(
        attempt,
        tmp,
        op,
        key,
        platform,
        bare,
        mode,
        group=group,
        interactive=interactive,
        progress=progress,
        compare_edits=compare_edits,
    )
    first = await run_once()
    if group is None or not join.can_reassociate(first, mode):
        return first
    try:
        if group != join.group():
            return first | {"restart_skipped": "group changed"}
        journal.observed("reassociate")
        result = await run_once()
    except Unfinished as error:
        error.partial["previous_association"] = first
        raise
    except (ValueError, OSError, EOFError, struct.error) as error:
        raise Unfinished(str(error), {"previous_association": first}) from error
    return result | {"previous_association": first}


async def attempt(
    tmp,
    op,
    key,
    platform,
    bare,
    mode,
    *,
    group,
    interactive,
    progress,
    compare_edits,
):
    if mode in join.SERVICES:
        await service.require_receiver(op)
    if mode not in programs.RUNTIME:
        return await cycle(tmp, op, key, platform, bare, mode)
    check(not bare, "Need a normal calibration before runtime")
    calibration = await cycle(tmp, op, key, platform, False, "calibrate")
    init = calibration.get("init", {})
    if platform == "physical" and not (
        init.get("passed")
        and calibration["stop_confirmed"]
        and calibration["translation_off"]
        and calibration["restored"]
    ):
        journal.observed("runtime_skipped")
        return calibration | {"runtime_skipped": True}
    if platform == "physical" and mode in programs.APPLY_PHY:
        stop = init["stop"]
        if (
            stop["chains"],
            stop["records"],
            stop["stored"],
            stop["papd"],
            stop["tx_power"],
        ) != (0x33, 11, 24748, 1, 255):
            journal.observed("runtime_skipped")
            return calibration | {"runtime_skipped": True}
    try:
        result = await cycle(
            tmp,
            op,
            key,
            platform,
            False,
            mode,
            interactive=interactive,
            progress=progress,
            compare_edits=compare_edits,
            group=group,
        )
    except Unfinished as error:
        error.partial["calibration"] = calibration
        raise
    return result | {"calibration": calibration}


def dashboard_report(before, after, station):
    """Discount only edits the controller verified on the live dashboard."""
    edits = [station.get("live_edit")]
    edits.extend(d.get("live_edit") for d in station.get("deliveries", ()))
    for window in station.get("input_checks", ()):
        edits.extend((window.get("start"), window.get("end")))
    applied = sum(e.get("effect") == "applied" for e in edits if e)
    return board.dashboard_report(before, after, applied_edits=applied)


def dashboard_changes(before, after, station):
    return dashboard_report(before, after, station)["dashboard_changes"]


async def cycle(
    tmp,
    op,
    key,
    platform,
    bare,
    mode,
    *,
    interactive=False,
    progress=False,
    compare_edits=False,
    group=None,
):
    physical = platform == "physical"
    runtime = mode in programs.RUNTIME
    journal.observed("cycle", runtime=runtime)
    prior = await board.ready(op)
    if mode:
        check(
            prior["generation"] == 13
            and not bare
            and mode in ("command", "no-kick", *programs.RUNTIME, *programs.CONTINUE),
            "Need generation 13 and a normal INIT load",
        )
    # Prepare every program including cleanup before enabling translation.
    ring_raw, ring_meta = programs.receive(mode).build(tmp, prior)
    firmware, meta = programs.loader(mode).build(tmp, prior)
    if mode in join.MODES:
        peer = join.group() if physical else None
        if mode in join.PAIRED and physical:
            check(peer == group, "Group changed during calibration")
        firmware, station_address = join.bind(firmware, peer, mode)
        meta["template_header_sha256"] = meta.pop("header_sha256")
    if mode in beacon.MODES:
        peer = beacon.peer_address(mode) if physical else bytes(6)
        firmware = beacon.bind(firmware, peer, mode)
        meta["template_header_sha256"] = meta.pop("header_sha256")
    if mode in programs.CONTINUE:
        raw, init_meta = programs.continuation(mode).build(tmp, prior)
        continuation = board.signed(key, raw)
    off, off_meta = wake.program(tmp, off=True, prior=prior)
    ring_release, loader, switch = (
        board.signed(key, raw) for raw in (ring_raw, firmware, off)
    )
    if mode in join.SERVICES:
        identity = (meta["trial"], loader[24:56].hex())
        if mode == "handbook":
            run_station = functools.partial(
                wifi_handbook.exercise,
                identity=identity,
                payload=wifi_handbook.current() if physical else None,
                progress=progress,
            )
        elif mode == "library":
            run_station = functools.partial(
                wifi_library.exercise,
                compare_edits=compare_edits,
                identity=identity,
                payload=wifi_library.catalog() if physical else None,
                interactive=interactive,
                progress=progress,
            )
        else:
            run_station = functools.partial(
                service.exercise,
                identity=identity,
                interactive=interactive,
                progress=progress,
            )
    before = await board.state(op)

    async def recover(op):
        row = await reports.init_report(op, 29)
        journal.observed("stopped", stopped=row.get("stopped"))
        return row

    async def turn_off(op):
        row = await wake.probe(op, physical, True)
        journal.observed("translation_off", translation_off=True)
        return row

    journal.intent("guard")
    guard = await wake.prepare(tmp, op, key, prior)
    result = {"platform": platform, "guard": guard}
    if mode:
        result["mode"] = mode
    try:
        try:
            journal.receipt("guard")
            journal.intent("ring")
            seen, times = await board.trial(
                op, ring_release, prior, collect=lambda op: prepare(op, physical, bare)
            )
            journal.receipt("ring", stage=seen.get("stage"), faults=seen.get("faults"))
            result["ring"] = {"build": ring_meta, "radio": seen, **times}
            result["load"] = {"build": meta}
            journal.intent("loader")
            if mode in join.SERVICES:
                seen, times = await board.trial(
                    op,
                    loader,
                    prior,
                    companion=True,
                    collect=lambda op: feed(
                        op, physical, mode, result["load"], run_station=run_station
                    ),
                )
            else:
                seen, times = await board.trial(
                    op,
                    loader,
                    prior,
                    collect=lambda op: feed(op, physical, mode, result["load"]),
                )
            journal.receipt("loader")
            result["load"] |= times
            if mode in programs.CONTINUE and (
                not physical or result["load"].get("handoff")
            ):
                trial = result["init"] = {"build": init_meta}
                journal.intent("init")
                _, times = await board.trial(
                    op,
                    continuation,
                    prior,
                    collect=lambda op: finish_init(op, physical, mode, trial),
                )
                journal.receipt("init", passed=trial.get("passed"))
                trial.update(times)
            if physical:
                result["stop_confirmed"] = True
        finally:
            # If returning to the dashboard or staging the continuation failed,
            # try a stop-only trial. Never issue a second calibration or override
            # a negative stop acknowledgement.
            if result.get("load", {}).get("handoff") and "stop" not in result.get(
                "init", {}
            ):
                journal.intent("recovery")
                result["recovery"], _ = await board.trial(
                    op,
                    continuation,
                    prior,
                    collect=recover,
                )
                journal.receipt("recovery", stopped=result["recovery"].get("stopped"))
            # The switch itself refuses an unconfirmed or interrupted shutdown.
            journal.intent("switch")
            state, times = await board.trial(op, switch, prior, collect=turn_off)
            journal.receipt("switch", translation_off=True)
            if mode:
                result["shutdown"] = {"build": off_meta, "radio": state, **times}
        if not physical:
            check(wake.status(op) >> 31 == 0, "Unit still translating")
        result["translation_off"] = True
        check(await board.ready(op) == prior, "Unexpected live state")
        result["restored"] = True
        journal.observed("restored")
        if mode in join.MODES and physical and "join" in result["load"]:
            row = result["load"]["join"]
            row["same_group"] = False
            try:
                row["same_group"] = peer == join.group()
            except ValueError:
                pass
            if mode in join.PAIRED:
                row["authorized"] = row["same_group"] and join.authorized(
                    station_address
                )
            row["passed"] = join.passed(row, mode)
        if mode in beacon.MODES and physical and "beacon" in result["load"]:
            row = result["load"]["beacon"]
            name = beacon.peer_field(mode)
            row[name] = False
            try:
                row[name] = peer == beacon.peer_address(mode)
            except ValueError:
                pass
            row["passed"] = beacon.passed(row, mode)
        after = await board.state(op)
        station = result["load"].get("join", {}) if mode in join.SERVICES else {}
        result.update(dashboard_report(before, after, station))
    except (ValueError, OSError, EOFError, struct.error) as error:
        # Whatever stopped the cycle, keep what the radio had already said.
        raise Unfinished(str(error), result) from error
    seen = result["load"].get("seen", {})
    error = result["load"].get("error", {})
    if bare:
        # The same chain without the scheduler's mode must stop the same way.
        result["stopped"] = not seen.get("closed", 1) and reports.STOPPED == {
            name: error.get(name, {}).get("error_id") for name in reports.STOPPED
        }
    return result | {
        # ALIVE with no refused access, naming the tables the file names.
        "alive": reports.alive(seen, runtime),
        "retries": op.retries,
    }


async def run(args):
    args.off = False
    mode = getattr(args, "mode", None)
    interactive = getattr(args, "interactive", False)
    compare = getattr(args, "compare_edits", False)
    check(
        not compare or (args.progress and mode == "library" and interactive),
        "Edit comparison needs --library --interactive --progress",
    )
    check(
        not interactive or (mode in ("resident", "library") and args.session),
        "Interactive mode needs --resident or --library and a physical session",
    )

    async def experiment(tmp, op, key, platform):
        if not args.progress:
            return await observe(
                tmp,
                op,
                key,
                platform,
                args.bare,
                mode,
                interactive=interactive,
                progress=args.progress,
                compare_edits=compare,
            )
        progress = Progress(op)

        async def publish(*fields):
            record = await progress.report("Wi-Fi", *fields)
            print(json.dumps(record), file=sys.stderr, flush=True)

        # Never delay a live trial, a radio reset or the off switch to paint.
        await publish(
            "running",
            modes.title(mode, args.bare),
            "Predator" if platform == "physical" else "Guest without radio",
            "Check DMA stop",
        )
        try:
            result = await observe(
                tmp,
                op,
                key,
                platform,
                args.bare,
                mode,
                interactive=interactive,
                progress=args.progress,
                compare_edits=compare,
            )
        except Exception:
            try:
                await publish(
                    "unknown",
                    "Trial interrupted",
                    "State unverified",
                    "Check translation",
                )
            except (ValueError, OSError, EOFError, struct.error) as error:
                print(f"Progress unavailable: {error}", file=sys.stderr)
            raise
        try:
            await publish(*modes.outcome(result, args.bare))
        except (ValueError, OSError, EOFError, struct.error) as error:
            print(f"Progress unavailable: {error}", file=sys.stderr)
        return result

    with journal.recording(args):
        return await wake.run(args, experiment)


if __name__ == "__main__":
    p = modes.parser(__doc__)
    try:
        print(json.dumps(asyncio.run(run(p.parse_args())), indent=2))
    except Unfinished as error:
        print(json.dumps(error.partial | {"unfinished": str(error)}, indent=2))
        raise
