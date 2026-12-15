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
