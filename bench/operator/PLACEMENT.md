# Where a Ganglion decision belongs

**Question for 20 December 2026.** Does a tree of device groups improve
the response to a user action? Treat the topology as a variable. Existing
measurements can tell us whether a remote decision fits in a time budget.
They cannot by themselves distinguish a local tree from another local
implementation.

## Why test two different questions

The owner's environment includes the firmware, exposed commands and the
current physical arrangement. In an editor, a tab and an RV64 world it
also includes the services the host exposes. A versioned command contract
can stay valid for a long time. What the device is doing, which workspace
owns a request, which attachment answered and how long a decision can
wait can change during a single turn. Keep three kinds of information
separate.

| Information | When to consult it |
|---|---|
| Known command semantics, version and supported limits | Bind on discovery. Rebind after a version or attachment change. An unsupported interface remains unavailable. |
| Current grants, job, target revision and observation age | Consult the owner before using a result. A change of worker need not mean a change of device. |
| Queue, current pointer, sample, frame, pending receipt | Observe as close to the action as its deadline and lifetime require. |

Biology supplies examples of separation. An octopus arm can execute
[an extension locally](https://pubmed.ncbi.nlm.nih.gov/11546877/).
In [single-arm maze experiments](https://pubmed.ncbi.nlm.nih.gov/32916119/)
animals also used arm sensory information for centrally directed choices.
In primates, [changing the goal changed fast responses to perturbations](https://pubmed.ncbi.nlm.nih.gov/24672006/).
This suggests testing both local execution and a way for a changing goal
to alter what happens locally. It supplies no OS-specific wiring rule.

In robotics, [RMA](https://roboticsconference.org/2021/program/papers/011/index.html)
separated a quadruped's movement policy from adaptation to changed
conditions. [ANYmal Parkour](https://arxiv.org/abs/2306.14874) grouped
skills by the maneuvers the robot could achieve. This is a reason to
try grouping by task as well as by device.

Actual computer systems supply competing examples. [Linux scheduling
domains](https://docs.kernel.org/scheduler/sched-domains.html) use
hierarchy and can represent overlapping CPU groups. A [comparison of
microsecond-scale scheduling policies](https://www.usenix.org/conference/nsdi22/presentation/mcclure)
favored work stealing among the tested load balancers and found that
fixed allocations often won on small tasks. [Caladan](https://www.usenix.org/conference/osdi20/presentation/fried)
used a centralized scheduler for contention among cores and shared
resources. These studies have different workloads and objectives.
POSITRON has to measure its own.

## Comparison specified before replay

1. **What cannot wait?** Use all six [QEMU traces](../results/GANGLION.md),
   240 scored edits each after training, and the 40 measured challenge
   round trips in the [physical linked run](../results/x86-touch/wifi-linked-physical.json).
   Recheck the original reports before extracting values. Compare recorded
   local latency with an otherwise identical edit that waits for one remote
   decision with zero compute time. Repeat the ordered 40-sample series
   six times and try all 40 cyclic offsets. For each trace report ranges
   for late edits and nearest-rank p95 relative to the original 50 ms
   target. Also test a flat controller with zero added delay. Do not
   infer paired timings or a probability from unrelated runs.
2. **What needs coordination?** With the parent stalled, replay one
   local input and three pairwise interactions. Pinning a card needs
   the pointer and the current surface. A copy needs the surface's
   selected revision and the destination. Returning the shared USB
   controller needs the mouse and removable store quiescent. Compare a
   single parent, independent leaves, each of three possible two-device
   groups and direct evidence exchange with one owner per effect.
   Deliver a late pre-change decision, reattach a device with the same
   interface, then change its interface. Require rejection of obsolete
   decisions, one completion per request and no concurrent grants of the
   shared controller. Resume the parent and account for deferred work.
   Also compare a flat local owner that has all three observations.
   These are abstract dependencies in a host test. There is no device I/O.

Favor the smallest working placement. A shared failure domain, a
serialization requirement or a measured saving can justify a group.
A group that only forwards every decision adds no demonstrated value.
A useful system must continue eligible work under a stalled parent and
explain any operation it cannot complete. Measure the maintenance and
data-sharing costs on a running system before choosing a permanent layout.

## What to try first

The [replay and dependency controls](../results/GANGLION.md#which-decisions-can-wait-for-a-parent)
justify keeping input local. They leave the shape of the local operator
open. Start with one task owner. Keep pointer motion local, let the
surface owner interpret a click using the current view, and let the
copy owner alone reconcile the selected revision. A USB owner has to
consider both the mouse and the store before an exclusive operation.
Exchange the observations required to make those decisions. Revalidate
them before committing a shared effect.

An escalation should identify the unresolved goal, observations and
their ages, what the local controller already did, when an answer
would still help, and what will continue in its absence. A return
decision must still match the request, binding and current authority.
A parent can replace a policy within its remit or ask the person who
controls the workspace. The fastest local action may be to wait,
preserve an outstanding receipt and keep the user informed.

A language model may help with an unfamiliar instruction. That choice
is independent of whether two drivers share a controller. Review the
[actual choice errors](../results/WORKSPACE.md#choosing-between-a-draft-and-its-counts)
before relying on one. The next discriminating test is an end-to-end
comparison on the same running workload with real service costs and
the same grants. Split an owner only if the improvement survives that
control.
