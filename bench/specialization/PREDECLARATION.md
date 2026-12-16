# Specialization benchmark v1: predeclaration

Written 2026-12-16, before the harness in this directory existed and before
any run of it. This file is committed before any scored run. After that
commit it is changed only by appending a dated entry under
[Amendments](#amendments). The body above that heading is not edited.

## What was already known when this was written

- The single M2 run ([`M2-exit.md`](../results/M2-exit.md)): POSITRON at
  1.128× Linux p50 latency, 0.608× p99 and 1.269× QEMU CPU per request, one
  boot per guest, 200 requests.
- From reading the source: the POSITRON HTTP cargo polls in a spin loop on
  its own hart, and the Linux server sleeps in `epoll_pwait`. So POSITRON is
  expected to use more host CPU whenever requests are sparse. The paced
  workload below was chosen knowing this and is expected to be unfavourable
  to POSITRON on CPU.
- From reading the build scripts: the Linux arm loads a distribution kernel
  image of tens of megabytes, and the POSITRON arm loads three images of
  tens of kilobytes.
- Not known: any repeated measurement, any measurement of the tuned arm, the
  executed-byte counts, the component lists, the size of the host software
  on the POSITRON side as counted below.

## Question

[DESIGN.md §13 criterion 3](../../DESIGN.md#13-falsification-criteria): "No
specialization benefit — operator-built worlds consistently beat neither the
best fixed mechanism for the same job (microkernel, unikernel, tuned Linux)
in overhead nor in simplicity."

For one job, a static HTTP reply over virtio-net on the QEMU `virt` RV64
machine, does POSITRON's operator-built service world beat Linux, as shipped
in `bench/linux` and as tuned, in per-request overhead? Is it simpler by a
count that is taken the same way on both sides?

Only Linux is tested. No microkernel and no unikernel is measured, so "best
fixed mechanism" here means the better of two Linux configurations.

## Execution mode

Both sides run under QEMU TCG. The QEMU binary on this host is
`qemu-system-riscv64`, and the host is x86-64. KVM runs a guest only on a
host of the same architecture, and a KVM RISC-V guest starts in VS-mode
with the host kernel holding M-mode, so a gate that owns M-mode cannot run
under it on any host. The harness records `qemu-system-riscv64 -accel help`
with every trial. KVM is not used for either side.

## Arms

| Arm | What runs in the machine | How it gets there |
|---|---|---|
| `positron` | The RV64 gate in M-mode on hart 0, `recipes/virtio-net` on hart 1, `workloads/http` on hart 2, flat physical memory, no page tables | `-bios none -kernel gate.elf`; the host operator (`bench/m2_service.py` over the gate port) reads the device tree, pokes the two images and the rings, routes the interrupt and starts the harts |
| `linux` | OpenSBI 1.6, the pinned Debian 6.12.86 RISC-V kernel, four modules, the freestanding `epoll` PID 1 from `bench/linux/server.c` | QEMU loads firmware, kernel and initramfs. Unchanged from M2, including the kernel command line |
| `linux-tuned` | The same firmware, kernel and modules with a second freestanding PID 1 and a different command line | QEMU loads firmware, kernel and a second initramfs |

The machine is the same for all three: `-M virt -cpu rv64 -smp 4 -m 1024M`,
one `virtio-net-device` on a socket netdev with the same MAC, the same
static address `10.0.2.15/24`, and the same byte-exact response.

### The tuned arm

Candidate tunings. Each is applied only if it works on the pinned kernel,
shown by the guest printing the setting back on its console or by the
effect being visible in the console log.

1. Command line: `quiet` and no `earlycon`, so the kernel does not print
   its boot log through the emulated console. Affects boot time only.
2. Server: a non-blocking `accept4`/`read` spin loop in place of `epoll`,
   so no request waits for the scheduler to wake the server. This is the
   same choice the POSITRON cargo makes.
3. Server pinned to one hart with `sched_setaffinity`, with that hart
   isolated from the scheduler by `isolcpus=`, and `nohz_full=`/`rcu_nocbs=`
   if the kernel was built with them.
4. Interrupt affinity for the NIC set through
   `/proc/irq/default_smp_affinity` before the driver loads: either the
   server's hart (run to completion on one hart) or a different hart.
5. Keeping the interrupt hart out of `wfi`: `nohlt` if the kernel accepts
   it, otherwise a second spinning thread on that hart.
6. Kernel busy polling: `net.core.busy_poll`/`busy_read`, with the `epoll`
   server.
7. Sending the response with `MSG_MORE` before `close`, so the FIN rides on
   the data segment and one fewer frame crosses the wire.

Not available: a rebuilt kernel with a minimal configuration or built-in
drivers. The baseline pins a binary Debian kernel, and this host has no
RISC-V kernel toolchain or kernel source. The tuned arm is therefore
"tuned use of a generic kernel", which is weaker than a purpose-built
kernel.

Selection. Calibration boots of candidate combinations are made with the
Linux arms only, through the same harness. The tuned arm is the combination
whose functional checks pass and whose median, over three calibration
boots, of the per-boot p50 on the sequential workload is lowest. CPU is not
a selection criterion, because the untuned arm stays in the comparison as
the low-CPU configuration. POSITRON's numbers are not consulted for the
selection. The chosen combination and the calibration data are recorded in
an amendment before the first scored trial.

## Workloads

Both run in every trial, in this order, on the same boot.

- **W1, sequential.** The M2 workload: one HTTP/1.1 connection at a time,
  each opened as soon as the previous one has closed. 20 warm-up
  connections that are not scored, then 500 scored.
- **W2, paced.** One connection every 10 ms on a fixed schedule: request
  *i* is sent at *t₀ + i·10 ms*, or immediately if the previous one has not
  finished. 200 scored connections. The machine is idle for most of each
  period. M2 had no workload with idle time.

Keep-alive and a larger response were considered and are not possible
without changing `workloads/http`, which closes after one fixed 19-byte
reply. This experiment measures the world as built and does not alter it.

Latency is taken on the client's clock, `time.perf_counter_ns`, from
sending the SYN to receiving the last byte of the response.

## Overhead metrics

Per trial and workload, from every retained sample:

| Metric | Definition | Role |
|---|---|---|
| p50 latency | nearest-rank median of the scored requests | primary |
| p99 latency | nearest-rank 99th percentile of the scored requests | primary |
| CPU per request | scheduled CPU time of all QEMU threads over the window (`/proc/<pid>/task/*/schedstat`), divided by requests | primary |
| mean, p95, maximum latency | same samples | reported |
| wire bytes and frames per request | Ethernet frames in each direction counted by the client | reported |

Per trial:

| Metric | Definition | Role |
|---|---|---|
| boot to first reply | from just before the QEMU process is started to the last byte of the first response, on the client's clock; for POSITRON this includes the operator's construction | reported |
| guest RAM touched | resident bytes of QEMU's guest-RAM mapping (`/proc/<pid>/smaps`) after W2 | reported |
| QEMU peak resident set | `VmHWM` after W2 | reported |

The three primary metrics are the per-request costs that M2 and the review
argued about. Boot time and memory are consequences of image size, which
the simplicity count already scores, so they are reported with the same
statistics and do not enter the overhead decision.

## Simplicity metrics

Counted for each arm under two accountings, following the distinctions in
[`TRUSTED-BASE.md`](../results/TRUSTED-BASE.md):

- **machine**: code loaded into the emulated machine.
- **machine + construction**: the above plus host software that only this
  arm needs between starting QEMU and the first reply. For POSITRON that is
  the Python operator and the interpreter under it. Software both arms need
  (QEMU, the host kernel, the measuring client and its interpreter) is
  listed in the bill of dependencies and not counted for either. Software
  needed only to build the images (compilers, linkers, build scripts) is
  listed separately as build-time and not counted.

Host software needed by the POSITRON arm while it is serving requests is
counted separately from construction: the harness records the number of
operator commands during the measured windows, and a non-zero count is
reported as a run-time dependency.

| Metric | Counting rule | Role |
|---|---|---|
| S1 loaded bytes | Bytes of program image placed in guest memory: for an ELF, the sum of `PT_LOAD` file sizes; for the flat kernel image, the decompressed image file; for firmware, the binary file; for a kernel module, the sum of its `SHF_ALLOC` non-`NOBITS` section sizes. Device trees and zero-filled memory are not counted. Under machine + construction, add the source bytes of every repository Python module the arm's bring-up imports, the bytes of every standard-library module file it imports, and the interpreter executable and its mapped shared objects | primary, both accountings |
| S2 executed bytes | Distinct guest instruction bytes that QEMU translates from reset through 20 warm-up and 20 further requests of each workload, taken from a separate instrumented boot with `-d in_asm`, deduplicated by privilege level and address. Under TCG an instruction is translated when it is first fetched for execution | primary, machine accounting only; the host side is not instrumented |
| components | (a) separately loaded images; (b) distinct upstream projects with code in those images, where the kernel and its modules are one project, each third-party crate is one, and the Rust core library is one | reported, both counts |
| source lines | `tools/kloc.py` rule (no blank lines, comments or test-only code) over every source file compiled into a loaded image | reported; counted for POSITRON including third-party crates, and for `server.c`; the kernel, module and OpenSBI sources are not on this host and are not counted |

The component count is reported and not thresholded. Its two units point
in opposite directions by construction: a monolithic kernel is one project
and many images, and a Rust program with dependencies is few images and
several projects. Neither unit is commensurable across the arms.

## Sample sizes, order and pinning

- 30 blocks. A block is one fresh boot of each of the three arms. 90 scored
  trials if none is repeated.
- The order of the arms inside each block is a permutation drawn from
  Python's `random.Random(20261216)`, one `shuffle` of
  `["positron", "linux", "linux-tuned"]` per block in block order. No arm
  runs all of its trials first.
- QEMU is started under `taskset -c 6-10` and the client process under
  `taskset -c 11`. CPUs 4 to 11 on this host are efficiency cores of one
  type; the two performance cores and the two low-power cores are not
  used. The harness records the affinity it reads back from `/proc`.
- Every trial records the QEMU version, the accelerator list, the load
  average, per-CPU busy time on the reserved CPUs and the command line.
- Every per-request sample of every trial, valid or not, is kept.

## Invalid, failed and repeated trials

Other emulators run on this host. Before each trial the harness waits until
the reserved CPUs are less than 5% busy over a 0.5 s sample, for at most
120 s, and records the wait.

A trial is **invalid** when, for the boot phase or either scored window,

- foreign CPU time on the reserved CPUs exceeds 10% of the window, where
  foreign time is the busy time of CPUs 6 to 11 from `/proc/stat` minus the
  scheduled time of the QEMU and client processes; or
- the client process waited on a run queue for more than 2% of the window
  (`schedstat` field 2).

The 120 s wait expiring also makes the trial invalid. Nothing else does.

A trial is **failed** when the arm did not produce a byte-exact response to
every request, QEMU exited, or a step timed out. Validity is judged first:
a trial that is both is invalid.

An invalid trial is repeated at the end of its block, at most twice per arm
per block. A failed trial is not repeated. A block is **complete** when it
holds one valid, successful trial of each arm. Invalid and failed trials
are published with the rest and are never scored.

## Statistics

For a primary overhead metric, workload and Linux arm *L*, each complete
block gives one ratio: POSITRON's per-boot value divided by *L*'s. The
summary is the geometric mean of the block ratios. Its interval is a 95%
percentile bootstrap over blocks: 10,000 resamples with replacement, drawn
with `random.Random(3)`. No correction for multiple comparisons is made.
The decisive verdicts below are conjunctions, so chance alone makes them
harder to reach; a single chance "better" can block "fires".

Each comparison is classed as

- **better** if the interval's upper end is below 1;
- **worse** if its lower end is above 1;
- otherwise **no resolved difference**, with two flags: *excludes a benefit*
  if the lower end is at least 1/1.05, and *excludes a cost* if the upper
  end is at most 1.05.

Per-arm distributions are published as the per-boot values with their
median, minimum, maximum and quartiles across boots.

## Decision rule

Overhead and simplicity are decided separately.

### Overhead

Six comparisons per Linux arm: p50, p99 and CPU per request, on W1 and W2.

- **Criterion 3 fires on overhead** if, against at least one Linux arm, no
  comparison is *better* and every comparison is *worse* or *excludes a
  benefit*. That arm is then a fixed mechanism POSITRON shows no benefit
  over.
- **Does not fire on overhead** if, against every Linux arm and on each
  workload, at least one comparison is *better* and every other one
  *excludes a cost*.
- **Undetermined** otherwise, with one of two labels. *Trade-off*: against
  the arm that comes closest to firing, some comparisons are better and
  some are worse. *Unresolved*: the intervals do not settle it.
- **Undetermined** also if fewer than 24 blocks are complete or any
  comparison has no data.

### Simplicity

Three comparisons per Linux arm: S1 under each accounting and S2. Each is
the POSITRON count divided by the Linux count. A comparison is *better* at
0.5 or below and *worse* at 2 or above. The factor of two is meant to
exceed any reasonable disagreement about the counting rules.

- **Fires on simplicity** if, against at least one Linux arm, no comparison
  is *better*.
- **Does not fire on simplicity** if, against every Linux arm, all three
  are *better*.
- **Undetermined** otherwise (the accountings disagree), or if any count is
  missing.

### Criterion 3 as written

The criterion fires only when the worlds beat the fixed mechanism in
neither respect. So it **fires** if it fires on both, **does not fire** if
it does not fire on at least one, and is **undetermined** otherwise. The
report states the two separate verdicts first. If POSITRON loses on
overhead, the report's first paragraph says so whatever the combined
verdict is.

## What may be amended before the scored run

Calibration runs are needed to build the harness, choose the tuned arm and
check that the invalid-trial bounds are above the noise of the accounting.
They are published as calibration and never scored. Amendments made before
the first scored trial may fix: the tuned arm's configuration, by the
selection rule above; the two invalid-trial bounds and the pre-trial wait,
if calibration on a quiet host shows the accounting noise exceeds them;
the reserved CPUs; sample sizes, for feasibility; and a measurement method
that turns out not to work, with the reason. The metrics, their roles, the
statistics and the decision rule are not amended. After the first scored
trial nothing is amended except to record a deviation that happened.

## Amendments

None yet.
