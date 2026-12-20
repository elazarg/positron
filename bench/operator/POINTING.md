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
archive. It checks the digests of the compiler's local source dependencies,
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
