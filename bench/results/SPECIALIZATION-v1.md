# Specialization benchmark v1

Date: 2026-12-16

This scores [falsification criterion 3](../../DESIGN.md#13-falsification-criteria)
under a rule [declared before the run](../../bench/specialization/PREDECLARATION.md).
The verdicts are **overhead: undetermined (trade-off)**, **simplicity:
undetermined (the accountings disagree)** and **criterion 3 as written:
undetermined**. The criterion did not fire, and this result does not clear
it either.

The thresholds behind those verdicts, including the factor of two for
size, were chosen by this benchmark's author before the run so that the
numbers could not be read to taste afterwards. The project's owner did not
set them and they are not project requirements. Read the measurements as a
guide to what to build next; the system is an experiment in progress.

POSITRON loses one overhead comparison outright. At 100 requests a second
it used 12.79× [12.28, 13.30] the host CPU per request of the untuned Linux
guest: 29.8 ms against 2.3 ms. The POSITRON machine holds about three host
CPUs whether or not a request is in flight, because its network owner and
its server poll in spin loops; Linux idles. On the other eleven primary
comparisons POSITRON was better. Its sequential p50 latency was
0.29× [0.28, 0.30] of untuned Linux and 0.32× [0.31, 0.34] of tuned Linux.
Under emulation that latency gap may say more about how many guest
instructions each path costs than about hardware.

On simplicity POSITRON loads 57,116 bytes of program into the machine
against 31,555,966 for Linux, a ratio of 0.0018. That count leaves out the
Python operator that builds the POSITRON world from the host. With the
operator and its interpreter counted the ratio is 0.70, which is not the
factor of two the rule asks for. The Linux arms need no host software to
reach their first reply. POSITRON also stops serving ten seconds after its
operator goes silent.

Both Linux arms use a generic Debian kernel that was not rebuilt, everything
ran under QEMU's TCG emulator on one shared host, and the service is one
19-byte HTTP reply. [What this does not show](#what-this-does-not-show)
lists the limits.

## Decision

- overhead: **undetermined** (trade-off)
  - against linux: better on ['paced/p50_ns', 'paced/p99_ns', 'sequential/cpu_ns_per_request', 'sequential/p50_ns', 'sequential/p99_ns'], worse on ['paced/cpu_ns_per_request'], unresolved on nothing
- simplicity: **undetermined** (the accountings disagree)
  - against linux: at or below 0.5 on ['loaded_bytes_machine', 'executed_bytes_machine'], not on ['loaded_bytes_machine_construction']
  - against linux-tuned: at or below 0.5 on ['loaded_bytes_machine', 'executed_bytes_machine'], not on ['loaded_bytes_machine_construction']
- criterion 3 as written: **undetermined**

The rule, in short. Overhead: six primary comparisons per Linux arm (p50,
p99 and host CPU per request, on two workloads), each the geometric mean of
per-block ratios with a 95% bootstrap interval. The criterion fires on
overhead if against some Linux arm nothing is better; it does not fire if
against every arm each workload has a better comparison and no resolved
cost; anything else is undetermined. Simplicity: three byte counts, better
at half or less; it does not fire only if all three are better against
every arm. Criterion 3 fires only if both fire.

## What was run

Three arms on the same machine, `qemu-system-riscv64 -M virt -cpu rv64 -smp 4
-m 1024M` with one `virtio-net-device` on a socket netdev, the same MAC and
address, the same raw Ethernet client and the same byte-exact response:

| Arm | In the machine |
|---|---|
| `positron` | the gate in M-mode on hart 0, `recipes/virtio-net` on hart 1, `workloads/http` on hart 2, built by the host operator over the gate port |
| `linux` | OpenSBI 1.6, the pinned Debian 6.12.86 kernel, four modules and the `epoll` PID 1 of M2, with M2's command line |
| `linux-tuned` | the same firmware, kernel and modules, a spin-loop PID 1 and `console=ttyS0 rdinit=/server panic=-1 quiet nohlt positron.tune=s` |

Each trial is one fresh boot: 20 warm-up connections, then 500 sequential
connections, then 200 connections paced one every 10 ms. A block is one trial
of each arm in an order drawn from `random.Random(20261216)`.

**Execution mode.** TCG for every arm. This QEMU lists `tcg` as its only
accelerator for RISC-V, and the host is x86-64. KVM would not be possible
for the POSITRON arm on a RISC-V host either: a KVM guest starts in
VS-mode, and the gate needs M-mode. No arm was run under a different mode.

**Pinning.** QEMU under `taskset -c 6-10` and the client under
`taskset -c 11`, efficiency cores of one type. Every trial records the
affinity it read back, the QEMU version and digest, the load average and the
busy time of the reserved CPUs.

## Trials

193 trials were run in 37 blocks between 11:28Z and 13:28Z. 30 blocks are
complete, which is the number the predeclaration asks for. The run started
at commit `eea6c33` and its last three blocks ran at `3f6b1a5`; see the
deviation below.

| Arm | valid | invalid | failed | unknown |
|---|---:|---:|---:|---:|
| `positron` | 31 | 38 | 0 | 0 |
| `linux` | 33 | 23 | 0 | 0 |
| `linux-tuned` | 33 | 35 | 0 | 0 |

No trial failed. Every invalid trial is published and none is scored. The
reasons, counted once per trial and window:

| Reason | count |
|---|---:|
| sequential: client waited a share of the window on a run queue | 60 |
| paced: foreign CPU a share of the reserved CPUs | 54 |
| sequential: foreign CPU a share of the reserved CPUs | 50 |
| boot: foreign CPU a share of the reserved CPUs | 46 |
| paced: client waited a share of the window on a run queue | 39 |
| reserved CPUs stayed busy for the whole pre-trial wait | 20 |
| host affinity was changed by the operator during the trial | 10 |
| boot: client waited a share of the window on a run queue | 1 |

The host was shared. Until 13:16Z other emulators and test suites ran
unpinned on the reserved CPUs, and most trials of that period were invalid
under the predeclared bounds (foreign CPU above 10% of a window, or the
client waiting on a run queue for more than 2% of it). The bounds were not
loosened. The arms differ in how often they were invalid, so validity was
not independent of the arm: the arms that hold more host CPUs were disturbed
more often. A trial is only scored when its own windows were quiet, but this
is a selection the design did not randomize.

**Deviation: ten trials excluded.** At 13:17:21Z a mistaken command from the
coordinating session that supervises this work changed the CPU affinity of
many host processes; it was undone by about 13:18:25Z, which does not put a
self-pinned emulator back on its CPUs. The 10 trials running between
13:17:15Z and 13:18:30Z were listed from their timestamps before their
values were looked at. They are treated as invalid with the reason "host
affinity was changed by the operator during the trial", and blocks 15, 16
and 17 were replaced by later blocks of the same schedule. They are in the
invalid counts above and in
[`exclusions.json`](specialization-v1/exclusions.json). This is not in the
predeclared rule; it is recorded there as deviation 1.

## Per-arm distributions

Median of the per-boot values, with [minimum, lower quartile, upper quartile, maximum] across boots.

| Metric | unit | `positron` | `linux` | `linux-tuned` |
|---|---|---|---|---|
| sequential/p50_ns | ms | 0.165 [0.157, 0.163, 0.169, 0.178] | 0.569 [0.513, 0.551, 0.588, 0.645] | 0.480 [0.422, 0.458, 0.585, 0.620] |
| sequential/p99_ns | ms | 0.224 [0.177, 0.210, 0.259, 0.426] | 0.905 [0.696, 0.826, 0.983, 1.559] | 1.093 [0.629, 0.901, 1.935, 3.811] |
| sequential/cpu_ns_per_request | ms | 0.561 [0.527, 0.545, 0.586, 0.660] | 1.174 [0.942, 1.138, 1.214, 1.313] | 3.096 [2.682, 2.863, 3.738, 4.230] |
| sequential/mean_ns | ms | 0.169 [0.158, 0.166, 0.176, 0.188] | 0.590 [0.528, 0.572, 0.620, 0.688] | 0.552 [0.465, 0.511, 0.626, 0.703] |
| sequential/p95_ns | ms | 0.183 [0.166, 0.176, 0.194, 0.223] | 0.726 [0.615, 0.704, 0.755, 0.923] | 0.715 [0.528, 0.604, 0.838, 1.009] |
| sequential/max_ns | ms | 0.508 [0.277, 0.406, 0.587, 4.760] | 1.478 [0.884, 1.173, 2.624, 4.184] | 6.951 [1.029, 4.843, 8.403, 16.642] |
| sequential/wire_bytes_per_request | bytes | 520.000 [520.000, 520.000, 520.000, 520.000] | 682.000 [682.000, 682.000, 682.000, 682.000] | 682.000 [682.000, 682.000, 682.000, 682.000] |
| sequential/wire_frames_per_request | frames | 7.000 [7.000, 7.000, 7.000, 7.000] | 10.000 [10.000, 10.000, 10.000, 10.000] | 10.000 [10.000, 10.000, 10.000, 10.000] |
| paced/p50_ns | ms | 0.297 [0.241, 0.279, 0.371, 0.485] | 1.097 [0.918, 1.013, 1.171, 1.434] | 0.805 [0.604, 0.723, 0.855, 1.028] |
| paced/p99_ns | ms | 0.748 [0.553, 0.685, 0.884, 6.353] | 2.019 [1.566, 1.834, 2.272, 4.357] | 5.072 [1.835, 3.782, 6.699, 10.564] |
| paced/cpu_ns_per_request | ms | 29.828 [29.181, 29.803, 29.850, 29.888] | 2.294 [1.912, 2.154, 2.505, 3.021] | 40.119 [39.932, 40.103, 40.138, 40.190] |
| paced/mean_ns | ms | 0.352 [0.279, 0.329, 0.398, 0.792] | 1.145 [0.940, 1.080, 1.243, 1.440] | 1.006 [0.813, 0.913, 1.115, 1.546] |
| paced/p95_ns | ms | 0.606 [0.442, 0.564, 0.685, 4.516] | 1.589 [1.170, 1.485, 1.800, 2.471] | 1.827 [1.008, 1.490, 2.388, 4.309] |
| paced/max_ns | ms | 1.301 [0.590, 0.758, 3.544, 8.279] | 2.935 [1.787, 2.279, 4.271, 6.450] | 7.684 [1.977, 5.898, 10.898, 18.121] |
| paced/wire_bytes_per_request | bytes | 520.000 [520.000, 520.000, 520.000, 520.000] | 683.330 [683.330, 683.330, 684.130, 684.580] | 683.330 [683.330, 683.330, 684.130, 684.580] |
| paced/wire_frames_per_request | frames | 7.000 [7.000, 7.000, 7.000, 7.000] | 10.015 [10.015, 10.015, 10.025, 10.030] | 10.015 [10.015, 10.015, 10.025, 10.030] |
| boot_to_first_reply_ns | s | 1.917 [1.836, 1.876, 1.984, 2.070] | 2.137 [2.046, 2.086, 2.223, 2.415] | 2.160 [2.083, 2.114, 2.361, 2.552] |
| guest_ram_bytes | MiB | 10.000 [10.000, 10.000, 10.000, 10.000] | 114.000 [108.000, 112.000, 116.000, 118.000] | 120.000 [114.000, 118.000, 122.000, 128.000] |
| qemu_peak_rss_bytes | MiB | 65.004 [62.934, 64.887, 65.117, 65.191] | 241.629 [235.402, 241.266, 243.812, 247.426] | 249.383 [243.066, 247.188, 251.578, 257.668] |

## POSITRON over each Linux arm

Geometric mean of the per-block ratios with its 95% bootstrap interval. Below 1 means POSITRON's value is smaller.

| Metric | role | over `linux` | over `linux-tuned` |
|---|---|---|---|
| sequential/p50_ns | primary | 0.290 [0.285, 0.296] better | 0.325 [0.312, 0.338] better |
| sequential/p99_ns | primary | 0.259 [0.237, 0.282] better | 0.178 [0.152, 0.209] better |
| sequential/cpu_ns_per_request | primary | 0.485 [0.474, 0.499] better | 0.173 [0.166, 0.181] better |
| sequential/mean_ns | reported | 0.286 [0.280, 0.293] better | 0.301 [0.290, 0.312] better |
| sequential/p95_ns | reported | 0.256 [0.247, 0.265] better | 0.260 [0.245, 0.276] better |
| sequential/max_ns | reported | 0.358 [0.266, 0.492] better | 0.097 [0.074, 0.130] better |
| sequential/wire_bytes_per_request | reported | 0.762 [0.762, 0.762] better | 0.762 [0.762, 0.762] better |
| sequential/wire_frames_per_request | reported | 0.700 [0.700, 0.700] better | 0.700 [0.700, 0.700] better |
| paced/p50_ns | primary | 0.290 [0.268, 0.315] better | 0.398 [0.366, 0.435] better |
| paced/p99_ns | primary | 0.424 [0.363, 0.512] better | 0.180 [0.147, 0.221] better |
| paced/cpu_ns_per_request | primary | 12.794 [12.280, 13.302] worse | 0.743 [0.742, 0.744] better |
| paced/mean_ns | reported | 0.322 [0.300, 0.346] better | 0.358 [0.334, 0.386] better |
| paced/p95_ns | reported | 0.390 [0.350, 0.447] better | 0.331 [0.289, 0.382] better |
| paced/max_ns | reported | 0.506 [0.383, 0.673] better | 0.215 [0.160, 0.295] better |
| paced/wire_bytes_per_request | reported | 0.761 [0.761, 0.761] better | 0.761 [0.760, 0.761] better |
| paced/wire_frames_per_request | reported | 0.699 [0.699, 0.699] better | 0.699 [0.698, 0.699] better |
| boot_to_first_reply_ns | reported | 0.894 [0.882, 0.905] better | 0.865 [0.850, 0.879] better |
| guest_ram_bytes | reported | 0.088 [0.087, 0.089] better | 0.083 [0.082, 0.084] better |
| qemu_peak_rss_bytes | reported | 0.267 [0.266, 0.269] better | 0.260 [0.259, 0.261] better |

Median number of host CPUs held over the window, across the arm's valid trials, summed over the threads of each name. Reported only.

| Arm | window | `qemu-system-ris` |
|---|---|---:|
| `positron` | sequential | 2.48 |
| `positron` | paced | 2.98 |
| `linux` | sequential | 1.46 |
| `linux` | paced | 0.23 |
| `linux-tuned` | sequential | 4.08 |
| `linux-tuned` | paced | 4.01 |

This QEMU does not name its hart threads, so the table has one column for
the whole emulator. The `positron` arm holds about three host CPUs in both
windows and the tuned Linux arm four, because `nohlt` keeps every hart out
of `wfi`. Untuned Linux holds a fraction of one CPU at the paced rate. That
is the whole of the paced CPU result: at 100 requests a second an arm's CPU
per request is mostly its idle cost. Which POSITRON harts account for the
three CPUs was not measured.

Wire frames per request are 7 for POSITRON and 10 for Linux. The client is
the same; the two TCP stacks acknowledge and close differently. Fewer frames
may be part of why POSITRON's latency is lower. How much was not separated.

## Simplicity

### Simplicity counts

| Count | `positron` | `linux` | `linux-tuned` | POSITRON / `linux` | POSITRON / `linux-tuned` |
|---|---:|---:|---:|---:|---:|
| loaded_bytes_machine | 57,116 | 31,555,966 | 31,560,248 | 0.0018 | 0.0018 |
| loaded_bytes_machine_construction | 22,190,021 | 31,555,966 | 31,560,248 | 0.7032 | 0.7031 |
| executed_bytes_machine | 19,926 | 1,275,016 | 1,276,538 | 0.0156 | 0.0156 |
| components: loaded_images (reported) | 3 | 7 | 7 | | |
| components: upstream_projects (reported) | 10 | 3 | 3 | | |

### Loaded images

| Arm | Image | Project | Rule | Loaded bytes | File bytes |
|---|---|---|---|---:|---:|
| `positron` | gate | this repository | ELF PT_LOAD file bytes | 32,768 | 83,512 |
| `positron` | virtio-net | this repository | ELF PT_LOAD file bytes | 3,022 | 25,544 |
| `positron` | http | this repository plus linked crates | ELF PT_LOAD file bytes | 21,326 | 60,064 |
| `linux` | OpenSBI fw_dynamic | OpenSBI | firmware binary file | 273,472 | 273,472 |
| `linux` | Linux kernel Image | Linux | flat image file (not compressed) | 31,172,608 | 31,172,608 |
| `linux` | modules/failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 5,663 | 53,390 |
| `linux` | modules/net_failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 12,041 | 107,320 |
| `linux` | modules/virtio_mmio.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 10,402 | 106,320 |
| `linux` | modules/virtio_net.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 79,712 | 928,584 |
| `linux` | /server (PID 1) | this repository | ELF PT_LOAD file bytes | 2,068 | 7,112 |
| `linux-tuned` | OpenSBI fw_dynamic | OpenSBI | firmware binary file | 273,472 | 273,472 |
| `linux-tuned` | Linux kernel Image | Linux | flat image file (not compressed) | 31,172,608 | 31,172,608 |
| `linux-tuned` | modules/failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 5,663 | 53,390 |
| `linux-tuned` | modules/net_failover.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 12,041 | 107,320 |
| `linux-tuned` | modules/virtio_mmio.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 10,402 | 106,320 |
| `linux-tuned` | modules/virtio_net.ko | Linux | SHF_ALLOC non-NOBITS section bytes | 79,712 | 928,584 |
| `linux-tuned` | /server (PID 1) | this repository | ELF PT_LOAD file bytes | 6,350 | 13,576 |

### Executed instruction bytes by region

| Arm | Region | Distinct instruction bytes |
|---|---|---:|
| `positron` | gate | 7,176 |
| `positron` | http | 11,098 |
| `positron` | reset ROM | 24 |
| `positron` | virtio-net | 1,628 |
| `positron` | **total** (6,554 instructions) | **19,926** |
| `linux` | OpenSBI (M-mode, physical) | 45,100 |
| `linux` | kernel before paging (physical) | 6,286 |
| `linux` | kernel image | 1,209,602 |
| `linux` | kernel modules | 12,464 |
| `linux` | reset ROM | 24 |
| `linux` | user: /server | 1,540 |
| `linux` | **total** (433,330 instructions) | **1,275,016** |
| `linux-tuned` | OpenSBI (M-mode, physical) | 44,644 |
| `linux-tuned` | kernel before paging (physical) | 6,290 |
| `linux-tuned` | kernel image | 1,210,068 |
| `linux-tuned` | kernel modules | 12,476 |
| `linux-tuned` | reset ROM | 24 |
| `linux-tuned` | user: /server | 3,036 |
| `linux-tuned` | **total** (434,139 instructions) | **1,276,538** |

### Host software the POSITRON bring-up loads

| Part | Bytes |
|---|---:|
| 27 repository Python modules (source) | 369,428 |
| 98 standard-library modules (source) | 2,623,575 |
| 3 other Python modules (source) | 15,806 |
| CPython 3.14.4 executable and 13 mapped shared objects | 19,124,096 |
| **total** | **22,132,905** |

### Source lines (reported, not scored)

| Component | Project | Counted lines | Note |
|---|---|---:|---|
| gate | this repository | 3,339 | gate/src |
| virtio-net | this repository | 691 | recipes/virtio-net/src |
| http | this repository | 354 | workloads/http/src |
| bitflags 1.3.2 | crate bitflags | 404 | whole crate source; features compiled out are still counted |
| byteorder 1.5.0 | crate byteorder | 1,089 | whole crate source; features compiled out are still counted |
| cfg-if 1.0.4 | crate cfg-if | 46 | whole crate source; features compiled out are still counted |
| hash32 0.3.1 | crate hash32 | 248 | whole crate source; features compiled out are still counted |
| heapless 0.9.3 | crate heapless | 7,829 | whole crate source; features compiled out are still counted |
| managed 0.8.0 | crate managed | 792 | whole crate source; features compiled out are still counted |
| smoltcp 0.13.1 | crate smoltcp | 35,071 | whole crate source; features compiled out are still counted |
| stable_deref_trait 1.2.1 | crate stable_deref_trait | 68 | whole crate source; features compiled out are still counted |
| Rust core and compiler_builtins | Rust standard library | not counted | linked into each image; not counted |

The three scored counts point in different directions, which is why the
verdict is undetermined. In the machine POSITRON is about 552 times smaller
by loaded bytes and 64 times smaller by executed bytes. Its construction,
though, is a host program: 22,132,905 bytes of interpreter, shared objects
and Python modules, against none for Linux. The
component counts are reported and not scored, and they disagree with each
other by construction: POSITRON is 3 loaded images from 10 upstream
projects, Linux is 7 images from 3.

## Bill of dependencies

What each arm needs, split by when it is needed. Software in the first two
groups is counted by the simplicity metrics; the rest is listed and not
counted, as the predeclaration says.

### `positron`

| When | What | Identity |
|---|---|---|
| In the machine | gate, M-mode, hart 0 | this repository, `gate/src`, 3,339 counted lines; image digest in `simplicity.json` |
| In the machine | `recipes/virtio-net`, S-mode, hart 1 | this repository, 691 lines |
| In the machine | `workloads/http`, S-mode, hart 2 | this repository, 354 lines, linked with smoltcp 0.13.1, heapless 0.9.3, byteorder 1.5.0, managed 0.8.0, bitflags 1.3.2, hash32 0.3.1, stable_deref_trait and cfg-if from crates.io, and the Rust core library |
| In the machine | QEMU's reset vector and generated device tree | part of QEMU; 24 bytes of the reset vector are executed |
| Host, from QEMU start to the first reply | the operator: CPython 3.14.4 with 13 shared objects, 98 standard-library modules, 27 repository modules (`harness/` and `bench/m2_service.py`) | listed by file in `simplicity.json` |
| Host, while serving | no operator command during either measured window; a frame from the operator at least every 10 s, or the gate parks every hart | see "Operator silence" |
| Build time | rustc and cargo 1.97.1 with `llvm-tools`, the crates.io registry, `./positron build` | `rust-toolchain.toml`, the `Cargo.lock` files and the committed image sidecars |

### `linux` and `linux-tuned`

| When | What | Identity |
|---|---|---|
| In the machine | OpenSBI 1.6, M-mode | Debian `opensbi_1.6-1`, sha256 `8f34d231…` |
| In the machine | Linux 6.12.86 `Image`, S-mode | Debian 13 installer kernel `6.12.86+deb13-riscv64`, sha256 `6ee827a2…` |
| In the machine | modules `failover`, `net_failover`, `virtio_net`, `virtio_mmio` | from the same Debian installer initramfs |
| In the machine | PID 1: `bench/linux/server.c` (339 lines) or `bench/linux/server_tuned.c` (549 lines) | built here; digests in every `trial.json` |
| In the machine | QEMU's reset vector and generated device tree | part of QEMU |
| Host, from QEMU start to the first reply | nothing beyond QEMU loading the three files | |
| Host, while serving | nothing | |
| Build time | clang 21.1.8 and `rust-lld`, `bench/linux/build.py` under Python, `xz` and `dpkg-deb`, the Debian snapshot of 2026-07-07 | pinned digests in `bench/linux/build.py` |

### All arms

| What | Identity |
|---|---|
| Emulator | `qemu-system-riscv64` 10.2.1 (Debian 1:10.2.1+ds-1ubuntu3.4), sha256 `e87af3e3…`, TCG, `-M virt -cpu rv64 -smp 4 -m 1024M`, one `virtio-net-device` on a socket netdev |
| Host | Linux 7.0.0-48-generic on an Intel Core Ultra 7 155U, 14 logical CPUs; emulator on CPUs 6 to 10 and client on CPU 11 through `taskset` |
| Client | `bench/rawnet.py` driven by `bench/specialization/trial.py`, CPython 3.14.4: a raw Ethernet and TCP peer on the far end of the netdev socket |

The kernel, module and OpenSBI sources are not on this host. Their lines
are not counted, so there is no source-line total for the Linux arms.

## The tuned arm

The predeclaration listed seven candidate tunings and a selection rule: the
combination with the lowest median sequential p50 over three valid
calibration boots, chosen from Linux boots alone. Ten combinations were
booted, 74 boots in all, and the rule chose the spin-loop server with
`nohlt` at 0.453 ms. The table is in
[amendment 1](../../bench/specialization/PREDECLARATION.md#amendments) and
the records are under `specialization-v1/calibration/`.

Two things limit what the tuned arm shows.

- The choice was a near tie. The spin loop without `nohlt` had a calibration
  p50 of 0.462 ms and used 11.7 ms of host CPU per request at the paced
  rate, against 40 ms for the chosen arm. POSITRON's scored paced CPU is
  between the two. Had the runner-up been chosen, the paced CPU comparison
  against the tuned arm would probably have gone against POSITRON as it does
  against the untuned arm. That comparison was not run.
- The kernel was not rebuilt. A minimal configuration, built-in drivers or a
  unikernel were not possible on this host, so the tuned arm is tuned use of
  a generic kernel. It is not "the best fixed mechanism" of the criterion.

## Operator silence

No operator command crossed the gate port during any measured window. That
does not make the service independent of the host. In an unscored boot with
the paced window lengthened to 1500 requests, the service answered 990 and
then stopped: the gate parks every hart after 100 silent ticks of 100 ms.
The record is `specialization-v1/unscored/operator-silence/trial.json`; that boot ran on CPUs 0 to 3, outside the scored pinning. The
scored windows end a few seconds after the last operator frame and never
reach this. A Linux guest has no equivalent dependency. The simplicity
counts score host software needed up to the first reply; software needed
to keep serving is this paragraph and is not in a scored count.

## Deviations from the predeclaration

All are recorded in the predeclaration's amendment section with their
reasons. Amendment 1 was committed before the first scored trial.

- The tuned arm's configuration, fixed by calibration (amendment 1.1).
- An invalid trial was repeated up to five times and the schedule ran past
  block 30 until 30 blocks were complete, with a 10 s quiet-host wait before
  each block (amendment 1.2). The stopping test reads validity only.
- Executed bytes are deduplicated by address, because this QEMU's log
  carries no privilege level (amendment 1.3).
- Ten trials were excluded for a host event caused by the coordinating
  session, after the run had started (deviation 1). The scorer changed
  between the commit that started the run and the one that finished it; the
  trial runner, the arms and the images did not.
- The author had seen unscored development numbers for all three arms
  before writing amendment 1.

## Against the M2 numbers

[M2's comparison](M2-exit.md#controlled-comparison) had POSITRON at 0.802 ms
p50 and Linux at 0.712 ms in one run each. Here the medians across boots are
0.165 ms for POSITRON and 0.569 ms for untuned Linux. Between the
two runs QEMU went from 10.1.0 to 10.2.1, the emulator and client were
pinned, and the gate and the service changed in a number of commits. Which
of these moved POSITRON's latency was not investigated. The M2 numbers are
not changed by this report.

## What this does not show

- **Emulation only.** Every number comes from QEMU TCG. Latency under TCG
  follows the count of emulated instructions and the cost of waking an idle
  hart's host thread. Neither is a hardware cost. No physical board was
  measured.
- **One host**, shared with other work, and one QEMU version.
- **One workload family.** One connection per request and a fixed 19-byte
  reply, sequential or paced. No keep-alive, no concurrency, no larger
  payloads, no load near saturation.
- **Linux is the only fixed mechanism.** No microkernel or unikernel arm,
  and no rebuilt kernel.
- **Idle cost is a design choice in both directions.** POSITRON's cargo
  spins; an interrupt-driven cargo was not built or measured.
- **Source lines for Linux and OpenSBI** were not counted, so the
  simplicity verdict rests on bytes.
- **Host construction software** is counted by file size, which is crude:
  it charges POSITRON for an interpreter and standard library of which the
  operator uses a small part.
- **No correction for multiple comparisons**, as declared.

## Reproduce

```sh
./positron build
python3 bench/linux/build.py --tuned
python3 -m bench.specialization.run scored --out run/specialization-v1
python3 -m bench.specialization.run simplicity --out run/specialization-v1
python3 -m bench.specialization.run score --out run/specialization-v1
python3 -m unittest tests.test_specialization
```

`./positron bench specialization scored --out run/specialization-v1` is the
same entry point. The scored run needs a host whose CPUs 6 to 11 are quiet;
on a loaded host it waits and repeats, and can take hours. For a new run,
`score` rechecks S2 from the compressed logs and prints its report again
without overwriting a prior score. The tuned arm's selection is
`python3 -m bench.specialization.run tune --out run/tuning`.

## Raw data

[`specialization-v1/`](specialization-v1/) holds `manifest.json` (schedule,
every attempt, its state and reasons, both commits), `score.json`,
`tables.md`, `simplicity.json`, `exclusions.json`, one `trial.json` per
attempt under `trials/` with every latency sample and the host accounting,
the full transcript, port log and console of block 0 as a worked example of
each arm, the instrumented boots' records, the calibration boots, and the
operator-silence boot. In two `verdict.json` files of block 0 the absolute
path of the checkout was replaced by `.` after the run.

**20 December evidence note.** The historical instrumented runs retained
the translation log sizes, hashes and aggregate counts. Their original
`in_asm` logs were deleted after counting. Reusing those counts reproduces
the recorded arithmetic, but S2 cannot be independently counted again.
On this archive the current `score` command still reports overhead,
marks simplicity undetermined and returns nonzero. The published result
is unchanged. Address-only counting was fixed before scoring in amendment
1.3 of the [predeclaration](../specialization/PREDECLARATION.md#amendments).

New instrumented trials record the size and SHA-256 after QEMU exits.
Each trial directory retains `in_asm.log.gz`. Recounting checks that the
decompressed bytes match the trial, the last translation block is complete,
reset and service code are present, and all three groups of 20 requests
received exact replies. The measured address ranges accompany the counts.
The tests include a lost final block, a torn block and an altered total.
A log that already lost whole blocks before the first digest could still
pass. Translation alone cannot establish instruction retirement.
