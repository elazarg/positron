# Two pointers on one dashboard

The [pointing trace](../results/ganglion/pointing-v1/trace.json) follows
one disposable v0.13.4 dashboard through 32 ordered observations. It gives
the [body experiment](BODY.md) two routes to the same cursor. Both moved
it by nine logical pixels per accepted motion. Each also moved it while
the other was unavailable. Losing the mouse mid-click cancelled one
pending selection. Its release after reconnection left the commit count
unchanged. The Processor card stayed selected on MAP throughout.

## Reproduce

Run from the repository root on x86-64 with Python and `cc`.

```sh
python3 -m bench.operator.pointing
python3 -m unittest tests.test_pointing
```

The first command compiles [the fixture](pointing.c) in a temporary
directory, runs it in host memory and compares every field with the
[current fixed trace](../results/ganglion/pointing-v2/trace.json).
It checks the digests of the compiler's local source dependencies,
the glyphs and the packed scene. Run it at the revision that published
the trace for exact source agreement. The unit tests also compare the
current native observations with the archive when a compiler is available.

To audit the sequence and provenance format without compiling, use
`--replay`. To keep a fresh measurement, give `--record` an unused path.

```sh
python3 -m bench.operator.pointing --replay bench/results/ganglion/pointing-v1/trace.json
python3 -m bench.operator.pointing --record build/pointing/fresh.json
```

## What the observer sees

Give a learner only the ordered `windows`. The [checker](pointing.py) uses
the intervention schedule separately. The trace contains no raw reports,
absolute positions or per-window diagnoses.

| Field | Meaning |
| --- | --- |
| `seq` | Order from zero on a simulated clock |
| `attempt` | Requested `[route, gesture]` before transfer, or `null` for no gesture |
| `link.mouse`, `link.touchpad` | Each holds `[attachment epoch, cumulative report count]` |
| `link.offset`, `view.offset` | Shared cursor displacement from the initial tip in logical pixels |
| `link.commits`, `link.cancellations`, `link.armed` | Running totals and whether a press awaits release |
| `link.selection` | Selected card, chart hold flag and page |
| `view.ink`, `view.panel` | Tip color or `absent`, and a 32-bit fingerprint of pixels in the selected detail panel |

A missing reading is `link: null` or `view: null`. A present view with
`ink: "absent"` and `offset: null` means the observer saw the clean card
where it searched for the cursor. A quiet interval can have both readings.

| Windows | Intervention used to check the observations |
| --- | --- |
| 0–5 | Start with one selection and one touchpad motion, move twice on each route, then pause |
| 6–9 | Press and release on the selected card with each route |
| 10–15 | Remove the mouse during a press, try releasing it, alternate touchpad and mouse motions |
| 16–18 | Reattach the mouse with a new epoch, send a late release and move |
| 19–23 | Fail a touchpad transfer, try each route, restore the touchpad with a new epoch and move |
| 24–27 | Withhold the view during mouse motion and the link during touchpad motion, with a quiet check after each |
| 28–31 | Reset the mouse counter inside its epoch, move twice, then click with the touchpad |

## Where the readings come from

The fixture replaces the clock and two transfer calls. It supplies a
synthetic wired report counter, precision contacts and attachment epochs.
The production dashboard handles mouse polling, touchpad sampling, shared
pointer ownership, clicks and drawing. The controller observer reads
dashboard reports 2, 17, 18 and 20 and the local pending-click bit. Epochs
and that bit need local instrumentation for this experiment.

The pixel observer searches the rendered Processor card for the cursor
outline and checks all four physical pixels of each logical sample. It
reads the in-memory framebuffer without consulting pointer state. Both
observers share the same process, dashboard and synthetic inputs, so a
fault upstream of both could make them agree incorrectly. The fingerprint
covers a fixed region in this layout. The experiment measures handler
behavior in memory. Physical input, bus discovery, display output, link
delivery, real timing and autonomous decisions remain untested here.

## Choosing the next move

The fixed sequence above cannot establish that the controller can choose
what to try next. This follow-up specifies its test before collecting new
traces. The fixed trace and dashboard code were available when designing it.

Use a fresh in-memory dashboard for each case. The only actuators belong
to the simulator. They can supply a bounded motion on one of two unnamed
routes or wait for another observation. A real mouse and touchpad would
be sensors. There is no permission here to move a person's pointer.

* Supply two example motions per route. Learn the displacement and
  which counter changes, with no route labels, controller constants or
  failure schedule. Hold the Processor selection, click state and
  detail panel fixed. Forecast the next change **before** observing it.
* Use step sizes 5 and 7, then 4 and 6 logical pixels. Swap assignment
  to input devices and order of control slots independently. After
  calibration ask for their least common multiple in additional pixels.
  These distances admit a solution on either route alone. The fastest
  route takes the fewest actions. Reverse the counter labels in replay.
* Test normal motion, each missing route separately, one lost frame,
  one lost report and a delayed motion. Lose each observation channel
  persistently in separate runs. Also supply motion from the other
  route, a counter reset, a changed attachment and disagreeing pixels.
  Apply the disturbance at the first goal action. Do not give the
  decision procedure the trial name or any later observation.
* In this simulator only, an extra observation settles any delayed
  motion. An unchanged pair of readings then supports trying the
  alternative. A lost reading alone never justifies repeating an action.
  Leave the request unresolved on a persistent loss or disagreement.
  Silence gives no general deadline guarantee on a real machine.
* Score exact verified arrivals separately from stops. Count extra
  moves, waits, overshoots, unsatisfied requests and any disturbance
  of selection. Compare with the same policy restricted to its fastest
  route and with the supplied correct binding. Report the examples
  needed by the learner separately. Test both missing and conflicting
  evidence even if this costs an otherwise reachable goal.

The point is to test adaptation to current observations. Step sizes,
the family of actions, the goal, the sensors and the settling rule are
supplied. Learning these concepts from scratch falls outside the trial.

## Feedback trial

The [recording](../results/ganglion/pointing-v2/goals.json) contains
96 fresh native processes. See the [results and comparisons](../results/GANGLION.md#choosing-between-two-movements).
Run from the repository root.

```sh
python3 -m bench.operator.reach
python3 -m bench.operator.reach --replay bench/results/ganglion/pointing-v2/goals.json
python3 -m unittest tests.test_motion tests.test_pointing tests.test_sensorimotor
```

The first command rebuilds the dashboard, sends one request at a time
and checks every resulting decision and observation. Use `--record FILE`
for a new file. The second command needs no compiler. It walks the
archive, checks the apparatus against a separate reconstruction of
the planned interventions and repeats decisions using only observations
up to that point. Reversing the two report channels must leave the
choices unchanged. The comparison policies can only follow an observed
prefix. A new action with no matching observation fails the replay.

The [model](../../harness/motion.py) receives the current horizontal
goal and allowable slots. It gets four demonstrations and sees only
ordered counters, position, protected fields, cursor and panel. Each
slot must twice produce the same positive horizontal displacement,
one increment on the same channel and agreement with the rendered
tip. The [planner](../../harness/sensorimotor.py) also serves the
earlier dashboard experiment. It finds a shortest supported path to
the goal, issues one step and replans from the observed result.

The [apparatus](reach.py) keeps the physical assignment and incident
schedule to itself. It records the following separately.

* `rows` starts with a quiet observation followed by the four
  demonstrations. Each later row contains the actual simulator request
  and both observations **before** hiding a reading or supplying an
  older view. The first five rows are common setup for all policies.
* `decisions` gives the chosen slot, predicted endpoint and outcome
  at each later row. A null slot asks for another observation. A
  delayed movement can arrive in this interval. Only in this simulation
  is a second unchanged observation sufficient to exclude a late move.
* `case` names the intervention for auditing. For a missing route the
  simulator omits its transfer. The slow route is never tried when the
  fast one keeps working, so that loss goes undetected. A reset changes
  the counter. A new attachment changes the adapter epoch. Neither
  injects a USB electrical fault.

On the real dashboard the operator could observe, display uncertainty
and offer another input route. It could not direct a user to make a
calibrated movement on demand or assume a quiet device has stopped.
