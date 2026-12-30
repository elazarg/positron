# A vocabulary for machine decisions

When POSITRON says **verified**, which question has it answered?
A storage read can finish correctly while returning the wrong text.
A correct copy of `sun` can coexist with an unsaved draft of `sunrise`.
We need a way to express both claims to a replacement worker.

## What we already speak

| Question | Existing language | Example |
| --- | --- | --- |
| What can the machine do? | [Port commands, replies and events](../../harness/protocol/schema.py) | Park a hart. Receive a trap. |
| Which step might help? | [Operations and their inputs and predicted results](../../harness/ganglion.py) | An append can create an attempt that a check can settle. |
| Who may act, and what is still owed? | [History contracts](../../contracts/README.md#writing-a-history-contract) | A repair may be permitted during an open duty. A separate observation closes it. |
| What might happen? | [The body model](../../harness/sensorimotor.py) and [RV64 rehearsal](../../workloads/reflex-lab/README.md) | Predict the next report for one attachment or retain several possible replies. |
| What did the owner observe? | [Workspace turns](../../harness/autonomy.py) and [monitoring](../../harness/monitor/README.md) | The confirmed copy matched. Later edits remain in memory. |

**Name the subject, the observer and the question.** An attempt, a
prediction, a permission and an observation can all refer to one action.
Losing one of them has different consequences. Keep the native data and
its provenance available when rendering any shorter view.

For example, after the [lost receipt](../results/KEEP-RADIO.md) a worker
could be told the following. This is a reading of the evidence. The
[actual protocol](../keep_radio/README.md#what-crosses-the-link) carries
bytes and attachment identities.

| Subject | What the editor knows |
| --- | --- |
| Confirmed revision | The user selected one folder and confirmed the three bytes of `sun`. |
| Attempt | The editor handed out the write page for revision 1. |
| Publication | Unknown to the editor. The service could have published the file. |
| Next check | Compare the complete contents of that slot on the same attachment with the frozen bytes. |
| Current draft | The user has since typed `rise`. Verifying revision 1 cannot establish that these edits survived. |

**Result unknown** describes the editor's knowledge. What can the
service tell it? In the [signed trial](../keep_radio/README.md#what-crosses-the-link)
the reply to a numbered read distinguishes two situations.

| Service reply on the same attachment | What the editor can conclude | Next step |
| --- | --- | --- |
| [`U` after a lost page](../results/KEEP-RADIO.md#a-lost-page-and-a-lost-receipt-need-different-answers) | The service never tried to publish. | Recheck that the slot is free before resending the confirmed revision. |
| [`N` after a read error](../results/KEEP-RADIO.md#when-the-first-read-fails) | The service spent its write attempt. The contents remain unknown. | Offer F5 for a fresh read. |

These meanings belong to this protocol. The serial preview also uses
`N` when no write was attempted. Neither an empty folder nor an earlier
error gives permission to resend.

The [local notebook](../results/KEEP-FILE.md#when-only-the-revision-remains)
can show the same three characters, `sun`, with different
evidence. If a saved checkpoint and the revision agree, the editor can
say **verified**. If both checkpoint records are blank and the revision
alone passes its checks, the editor can show the bytes with a warning.
Neither damaged history permits another write. A worker needs to know
what was compared and which actions remain available, even when it
already knows every character on screen.

Scope identifiers too. In one [hosted example](../../tests/test_autonomy.py)
the confirmed view is revision 7 and the attempted store slot is 1.
A worker number belongs to an editor boot. A copy job can count route
changes separately. The [hosted history](../operator/GANGLION.md#what-the-worker-gets-to-decide)
now uses the editor's generation throughout.

## Two tests for a useful term

**Does it preserve a decision?** Run these without a model.

```sh
python3 -m bench.control_language
python3 -m bench.control_language --show publication/issue
python3 -m bench.control_language --show control/counter --names source
python3 -m unittest tests.test_control_language
```

The [cases](cases.py) query the actual hosted copy planner, suggestion
check, restart check, device model and history monitor. Each pair
changes one visible value and reverses the reference decision. Hide
that value and the records become identical. No reader of those
records could always choose correctly. The converse matters too.
A lost reply can hide a missing slot, different contents or a matching
copy. All three must produce identical evidence and a request for the
same check. Only a later observation distinguishes them.

### Hide a fact

Use the [hosted editor and a synthetic folder](scope.py). Leave a field
out to retain every history compatible with the others. No model or
external store is needed. The [recorded cases](../results/CONTROL-LANGUAGE.md)
show why the question determines which observations can share a word.

```sh
python3 -m bench.control_language.scope
python3 -m bench.control_language.scope --given '{"issued":true,"returned":false,"observation":"unchecked","cancelled":false}'
python3 -m bench.control_language.scope --given '{"observation":"match"}'
python3 -m bench.control_language.scope --given '{"observation":"match","same_draft":false}'
python3 -m unittest tests.test_control_scope
```

The second command describes one lost reply. The proposed step is
`check`. The folder might be empty or contain `sun` or `sin`. The
third gives the editor a matching readback. Now the copy is verified.
The editor still needs the answers to two other questions for restart.
Is the draft the same? Is the original folder attached? The last
command supplies a later edit, which alone blocks restart.

| Field | What was observed |
| --- | --- |
| `issued` | The editor dispatched this append. |
| `returned` | The call reported success. False includes a call that never started. |
| `observation` | Result of checking the attempted revision. Use `unchecked`, `unavailable`, `in progress`, `missing`, `different` or `match`. |
| `cancelled` | The user stopped automatic work while the request was active. A pending write can still finish. |
| `same_draft` | The live bytes equal the confirmed bytes. |
| `same_store` | The original folder instance is still attached. |
| `worker` | Editor worker 1 or its replacement 2. Both run the local policy. |

Each question lists all compatible answers. For an ambiguous answer,
`sufficient_additions` lists the shortest sets of additional fields
whose values would decide that question in **every** remaining history.
An empty list means the available fields cannot do it. The evaluator
can compare hidden contents across histories. The worker cannot supply
them as evidence. An impossible combination is an error.

The exercise starts with one confirmed copy of `sun`, an empty folder
and space to append. It varies dispatch, reply, actual slot contents,
the attempted check, cancellation, a later edit to `sunrise`, attachment
replacement under the same name with the same contents, and worker
replacement. A returned write can be disturbed by another actor before
the check. The owner disallows cancellation after completion and
detachment with a pending write. Counts here describe enumerated cases,
without assigning probabilities.

For each question, group histories by the selected fields. A group with
two different answers disproves sufficiency. Search subsets in order of
size, then try all partitions of the six check results in order of
increasing word count. `step` is the next local proposal or `wait` or
`stop`. `copy` and `restart` are the owner's current states. A paused
restart calls for a fresh check before closing. `together` asks for
all three. `explanation` asks for both the current copy message and
its evidence. `contents` asks for the actual slot in the simulation.

The result is local to these questions, cases and seven candidate
fields. For a counterexample, `outside_scope` changes the available
capacity. Identical records now yield different proposals. The real
planner checks the offer again before writing. Retain the original
evidence and owner checks even when a shorter view suffices today.

### Hand a read to another worker

The [RV64 planner](../../workloads/reflex-lab/examples/readback/plan.rs)
chooses a read span for one confirmed revision. An alignment declaration
and an earlier successful read can both suggest a 512-byte read. Which
of them predicted that the bytes might arrive without a storage charge?
Would either justify trying a longer read after a refusal?

Use the same planner on the host. The CSV contains the size, prior set
of machines, selected alignment in blocks and the three successor sets
for rejection, uncharged and charged completion. A zero alignment means
stop. The [independent check](reads.py) uses the Python model to verify
every field before counting how many different answers are possible.

```sh
out=$(mktemp -d)
cargo run --quiet --locked --manifest-path workloads/reflex-lab/Cargo.toml \
  --example readback -- --decisions >"$out/decisions.csv"
python3 -m bench.control_language.reads "$out/decisions.csv"
python3 -m unittest tests.test_control_reads
```

Count descriptions for three questions. The first names the next
span in bytes or a stop. The second names the whole sequence of
spans the planner would propose on successive rejections. The third
adds whether rejection and uncharged completion are possible at each
of those steps. Charged completion is possible at every proposed read.
None of these descriptions authorizes a read, replaces the actual
length and content checks or specifies the exact surviving machines.

The general test covers every nonempty subset of nine models. The
adapter test starts with an alignment declaration or no declaration.
It follows rejections in the current check and retains the charged
successors for a repeat check of that revision. An uncharged result
stops the check. An incompatible reply or worker failure discards
the method. See [read permissions and limits](../readback/README.md#use-the-revision-itself).
The [recorded table](../results/CONTROL-LANGUAGE.md#what-a-replacement-reader-needs)
compares both tests with the earlier guest decisions.

### Compare labels

**Does a reader use the distinction?** Give a CPU model the same rule,
ordered glossary, facts and two options. Change only the labels next
to the values. A field can be named by a source expression such as
`sample.counters`, a role such as `observed count`, or its position
in that glossary. These are authored renderings of public synthetic
facts. The role labels repeat the wording of the glossary. The source
labels refer to projected values, including aliases for private identities.

In the [recorded comparison](../results/CONTROL-LANGUAGE.md#did-better-names-help-the-cpu-model)
the model preferred the first letter 455 times in 456 questions.
[Reusing the glossary](../results/CONTROL-LANGUAGE.md#what-did-reusing-the-glossary-save)
cut median time from 3.16 to 1.43 seconds against a fresh split.
Use the native checks to decide whether a machine may act.

### Plan before measuring

Use the 19 pairs in five tasks. Present each side under both answer
orders and both field orders. That gives 152 distinct prompts per
vocabulary. Score the larger of the single-token A and B logits, with a
tie withholding the first action in the task definition. Count a pair
as robust only if all eight choices are correct. Report the number of
unsupported recommendations to proceed and unnecessary holds separately.
A constant letter gets 76 right and no robust pair. These are decisions
about a fixed rule. No model output reaches an actuator.

The primary vocabulary comparison uses one fresh evaluation of the
whole prompt. To prefer a vocabulary for further tests, require more
robust pairs without more unsupported recommendations. Check for
reversals across tasks and processing methods. Record token cost and
time separately. The same author chose the tests and the wording.
There is no unseen task, user study or general competence claim here.

### Test a CPU optimization independently

The [CPU-llms catalog](https://github.com/Lemonbuds/CPU-llms/tree/cb982675199d73b860b4d4beb523388d6666e5d9)
points to [LemonCake](https://github.com/Lemonbuds/LemonCake/tree/59682c48e0a237085d2c5976cf55e8634ef57100).
Its Linux launcher uses a precompiled engine with [separate terms](https://github.com/Lemonbuds/LemonCake/blob/59682c48e0a237085d2c5976cf55e8634ef57100/ENGINE-LICENSE.txt).
The documented picker and chat API do not give a matched comparison
for our pinned Qwen weights and two first-token scores. Their [Apple M3
repeat questions](https://github.com/Lemonbuds/CPU-llms/tree/cb982675199d73b860b4d4beb523388d6666e5d9/results/lemoncake-context-m3)
suggest testing a stable prefix. Their [chat measurements](https://github.com/Lemonbuds/CPU-llms/tree/cb982675199d73b860b4d4beb523388d6666e5d9/results/lemoncake-m3)
vary model encodings or decoding settings. We use the idea with
the existing local model. We make no comparison of engine speeds.

Keep the model warm within each block. Compare three methods.

1. **Whole.** Clear the context and process the full prompt in one batch.
2. **Split.** Clear the context and process the fixed rules and glossary,
   then the current evidence and choices. Batching can affect the scores.
3. **Reuse.** Process the same batches but keep the fixed tokens when
   identical. Remove the entire earlier evidence and choices before
   every new turn. The [runner](choice.cpp) checks the token boundary
   against the full prompt and checks the last retained position.

Repeat the whole schedule in reverse, including the order of methods.
This gives 2,736 evaluations in 20 blocks. Compare the decisions under
reuse with both fresh methods and report differences in the scores
against split. Test whether reuse saves time without changing the
split decisions. Reversed runs check order sensitivity and do not add
new questions. No timing threshold grants permission to act.

### Check for answer order effects

The [replay](score.py) also reports an exploratory check added after
seeing a preference for A in the first three blocks. Its inputs are
the first fresh whole evaluations. The comparison above remains fixed.

* Count how often A scores higher. Swap the two options while holding
  the evidence fixed and count how often the chosen action changes.
* Hold both orders fixed and change one fact. Count how often the
  score for proceeding minus the score for holding is higher in the
  case that permits proceeding. A change in that direction can fall
  short of changing the answer.
* Sum those differences across both option orders for one case.
  Recommend proceeding if the sum is positive. A fixed additive
  preference for one letter cancels. This costs two evaluations.
  Report these 76 decisions separately, including pairs correct on
  both sides in both field orders.

The replay also totals warm time and tokens actually decoded by each
method over both passes. Every prompt is still tokenized in full.

### Check the reader and the presentation separately

The first pass showed a strong preference for A. Two subsequent controls
check different possible explanations. They do not enter the primary score.

* Can a reader recover the answer from what we printed? A [scripted
  reader](../../tests/test_control_language.py) knows the five rules.
  It identifies the rule by the printed instruction and uses the glossary
  to name the values, ignoring everything left of the equals signs. It
  finds the resulting action in the two printed choices. Run
  `python3 -m unittest tests.test_control_language`. All 456 choices matched
  their owners, including 228 of each letter. This relies on preserving
  field order and covers only these synthetic cases.
* Can the same runner prefer B? After the main trial, give it two
  [single-letter copying tasks](controls.py) and the numerical warmup
  in both orders. Expect A, B, B, A. Each uses a fresh whole prompt.
  Compare the mounted file hashes with the main trial. A preference
  for B on simple prompts would establish that the scoring path can
  select B. It would say little about understanding machine operations.

### Reproduce the CPU trial

Use the [pinned Linux build and weights](../operator/E3_LOCAL.md#rebuild-the-development-setup).
Use a fresh output directory. This is an offline benchmark. The program
feeds only the synthetic prompts through standard input to an isolated
process with the pinned model and libraries mounted read-only.

```sh
sh bench/control_language/build.sh
out=$(mktemp -d)
python3 -m bench.control_language --measure "$out/trial"
python3 -m bench.control_language --replay "$out/trial"
python3 -m bench.control_language.controls > "$out/controls.json"
```

The runner uses four CPU threads. Each block gets a fresh process
and an unrelated warmup. Per-question time includes tokenization,
context handling, decoding and reading the two logits. Model loading
and the warmup are measured separately. The [replay](score.py)
regenerates each prompt and reference answer, checks the input hashes
and reuse counts and reconstructs the score from the two recorded
logits. It cannot independently attest to the origin of those logits.
