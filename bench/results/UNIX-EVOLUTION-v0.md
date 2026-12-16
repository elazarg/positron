# Supplying new behavior after login

Two runs on QEMU 10.2.1, Python 3.14.4 and rustc 1.97.1. Both used one
guest shell per run, two execution harts and a third hart reserved for
new code. The host retained session state, dispatch and the gate port.

## A new operation chosen during the session

After the shell reported ready, a test driver selected a previously
unassigned operation number and two coefficients. A separately generated
guest ELF invoked the operation. Its exit status was 218 (the low byte of
−ENOSYS). The controller saw syscall 1299 in the miss counts. The mission
asked for the low byte of `((arg0 XOR arg1) * 6 + 6)`.

Codex acted as the external decision maker over the
[local worker interface](../operator/unix_worker.py). It supplied a new
40-byte program after the miss. The first decision took 8.57 s including
tool and interaction overhead. A preview for 255 and 128 returned zero,
as expected. Then a 60-second trial began. The driver generated fresh
caller programs after activation. Each called the new operation and
passed the result to Linux exit. The host shell observed these statuses.

| First argument | Second argument | Expected | Observed |
|---:|---:|---:|---:|
| 732 | 352 | 110 | 110 |
| 958 | 34 | 174 | 174 |
| 113 | 397 | 238 | 238 |
| 1012 | 903 | 184 | 184 |
| 206 | 647 | 188 | 188 |
| 7 | 11 | 78 | 78 |

The sixth check ran after the worker kept the program and stopped.
The [session record](unix-evolution-v0/new-call-session.json) records one
miss, one preview, six executions, the digest and both revisions. Caller
inputs and exit statuses above come from the separate driver's output.
The register-level program can be reconstructed from these RV64 words
in order, each serialized little-endian.

```text
02053283   ld t0,32(a0)
02853303   ld t1,40(a0)
0062c2b3   xor t0,t0,t1
00600313   li t1,6
026282b3   mul t0,t0,t1
00628513   addi a0,t0,6
0ff57513   andi a0,a0,255
00000593   li a1,0
00000613   li a2,0
00000073   ecall
```

This is an interactive demonstration. Codex saw the test driver and its
client observations. The worker's ordinary API projection does not yet
include that independent client feedback. No Astra API call was made.

## Client timing with a scripted controller

Reproduce with a fresh work directory after launching the Unix world once
to cache BusyBox.

```sh
python3 -m bench.operator.unix_timing run/measure
```

The [runner](../operator/unix_timing.py) times writing `uname -r` to a pipe
through receipt of the checked output line. It excludes the cost of arming
a watch. After one warmup it runs the three conditions in order, with 30
observations each. A local script supplies immediate answers. The native
program is built from the [example source](../../worlds/unix/identity.rs)
during the session. Only its syscall 160 handler is enabled for timing.

| Provider | Median client time | 95th percentile |
|---|---:|---:|
| Original | 28.59 ms | 29.14 ms |
| One answer per request over the local socket | 29.31 ms | 31.13 ms |
| Installed RV64 handler | 27.15 ms | 28.08 ms |

The median held interval was 2.08 ms. The median native invocation was
1.54 ms including setup, across 31 calls including recovery. Compilation
took 101.06 ms. Staging, preview and activation together took 6.37 ms.

An unanswered 100 ms watch took 125.69 ms at the client and returned
the original release. A later infinite loop consumed 104.47 ms including
reclaim. The same request returned the previously installed release in
129.99 ms total. A descriptor opened before the changes still returned
the expected data after unlink and recovery.

[Samples and hashes](unix-evolution-v0/timings.json) include host and QEMU
scheduling noise. Phase order and warm caches can affect these small
differences. The measurements establish a local baseline for comparing
future model latency. They do not establish a speed advantage or measure
inference, SSH behavior, arbitrary Linux compatibility or self-hosting.

## Note of 16 December 2026 on the meaning of `answered`

In these recordings the controller wrote the outcome `answered` when it
handed a reply to the provider, before the copy into the caller's memory.
A reply aimed at a bad pointer was therefore recorded as `answered` while
the guest received `EFAULT`. A probe reproduced this with a held `uname`
whose destination was a null pointer.

The timing table does not rest on that record. The runner accepts a
sample only after the client prints the expected release line, so each
of the 30 direct answers was delivered. The 2.08 ms held interval is the
time from holding the call to releasing it. It is not a delivery time,
then or now.

The controller now records the chosen reply and the delivered result as
separate facts, and `answered` means the caller received the chosen value
and all of its bytes. See [a single live answer](../../worlds/unix/README.md#a-single-live-answer).
The earlier files are unchanged. Read `answered` in them as "reply chosen".

```sh
python3 -m unittest tests.test_unix_world.ControllerReplyTests
python3 -m unittest tests.test_unix_world.UnixBootTests.test_answer_to_a_bad_destination_is_recorded_as_chosen_and_undelivered
```

The first command needs no emulator. The second holds a real guest call
with a null destination and one with a valid destination. The timings
were not measured again after this change.
