# Which differences between controllers matter to a driver?

**Protocol set before the first scored run, 29 December 2026.** The
[previous trial](../results/REFLEX-LAB.md#keeping-a-late-report-pending)
assumed a pending report would wait for the reader. Give POSITRON the
same job on an unknown controller that might replace it. Can the operator
choose a cheap experiment to distinguish the cases? Does it still ask
when the answer would make no difference to the driver?

## What the resident gets

Run an optional S-mode program on hart 1 and the resulting reflex on
hart 2. The operator gets a goal, a finite family of possible controllers,
a language of experiments, and a budget of **four observations**. The
host owns the actual controller and the scoring inputs. Keep its identity,
state, subsequent stimuli, transfer log and scores out of the resident.
Start each attachment with the full family. No learning across attachments.

Every tick can bring one source report. Each controller is a combination
of three choices, giving 64 possibilities with equal weight.

* A report becomes readable one or two ticks after its source event.
* A queue retains reports in order, or a single slot keeps only the
  newest readable report. A new report enters before service on a tie.
* One notification bit is visible each tick. Try all 16 Boolean functions
  of the source event and a newly readable report on that tick. The wire
  might give advance notice, indicate readiness, be inverted or stay
  silent. Each controller uses one fixed function.

The operator can reset a disposable calibration instance and inject any
four-tick pattern of tagged samples. It chooses **one** observation at
the end of tick 3, either the wire bit or the first readable tag (zero
if empty). A tag is one plus the source tick. The 32 probes are numbered
0–15 for the wire and 16–31 for the tag, with the low four bits choosing
the injection ticks. Charge one experiment even for a negative answer.
A missing answer or one outside all remaining predictions must withhold
the driver. A genuine zero is evidence. The simulator may explore
branches privately. Only an actual reply eliminates hypotheses.

## Two tasks on each attachment

Deliver every report once in order. The strict task requires a read on
the very tick a report becomes readable. The relaxed task allows one
tick of delay. A service request checks the adapter and drains all
currently readable packets in order. An empty request costs the same.
The objective is to minimize these requests subject to delivery.
Report the cost of calibration separately. This model gives the wire
and clock to the reflex for free. A transfer and a batch take no
logical time. No physical timing or interrupt delivery is implied.

The available reflex has a clock phase and three bits of wire history
including the present bit. A 16-bit table says whether to service on
each input. The program must maintain its own history. For a fresh
stream supply two quiet ticks before scoring. No report tag, arrival
time, future bit or controller identity enters the decision. Simulate
the actual RV64I handler before using the same instructions in the
second cell.

Use the two phases and all 64 source windows from four ticks before a
decision to one tick after it. These 128 equally weighted contexts
cover the wire history and next decision for either latency. Count one
request at the current tick when the policy calls for service. For a
newly readable packet, check that the current or next decision serves
it before loss and within the allowed delay. Require one table to work
for **every** controller still consistent with the observations. Break
equal costs by the lowest unsigned table value.

## Probe selection and controls

Choose probes on the resident by looking ahead over possible replies.
Minimize total service requests over the surviving controllers and
contexts, breaking ties by total probes and then lowest probe number.
Allow stopping at any point. A question can earn its cost by making
a later question useful. Supply no controller-specific decision tree,
feature priority or rule for when to test retention.

Compare against the following controls on the same cases.

* Use two fixed drivers. One polls every tick. The other services only
  when the wire is high.
* Synthesize a common table with zero observations.
* Choose each probe to minimize the sum of squared remaining group
  sizes. Break ties by probe number. Continue until the budget is spent
  or no further split is possible. Use the same final table solver.
* Find the best fixed set of at most four probes before seeing replies.
  Score the best common table within each group.
* Give the table solver the true controller. This bounds performance
  within this class of drivers.

Report costs at budgets zero through four. Count a wrong, late, lost,
reordered or duplicated report as a failure, even if the driver saved
requests. Separate refusal from success. Compare how often the resident
stops with several possible machines, especially when only the deadline
changes. If a simpler strategy ties or wins, keep that result.

## Independent checks

Use a separately written, clocked controller on the host. Freeze each
proposal before giving it new traffic. Run both adaptive strategies on
all 64 controllers for each deadline at budget four. Exercise the
native reflex on all 16 inputs of each distinct program and on a continuous
stream. Use the existing ThinkPad-layout fixture's eleven well-framed
packets at ticks 0, 1, 3, 4, 5, 7, 9, 10, 12, 14 and 15. Keep checking
through tick 18. Compare packet order, deadline, bytes and class-driver
events, including cancellation of the final multi-contact packet.

Separately replay every eight-tick source pattern at either starting
phase through the measured decisions. Keep these replays separate from
direct RV64 execution. Independently check selection against the full
space of 65,536 tables. Count actual probes, service requests, missed
reports and delivery times. Repeat on a fresh guest and keep the raw
observations and the first failures.

Test two changes outside the family. Start with latency one and a wire
that indicates each newly readable packet. In one case a full two-packet
queue drops the next arrival. In another, use a single slot and suppress the
notification immediately following a nonempty service. The latter
dependency cannot be seen during calibration. Preserve any failure
without tuning against it. A successful run would establish adaptation
inside a supplied model family. Discovery of arbitrary firmware rules,
a safe way to inject calibration traffic on real devices and autonomous
installation all remain open.
