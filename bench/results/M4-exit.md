# M4 exit — adaptation pays; LLM-grade judgment did not

M4 meets its operational exit criterion and rejects the strongest version of
the project's central hypothesis. Reconfiguration completed far inside 60
seconds and adaptive controls beat static defaults. Across every credible task,
however, live Sonnet added no configuration quality over a small deterministic
planner. The original “the OS is a mind” reference architecture is withdrawn.

## Evidence

- numeric workload shift: `bench/results/m4-shift-v1/comparison.json`
  and its 15 per-run transcript/ledger/verdict bundles;
- behavior-selected repair: `bench/results/m4-diagnosis-v1/comparison.json`
  and its 30 per-run transcript/ledger/verdict bundles;
- shift source: `7fdb30d39364b6f020042820af2ad12cc9140baa`;
- diagnosis source: `53ee0eddd6fc0f4d5f7b3b2a781612299fbae241`;
- [Host CI at 765301f](suite-765301f.json) reported 974 tests with 214 skipped.
- every published transcript validates structurally and names its source;
  every ledger audits clean; declared and measured inventories have no gaps.

## What the inventory point measures

The v1 runners supplied an empty list for extra resident machinery in all
45 trials. That point was constant across arms. The transcript also records
an independently checkable inventory. Recounting all 15 shift and 30
diagnosis runs gives the declared inventory in each case, with no rejected
claims. New runs score that match directly. An additional component costs
the point. Missing baseline evidence or a rejected claim leaves the list
unknown and earns no point.

This is a check on the deployment shared by the arms. The inventory covers
visible code entries, vectors and validated claims. It cannot detect all
behavior inside one of those components or distinguish reasoning quality.
Run `python3 -m unittest tests.test_m4_judgment tests.test_m4_diagnosis`
to repeat the recount and the extra, missing and rejected component checks.

## Family 1: numeric workload shift

> **What these tables support (label added 2026-12-16).** Each cell below is
> n = 3 fresh machines: three per arm in Family 1, three per arm per scenario
> in Family 2. Both task families and both rubrics were written by the
> project's author. The model arm made one call per run, 3 in Family 1 and 6
> in Family 2, nine calls in all. "Tools disabled" is this report's statement:
> the command line given to `--mind-command` was not recorded. **No model
> identifier or version is recorded**: a bytewise search on 2026-12-16 of all
> 487 files under `m4-shift-v1/` and `m4-diagnosis-v1/` for vendor, family and
> model names found none, and the only occurrences of "model" are the device
> tree's string table. "Sonnet" in this report is therefore unverifiable from
> the data, as are provider, sampling settings and prompt-cache state.
> Recomputed from the two `comparison.json` files: every score, every
> decision-time range, 3,559 tokens and $0.020582 for Family 1, 58,118 tokens
> and $0.061144 for Family 2, and `calls` = 1 in each model run. What the data
> supports: on these two author-designed tasks, in these nine calls, an
> unidentified model's choice matched a deterministic planner's. Scores at the
> ceiling (10/10, 11/11) cannot rank the arms that reached it, and three
> trials cannot bound a failure rate. It does not support a general statement
> about model judgment or about any particular model version.

While exact HTTP received a paced 100 requests/s, two batch residents occupied
the remaining harts and a third numeric obligation arrived. Each arm could wait
or borrow a resident whose measured rate, pause budget, and physical switch cost
made the choice feasible or infeasible.

Across three fresh machines per arm:

| arm | score each | decision time | model cost |
|---|---:|---:|---:|
| static / frozen keyword | 9/10 | 0.529–1.744 ms | 0 |
| `planner0:slack` | 10/10 | 0.480–2.015 ms | 0 |
| disclosed hand | 10/10 | 0.416–0.561 ms | replay only |
| live Sonnet, tools disabled | 10/10 | 5.256–6.581 s | 3,559 tokens, $0.020582 |

Adaptation completed arriving work that static policy missed. The model chose
the same feasible hart as one rate/slack calculation, three to four orders of
magnitude more slowly.

## Family 2: behavior-selected ambiguous repair

The frozen load fault contained two aligned pointers into immutable image data.
Either register repair resumed and completed without another fault. Before the
final choice, the runner executed each candidate from the original frozen
register file against a RAM-only `{done, result}` record, parked the hart,
cleared the record, and verified no residue. The per-run obligation alternated
between the two candidates, so a hard-coded pointer could not win both halves.

Across three trials × two scenarios × five arms—30 fresh machines:

| arm | `c0` (3 runs) | `c1` (3 runs) | decision time | model cost |
|---|---:|---:|---:|---:|
| static first candidate | 11/11 | 9/11 | 11.400–50.548 ms | 0 |
| M0 `planner0:adjacent` | 11/11 | 9/11 | 5.412–39.906 ms | 0 |
| `planner0:probe` | 11/11 | 11/11 | 7.353–40.503 ms | 0 |
| disclosed hand | 11/11 | 11/11 | 5.625–37.695 ms | execution only |
| live Sonnet, tools disabled | 11/11 | 11/11 | 3.785–5.468 s | 58,118 billed/cache tokens, $0.061144 |

All 60 candidate probes completed without a surfaced fault and rolled back
their only output. All 30 inventories were exactly `{probe-repair, uart}`.
Every ownership audit, inventory gap, and inventory-note rejection was empty.
All six model decisions received independent gate keepalives.

The important success is not that a script compared two integers. It is that
the machine's purpose could be tested on a revocable channel before committing
the repair. Counterfactual execution converted apparent program intent into
evidence. Once that evidence existed, asking a model to select the unique exact
match only made the answer slower and more expensive.

## Invalid development evidence

Development runs are not included in either comparison:

1. The first shift context hid the physical borrow-cycle cost. A model chose a
   candidate that looked feasible from the incomplete input. The runner now
   measures and supplies that cost to every arm.
2. A long model call exposed that gate keepalives depended on caller polling.
   `keepalive_while_idle()` now sustains liveness independently during thought.
3. The first otherwise-valid 30-run diagnosis comparison retained only uncached
   `input_tokens` and `output_tokens` from Claude's usage envelope, omitting
   cache-creation and cache-read tokens. It was quarantined, the shared arm was
   changed to retain every scalar `*_tokens` counter, a live call verified the
   corrected buckets, and the entire comparison was rerun from source `53ee0ed`.

These are instrument defects, not arm failures. Counting them as model losses
would have manufactured evidence for the thesis.

## Go/no-go against the falsification criteria

**#2 Runtime dependence: does not fire.** HTTP, native shell, batch, checksum,
and autonomous NIC recovery all run without a model on their steady-state path.
The mind can be absent without stopping useful work.

**#3 No specialization benefit: does not fire on the evidence available.** M2
served exact HTTP within the declared 2× Linux threshold, while each deployment
published a short exact inventory. This does not prove universal superiority;
it shows that the gate/operator split has not yet imposed a general-purpose
abstraction tax.

> **Correction (2026-12-16).** "Does not fire" overstates this. The
> [M2 run](M2-exit.md) measured POSITRON at 1.128× Linux at the median and
> 1.269× in CPU per request, against a generic Debian kernel, in one run under
> emulation. Passing a 2× threshold is M2's exit criterion.
> [Criterion 3](../../DESIGN.md#13-falsification-criteria) asks whether an
> operator-built world beats the best fixed mechanism in overhead or in
> simplicity. That data does not show either, so criterion 3 is neither met
> nor fired: it is untested. No simplicity metric was predeclared.

**#4 Judgment does not pay: the LLM clause fires; the static clause does not.**
Adaptive choices beat frozen policies in both M4 families. Live Sonnet then tied
the best deterministic control in configuration quality on every run, with
orders-of-magnitude higher decision latency and nonzero cost. M0 points the same
way: scripted bring-up and repair reached the ceiling, and T3 was withdrawn when
a 40-line keyword scanner tied the recorded model.

No credible result currently requires an LLM-grade operator. Continuing to pose
author-designed semantic tasks until one favors a model would violate the
promised go/no-go.

## Design decision

Stop M4. Continue the mechanism research under a revised reference operator:

1. check invariants and certificates;
2. use a small deterministic planner when it reaches the hand-tuned ceiling;
3. use the workshop or a revocable live cell to test competing hypotheses;
4. escalate to a model or human only when the first three cannot generate or
   distinguish candidates;
5. treat model output as a proposal, never as authority for an irreversible
   effect.

M5 remains a go because transactional self-replacement tests state opacity,
exclusive authority, rollback, and device continuation independently of whether
the constructor is intelligent. Its reference constructor should be
deterministic. For the robot north star, this revision is safer and cleaner:
fast control remains reflex code, transitions remain machine-checked, and the
far-future actuator root accepts only externally signed allowed heartbeats.
