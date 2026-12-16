# Gate recovery repairs

**16 December 2026 · baseline `88c9df4` · QEMU 10.2.1 `virt`, TCG · rustc 1.97.1**

The [combined review](../../REVIEW.md#1-restore-operator-control) found that
the RV64 gate could lose the machine to installed code. This record lists
each finding, the test that reproduces it on the unrepaired gate, and what
the repaired gate does. Nothing here was run on a physical board.

## Findings and outcomes

Every row is a test in [`tests/test_gate_boot.py`](../../tests/test_gate_boot.py).
"Before" is the gate built from `88c9df4`; "after" is this change.

| Finding | Test | Before | After |
|---|---|---|---|
| S- or U-mode code stores to `mtimecmp`, `mtime`, another hart's `msip`, the UART or QEMU's power-off register | `TestGateRecovery.test_cargo_cannot_reach_the_timer_the_port_or_the_power_switch` | no trap; watchdog, port or the whole emulator lost | store or load access fault with the device address in `tval`; hart frozen; operator keeps port and clock; a load of `mtime` still succeeds at S and U |
| Default PMP layout protects only the gate image; a checked cell may cover a reserved device | `TestGateRecovery.test_default_reservations_and_cell_validation` | 3 entries; cells over CLINT and UART accepted | 9 entries read back on all four harts; overlapping cells refused with `BAD_ARGS`; the UART's virtio neighbour still grantable; clearing cells restores the reserved default |
| Operator `poke` into a reserved device | `TestGateRecovery.test_operator_poke_cannot_reach_them_either` | accepted | `SOVEREIGNTY`; reads of `mtime` still work |
| A fault the gate recovers from inside a timer trap returns the interrupted S-mode code at U-mode | `TestGateRecovery.test_nested_fault_keeps_interrupted_frame` | privilege 0 instead of 1 on one and four harts | privilege, pc, `a0` and `sp` unchanged on 1 and 4 harts at S and on 1 hart at U |
| The silence backstop skips the hart that notices the silence | `TestGateRecovery.test_silence_stops_even_the_hart_servicing_the_port` | a sole running hart, and one of four, never parks | every hart parks; the next `regs` answers without a park or reset; `run` works again |
| `run` of code that traps on its first instruction is answered `BUSY` two seconds later, although the code ran | `TestGateRecovery.test_run_of_code_that_faults_at_once_is_not_reported_busy` | fails on the first attempt with the test pinned to one CPU (`taskset -c 0`); rare on an idle host | 150 consecutive runs acknowledged, each followed by its trap |
| On one hart, a `regs` sent straight after `run` is answered as if the hart were still parked | `TestGateRecovery.test_a_run_of_the_port_serving_hart_is_in_effect_before_the_next_answer` | fails within 40 attempts | 40 of 40 answered `HART_RUNNING`; 0 of 60 wrong in a separate loop |
| With the port open and nobody reading it, the hart sending a heartbeat waits for the UART inside the gate, interrupts off and port lock held | `TestGateRecovery.test_an_unread_port_does_not_stop_the_gate` | cargo ran 1.50 s into a 0.2 s silence window, for as long as the host stayed away | both harts stopped inside the window; the abandoned frames are counted in `sysreg portdrops` |
| A `poke` is refused `BUSY` because a parked hart was polling the transition deadline at that instant | `TestGateRecovery.test_a_verb_is_not_refused_because_an_idle_hart_polled_the_deadline` | 3 of 20,000 pokes refused with two harts running | 0 of 20,000; the test sends 12,000 |
| With the hart that serves the port given to cargo, parked harts sleep on and each verb waits about thirty heartbeats | `TestGateRecovery.test_an_idle_hart_takes_the_port_when_its_server_is_given_to_cargo` | forty verbs took 1390 heartbeats; a `poke` took 340 ms at a 10 ms heartbeat with hart 0 running | 0.9 ms a `poke`; an idle hart takes the port |
| The watchdog parks every hart for silence while the operator is sending verbs | `TestGateRecovery.test_a_verb_is_not_refused_because_an_idle_hart_polled_the_deadline` (its closing check) | a running hart was found parked after 199, 799 and 999 pokes in three runs; 2 of 45 boots in the operator experiment | never in two runs of 30,000 pokes |
| The polling actuator never serves its `sysreg` mailbox | `TestGateTransition.test_local_handoff_may_name_the_hart_that_serves_the_port` | handoff to the port-serving hart waits and fails | succeeds; the constructor takes over the port |
| Any confined hart can use a prepared transition by guessing its sequential capability | `TestGateTransition.test_remote_only_prepare_gives_no_hart_the_local_aperture` | hart 1 performs the handoff with no grant | frozen with `tval = 16` (`UNAUTHORIZED`); the operator's own `activate` still succeeds |

Seven rows were not in the review. One S-mode `sw` of `0x5555` to `0x10_0000`
made QEMU exit with status 0; that register is reserved with the timer and
port. The `run` race surfaced when the first full-suite run of the repaired
gate shared the host with other emulators: `run` waited for a sample of
`RUNNING`, and a hart that had already trapped again was never seen running.
The one-hart ordering fault showed up in the same fixture: the actuator
drained every waiting frame before collecting a `run` of its own hart. The
unread-port stall and the stray `BUSY` were found by the agents working on
the idle lease and on the failed servo run in CI; the servo investigation
caught a hart inside the transmit loop with a machine dump. The false
silence was found by the first external-operator experiment, which lost two
boots to it: the watchdog subtracted the time another hart had just heard
the operator from a time it had read earlier, and the difference wrapped.

The first version of the repair denied the whole CLINT. Five live suites
then failed, because the network stacks and Doom read `mtime` at an address
the mind supplies. The clock is now a read-only range of its own.

The grant has no "before": the old gate has no way to name a constructor.
These cases pass on the repaired gate.

| Case | Test in `TestGateTransition` | Outcome |
|---|---|---|
| Wrong caller | `test_only_the_named_hart_may_become` | hart 3 frozen `UNAUTHORIZED`; named hart 1 then succeeds on the same grant |
| World changed after naming; unconfined or absent constructor | `test_a_grant_binds_the_world_the_constructor_held_when_named` | frozen `UNAUTHORIZED`; `prepare` refused `BAD_ARGS` and allocates nothing |
| Expiry | `test_a_grant_expires` | frozen `STALE` after a 1 ms grant; a fresh grant succeeds |
| Stale grant | `test_a_later_prepare_replaces_the_grant` | old and current capability both refused after a remote-only `prepare`; old capability `STALE` after a new grant |
| Same-hart replacement | `test_a_constructor_cannot_replace_itself_on_its_own_hart` | frozen `BAD_ARGS`, world intact; the corrected descriptor succeeds inside the same grant |
| Rollback | `test_local_timeout_returns_after_the_consumed_become` | predecessor resumes after the `ecall`; the grant is spent with the identity |
| Authorized succession | `test_a_successor_needs_its_own_grant_to_build_the_next_world` | generation 1 is refused until the operator names it, then builds generation 2 |

After each refusal the test reads the frozen frame, reads memory and waits
for a heartbeat, so "refused" also means "the operator still has the machine".

## Reproduce

```sh
./positron build
python3 -m unittest tests.test_gate_boot.TestGateRecovery tests.test_gate_boot.TestGateTransition
```

To see the failures, build the gate at `88c9df4` in another checkout and point
the same tests at it:

```sh
python3 - <<'EOF'
import unittest, tests.test_gate_boot as t
t.GATE = "/path/to/old/build/gate/gate.elf"
unittest.TextTestRunner(verbosity=2).run(
    unittest.defaultTestLoader.loadTestsFromTestCase(t.TestGateRecovery))
EOF
```

On the old gate every `TestGateRecovery` test fails except the `run` race,
which needs the single-CPU pin to show reliably. The two transition tests in the first table need
`rig.prepare` called without a constructor on the old gate, which rejects the
eight-byte grant as `BAD_LENGTH`.

## What changed in the gate

- `platform::RESERVED` lists the device ranges and what S/U mode may still do
  in each (nothing, or read); `pmp::lock` builds the default layout from it
  and `pmp::cell_range` refuses any cell that overlaps one.
- `run` is acknowledged by a per-hart resume counter, and the port stops
  draining frames while a `run` of the servicing hart is waiting.
- A byte waits at most 50 ms for the transmitter. After one stall, later
  bytes do not wait until the transmitter is seen empty again. A frame cut
  short this way is counted in the new read-only register `portdrops`
  (`0x7c3`); the receiver sees a damaged frame and resynchronises.
- Every taker of the transition lock except the deadline poll waits up to
  10 ms for it.
- A hart that leaves the port to run cargo wakes the parked harts, and one
  of them takes the port.
- The trap stub restores `mstatus.MPP` and `MPIE` after the handler returns.
- `harts::park_everything` includes the calling hart.
- The actuator loop calls `harts::service_sysreg`.
- Mailbox deadlines are one second of `platform::TIMEBASE_HZ`. They were ten
  million ticks, which is ten seconds on the 1 MHz board clock.
- `prepare` takes an optional `(constructor hart, lifetime)`. `activate_local`
  checks the grant first and waits a bounded 10 ms for the transition lease.
- A refused local call freezes with its reason in `tval`.

Gate size: 3387 of 4000 lines. It was 3307 by the old count, which left out the 40-line linker script and is 3347 by the count used now.

## Not verified

- **Grant lifetime.** The default is 30 seconds on the machine's clock. The
  first default, 5 seconds, expired between `prepare` and the constructor's
  call in 8 of 17 transition tests with the suite confined to two CPUs. An
  expired grant is refused as `STALE` and the operator prepares again.
- **Timing under load.** `tests.test_m4_judgment.M4LiveShiftTests` scored
  9 of 10 on both the old and the repaired gate while the host ran at load
  average 19 on 14 cores, and 10 of 10 on the repaired gate between those
  runs. It is a latency budget measured in host time.
- **Lost frames.** A reply or trap report abandoned on a stalled port is
  not sent again. The operator learns of the loss from `portdrops` and from
  the gap in heartbeat counts, and reads the state back with `regs`.
- **Every hart busy.** With no idle hart the port is still served only from
  timer traps, one receive buffer per heartbeat. The tests that keep every
  hart busy run at a 10 ms heartbeat.
- **Cells and the clock.** A checked cell cannot include `mtime`, so code
  confined to a cell cannot read the clock by address. No existing workload
  does.
- **Physical hardware.** The BeagleV-Fire build compiles and its payload is
  regenerated, but its reserved range (`0x2000_0000` + 32 KiB: MMUART0,
  watchdog, system and bus configuration) comes from the vendor memory map
  and has not been checked on a board. Other registers that can reset or
  reclock that SoC may exist outside it.
- **The timebase fix at 1 MHz.** The deadline is derived by construction; no
  test runs the board build.
- **The interrupt controller.** PLIC registers stay reachable by S-mode in the
  default layout, because S-mode reflexes claim and complete there. Cargo can
  enable a source in a hart's M-mode context. `route::service_external` loops
  until no source is pending, so a level source that stays asserted could hold
  a hart in the gate. This did not reproduce on QEMU, whose PLIC re-pends only
  when the device raises the line again (one event per alarm with the goldfish
  RTC). It needs a bound and a hardware test.
- **DMA.** PMP constrains harts, not devices. Unchanged; an M6 obligation.
- **Operator reads.** `peek` of the UART receive register still consumes a
  port byte. Only writes are refused.
- **The constructor's code.** A grant names a hart and its PMP world. It does
  not identify what runs there.
- **One number for a refusal.** A refused local call reports only the NAK
  number in `tval`. `ACCESS_FAULT` and `BAD_ARGS` each cover a refusal that
  changed nothing and one that undid a capture, and the conformance check
  reports those as undetermined.
- **A rollback that fails before the handoff is provisional.** Read from the
  source, not reproduced: if restoring the predecessor fails after a hash
  mismatch, the phase stays `PREPARED` with the predecessor's harts parked,
  and the deadline poll retries only a provisional transition. The refusal
  names the hart that did not answer and the operator can run the parked
  harts again. Forcing that failure needs a hart that ignores an IPI.
- **Which hart served a request.** The tests arrange the roles (every hart
  busy, or a polling actuator) but the gate does not report the servicing
  hart.
