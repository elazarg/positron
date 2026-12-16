# Where POSITRON fits

POSITRON's most portable idea is to **observe a workload, build a small
local implementation, then change it at a boundary that preserves the
caller's contract**. The privileged gate is the least portable part. A
third part, the power to take control back, depends on which component
can actually stop a device or refuse an effect.

| Target | Useful role | What runs locally | Limit of the evidence |
|---|---|---|---|
| Distributed systems | Independent nodes with coordinated authority transfers | A gate per machine and a recipient that checks ownership | Two emulated nodes survived a lost release message. Restart with lost state remains open. |
| Supercomputers | Adaptive runtime inside an allocation | A compiled placement or packing function per rank, plus a node supervisor where permitted | Four local MPI ranks changed placement twice. No cluster throughput result. |
| IoT | A nearby supervisor programs a device-local reflex | A compact function and a protected recovery path on capable chips | Identical 76-byte functions ran under RV64 and RV32 emulation. The gate still targets RV64. |
| Quantum computers | Classical controller for a hybrid experiment | Timely classical feedback close to a QPU, outer optimization between jobs | A three-qubit simulation used decisions from the emulators. No QPU ran POSITRON. |

The [measurements and commands](bench/results/SYNTHESIS.md) distinguish
the executable experiments from the following deployment proposals.

**Evidence behind the table (label added 2026-12-16).** Each row rests on
one emulated run on one host. None was repeated, and none used hardware of
the class it names. The [experiment index](bench/results/EXPERIMENTS.md#index-of-every-report)
gives the command, raw data and status for the reports cited here. The
gate that this document calls small is 3,307 counted lines for RV64 and
1,388 for x86-64. Every run here was also driven by about 24,000 lines of
host Python and by QEMU or another emulator, which a port to any of these
targets would have to replace or trust. [The trusted-base accounting](bench/results/TRUSTED-BASE.md)
lists them per claim.

## Distributed systems

This is the closest architectural match. Keep authority local to each
node. Coordinate exclusive effects at the resource that accepts them.
For example, two storage nodes can independently change their read
implementations. Moving the right to append requires the destination
to check a durable generation and the last committed sequence.

In the [two-node experiment](bench/results/CONTROL-v0.md#two-node-transfer),
the source retired before sending its release. Losing the frame left
neither node able to commit. A repeated release restored progress on
the destination. Replaying it did not repeat the effect. This trades
availability during uncertainty for one writer. The host mediated the
network and both machines stayed alive.

A deployment with failover needs durable ownership records, authenticated
messages, deduplication and an authority capable of issuing new epochs.
A quorum service could allocate those epochs. The [etcd failure
model](https://etcd.io/docs/v3.6/op-guide/failures/) explains the
availability cost of losing a majority. An old writer could still send
a delayed command. Require the endpoint accepting writes to reject it,
as in the [Chubby sequencer design, section 2.4](https://research.google.com/archive/chubby-osdi06.pdf#page=5).

**Next test.** Crash the old writer after retirement, restart it from
an older snapshot and deliver its delayed write after the new writer
has advanced. Check one durable append history at the receiver. Include
recovery of the operator during the uncertain interval. A second accepted
write at the same sequence falsifies the claim.

## Supercomputers

Start with an application that already redistributes irregular work, such
as particle binning or sparse matrix assembly. Observe the distribution
of keys and the slowest rank at each iteration. Generate routing and
packing functions locally. Coordinate their digests and activation at an
existing collective boundary. MPI requires participants to call
collectives in compatible order [under its correctness
rules](https://www.mpi-forum.org/docs/mpi-4.1/mpi41-report/node172.htm).
Changing a local hashing function out of step can send a perfectly valid
packet to the wrong owner.

The [four-rank experiment](bench/placement.py) compiled the routing
function on each rank's RV64 machine and executed the emitted bytes in
RV32 emulators. MPI carried the actual jobs on the host. The maximum
load fell from 64 jobs to 16 twice. The experiment uses uniform-cost
jobs, full replication of the tiny verification set and a fresh emulator
for each vector batch. A balanced count alone cannot show a speedup.

For a real machine, run inside the site's existing resource allocation.
For example, the [Frontier guide](https://docs.olcf.ornl.gov/systems/frontier_user_guide.html)
describes Slurm placement, accelerator affinity and GPU-aware MPI over
Slingshot. An application operator there could change batching, work
distribution or buffer placement. Taking over the site scheduler or
owning the NIC would require different authority. Device completion
also has machine-specific meaning. For example, [NVIDIA's GPUDirect
RDMA ordering rules](https://docs.nvidia.com/cuda/gpudirect-rdma/#synchronization-and-memory-ordering)
matter before reusing buffers on an NVIDIA system.

At 10,000 ranks and a million work items per rank per second, one
central event per item would require ten billion events per second.
Instead, keep local decisions and counters close to the computation,
aggregate summaries hierarchically, and retain the exact control changes
and exceptional evidence. A site-wide synchronous operator in the
per-item path is a poor fit.

**Next test.** Run a skewed workload on two physical nodes. Compare
wall time to a hand-tuned static mapping, including code generation,
communication, verification, the slowest rank and any migration. Delay
one rank's proposal. Require unchanged results and collective order.
For mutable data, prove ownership transfer separately.

## IoT chips

Separate the budget for the reflex from that for a recoverable computer.
The [machine hello](bench/results/synthesis/portable/transcript.jsonl)
reports a protected span of 77,824 bytes, including stacks and padding.
The [linker script](gate/link.ld) reserves eight 4 KiB stacks. The
reference drive alone assumes 8 MiB of block storage in RAM. Neither
that cache nor the desktop workshop belongs in a sensor's default build.

The [RP2350](https://www.raspberrypi.com/products/rp2350/) has 520 KB of
on-chip SRAM and selectable Arm and RISC-V cores. It is an interesting
target for a **new** small monitor. A port must specify boot ownership,
interrupt and timer control, writable versus executable memory, peripheral
access and DMA boundaries. The current [platform requirements](gate/PLATFORM.md)
include RV64 machine-mode entry and specific physical protection support.
Fitting the bytes alone establishes none of these. At the other extreme,
the [ATtiny85](https://www.microchip.com/en-us/product/ATtiny85) has 512
bytes of SRAM and an AVR instruction set. It could host a separately
compiled filter under an external supervisor. The current gate and the
RISC-V instruction stream cannot run there.

The [RV32 experiment](bench/portable.py) tests a smaller portability unit.
The compiler emits only integer operations with compatible semantics at
both widths. The slot function consumes the low 32 bits. The predicate
loads 16-bit fields and returns a small integer. Neither function calls
a runtime or allocates a stack frame. The test runner itself has 16 MiB
of emulated RAM and a table of fixtures. Code size excludes the runner,
data, loader, supervision, interfaces and recovery mechanism.

**Next test.** Install a two-bank sensor filter on a physical MCU. Keep
the last verified bank through a torn update and operator disconnection.
Measure worst-case sample gap, flash writes, SRAM and energy per sample.
If the monitor cannot recover the core independently of a stuck payload,
describe the device as a supervised peripheral.

## Quantum computers

The transferable control point is classical. A gate that could inspect,
copy and roll back arbitrary unknown quantum state would violate the
assumptions of quantum computation. [IBM's discussion of
no-cloning](https://quantum.cloud.ibm.com/learning/en/courses/basics-of-quantum-information/quantum-circuits/limitations-on-quantum-information)
explains why a generic backup of a live unknown state is unavailable.
A transcript can capture circuit versions, selected parameters, classical
measurement results and branches. Repeating a circuit generally validates
a distribution, without reproducing the same individual outcomes.

There are two distinct deployment opportunities.

* **Within a circuit**, compile classical decisions into the local
  controller's supported conditional operations. [IBM's dynamic circuit
  documentation](https://quantum.cloud.ibm.com/docs/en/ibm-quantum-compute/execute-dynamic-circuits)
  describes mid-circuit measurements and classical feed-forward. The
  latency budget includes measurement, processing and conditioned gates.
  A remote model or a host emulator in this path is unsuitable.
* **Between circuits**, inspect shot data and calibration, then choose
  parameters, circuit variants, placement or shot allocation for the next
  submission. [Braket Hybrid Jobs](https://docs.aws.amazon.com/braket/latest/developerguide/braket-jobs.html)
  already supplies a classical and quantum execution boundary for such
  experiments. A POSITRON operator could optimize an objective within it.

The [feedback experiment](bench/portable.py) uses the two classical bits
in [quantum teleportation](https://quantum.cloud.ibm.com/learning/en/courses/basics-of-quantum-information/entanglement-in-action/quantum-teleportation).
It checks the controller's correction table against all four possible
outcomes for six input states. A classical simulator computes the quantum
branches. The controller never receives the amplitudes. Real-time
deadlines, noise and hardware integration remain untested.

**Next test.** Lower that same decision into a supported dynamic circuit.
Compare a fixed implementation with a version selected between jobs.
Track fidelity with confidence intervals, feed-forward delay and total
shot cost. Treat reset and fresh state preparation as new attempts.

## Design consequence

A backend should state which observations it can produce, which effects
it owns, where it can replace code and what remains recoverable. Keep
the [gate's existing obligations](DESIGN.md#2-goal-and-success-criteria)
for full machines. A job allocation, a sensor and a QPU can participate
with narrower contracts. The first concrete generalization is a
replaceable **function of named classical inputs with a checked result**.
A universal machine snapshot is unnecessary for that function.
