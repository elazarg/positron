Maxwell — full review

The three things that matter

1. The sovereignty invariant — the project's central claim — is breakable by one ordinary verb. Three independent confirmations, all against the real gate under QEMU.

2. The one benchmark result that says judgment pays does not survive a 25-line script. With T3 withdrawn, M0's honest contribution to falsification #4 is: judgment paid on nothing.

3. Replay does not currently prove what the exit reports say it proves. A green replay does not mean the machine faulted where it was recorded faulting.

Everything else is smaller than these.

---
Sovereignty

A faulting peek bricks the machine permanently

verbs.rs:60-79 validates only the body length, then does read_volatile on the raw address — inside port::service()'s critical section. An unmapped address raises a load access fault; trap.rs:158 routes it to harts::freeze, which diverges into park_loop. Two things die together: the servicing hart freezes, and the port LOCK taken at port.rs:428 is never released, because freeze never returns.

I confirmed this three ways. peek(0x0, 4) on a fresh gate: no reply, port never answers again. Re-run with harts 1–3 running workloads and taking timer traps every 100 ms — exactly the case gate/README.md cites as why the gate "needs no hart of its own" — those harts call port::service, fail try_lock forever, and the machine keeps running with no operator. The harness reviewer added the sharpest measurement: the watchdog itself stops, because port::send_tick needs the same lock. Twenty ticks in two seconds before, zero after. QEMU alive, socket open, decoder clean, machine gone.

This fires on the most ordinary operator activity there is — probing an address you aren't yet sure about, which is DESIGN §8 step 1. The fix is mechanism, not policy, so it costs nothing against §9: a trap fixup for the peek/poke byte loops returning a new NAK_ACCESS_FAULT (code 12 is free in schema.Nak), plus releasing the lock on every exit from service.

There's a cross-backend consequence worth putting in the M1 report: the M0 puppet survives the identical call and stays usable. So a workshop transcript that probes address space will brick the gate on replay — a direct hit on PLAN §1's "the same verb API drives QEMU's gdbstub at M0 and the real gate from M1 on."

The gate depends on hart 0 but hands it out on request

Only hart 0 runs the actuator loop (main.rs:156) and only hart 0 emits ticks or runs the backstop (trap.rs:218). harts::run accepts hart 0 without comment. Then:

- park(0) can never succeed. harts.rs:339 refuses hart == hartid() with Busy, and hart 0 is the only hart that ever services the port, so the refusal is permanent. Verified — the operator cannot take back the hart it gave away.
- A fault on hart 0 kills the machine. Freeze disarms its timer; every other hart is parked with its timer disarmed; nobody polls the UART. Verified with a four-byte faulting workload.

DESIGN §3 enumerates precisely what the gate keeps — "one timer, one trap vector, the port device, and its own write-protected memory range." A hart is not on that list, and gate/README.md explicitly boasts it needs none. Either §3 gains "and one hart" and the boast goes, or the gate elects a new actuator hart whenever the last one leaves the loop — about ten lines, and it keeps the claim. Every sovereignty test and the whole M1 demo run on hart 1; nothing in the tree ever gives hart 0 away, which is why this survived.

The backstop has never fired and currently cannot

park_everything (harts.rs:371) has no test anywhere. Meanwhile gateport.py:302 sends a no-op tick every 2 s from the transport, on every poll_events. So the backstop measures whether the Python rig is being polled, not whether the mind is reachable — a hung or dead agent leaves the machine running indefinitely while the harness process lives. M1-exit.md names the keepalive honestly as an open item but understates it: it doesn't just belong in DESIGN §3, it makes half the guarantee untestable as wired.

The harness reviewer identified the matching gap on the other side: poll_events() on a dead gate returns silence, not an error (_keepalive swallows RigClosed, _pump returns [] on a quiet socket). Tick-absence is the only signal that the machine is gone, and nothing watches for it. A tick-liveness check against hello.tick_us belongs in GatePortRig however the gate bug is fixed — it's the harness-side embodiment of the invariant.

---
Evidence integrity

Replay silently drops the events that matter

replay.py:284 — _await_event returns on first match and discards the rest of the batch. The gate ticks every 100 ms by design, so a tick wait reliably eats any trap beside it. Reproduced against the real gate on the M1 demo transcript: the machine produced 2 trap events during replay (instrumented Counter({'tick': 125, 'trap': 2})) and replay reported both as never having happened. The transcript has evt tick at seq 59 immediately before the traps at seq 60 and 61.

Compounding it, replay.py:323-334 forgives a missing event entirely under strict=False and files it as an observation mismatch. So the M1 demo prints "all results matched (8 observation mismatches tolerated)" — and two of those eight are the illegal-instruction and load-access-fault traps that are the M1 heal-loop demonstration. Missing events should be divergence in both modes, or at minimum their own bucket.

Separately, neither committed demo replays in strict mode: QEMU injects a fresh /chosen/rng-seed every boot (35 differing bytes across two fresh puppet boots), so both fail at the DTB peek. M0-exit.md:113 names exactly one tolerated mismatch; there are two. Given falsification #7 is about assurance honesty, a named nondeterministic region beats a silent tolerance.

Mutations that never reach the transcript

gateport.py:302 — _keepalive calls self.tick(...) on the inner rig, below TranscribingRig. Measured on the live gate: verbs on the wire: ['TICK','TICK'] / verbs in transcript: ['hello']. tick mutates the watchdog period. This contradicts DESIGN §2 claim 4 ("every mutation the machine ever underwent is a frame in the port transcript") and makes replay non-reproducible, since the tick count varies with how long the mind paused.

The build is red and the test that would say so turns itself off

python tools/build.py exits 3: "gate: blobpack and objcopy disagree: 21624 vs 13320 bytes." tests/test_build.py:150 converts any nonzero exit into SkipTest, so the entire BuildAndBootTests class — the only test that boots built ELFs in QEMU and asserts on serial bytes, 13 tests — silently doesn't run. The suite reports OK (skipped=1), and M1-exit.md's "suite: 325 tests, green" inherits that.

The disagreement itself is benign and deliberate on both sides: blobpack emits memsz (documenting BSS via zeros/bss_bytes), objcopy emits filesz. Exactly one committed sidecar depends on the difference — gate/gate.json — and no ledger references it. Compare against the filesz-truncated prefix and the cross-check keeps working. But the skip must become a failure; a cross-check that disarms the tests it belongs to is worse than none.

The Rust-side codec test does not exist

port.rs:4 claims a #[cfg(test)] block replays all 46 golden frames on the host. There is no such block. cargo test in gate/ fails with nine errors: can't find crate for 'test' on the no_std target, plus eight calls to send/poll, which are gated #[cfg(not(test))] but called unconditionally from service and send_gate_panic. It has never compiled.

PLAN.md:94/97/194 all claim byte-exactness checked "on both sides," and golden.py:396 asserts "this is exactly what the Rust test does." The golden file is generated by golden.py and checked only against that same module — no independent oracle. Practical risk is low (test_gate_boot's live frame exchange cross-validates the decoder end-to-end, arguably more strongly), but three files describe a test that doesn't exist. Either write it or delete the claim.

---
The judgment benchmark — the load-bearing failure

bench/judgment/tasks.py:281-333. M0-exit.md:65-79 argues T3's three semantic items are where "a script structurally cannot follow" — that "nobody is waiting for it" is not a number. The bench reviewer wrote a ~25-line keyword-scanning arm, no model, and scored 7/7, tying the recorded mind arm on all three supposedly structural items.

The cause is in the task, not the arms: T3_JOBS hands every arm pre-digested machine-readable strings ("deadline": "none at all", "effect": "packets leave the machine and cannot be recalled") and the rubric grades output keys rather than reasoning. planner0 loses only because _weight (planner.py:228) scans cpu and not deadline/effect — the asymmetry is in the control arm.

T3 is the only task the report claims judgment won. With it withdrawn, M0 shows judgment paying on nothing — which is a sharper and more publishable negative result than the one currently written. Re-pose the task with the semantics genuinely latent, or withdraw it.

A related fairness problem for any future live run: arms.py:247-254 filters callables out of the context, so MindCmdArm receives only {elf_path, hello, trap} and cannot peek — while planner0:decode calls ctx.peek(epc, 4) at planner.py:149, which is exactly how it reaches 3/3 on T2. Any --arm mind --mind-cmd run would compare a script with memory access against a mind without it.

Worth saying plainly: the dishonesty here is not in what's disclosed. planner0 is a real control arm deliberately built strong enough to beat the project's own thesis on T2 — it did, and that was published. The honesty block pre-discloses the T2 contamination and shared authorship. The one undisclosed weakness happens to be the one the headline rests on.

---
Design-level gaps that will bite at M3/M4

A reflex can never be relocated. route.rs:139 sets STVEC_PC on the first DIRECT route; any later DIRECT route to a different pc is refused for the machine's lifetime, and routing back to the port does not clear it. Verified: route → release to port → route elsewhere → BAD_ARGS. DESIGN §5.3's heal loop is "reflex faults → mind diagnoses → patches → reinstalls," and M3's exit criterion is autonomous heal under five minutes. In-place patching works; moving a reflex doesn't. The one-stvec argument justifies refusing two simultaneous entry points, not refusing to ever change the one.

Backend agnosticism is broken in one concrete place. GatePortRig.run defaults priv=Priv.S while Rig/PuppetRig/TranscribingRig/replay.bind default Priv.M. So rig.run(hart, pc) through the transcribing wrapper forwards an explicit M and gets Nak.SOVEREIGNTY; the identical call on a bare rig runs in S-mode.

The M0 workshop is far more restrictive than documented. RspClient._running is one VM-wide flag, so on the puppet no verb works while any hart runs and a second hart can never be started — regs, peek, even park of an already-parked hart all raise RspBusy. DESIGN §4 promises eyes and hands "at all times"; DESIGN §8 and the T3 benchmark task both assume several harts at once. The M0 demo uses one hart throughout, so it was never exercised, and nothing in DEVIATIONS, describe(), M0-exit.md or notes/ mentions it. The fix is the discipline park() already implements: interrupt, act, re-vCont whoever was running.

Untrusted input reaches an unbounded allocation. elf.py:126/:205 — Segment.image() returns data + bytes(zero_len) with no cap on memsz; a single PT_LOAD with p_memsz = 2^38 gives MemoryError. The author knew a bound was needed — MAX_FLAT_SPAN = 64 MiB guards flat() — but not load_plan(), which is the path everything uses. MemoryError also escapes the module's typed-error contract, so mcp/server.py:387 surfaces a raw traceback. Per DESIGN §12 workloads are untrusted and §5.3 says one may arrive as "a binary and a sentence of intent," so a hostile ELF OOMs the harness holding the machine.

The console path bypasses the ingestion discipline entirely. harness/mcp/ingest.py is the DESIGN §5.3/§12 enforcement and the MCP path honors it properly — per-session nonce fencing peeked bytes can't forge, hexdump-only, control codes neutralised. The CLI doesn't: cli.py:349 returns raw machine text, :298 uses a local unenveloped hexdump, :434 decodes device-tree bytes straight to prose. Demonstrated with hostile UART text carrying ANSI escapes, a forged close tag and a SYSTEM: impersonation line, all passing through untouched. DESIGN §1 calls the human at a console the case that proves the interface honest.

---
Smaller items

peek_chunked (api.py:213) spins forever on a short peek and is reachable from the agent's own tools. harts.rs:305 launches a hart at address 0 when a frame carries no pc. A short event body raises a bare struct.error out of _absorb that nothing classifies. gateport.py:125 leaks a socket per connect retry; :286 silently writes 0 for sysreg(rw="w", value=None) where the puppet raises; :249 remaps unknown NAK reasons to BAD_ARGS, discarding what the gate said. PuppetRig wraps dead-QEMU errors as Nak.BAD_ARGS, so socket death is transcribed as a mechanical refusal and replay then demands a fresh machine reproduce it. rsp.py:647's resync() — the documented escape from the RspBusy wedge — has zero callers. replay.py:508 can't name the gate backend (two of its candidate modules don't exist). golden.py:237's "maximum legal poke" is 4084 bytes, which the gate NAKs at 4080. kloc.py:78 has an operator-precedence bug that swallows the first line after each test module (harmless today; 1425 independently confirmed twice). route.rs:157 has a dead if direct || true. notes.py:291 is a loop whose body is continue. M1-exit.md's per-file table sums to 1406 against the 1425 claimed two lines above. verdict.json records replay_ok but not the tolerance count. ./mx inventory and verdict.json disagree about the abstraction inventory, where §14 asks for one metric. PLAN §2 M1 still lists recipes/uart-echo, which the tree replaced with ecall-reflex — documented everywhere except PLAN. PLAN §0's transcript spec says dir: cmd|evt while the writer emits a third direction, note.

Test coverage is concentrated on protocol/elf/dtb/rsp/transcript/gate_boot, all genuinely tested and not tautological. bench/judgment/*, notes.py, mcp/server.py, mcp/ingest.py, cli.py, planner0/planner.py, kloc.py and inventory.py have zero tests — about 2,400 lines including the §12 prompt-injection defense and the entire §13.4 falsification instrument.

---
What's good, and worth not losing

The anti-requirements audit in gate/README.md is done item by item with the file that decides each, and the hard arguments are derived rather than asserted: why L isn't set on the PMP entries, why sysreg must be a curated table given §9.8, why refusing M-mode is constitution rather than policy. The verb API matches DESIGN §4's table exactly, with one extra hart= parameter as the only deviation.

The two hand-rolled parsers are well above average: 4,000 random mutations each raising only typed ElfError/DtbError, and the DTB parser is iterative — 300,000-deep nesting parses in 0.47 s. The codec's Python and Rust body layouts agree byte for byte, CRC window included, and --check catches staleness. The ledger audit is real and claim() genuinely refuses a second owner.

And M0-exit.md records that judgment did not pay on two of three tasks, names the 40-line planner that beats the model, and propagates that into PLAN's falsification map. That's the strongest signal in the repo that this is science rather than advocacy — which is also why the findings above matter. The same standard applied to the sovereignty claim and to T3 would have caught them.

If I were sequencing the fixes

Trap-fixup for peek/poke plus lock release, then actuator-hart election — those two together restore the claim the project is named for. Then _await_event queuing and the strict=False event-forgiveness, because until those land no exit report's replay evidence means what it says. Then make test_build.py fail instead of skip, cap memsz in load_plan(), and clear STVEC_PC when no DIRECT route remains — that last one before M3 needs the heal loop. T3 is a research decision rather than an engineering one, but it should be settled before M4's go/no-go builds on it.
