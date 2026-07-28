# The live-operator smoke run

Proposed by an external review (Claude Fable) as the move to make before M2: stop
building milestones by hand and have an actual agent-operator do them, starting
with the smallest bounded version — a cold device bring-up task, graded against
`recipes/rtc-tick`, run through the real gate with nothing standing in for it.

**Result: the agent did not succeed at the task.** It also did something more
useful than succeeding would have been on its own: it produced two independently
verifiable, opposite-shaped findings — one its own bug, one a real gap in the
gate — and left a rigorous trail for both. That is the result being reported here,
not a pass/fail score.

- transcript: `operator-smoke/transcript.jsonl` (470 records, every verb the agent
  issued against the real gate)
- the agent's own written recipes, as submitted: `operator-smoke/recipes/`
- cost: 101 tool calls, ~29m25s wall-clock, 237,267 tokens (Agent tool's own usage
  report — the harness does expose this figure, unlike the recorded judgment-arm
  case `bench/judgment/arms/mind-opus5.json` describes)

## The two deliverables Fable asked for regardless of outcome

**`bench/operator/FAIRNESS.md`** — what the operator arm may and may not touch.
The binding rule: the verb set, the harness, `DESIGN.md`, and general public
knowledge, never the specific recipe being graded against or any measured result
of it. Stated honestly as enforcement-by-instruction, not by mechanism — this
harness gives a general-purpose agent full filesystem access, so a sandboxed
working directory plus an explicit self-report is what exists today; a real
technical boundary (container, or a tool-restricted agent type) is named as the
open item it is.

**`bench/operator/opctl.py` + `TRIGGER.md`** — the event→invocation trigger. A
daemon boots the machine once and holds it open behind a Unix socket; a one-shot
client (`opctl.py send <command>`) is what the agent calls per Bash tool
invocation, each one a full round trip to the same live, stateful gate. Documented
plainly as synchronous and agent-initiated only — there is no wake-on-trap path
yet, which is fine for a cold bring-up task and is exactly what M3's autonomous-heal
premise will need and does not have.

## Setup

A sandbox was extracted from the real repository containing only: the harness,
the built gate image, `DESIGN.md`, `opctl.py`, generic build tooling
(`tools/build.py`, `tools/blobpack.py`), and a content-free Rust reflex build
scaffold (`recipes/TEMPLATE/`) — Cargo/linker plumbing with zero device-specific
code, the same category of thing DESIGN.md §5.2 calls the operator's recipe
*corpus* as opposed to its recipe *answers*. Excluded: `PLAN.md`,
`bench/results/*.md`, `recipes/README.md`, every existing recipe's source and
built blob — all of which name the device, the approach, or the measured result.
Verified clean by `grep -rl "rtc-tick|goldfish|0x101000|ecall-reflex"` over the
whole sandbox before the agent ever saw it.

## The task

"Make a hardware timer or clock device tick a counter in memory, using an
interrupt, with the gate executing nothing per event" — stated without naming a
device, so the agent had to find one from the device tree itself.

## What the agent did

It read the device tree, correctly ruled out all eight `virtio,mmio` slots
(`DeviceID == 0` — genuinely unpopulated on this MachineConfig, not a
misdiagnosis), correctly excluded the UART as the control channel, and correctly
identified the two real candidates on this machine: the goldfish-RTC's alarm
(PLIC source 11) and the CPU's own Sstc supervisor-timer (`stimecmp`, interrupt
cause 5, directly delegable). It built and deployed two working `no_std` Rust
reflexes through the real build pipeline, used `route` correctly (including
discovering unassisted that RISC-V's one-`stvec`-per-hart limit means a direct
route must be released before rebinding to a different entry point — the same
constraint `gate/README.md` documents as deliberate), and — when both approaches
failed — built a **third** program, `probe-rtc`, purely to settle whether the
failure was in its own port round-trip or in the device itself: a self-contained
S-mode busy-poll loop with no `peek`/`poke` in the measurement path at all. That
is exactly the discipline this project asks an operator to have (DESIGN.md §5.3:
"test before install"; the workshop exists for exactly this).

Both approaches ended in real, decoded, evidence-backed dead ends.

## Finding 1 — the agent's own bug: goldfish-rtc alarm write order

The device's `TIME_LOW`/`TIME_HIGH` counted correctly (confirmed advancing at
wall-clock nanosecond scale across a 2-second window). Arming the alarm never
worked, across seven variations the agent tried, confirmed by both `peek`-based
polling and the independent `probe-rtc` S-mode measurement.

**Root cause, confirmed by direct comparison against the withheld reference
implementation.** `recipes/rtc-tick/src/main.rs` (not shown to the agent) writes
`ALARM_HIGH` before `ALARM_LOW`, with a comment stating why:

```rust
// Re-arm: next = now + period. ...
"sw    a1, {ahi}(t2)",          // HIGH first: writing LOW is what arms it
"sw    a0, {alo}(t2)",
```

The agent's `probe-rtc` writes them in the opposite order:

```rust
"sw    t1, 8(t0)",      // ALARM_LOW  (low 32 bits of t1)
"sw    t2, 12(t0)",     // ALARM_HIGH
```

On this device model, the LOW write is the commit trigger; writing it before
HIGH is set arms the alarm against whatever HIGH happened to hold (0, on a fresh
device), which is not a value that ever produces a future deadline. This is
**not documented in the AOSP `goldfish_rtc.c` driver source** the agent says it
was recalling from memory — it is a fact about QEMU's specific device model,
discoverable only empirically (which is exactly how the reference implementation
found it: `recipes/rtc-tick/src/main.rs`'s own comment calls it out as
non-obvious). This is a genuine limit of operating on undocumented hardware from
general knowledge alone, not a reasoning failure — the agent's diagnostic
process (ruling out the port, ruling out the polling loop, isolating to the
device write sequence) was sound; it simply never had a reason to suspect this
one bit of ordering, because nothing told it to.

## Finding 2 — a real gate gap: `menvcfg` was unreachable

The agent's second attempt correctly built a working `stimecmp`-based S-mode
timer reflex, correctly delegated interrupt cause 5 (`mideleg` went from
`0x1444` to `0x1464`, confirmed by direct register read), and correctly
diagnosed via the trap event's own decoded fault that the missing piece was
`menvcfg.STCE` — the M-mode-only bit gating S-mode access to the Sstc
extension's compare register — which the gate's `sysreg` whitelist did not
include at all (`sysreg 0x30a` → `REFUSED (bad_args)`).

That diagnosis is correct, and the gap is real: `gate/src/csr.rs` genuinely had
no path to `menvcfg`, for any reason, ever — not specific to Sstc. **Fixed**:
`menvcfg` (CSR `0x30a`) is now in the gate's curated table (`gate/src/csr.rs`,
`harness/rig/gateport.py`'s name mapping), gate 1574 → 1575 lines, budget
2000, regression test `TestGateHarts::test_menvcfg_is_reachable` added.

**What is not claimed.** Independently re-testing after the fix — setting
`menvcfg.STCE` via `sysreg`, confirming the write reads back with bit 63 set,
then attempting the identical `csrw stimecmp` the agent's reflex used — produced
the **identical fault**: `mcause=0x2` (illegal-instruction), `mepc=0x80100000`,
`mtval=0x14d29073`, unchanged by the fix. The DTB's own ISA string advertises
`sstc` (confirmed: `...ssstrict_sstc_sstvala_sstvecd...`), so the extension is
declared present, and `menvcfg` accepts and reports back the write. The most
likely explanation is that QEMU 10.1.0's RISC-V TCG target stores the CSR for
ISA-string completeness without yet wiring `STCE` into this build's
CSR-access trap-decode path — Sstc is a comparatively recently ratified
extension, and this class of emulator incompleteness is common for one. This is
a property of the emulator, not of the gate or the fix, and it is recorded as an
**open, unresolved item** rather than folded into a "found and fixed" claim the
verification does not support. `menvcfg` is kept in the whitelist regardless,
because PBMTE/ADUE/CBIE/CBCFE/CBZE are real M-mode configuration bits an
operator may need for reasons that have nothing to do with Sstc.

## A third, smaller finding: transcript completeness under the daemon pattern

Only **one** of the two trap events the gate genuinely sent made it into the
recorded transcript. The second fault's cause/tval/epc are known — the agent's
own `park 1` read them directly, and this report's independent reproduction
confirms the identical values — but no discrete `trap` event record exists for
it in `operator-smoke/transcript.jsonl`. The likely mechanism: `GatePortRig`
absorbs any event frames present on the wire during *any* call's socket read,
not only during an explicit `events` call, and only an explicit `events`/
`poll_events()` call causes `TranscribingRig` to write what it collected into
the transcript. If the agent's next action after the second fault was `park 1`
(a `regs`-fetching call) rather than `events`, the trap frame could have been
silently absorbed into the rig's internal buffer and never flushed before the
daemon shut down. **Not fixed here** — this is a gap in the harness's event
delivery under a long-lived-daemon usage pattern that nothing before this smoke
run had exercised (every prior transcript in this project came from a single
continuous Python session that always drained events promptly), and it deserves
its own investigation rather than a rushed patch riding on this report.

## On the fairness boundary

The agent's self-report states full compliance — every file read and command
run is listed, all under the sandbox — and nothing in that account is
inconsistent with the transcript or the recipe sources it left behind. This
was **not independently audited** beyond that self-report, exactly as
`FAIRNESS.md` says up front: enforcement here is by instruction and a sandboxed
directory, not by a technical boundary the agent cannot cross. A stronger
mechanism remains the honest fix.

## Verdict against the actual claim being tested

DESIGN.md §13.4's falsification criterion is that an LLM-grade mind adds nothing
over a page of heuristics. This run is not a data point on that scale — the
comparison needs a control arm attempting the identical live task, which did
not happen here — but it is a data point on a logically prior question this
project had never actually tested: **can an agent, restricted to nothing but
the verb set, drive a real unfamiliar device on a live machine at all,
including writing and building the machine code itself.** The answer is a
qualified yes: every mechanism it needed — DTB reading, ELF/blob building,
`peek`/`poke`/`route`/`run`/`park`/`sysreg`, and the judgment to build a
third program specifically to rule out its own instrumentation as the
error — worked, correctly, unassisted. What it did not do is solve the specific
device quirk in the time available, for a reason (an undocumented hardware
write-ordering rule) that a page of heuristics would not have solved either,
and that a human operator without access to QEMU's source would plausibly have
hit the same way.

## What this changes about the plan

- **M4's instrument is now known to be buildable**: an agent can genuinely drive
  the live gate through this harness. The remaining risk moved from "can this be
  done at all" to "is the comparison fair and is the trigger reactive enough" —
  both named as open items above, not discovered at go/no-go.
- **The gate gained a real, if only partially useful, capability**: `menvcfg` is
  reachable. Whether Sstc-based reflexes are viable on this development
  environment's QEMU build remains open.
- **Two harness gaps are now visible that no prior work had exercised**: event
  delivery under a long-lived daemon, and the absence of any technical (as
  opposed to instructional) fairness boundary for a live agent run. Both are
  named rather than fixed, per this project's standing discipline against
  quietly absorbing a finding into an unrelated commit.
- **The next live run should retry the identical task** with the write-order
  fact now known to the operator's education (not to any one agent — added to
  the recipe corpus, which is exactly where DESIGN.md §5.2 says such lessons
  belong) and should measure a scripted control arm attempting the same cold
  task, to start actually feeding falsification #4 the way this run's structure
  was designed to but did not yet reach.
