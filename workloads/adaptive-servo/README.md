# Operating the servo world

The world starts disarmed. On each 10 ms RTC release, hart 1 owns the output
and advances a simulated position. Two isolated harts can propose effort.
From the repository root, after `./positron build`, try a fresh directory:

```sh
./positron world servo --workdir run/my-servo \
  --command 'arm 300' --command 'target -96' --command 'wait 24' \
  --command 'status' --command 'plant -2.5 2' --command 'wait 48' \
  --command 'status' --command 'hold'
```

Omit the command flags for a prompt. Use `help` for commands. Targets range
from −512 to 512. Gain magnitudes range from 1 to 7 in quarter steps with either
polarity, and integer bias ranges from −8 to 8. A permit lasts up to 3,000
ticks. Expiry, a late decision, or loss of both fresh proposals produces zero
effort. Bias and disturbances can still move the plant.

The learner fits gain and bias from eight observed effort/movement pairs using
a median of pairwise slopes and a median intercept. It requires six inliers.
It writes five RV64 instructions implementing a fixed-point inverse, executes
`fence.i`, then calls the function. The owner compares predictions with actual
movement and checks proposed progress. Four consecutive qualifying replies
from the same revision grant authority. The owner retains the admitted model
for fallback and restart. A fresh worker must qualify again.

## Supplying a controller

At the prompt, use `arm 1000` followed by
`install build/workloads/calibrated-servo.elf` to try the independent example.
It assumes gain +2 and zero bias. Use `restart learner` to reinstall the
estimator. Installation reads back the new cell while the fixed worker serves.
The operator and the clock are trusted. Only the clock has RTC and PLIC access.

Link RV64 code at 0x80510000 with identity addresses. The top 4 KiB of the
64 KiB cell is reserved for the initial stack. The entry point receives its
mailbox in a0. Use aligned atomic 64-bit loads and stores. The three words
at byte offsets 0, 8 and 16 hold input, reply and the owner's checkpoint.
From least to most significant, input fields are ticket (32 bits), signed
position error (16), signed previous effort (6), signed movement (10).
Reply fields are the same ticket (32), signed effort (8, limited to ±24),
signed gain in quarter units (8), signed bias (8), and revision (8).
Only the reply is a worker proposal. Each worker has a separate mailbox.

## Reproducing the experiments

`./positron bench adaptive-servo --workdir run/my-servo-trials` records paired
adaptive and fixed-only machines, hostile and absent proposals, operator repair,
a one-shot guest repair of a programmed breakpoint, and live ELF installation.
The guest repair uses a private Sv39 mapping of the shared exception vector.
Its handler recognizes one fault site, consumes that ticket, clears the generated
code, and restarts the worker from the retained model. It shares the worker's
trust domain. The default interactive world uses operator-managed repair.

The breakpoint is programmed for ticket 133. A worker polls its mailbox and the
clock does not wait for it, so a learner whose hart is held up can miss a
ticket. The breakpoint is therefore taken on the first ticket at or after 133
that the learner observes. The fault site receives that ticket in `a0`. The
handler records it as consumed, and separately records the ticket on offer when
it ran. The benchmark verdict requires the fault on ticket 133 and the renewed
lease on ticket 137, which holds only when the host kept every hart running.
The live test in `tests/test_adaptive_servo.py` requires one breakpoint at the
fault site, a consumed ticket that the clock's journal brackets, matching
generated code and a renewed lease.

## Reading the port while silent

The gate sends a 36-byte heartbeat every 100 ms and transmits it with
interrupts off. QEMU passes each UART byte to the host socket in a separate
write, and with Linux defaults the socket accepts 278 unread one-byte writes.
An operator that stops reading for about 0.7 s therefore blocks, inside the
gate, whichever hart sends the eighth heartbeat. That hart can be the clock or a
worker. It holds the port lock and stays blocked until the operator reads.
During a silent window, keep calling `rig.poll_events()` as
`bench.adaptive_servo.stay_silent` does. With `keepalive_s=0` this reads
without sending. The benchmark then checks that the transcript holds only
heartbeats for the window and that no keepalive was sent.
[Measurements](../../bench/results/ADAPTIVE-SERVO-v0.md#correction-16-december-2026-a-blocked-hart-the-fault-trigger-and-the-live-test)
