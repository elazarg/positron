# A gate trap while the operator waits

All 30 trap snapshots reached the waiting consumer with a 10 ms limit
between reads. With the former 250 ms limit, three snapshots were missing.
Both conditions ran on the **same QEMU guest**.

| Reader | Trials | Frames dropped | Trials with drops | Trap events decoded | Traps delivered | Traps missing |
|---|---:|---:|---:|---:|---:|---:|
| previous | 30 | 10 | 4 | 27 | 27 | 3 |
| current | 30 | 0 | 0 | 30 | 30 | 0 |

The gate's `portdrops` counter includes abandoned heartbeats and other
frames. In control groups 0, 16 and 17 it advanced by three each time and
the consumer received no trap. In group 29 it advanced by one and the trap
still reached the consumer. The counter alone cannot identify which
frames went missing.

## What happened

QEMU sends guest UART bytes over a Unix socket. A single 380-byte trap
can fill it. The [gate](../../gate/src/platform.rs) stops transmitting a
frame after a 50 ms stall so it can continue servicing the machine.
The earlier idle reader could sleep for 250 ms between polls. Waiting
longer for a wakeup cannot complete an abandoned frame.

The [idle helper](../../harness/rig/gateport.py) now asks to read the
emulated port at least every 10 ms. Scheduling delays can still postpone
those reads. The same limit applies to the interactive operator lease in
QEMU. The physical serial transport, gate timeout, renewal schedule and
worker command budgets are unchanged.

## Measurement

The [runner](../operator/idle_traps.py) used a clean checkout of
`a6ee529119c07414ca338e0e79226193ba3fdf4e`, Python 3.14.4 and QEMU
10.2.1. The four-hart RV64 guest and harness shared two logical CPUs.
One boot ran 30 pairs, reversing the order on every other pair.
The control returns the old read interval at the helper's delay selection
point. Both conditions run the same gate image and the same workload.
The current runner gives each phase its own callback and delay log.
A [host test](../../tests/test_idle_traps.py) calls the two callbacks
in reverse order and checks each recorded interval separately.

In each trial the runner reads `portdrops`, starts `probe-repair` on
hart 1 and holds the daemon's idle helper open for 170 ms. It polls for
25 ms, records the trap PCs returned, reads the counter again and asks
the gate for the frozen registers. The recount checks the load fault at
entry + 22 bytes even in trials where no event arrived. Every reported
delivery must have a matching decoded event with the frozen snapshot.

The [compressed transcript](idle-traps/transcript.jsonl.gz) and
[seal](idle-traps/transcript.jsonl.seal) preserve all 60 trials. This
measures the helper directly. The separate live agent tests exercise the
daemon, journal and worker replacement with a scripted model. These
measurements cover one guest on one host and provide no bound on drops
with other host scheduling or hardware.

## Repeat

Check the archive without a guest.

```sh
python3 -m bench.operator.idle_traps check bench/results/idle-traps
python3 -m unittest tests.test_idle_traps
```

For a new run use an unused directory and two available logical CPUs.
The original pair was 6 and 7. Timing and drop counts can vary.

```sh
python3 tools/build.py gate probe-repair
taskset -c 6,7 python3 -m bench.operator.idle_traps record run/idle-traps
taskset -c 6,7 python3 -m unittest -v tests.test_local_agent.TestLiveExperiment
```
