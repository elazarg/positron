# A servo that learns and repairs its controller while running

On a four-hart QEMU RISC-V machine, a resident clock owned a simulated actuator.
A second hart supplied fallback proposals. A third inferred a linear plant model
from its mailbox, emitted native code, and qualified for control. When the active
learner executed a programmed breakpoint at tick 133, fallback supplied that
tick's output. A guest handler restarted the learner. Its regenerated code earned
authority at tick 137. The port transcript sequence stayed at 51 through the run.
All 192 decisions met their 10 ms deadlines. The longest time from scheduled
release to completed decision was 378 µs. [Verdict and build hashes](adaptive-servo-v0/verdict.json) · [Guest journal](adaptive-servo-v0/guest-repair/samples.json)

![Fixed and adaptive position trajectories, with the reversal and guest repair marked](adaptive-servo-v0/polarity-reversal.png)

## Tracking

Each experiment used the same alternating target, occasional impulses, and a
change of gain and bias at tick 65. Smaller sums of absolute post-step position
error indicate closer tracking. Each fixed-only baseline ran in a separate
machine and reproduced the corresponding counterfactual exactly. The adaptive
trials in the table include operator-assisted repair after the programmed trap.

| Actual plant gain before → after | Adaptive error sum | Fixed-only error sum |
|---|---:|---:|
| +2 → +3.25 | 3,929 | 6,116 |
| +3.5 → −2.5 | 3,934 | 104,770 |
| −4.25 → +2.75 | 4,763 | 72,681 |

The additional guest-local repair run on the second plant scored 3,749. Across
all seven 192-release trials, every recorded decision met its deadline. An
independent Python model replayed the guest's raw replies and checked the output
owner, applied effort, reference, plant transition and release grid at each tick.
Frozen and regenerated machine code matched the five instructions expected from the
fitted model. [Benchmark](../../bench/adaptive_servo.py) · [Raw runs](adaptive-servo-v0/)

## Replacing the learner from the prompt

A separate 281-release run installed a separately linked ELF on the running
machine between tickets 52 and 201. The fixed worker supplied output during
installation. The plugin qualified and reached the target. Restoring the
estimator and reversing polarity let it learn the changed plant and reach the
new target. Ticket 24 was deliberately delayed past its deadline and produced
zero effort. It was the only missed deadline. Expiry at ticket 36 also produced
neutral output on subsequent tickets despite fresh proposals. [Live journal](adaptive-servo-v0/live-upgrade/samples.json) · [Operator commands and ABI](../../workloads/adaptive-servo/README.md)

These measurements cover a bounded scalar simulation and one recognized fault
site. QEMU timing is host-dependent. Lean proves properties of the arbitration
model. Physical control, arbitrary-crash recovery, and equivalence between the
compiled firmware and the model are open. [Lean model](../../formal/Positron/Servo.lean)

## Correction, 16 December 2026: a blocked hart, the fault trigger and the live test

The CI job for commit 710763f failed the live test at "one local breakpoint
consumed at the expected PC". Repeating the unchanged test reproduced that
failed check through three separate mechanisms. The CI log cannot say which
one occurred there.

**An operator that does not read the port blocks a hart inside the gate.** The
gate sends a 36-byte heartbeat every 100 ms with interrupts off. QEMU writes
each UART byte to the host socket separately, and that socket accepted 278
unread one-byte writes on the test machine. The harness slept through each run
without reading. The eighth heartbeat then blocked its sender in the gate's
transmit loop, holding the port lock, until the next command about 1.2 s later.
A QEMU register dump during such a stall showed hart 1 in M-mode with
interrupts off, at one fixed address in `gate::port::send`, while the RTC
interrupt stayed pending. In 100 runs without added load, the blocked hart was
idle hart 0 in 98, the clock in 1, and no hart was caught in 1. A blocked clock
released its remaining tickets in one burst, or was parked before running them.
A blocked learner never saw ticket 133.

This also happened in the published guest-repair trial and the three fixed-only
trials. Each transcript holds eight heartbeats for its two-second window, and
the gate's tick counter kept advancing after the eighth. Their journals show
every release on time and fresh replies from each worker throughout, so the
blocked hart was the idle one. The published decisions, deadlines and tracking
sums stand. The statement that the transcript sequence stayed at 51 is accurate.
It also means the operator was not reading.

**The fault fired only on an exact ticket.** The learner polls its mailbox. When
its hart was not scheduled for one 10 ms period, it never observed ticket 133,
never took the breakpoint and left the restart record empty.

**The handler took the consumed ticket from the mailbox.** When the clock had
already published ticket 134, the record said 134 for a fault on ticket 133, and
the restarted learner skipped a ticket it could have answered.

| Test and conditions | Runs | Failed an asserted check | Refused by the gate |
|---|---:|---:|---:|
| Unchanged, four cores shared with other work | 200 | 3: blocked clock 2, mailbox ticket 1 | 0 |
| Unchanged, one core pair with two busy loops | 200 | 33: missed ticket 29, blocked hart 3, mailbox ticket 1 | 1 |
| Harness reads the port, old firmware, same pressure | 183 | 11: missed ticket 11 | 0 |
| Both changes, same pressure | 442 | 0 | 6 |
| Both changes, four cores shared with other work | 200 | 0 | 1 |

The harness now keeps reading the port while it sends nothing. A silent window
is judged from the transcript, which may hold heartbeats only, from a zero count
of unrecorded keepalives, and from the first later command finding the renewed
lease already journalled. The learner now takes the programmed breakpoint on the
first ticket at or after 133 that it observes. The handler records the ticket
passed by the fault site. The clock's journal must bracket it. The benchmark
verdict still requires the fault on ticket 133 and gains a named check for it.
The live test accepts a later ticket. With both changes and the same pressure,
436 runs reached the fault. It was taken late in 23 of them, by one ticket in
22 and by two in 1. In 6 the handler found a later ticket already on offer.

The archived runs used the firmware hashed in the verdict. The current image
differs. Rerun on the current image, all seven trials passed every check and
reproduced the published tracking sums. The live-upgrade part did not complete
on the loaded test machine at either revision: installation took longer than
the 512 retained releases. No new archive was published.

Three things remain open. The gate's transmit loop still blocks when nobody
reads; the harness change only avoids it for this benchmark. The gate also
refuses an ordinary command as busy, at once and without its one-second
handshake wait. The last column counts runs that ended in that error. The
longest unbroken run of passes under pressure was therefore 84, not the 300
aimed for. A separate probe issued harmless 8-byte pokes: 40 of 40,000 were
refused while two harts ran S-mode code, and none of 178,000 with every hart
parked. The refusal comes from the gate's transition lock. What holds the lock
at that moment is not established. The rates above come from one laptop, which
slowed during the later rows, and say little about CI hardware.

To repeat the measurement, start two copies of `taskset -c 0,1 python3 -c 'while
True: pass'` and loop
`taskset -c 0,1 python3 -m unittest tests.test_adaptive_servo.TestAdaptiveServo.test_running_guest_recovers_without_port_commands`.
[Live test and check cases](../../tests/test_adaptive_servo.py) · [Reading the port while silent](../../workloads/adaptive-servo/README.md#reading-the-port-while-silent)
