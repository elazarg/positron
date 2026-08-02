"""M0 exit demonstration — Puppet.

PLAN.md §2 M0 exit criterion:

> agent pokes+runs `hello` purely through verbs; transcript replays to identical
> UART output; benchmark report committed to `bench/results/`.

This script is the first two clauses, executed and checked. It is written as the
operator's own session, in the order a mind actually works:

1. Power on. The machine knows nothing; `hello` says how much nothing.
2. Peek the device tree out of the machine's own memory and parse it — in the
   mind's head, because nothing on the machine knows what a device tree is.
3. Write down what was found, in the operator's ledger: which harts exist, where
   the RAM is, which channel is which class of irreversible.
4. Parse `hello.elf` in the mind's head and poke its segments. There is no loader.
5. Run a hart at the entry point. Watch the console.
6. Ask for `route` and `tick`, which this backend cannot do, and record the
   refusals rather than hiding them.
7. Break something on purpose: load `crash`, let it fault, and hold the
   conversation DESIGN.md §7 promises — read the frozen registers, work out the
   bug, repair it, resume, and see the machine produce the answer it could not
   have computed otherwise.
8. Close the transcript and **replay it against a fresh machine**, comparing
   every result digest and the console output byte for byte.

Step 8 is the one that matters. Everything before it is a demo; step 8 is the
claim in DESIGN.md §2 — "every mutation the machine ever underwent is a frame in
the port transcript — replayable" — put to the test.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from harness.cli import Session, fmt_snapshot  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.notes import Assurance, Irreversibility, Ledger  # noqa: E402
from harness.protocol.schema import Priv, vec_plic  # noqa: E402
from harness.transcript.record import read_jsonl  # noqa: E402
from harness.transcript.replay import replay  # noqa: E402
from harness.verbs.api import RouteTarget, VerbUnsupported  # noqa: E402

HELLO_LINE = "hello from positron workload"
CRASH_SUM = "aaaaaaaaaaaaaaaa"


def say(step: str, text: str = "") -> None:
    print(f"\n\033[1m{step}\033[0m {text}" if sys.stdout.isatty() else f"\n{step} {text}")


def demo(workdir: str, keep: bool = False) -> dict:
    os.makedirs(workdir, exist_ok=True)
    session = Session("puppet", workdir=workdir)
    rig = session.rig
    out: dict = {"workdir": workdir, "transcript": session.path}

    try:
        # -- 1. power on ---------------------------------------------------
        say("1. power on.", "The gate does not exist yet; QEMU's gdbstub stands in for it.")
        h = rig.hello()
        print(f"   {h.nharts} harts, boot hart {h.boot_hart}")
        print(f"   device tree at 0x{h.dtb_addr:x} ({h.dtb_len} bytes)")
        print(f"   backend {h.backend}: {', '.join(sorted(session.raw.capabilities))}")
        out["hello"] = h.to_json()

        # -- 2. read the machine ------------------------------------------
        say("2. peek the device tree and parse it in the mind's own head.")
        blob = rig.peek_chunked(h.dtb_addr, h.dtb_len)
        dtb = Dtb.parse(blob)
        summary = dtb.summary()
        # The one part of this blob a second boot may legitimately differ in.
        out["volatile"] = [
            {"lo": lo, "hi": hi, "why": why}
            for lo, hi, why in dtb.volatile_ranges(h.dtb_addr)
        ]
        ram = summary["memory"][0]
        console = next(d for d in summary["devices"]
                       if "ns16550a" in (d.get("compatible") or []))
        print(f"   RAM   0x{ram['base']:x} + 0x{ram['size']:x}")
        print(f"   console {console['path']} at 0x{console['reg'][0][0]:x}, irq {console['interrupts'][0]}")
        print(f"   harts {[c['id'] for c in summary['harts']]}, timebase {summary['timebase_hz']} Hz")
        session.transcript.note("parsed the device tree", devices=len(summary["devices"]))

        # -- 3. write it down ---------------------------------------------
        say("3. write the world down. The machine will not remember; the notes will.")
        led = Ledger(machine="m0-puppet", backend=h.backend, hello=h.to_json())
        led.memory = summary["memory"]
        for cpu in summary["harts"]:
            led.declare("hart", f"hart{cpu['id']}", isa=cpu.get("isa", ""))
        led.declare("ram", f"ram:0x{ram['base']:x}", base=ram["base"], size=ram["size"])
        led.declare("device", console["path"], reg=console["reg"])
        led.declare("vector", f"vector:{vec_plic(console['interrupts'][0])}")
        led.declare_channel(
            "console", Irreversibility.COMPENSABLE, commit_path="mind",
            note="characters shown to a human cannot be unprinted, but can be corrected",
        )
        led.undertake(
            "console-output", "everything this machine prints was intended by the operator",
            Assurance.JUDGMENT,
            assumptions=["only operator-poked code runs on this machine"],
            residual_risk="a mistaken poke prints nonsense; nothing outside the machine acts on it",
        )
        print(f"   {len(led.resources)} resources declared, "
              f"{len(led.channels)} channel, {len(led.obligations)} obligation")

        # -- 4/5. load and run --------------------------------------------
        say("4. parse hello.elf in the mind's head and poke it. There is no loader.")
        elf_path = os.path.join(REPO, "build", "workloads", "hello.elf")
        img = ElfImage.parse(open(elf_path, "rb").read())
        for paddr, data in img.load_plan():
            rig.poke_chunked(paddr, data)
            print(f"   poke 0x{paddr:x} + {len(data)}")

        say("5. run hart 0 at the entry point and watch the console.")
        led.claim("hart0", "hello", seq=session.transcript.seq)
        rig.run(0, img.entry, {}, Priv.M)
        printed = collect(rig, HELLO_LINE, 6.0)
        print(f"   console: {printed.strip()!r}")
        out["hello_printed"] = HELLO_LINE in printed
        led.jobs["hello"] = _job("hello", [0], img.entry, ["console"], ["console-output"])
        led.commit("console", what="the hello line")

        # -- 6. the refusals ----------------------------------------------
        say("6. ask for what this backend cannot do. A refusal is history, not an error.")
        for label, call in (
            ("route", lambda: rig.route(vec_plic(10), RouteTarget.direct(0x8010_0000))),
            ("tick", lambda: rig.tick(100_000)),
        ):
            try:
                call()
                print(f"   {label}: unexpectedly succeeded")
            except VerbUnsupported as exc:
                print(f"   {label}: REFUSED — {str(exc).split(':', 1)[-1].strip()[:96]}")
        out["refusals_recorded"] = True

        # -- 7. the conversation ------------------------------------------
        say("7. break it on purpose. A fault is a conversation (DESIGN.md §7).")
        rig.park(0)
        crash_path = os.path.join(REPO, "build", "workloads", "crash.elf")
        crash = ElfImage.parse(open(crash_path, "rb").read())
        for paddr, data in crash.load_plan():
            rig.poke_chunked(paddr, data)
        rig.run(0, crash.entry, {}, Priv.M)

        trap = None
        deadline = time.monotonic() + 8.0
        while trap is None and time.monotonic() < deadline:
            for ev in rig.poll_events(0.25):
                if ev.name == "trap":
                    trap = ev
        if trap is None:
            out["healed"] = False
            print("   the workload never faulted — the demonstration could not be posed")
        else:
            f = trap.fields
            snap = f["snapshot"]
            print(f"   TRAP hart {f['hart']}: {f['cause_name']} "
                  f"tval=0x{f['tval']:x} epc=0x{f['epc']:x}")
            print(f"   the context is frozen, not dead. Its registers:")
            for line in fmt_snapshot(snap).splitlines()[:4]:
                print(f"     {line}")
            insn = rig.peek(f["epc"], 4)
            print(f"   instruction at mepc: {insn.hex()}  (a load through a base register)")
            base = (int.from_bytes(insn, 'little') >> 15) & 0x1F
            print(f"   its base is x{base}, which holds 0x{snap.x[base]:x} — the fault address.")
            live = snap.x[base + 1]
            print(f"   x{base + 1} holds 0x{live:x}: inside the image, aligned. That is the pointer.")
            session.transcript.note(
                "diagnosis: base register clobbered to zero; the live pointer is one register up",
                epc=f["epc"], base_reg=base, live=live,
            )
            rig.run(f["hart"], f["epc"], {f"t{base - 5}": live}, Priv.M)
            healed = collect(rig, CRASH_SUM, 6.0)
            ok = CRASH_SUM in healed
            print(f"   resumed. console: {healed.strip()!r}")
            print(f"   {'the machine computed the sum it could not have faked.' if ok else 'not repaired.'}")
            out["healed"] = ok
            led.undertake(
                "crash-repaired", "the repaired workload computes the sum it was written to compute",
                Assurance.TESTED, evidence=f"console output {CRASH_SUM}",
                assumptions=["the sum is not producible by a partial or misaligned walk"],
                residual_risk="the underlying bug in the image is unfixed; only this run was repaired",
                subject="crash",
            )

        # -- notes ---------------------------------------------------------
        notes_dir = os.path.join(REPO, "notes", "m0-puppet")
        led.note("M0 demonstration", transcript=os.path.relpath(session.path, REPO))
        led.save(os.path.join(notes_dir, "ledger.json"))
        problems = led.audit()
        print(f"\n   ledger written to notes/m0-puppet/ledger.json — "
              f"audit: {'clean' if not problems else problems}")
        out["ledger_clean"] = not problems
        out["inventory"] = led.inventory()
        # The machine's own log, captured before the session closes.
        #
        # Not the transcript's `uart` events: those are what the harness *happened
        # to be looking when* it polled, and `collect()` stops as soon as it sees
        # what it was waiting for, so trailing bytes can be missing from them. The
        # serial log is what the machine actually printed. Comparing logs to logs
        # is the honest reading of "replays to identical UART output", and it also
        # removes a flake that made this check fail about one run in four.
        out["first_console"] = session.raw.machine.serial_text()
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

    # -- 8. replay ---------------------------------------------------------
    say("8. replay the transcript against a fresh machine.",
        "This is the auditability claim, tested.")
    first_uart = out.get("first_console", "") or uart_of(session.path)
    # The transcript should also have caught it, and that is worth checking rather
    # than assuming: a transcript that missed console output is a weaker record
    # than it claims to be. It may hold *less* than the log (polling is sampled),
    # never more or different.
    recorded = uart_of(session.path)
    out["transcript_console_is_consistent"] = _console_subset(recorded, first_uart)
    replay_dir = os.path.join(workdir, "replay")
    from harness.rig.factory import open_rig

    rig2 = open_rig("puppet", workdir=replay_dir)
    try:
        volatile = [(v["lo"], v["hi"], v["why"]) for v in out.get("volatile", [])]
        # `strict=False`, for the same reason M1 does it, and it took a flaky run to
        # admit: this demo parks hart 0 while it is *running* — in `hello`'s `wfi`
        # loop, and again after the repair — and a `park` snapshot is wherever that
        # hart happened to be when the interrupt landed. Under `strict=True` it
        # passes about half the time, which is worse than not claiming it.
        #
        # Everything that *is* a byte range is named (see `volatile` above), so the
        # tolerated set is the park snapshots and nothing else. DESIGN.md §16:
        # "the transcript replays *operations* exactly; *decisions* may not replay."
        result = replay(session.path, rig2, strict=False, volatile=volatile)
        print(f"   {result.compared} operations re-executed")
        print(f"   {result.detail.strip().splitlines()[-1] if result.detail.strip() else ''}")
        # Wait for the machine to finish saying it.
        #
        # `replay` returns when the last *verb* has been issued, not when the hart
        # it resumed has finished printing: the final `run` is what produces the
        # repaired workload's sum, and reading the serial log the instant replay
        # returns is simply reading too early. Comparing at that moment made this
        # check fail about half the time — a race in the measurement, not in the
        # replay, which is exactly the kind of flake that teaches people to ignore
        # a red result.
        second_uart = ""
        if hasattr(rig2, "machine"):
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                second_uart = rig2.machine.serial_text()
                if _console_matches(first_uart, second_uart):
                    break
                rig2.poll_events(0.2)
    finally:
        rig2.close()

    same = _console_matches(first_uart, second_uart)
    print(f"   console first run : {first_uart.strip()!r}")
    print(f"   console replay    : {second_uart.strip()!r}")
    print(f"   identical console output: {'yes' if same else 'NO'}")
    out["replay_ok"] = result.ok
    out["replay_volatile"] = result.volatile
    out["replay_volatile_why"] = result.volatile_why
    # Recorded, because "green" and "green with eight tolerated mismatches" are
    # different claims and only one of them was being written down.
    out["replay_tolerated"] = result.tolerated
    out["replay_detail"] = result.detail.strip()
    out["replay_console_identical"] = same
    out["replay_compared"] = result.compared

    say("M0 exit criterion",
        "poked and ran hello purely through verbs; transcript replays to identical console output")
    verdict = {
        "hello printed through verbs alone": out.get("hello_printed"),
        "refusals recorded rather than hidden": out.get("refusals_recorded"),
        "fault became a conversation and the machine healed": out.get("healed"),
        "operator ledger audits clean": out.get("ledger_clean"),
        "declared intent matches the transcript": not out.get("inventory_gaps"),
        "transcript replayed without divergence": out.get("replay_ok"),
        "replay produced identical console output": out.get("replay_console_identical"),
        "the transcript's console record is consistent with the machine's":
            out.get("transcript_console_is_consistent"),
    }
    for k, v in verdict.items():
        print(f"   [{'x' if v else ' '}] {k}")
    out["verdict"] = verdict
    out["ok"] = all(verdict.values())
    return out


def _job(name, harts, entry, channels, obligations):
    from harness.notes import Job

    return Job(name=name, harts=harts, entry=entry, priv="M",
               channels=channels, obligations=obligations,
               note="space-shared: it has a hart to itself, so nothing multiplexes")


def collect(rig, needle: str, timeout: float) -> str:
    seen: list[str] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for ev in rig.poll_events(0.2):
            if ev.name == "uart":
                seen.append(ev.fields.get("text", ""))
        if needle in "".join(seen):
            break
    return "".join(seen)


def uart_of(path: str) -> str:
    """Everything the console said, as the transcript recorded it."""
    out = []
    for rec in read_jsonl(path):
        if rec.dir == "evt" and rec.name == "uart":
            out.append(rec.args.get("text", ""))
    return "".join(out)


def _console_subset(part: str, whole: str) -> bool:
    """Every line the transcript recorded really was printed by the machine."""
    a = [ln for ln in part.replace("\r", "").split("\n") if ln.strip()]
    b = [ln for ln in whole.replace("\r", "").split("\n") if ln.strip()]
    return all(line in b for line in a)


def _console_matches(first: str, second: str) -> bool:
    """Replay must reproduce the machine's output, not the harness's timing.

    Both runs are compared as the *set of lines produced*, in order, ignoring how
    the bytes happened to be chunked across polls — chunking is a property of when
    the harness looked, not of what the machine did.
    """
    a = [ln for ln in first.replace("\r", "").split("\n") if ln.strip()]
    b = [ln for ln in second.replace("\r", "").split("\n") if ln.strip()]
    return a == b


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--json", default=None, help="also write the verdict here")
    args = ap.parse_args(argv)
    workdir = args.workdir or os.path.join(REPO, "run", "demo-m0-" + time.strftime("%Y%m%d-%H%M%S"))
    out = demo(workdir)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, sort_keys=True)
            f.write("\n")
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
