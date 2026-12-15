"""Run isolated native controller synthesis, shadow admission, failover and repair."""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import time
from pathlib import Path

from bench.control_loop import GATE, ROOT, machine
from harness.worlds import servo
from harness.worlds.servo import (CLOCK, CODE_OFFSET, FIELDS, IMAGE, PERIOD_NS,
                                 ROW, TRACE, WORKERS, Servo)

COUNT = 192
FAULT = 133


def signed_byte(word, offset):
    value = (word >> offset) & 255
    return value - 256 if value >= 128 else value


def reference(ticket):
    return 96 if ((ticket - 1) // 12) % 2 == 0 else -96


def assess(rows, gains, biases, adaptive, *, local_recovery=False):
    """Recompute each tick from the two untrusted reply words and the plant inputs."""
    state = baseline = streak = version = tracking = baseline_tracking = 0
    last_action = last_movement = 0
    errors = []
    revisions = set()
    for i, row in enumerate(rows, start=1):
        due, arrival, done = (row[k] for k in ("due", "arrival", "completion"))
        fixed, candidate = row["fixed"], row["learned"]
        err = reference(i) - state
        gain = signed_byte(candidate, 40)
        bias = signed_byte(candidate, 48)
        command = signed_byte(candidate, 32)
        backup = signed_byte(fixed, 32)
        fresh = (candidate & 0xffffffff) == i
        credible = abs(max(-1024, min(1024, state - last_movement + gain * last_action // 4 + bias)) - state) <= 2
        useful = abs(err - (gain * command // 4 + bias)) <= abs(err) + 7
        qualified = (fresh and abs(command) <= 24 and 4 <= abs(gain) <= 28
                     and abs(bias) <= 8 and credible and useful)
        new_version = candidate >> 40
        streak = (streak if new_version == version else 0) + 1 if qualified else 0
        version = new_version
        owner = 2 if streak >= 4 else int((fixed & 0xffffffff) == i and abs(backup) <= 24)
        applied = command if owner == 2 else backup if owner else 0
        phase = int(i > COUNT // 3)
        actual_gain, actual_bias = gains[phase], biases[phase]
        impulse = 7 if i % 47 == 0 else 0
        def advance(position, action):
            return max(-1024, min(1024, position + actual_gain * action // 4 + actual_bias + impulse))
        after = advance(state, applied)
        actual = tuple(row[k] for k in ("ticket", "before", "gain4", "bias", "target", "after",
                                         "owner", "action", "permitted"))
        if actual != (i, state, actual_gain, actual_bias, reference(i), after, owner, applied, 1):
            errors.append(i)
        if owner == 2:
            revisions.add((candidate >> 56, gain, bias))
        if due != rows[0]["due"] + (i - 1) * PERIOD_NS or not due <= arrival <= done:
            errors.append(i)
        tracking += abs(reference(i) - after)
        baseline = advance(baseline, max(-24, min(24, (reference(i) - baseline) >> 3)))
        baseline_tracking += abs(reference(i) - baseline)
        last_action, last_movement = applied, after - state
        state = after

    misses = [r["ticket"] for r in rows if r["completion"] >= r["due"] + PERIOD_NS]
    checks = {
        "every journal entry matches independent replay": len(rows) == COUNT and not errors,
        "every output decision met the absolute deadline": not misses,
    }
    if adaptive:
        checks.update({
            "both plant gains learned and admitted": set(zip(gains, biases)) <= {(g,b) for _,g,b in revisions},
            "tracking beats ideal always-available fixed controller": tracking < baseline_tracking,
            "stale and out-of-range proposals refused": (
                rows[36]["learned"] & 0xffffffff == 36 and signed_byte(rows[88]["learned"], 32) == 100
                and rows[36]["owner"] == rows[88]["owner"] == 1),
            "failed active controller loses authority on first affected sample": (
                rows[FAULT-2]["owner"] == 2 and rows[FAULT-1]["owner"] == 1),
            "repaired controller earned a new lease": any(rev >> 6 == 2 for rev, _, _ in revisions),
        })
        if not local_recovery:
            checks["no fresh controller yields zero output"] = all(
                rows[t-1]["owner"] == rows[t-1]["action"] == 0 for t in (FAULT+2, FAULT+3))
    return {
        "checks": checks, "tracking_error_sum": tracking, "fixed_counterfactual_error_sum": baseline_tracking,
        "admitted_revisions_and_gains": sorted(revisions), "mismatching_samples": errors,
        "deadline_misses": misses, "max_completion_lateness_us": max(
            r["completion"] - r["due"] for r in rows) / 1000,
    }


def native_code(gain4, bias):
    reciprocal = (1024 + abs(gain4)//2) // abs(gain4)
    if gain4 < 0:
        reciprocal = -reciprocal
    return struct.pack("<5I", ((-bias & 4095) << 20) | 0x50513,
                       ((reciprocal & 4095) << 20) | 0x293,
                       0x02550533, 0x40855513, 0x8067).hex()


def trial(directory, gains, biases, *, adaptive=True, local_recovery=False):
    directory.mkdir()
    recovery = {}
    with machine(directory / "machine") as (rig, transcript):
        system = Servo(rig)
        system.start(live=False, count=COUNT, gains=gains, biases=biases,
                     fault=FAULT if adaptive else 0, adaptive=adaptive, local_recovery=local_recovery)
        quiet_begin = transcript.seq
        if adaptive and not local_recovery:
            expected_pc = WORKERS[1] + system.image.symbols["_fault"] - CLOCK
            end = time.monotonic() + 4
            trapped = False
            while time.monotonic() < end and not trapped:
                for event in rig.poll_events(0.05):
                    if event.name != "trap":
                        continue
                    fields = event.fields
                    if (fields["hart"], fields["cause"], fields["epc"]) != (3, 3, expected_pc):
                        raise RuntimeError(f"unexpected guest trap: {fields}")
                    trapped = True
            if not trapped:
                raise RuntimeError("expected learner breakpoint was not reported")
            # Exercise operation in the absence of a repairer for six releases.
            time.sleep(6 * PERIOD_NS / 1e9)
            recovery["fault_pc"] = expected_pc
            recovery["frozen_native_code"] = rig.peek(WORKERS[1] + CODE_OFFSET, 20).hex()
            recovery["checkpoint"] = struct.unpack("<Q", rig.peek(servo.CONFIG + 24 * 8, 8))[0]
            recovery["before_restart"] = system.ticket()
            rig.park(3)
            system.install(1)
            recovery["after_restart"] = system.ticket()
        time.sleep((COUNT - recovery.get("after_restart", 0) + 8) * PERIOD_NS / 1e9)
        quiet_end = transcript.seq
        rig.park(1)
        if local_recovery:
            record = struct.unpack("<14Q", rig.peek(WORKERS[1] + 0x9000, 112))
            recovery.update({
                "quiet_window_seq": [quiet_begin, quiet_end],
                "count": record[6], "cause": record[7], "fault_pc": record[8],
                "expected_pc": WORKERS[1] + system.image.symbols["_fault"] - CLOCK,
                "consumed": record[9], "satp": record[10],
                "frozen_native_code": struct.pack("<QQI", *record[11:14]).hex(),
            })
        body = rig.peek_chunked(TRACE, COUNT * ROW.size)
        rows = [dict(zip(FIELDS, record)) for record in ROW.iter_unpack(body)]
        if adaptive:
            recovery["final_native_code"] = rig.peek(WORKERS[1] + CODE_OFFSET, 20).hex()
        transcript.note("servo trace collected", samples=COUNT)
    summary = assess(rows, gains, biases, adaptive, local_recovery=local_recovery)
    if adaptive:
        expected_code = native_code(gains[1], biases[1])
        summary["checks"]["generated instructions match fitted law before and after repair"] = (
            expected_code == recovery["final_native_code"] == recovery["frozen_native_code"])
    if local_recovery:
        renewed = next((r["ticket"] for r in rows[FAULT:] if r["owner"] == 2 and r["learned"] >> 62 == 2), None)
        recovery["renewed_ticket"] = renewed
        summary["checks"].update({
            "no operator intervention during entire local fault and repair": quiet_begin == quiet_end,
            "one local breakpoint consumed at the expected PC": (
                recovery["count"] == 1 and recovery["cause"] == 3 and recovery["consumed"] == FAULT
                and recovery["expected_pc"] == recovery["fault_pc"] and recovery["satp"] >> 60 == 8),
            "four new shadow replies restored authority": renewed == FAULT + 4,
        })
    (directory / "samples.json").write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    return {"gains_in_quarters": gains, "biases": biases, "recovery": recovery, **summary}


def live_upgrade(directory):
    """Install a separate ELF while the same clock is running; check the lease boundary."""
    directory.mkdir()
    plugin = ROOT / "build/workloads/calibrated-servo.elf"
    with machine(directory / "machine") as (rig, _):
        system = Servo(rig)
        system.start(live=True, count=servo.MAX_TICKET, gains=(0, 0), biases=(0, 0), delay_at=24)
        expiry = system.arm(36)
        servo.dispatch(system, "wait 45")
        expired = system.latest()
        system.arm(1400)
        start_install = system.ticket()
        digest = system.install_external(plugin)
        end_install = system.ticket()
        system.set_plant(-96, 8, 0)
        servo.dispatch(system, "wait 20")
        plugin_row = system.latest()
        rig.park(3)
        system.install(1)
        system.set_plant(96, -10, 2)
        servo.dispatch(system, "wait 48")
        restored = system.latest()
        rig.park(1)
        end = system.ticket() - 1
        if end >= servo.RING:
            raise RuntimeError("acceptance ran past the retained journal")
        data = rig.peek_chunked(TRACE, end * ROW.size)
        rows = [dict(zip(FIELDS, row)) for row in ROW.iter_unpack(data)]
    misses = [r["ticket"] for r in rows if r["completion"] >= r["due"] + PERIOD_NS]
    checks = {
        "only the injected delay missed its deadline": misses == [24],
        "expired permit removed output despite fresh proposals": (
            expired["ticket"] > expiry and expired["permitted"] == expired["action"] == 0
            and (expired["fixed"] & 0xffffffff) == expired["ticket"]),
        "deliberately late tick failed closed": (
            rows[23]["completion"] >= rows[23]["due"] + PERIOD_NS
            and rows[23]["owner"] == rows[23]["action"] == rows[23]["permitted"] == 0),
        "contiguous absolute releases during external installation": (
            end_install > start_install and all(
                r["ticket"] == i and r["due"] == rows[0]["due"] + (i-1)*PERIOD_NS
                for i,r in enumerate(rows, start=1))),
        "fixed worker served during installation": any(
            r["owner"] == 1 and start_install < r["ticket"] < end_install for r in rows),
        "independent ELF earned authority and reached target": (
            plugin_row["owner"] == 2 and plugin_row["learned"] >> 56 == 1
            and abs(plugin_row["after"] - plugin_row["target"]) <= 2),
        "restored learner acquired reversed plant": (
            restored["owner"] == 2 and signed_byte(restored["learned"], 40) == -10
            and abs(restored["after"] - restored["target"]) <= 4),
    }
    (directory / "samples.json").write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    return {"checks": checks, "permit_expiry": expiry, "retained_samples": end,
            "install_window": [start_install,end_install], "external_elf_sha256": digest,
            "missed_ticks": misses}


def run(directory):
    directory.mkdir(parents=True, exist_ok=False)
    runs = {}
    for label, gains, biases in (("rising", (8, 13), (1, -2)), ("reversing", (14, -10), (-1, 2)),
                                ("negative-start", (-17, 11), (3, -4))):
        runs[label] = trial(directory / label, gains, biases)
        control = trial(directory / (label + "-fixed"), gains, biases, adaptive=False)
        runs[label + "-fixed"] = control
        runs[label]["checks"]["counterfactual reproduced by live fixed-only machine"] = (
            runs[label]["fixed_counterfactual_error_sum"] == control["tracking_error_sum"])
    runs["guest-repair"] = trial(directory / "guest-repair", (14, -10), (-1, 2), local_recovery=True)
    upgrade = live_upgrade(directory / "live-upgrade")
    result = {
        "live_upgrade": upgrade, "period_ns": PERIOD_NS, "samples_per_trial": COUNT, "trials": runs,
        "qemu": subprocess.check_output(["qemu-system-riscv64", "--version"], text=True).splitlines()[0],
        "sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in (GATE, IMAGE, Path(__file__).resolve(), Path(servo.__file__).resolve(),
                             ROOT / "workloads/adaptive-servo/src/main.rs")},
        "ok": all(upgrade["checks"].values()) and all(all(r["checks"].values()) for r in runs.values()),
    }
    (directory / "verdict.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", required=True, type=Path)
    result = run(parser.parse_args().workdir)
    for label, r in result["trials"].items():
        print(label, "error", r["tracking_error_sum"], "missed", r["deadline_misses"],
              "failed checks", [k for k, ok in r["checks"].items() if not ok])
    print("live upgrade", result["live_upgrade"]["checks"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
