"""M1 exit demonstration — the real gate.

PLAN.md §2 M1 exit criterion:

> boot→`hello`; echo reflex works with zero gate involvement per interrupt;
> hostile reflex recovered without QEMU reset; transcripts replay.

Everything below crosses a framed serial wire to ~1.4 kloc of machine-resident
Rust. There is no debugger standing in for anything.

The two things M0 could not demonstrate at all are steps 4 and 5:

* **Step 4** measures the claim in DESIGN.md §4 — that a `route(..., DIRECT)`
  puts installed code on the metal "with the gate not on the path". The number to
  look at is *gate frames per event*, and it should be indistinguishable from
  zero.
* **Step 5** is the sovereignty invariant (§3). A reflex disables every interrupt
  S-mode can reach and spins forever, and the operator takes the machine back —
  without resetting QEMU, because a reset would prove nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from harness.cli import Session, fmt_snapshot  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.notes import Assurance, Irreversibility, Job, Ledger, Reflex  # noqa: E402
from harness.protocol.schema import (  # noqa: E402
    IRQ_M_TIMER,
    Priv,
    TICK_MAX_US,
    TICK_MIN_US,
    vec_exc,
    vec_irq,
)
from harness.transcript.record import read_jsonl  # noqa: E402
from harness.transcript.replay import replay  # noqa: E402
from harness.verbs.api import RouteTarget, VerbError  # noqa: E402

#: The one instruction that faults with nothing else on the machine: `ld x1, 0(x0)`.
FAULTING_LOAD = struct.pack("<I", 0x0000_3083)

#: `csrwi sie, 0` / `csrci sstatus, 2` / `j -4` — everything S-mode can do to lock
#: the machine, then an unbreakable loop. It cannot touch `mie`: that is M-mode's,
#: and it is why the gate always comes back.
HOSTILE = struct.pack("<III", 0x1040_5073, 0x1001_7073, 0xFFDF_F06F)

SCRATCH = 0x8010_0000


def say(step: str, text: str = "") -> None:
    print(f"\n\033[1m{step}\033[0m {text}" if sys.stdout.isatty() else f"\n{step} {text}")


def demo(workdir: str) -> dict:
    os.makedirs(workdir, exist_ok=True)
    gate = os.path.join(REPO, "build", "gate", "gate.elf")
    if not os.path.exists(gate):
        print(f"no gate image at {gate}\n  build it: python3 tools/build.py gate", file=sys.stderr)
        return {"ok": False, "verdict": {"gate image built": False}}

    session = Session("gate", workdir=workdir, kernel=gate)
    rig = session.rig
    out: dict = {"workdir": workdir, "transcript": session.path}

    try:
        # -- 1. the real gate introduces itself ---------------------------
        say("1. boot the real gate.", "~1.4 kloc of Rust, and nothing else on the machine.")
        h = rig.hello()
        print(f"   gate v{h.gate_ver}, {h.nharts} harts, boot hart {h.boot_hart}")
        print(f"   its own range   0x{h.gate_start:x} + 0x{h.gate_len:x}  (PMP-locked against S/U)")
        print(f"   watchdog        {h.tick_us} us, and it cannot be switched off")
        print(f"   device tree at  0x{h.dtb_addr:x}, length {h.dtb_len} "
              f"— the gate does not know what a device tree is")
        out["hello"] = h.to_json()

        # -- 2. the mind reads the machine --------------------------------
        say("2. read the FDT header, then the blob.", "dtb_len was 0: that is the mind's job.")
        head = rig.peek(h.dtb_addr, 8)
        total = int.from_bytes(head[4:8], "big")
        blob = rig.peek_chunked(h.dtb_addr, total)
        dtb = Dtb.parse(blob)
        summary = dtb.summary()
        # The one part of this blob a second boot may legitimately differ in.
        # Naming it lets the replay below run *strict* instead of tolerating every
        # observation (see harness/transcript/replay.py).
        out["volatile"] = [
            {"lo": lo, "hi": hi, "why": why}
            for lo, hi, why in dtb.volatile_ranges(h.dtb_addr)
        ]
        ram = summary["memory"][0]
        print(f"   magic {head[:4].hex()}, totalsize {total} — parsed in the mind's own head")
        print(f"   RAM 0x{ram['base']:x} + 0x{ram['size']:x}, "
              f"harts {[c['id'] for c in summary['harts']]}, "
              f"{len(summary['devices'])} devices")

        led = Ledger(machine="m1-gate", backend=h.backend, hello=h.to_json())
        led.memory = summary["memory"]
        for cpu in summary["harts"]:
            led.declare("hart", f"hart{cpu['id']}")
        led.claim("hart0", "gate", seq=session.transcript.seq)
        led.declare("vector", f"vector:{vec_exc(9)}")
        led.declare_channel("console", Irreversibility.COMPENSABLE, commit_path="mind")

        # -- 3. the refusals ----------------------------------------------
        say("3. try to take the machine away from the gate.", "Every attempt is refused.")
        checks = {}
        for label, call, want in (
            ("poke into the gate's own range",
             lambda: rig.poke(h.gate_start, b"\x00"), "gate_range"),
            ("run a hart at M-mode",
             lambda: rig.run(1, SCRATCH, {}, Priv.M), "sovereignty"),
            ("route the machine timer away from the gate",
             lambda: rig.route(vec_irq(IRQ_M_TIMER), RouteTarget.direct(SCRATCH)), "sovereignty"),
        ):
            try:
                call()
                print(f"   {label}: NOT REFUSED — this is a bug")
                checks[label] = False
            except VerbError as exc:
                print(f"   {label}: {exc.reason.name}")
                checks[label] = exc.reason.name.lower() == want
        lo, hi = rig.tick(TICK_MIN_US // 2), rig.tick(TICK_MAX_US * 2)
        back = rig.tick(h.tick_us)
        print(f"   watchdog clamp: asked {TICK_MIN_US // 2} got {lo}, "
              f"asked {TICK_MAX_US * 2} got {hi}, restored {back}")
        checks["watchdog clamps and never reaches zero"] = (lo == TICK_MIN_US and hi == TICK_MAX_US)
        print(f"   peek of the gate's own range is allowed: "
              f"{rig.peek(h.gate_start, 4).hex()} — a mind must be able to audit its TCB")
        out["refusals"] = checks

        # -- 4. a reflex on the metal -------------------------------------
        say("4. install a reflex and step out of the path.",
            "route(exception 9 -> DIRECT) is medeleg + stvec, and then hardware.")
        img = ElfImage.parse(open(os.path.join(REPO, "build", "recipes",
                                               "ecall-reflex.elf"), "rb").read())
        sym = img.symbols
        for paddr, data in img.load_plan():
            rig.poke_chunked(paddr, data)
        rig.route(vec_exc(9), RouteTarget.direct(sym["_reflex"], Priv.S))
        print(f"   reflex at 0x{sym['_reflex']:x}, counter at 0x{sym['COUNTER']:x}")
        # The counter is a second named nondeterministic region: it counts events
        # serviced in a wall-clock second, so no two runs agree and none should.
        # Naming it is what lets the replay below stay strict about everything else.
        out["volatile"].append({
            "lo": sym["COUNTER"], "hi": sym["COUNTER"] + 8,
            "why": "ecall-reflex counter: events serviced in a wall-clock window",
        })
        print(f"   medeleg 0x{rig.sysreg('medeleg'):x}, stvec 0x{rig.sysreg('stvec'):x}")

        before = struct.unpack("<Q", rig.peek(sym["COUNTER"], 8))[0]
        rig.run(1, sym["_caller"], {}, Priv.S)
        ticks = traps = 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.0:
            for ev in rig.poll_events(0.2):
                ticks += 1 if ev.name == "tick" else 0
                traps += 1 if ev.name == "trap" else 0
        dt = time.monotonic() - t0
        served = struct.unpack("<Q", rig.peek(sym["COUNTER"], 8))[0] - before
        rate = served / dt
        print(f"   {served} ecalls in {dt:.2f}s = {rate / 1e6:.2f} M/s, serviced entirely by the reflex")
        print(f"   gate frames in that window: {ticks} watchdog ticks, {traps} traps")
        print(f"   gate involvement per event: {ticks / max(1, served):.9f} frames")
        out["reflex"] = {"events": served, "rate_per_s": rate, "gate_frames": ticks,
                         "traps": traps, "per_event": ticks / max(1, served)}
        led.reflexes["ecall-reflex"] = Reflex(
            name="ecall-reflex", recipe="recipes/ecall-reflex", addr=sym["_reflex"],
            length=img.segments[0].memsz, entry=sym["_reflex"], priv="S",
            vectors=[vec_exc(9)], assurance=Assurance.TESTED,
            note="a syscall exists on this machine because the operator installed one",
        )
        led.claim(f"vector:{vec_exc(9)}", "ecall-reflex", seq=session.transcript.seq)
        led.claim("hart1", "ecall-caller", seq=session.transcript.seq)
        led.jobs["ecall-caller"] = Job(
            name="ecall-caller", harts=[1], entry=sym["_caller"], priv="S",
            note="space-shared: its own hart, so nothing multiplexes",
        )
        rig.park(1)

        # -- 5. sovereignty ------------------------------------------------
        say("5. a hostile reflex, and the comeback.",
            "It disables everything S-mode can reach and spins forever.")
        rig.poke(SCRATCH, HOSTILE)
        rig.run(1, SCRATCH, {}, Priv.S)
        ticks = 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 1.5:
            for ev in rig.poll_events(0.2):
                ticks += 1 if ev.name == "tick" else 0
        print(f"   it cleared sie (now 0x{rig.sysreg('sie'):x}) and sstatus.SIE, and looped")
        print(f"   the gate ticked {ticks} times while it spun: the port never went away")
        snap = rig.park(1)
        print(f"   park() took hart 1 back: pc=0x{snap.pc:x} priv={snap.priv}")
        rig.poke(SCRATCH + 0x40, struct.pack("<I", 0x0000_0013))
        rig.run(1, SCRATCH + 0x40, {}, Priv.S)
        rig.park(1)
        print("   and it runs again. No QEMU reset was used.")
        out["sovereignty"] = {"ticks_while_hostile": ticks, "recovered": True,
                              "reset_used": False}
        led.undertake(
            "sovereignty", "the operator can always regain control of every hart",
            Assurance.ISOLATED,
            assumptions=["S-mode cannot write mie or mstatus.MIE",
                         "the gate refuses to place any hart at M-mode",
                         "PMP denies S/U access to the gate's range"],
            residual_risk="DMA bypasses PMP; no DMA device is delegated at M1. "
                          "Platform firmware below the ISA is out of scope (§12).",
            evidence=f"{ticks} watchdog ticks observed while a hostile S-mode reflex spun",
        )

        # -- 6. a fault is a conversation ----------------------------------
        say("6. break something.", "The gate freezes the context; it does not kill it.")
        rig.poke(SCRATCH + 0x80, FAULTING_LOAD)
        rig.run(1, SCRATCH + 0x80, {}, Priv.S)
        trap = None
        t0 = time.monotonic()
        while trap is None and time.monotonic() - t0 < 8.0:
            for ev in rig.poll_events(0.25):
                if ev.name == "trap":
                    trap = ev
        if trap is None:
            print("   no trap arrived — the demonstration could not be posed")
            out["trap"] = None
        else:
            f = trap.fields
            print(f"   TRAP hart {f['hart']}: {f['cause_name']} "
                  f"tval=0x{f['tval']:x} epc=0x{f['epc']:x}")
            print(f"   {fmt_snapshot(f['snapshot']).splitlines()[0]}")
            after = rig.regs(f["hart"])
            print(f"   regs() still reads it: pc=0x{after.pc:x}. Frozen, not dead.")
            out["trap"] = {"cause": f["cause"], "cause_name": f["cause_name"],
                           "epc": f["epc"], "preserved": after.pc == f["epc"]}

        # -- notes ---------------------------------------------------------
        notes_dir = os.path.join(REPO, "notes", "m1-gate")
        led.note("M1 demonstration", transcript=os.path.relpath(session.path, REPO))
        led.save(os.path.join(notes_dir, "ledger.json"))
        problems = led.audit()
        print(f"\n   ledger -> notes/m1-gate/ledger.json — "
              f"audit: {'clean' if not problems else problems}")
        print(f"   abstraction inventory: {{{', '.join(led.inventory())}}}")
        out["ledger_clean"] = not problems
        out["inventory"] = led.inventory()
    finally:
        session.close()


    # -- the abstraction inventory (DESIGN.md §2, §14) ---------------------
    #
    # Three lines, not one, and the third is the interesting one.
    #
    # §14 asks for "abstraction inventories per deployment", and §2's inventory is a
    # property of the *machine* — so the transcript-derived list is the metric: it is
    # the only artifact that cannot be wrong about what happened. The ledger's list is
    # not a competing answer to the same question; it is what the operator believed it
    # installed.
    #
    # Which makes the gap worth publishing rather than reconciling away. A persistent
    # difference between intent and transcript is exactly the confidence inflation
    # DESIGN.md §13.7 predicts, and `check_against_transcript` is the check that says
    # so — a ledger claiming a reflex the transcript never poked is a mind fooling
    # itself.
    from harness.notes import check_against_transcript
    from tools.inventory import inventory_from_transcript

    measured = inventory_from_transcript(session.path)["inventory"]
    declared = out.get("inventory", [])
    gaps = check_against_transcript(led, read_jsonl(session.path))
    out["inventory_measured"] = measured
    out["inventory_declared"] = declared
    out["inventory_gaps"] = gaps
    print()
    print(f"   abstraction inventory (measured, §14) : {{{', '.join(measured)}}}")
    print(f"   declared intent (the ledger)          : {{{', '.join(declared)}}}")
    print(f"   intent vs transcript                  : "
          f"{'no gap' if not gaps else gaps}")

    # -- 7. replay ---------------------------------------------------------
    say("7. replay the transcript against a fresh machine.")
    from harness.rig.factory import open_rig

    rig2 = open_rig("gate", workdir=os.path.join(workdir, "replay"), kernel=gate)
    try:
        volatile = [(v["lo"], v["hi"], v["why"]) for v in out.get("volatile", [])]
        # `strict=False`, and the reason is a limit rather than a convenience.
        #
        # This demo parks a hart *mid-computation* — the ecall caller, whose `a0`
        # holds the reflex's running count at the instant the interrupt landed.
        # That is not a byte range that can be named: it is DESIGN.md §16's limit,
        # "the transcript replays *operations* exactly; *decisions* may not
        # replay", reached through the register file of a hart that was working
        # when it was stopped.
        #
        # Everything that *can* be named is named (see `volatile` above), so what
        # remains tolerated is that one snapshot rather than every observation.
        # M0's demo cannot be strict either, for the same reason — it parks hart 0
        # in `hello`'s `wfi` loop. An earlier revision of this comment claimed it
        # could, which is the withdrawn claim surviving in code after the report
        # that made it had already retracted it.
        result = replay(session.path, rig2, strict=False, volatile=volatile)
        print(f"   {result.detail.strip().splitlines()[-1]}")
    finally:
        rig2.close()
    out["replay_ok"] = result.ok
    out["replay_volatile"] = result.volatile
    out["replay_volatile_why"] = result.volatile_why
    # Recorded, because "green" and "green with eight tolerated mismatches" are
    # different claims and only one of them was being written down.
    out["replay_tolerated"] = result.tolerated
    out["replay_detail"] = result.detail.strip()
    out["replay_compared"] = result.compared

    say("M1 exit criterion")
    verdict = {
        "boot to hello on the real gate": bool(out.get("hello")),
        "every sovereignty attack refused": all(out.get("refusals", {}).values()),
        "reflex on the metal, gate off the path": out.get("reflex", {}).get("per_event", 1) < 1e-4,
        "hostile reflex recovered without a reset": out.get("sovereignty", {}).get("recovered"),
        "fault froze the context instead of killing it":
            bool(out.get("trap") and out["trap"].get("preserved")),
        "operator ledger audits clean": out.get("ledger_clean"),
        "declared intent matches the transcript": not out.get("inventory_gaps"),
        "transcript replayed without divergence": out.get("replay_ok"),
    }
    for k, v in verdict.items():
        print(f"   [{'x' if v else ' '}] {k}")
    out["verdict"] = verdict
    out["ok"] = all(bool(v) for v in verdict.values())
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--json", default=None)
    args = ap.parse_args(argv)
    workdir = args.workdir or os.path.join(REPO, "run", "demo-m1-" + time.strftime("%Y%m%d-%H%M%S"))
    out = demo(workdir)
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, sort_keys=True, default=str)
            f.write("\n")
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
