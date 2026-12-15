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
