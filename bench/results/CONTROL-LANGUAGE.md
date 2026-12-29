# Which words does a worker need?

**29 December 2026.** When a write loses its reply, the editor can know
exactly what to do next while the contents of the folder remain unknown.
A short description should preserve both of those answers. We can test
that property before asking any particular reader to interpret the words.

## One write, three possible observations

At clean commit `8a5834b1` the [hosted exercise](../control_language/README.md#hide-a-fact)
ran the editor, its local worker and its copy planner over an in-memory
folder. For one example, the user confirmed `sun` at view revision 7.
The editor issued an append to folder slot 1. No reply came back.
The user kept the task active and the draft and folder unchanged.
Worker 1 has yet to check.

| Possible slot contents | Next proposal | Copy state before checking | Observation if the slot settles unchanged |
| --- | --- | --- | --- |
| Empty | Check 1 | Unknown | Missing |
| `sin` | Check 1 | Unknown | Different bytes |
| `sun` | Check 1 | Unknown | Matching bytes |

Only the evaluator can read the first column directly. A match verifies
the saved `sun`. If the user has since typed `rise`, the answer to
“can I restart?” is still blocked. Even with the original draft and
attachment the editor requires a fresh check before relying on the copy.
None of these observations measures power loss or durability.

## How small can the description be?

The [208 histories](control-language/8a5834b1/histories.jsonl) gave
112 distinct combinations of seven visible fields. For 48 combinations
all three slot contents were possible. The selection of histories
determines these counts. They tell us nothing about how often an event
occurs in service.

We searched for the smallest subset of fields that always gives the
same answer when its values agree. Within that subset we searched
the 203 ways of grouping six check results into words, starting with
the fewest words. The [summary](control-language/8a5834b1/summary.json)
lists the fields, groups and distinct shorter records.

| Question | Fields needed in this trial | Words for the check | Distinct records |
| --- | --- | ---: | ---: |
| What will the local worker propose? | Issued, check, cancelled, same folder | 2 | 8 |
| What is the copy state? | Issued, check, cancelled | 3 | 6 |
| What is the restart state before a new read? | Check, same draft, same folder | 2 | 8 |
| All three answers together | Issued, check, cancelled, same draft, same folder | 3 | 20 |
| What should the editor say about the copy and its evidence? | Issued, check, cancelled | 5 | 9 |
| What is actually in the slot? | No sufficient subset | — | — |

For the proposal, the two words can mean *settled* and *unresolved*.
For restart the split is *matched* and *everything else*. For the
explanation, missing and different need distinct words, as does a
publication still in progress. This measures how many distinct values
the check needs for each question. It leaves open the best spelling,
encoding and length in tokens.

The two omitted fields for the three decisions are whether a reply
returned and which worker is active. Both workers run the same policy.
The handoff history still needs [accurate attribution](../operator/GANGLION.md#what-the-worker-gets-to-decide).
The trial also fixes available capacity. Changing just that assumption
gave the same seven fields and opposite proposals before issue.
A free slot yielded `append`. A full folder yielded `wait`. The actual
[planner](../../harness/keep.py) observes capacity again. Keep that
check and the underlying observations.

## What a replacement reader needs

Suppose the [resident planner](../readback/README.md#use-the-revision-itself)
wants a 512-byte transfer to check three bytes of text. Consider three
reasons for proposing that transfer on the same attachment.

| Evidence available before the read | First span | Further spans on successive refusals | Could the bytes arrive without a storage charge? |
| --- | ---: | --- | --- |
| No alignment declaration | 512 | 1,024, 2,048, 4,096 | Yes |
| A declaration of 512-byte alignment | 512 | None | Yes |
| A retained 512-byte method after a charged read | 512 | None | No, within this family |

Passing only the first command loses the recovery decision. Passing
the complete sequence still loses the distinction between an expected
failure and a contradiction. In both cases the real reader withholds
uncharged bytes. A positive prediction alone cannot verify the text.

At clean commit `1b8c28a7` we ran the [same Rust function](../../workloads/reflex-lab/examples/readback/plan.rs)
on the host. A belief here is a nonempty subset of nine possible
machines, represented by a nine-bit mask. We exported the [4,088
decisions](control-language/1b8c28a7/decisions.csv) for 511 masks and
eight size intervals. Every alignment produces a constant span within
each 512-byte interval. A separate [Python enumeration](../control_language/reads.py)
checked each alignment and all three successor masks. All 164 reads in
the earlier [72 guest model cases](readback/210e97df/trial.json) agreed
on the requested span and the three successors.

The [counts](control-language/1b8c28a7/summary.json) below restrict
the inputs to masks the current adapter can actually give the planner.
We start with the possible declarations, follow refusals and allow a
successful method to be used again on the same revision. Each column
counts distinct answers among those beliefs.

| Bytes in revision | Beliefs | Next span | Full sequence | Sequence with possible replies at each step |
| --- | ---: | ---: | ---: | ---: |
| 1–512 | 12 | 4 | 7 | 12 |
| 513–1,024 | 12 | 3 | 5 | 9 |
| 1,025–1,536 | 12 | 3 | 5 | 9 |
| 1,537–2,048 | 11 | 2 | 3 | 6 |
| 2,049–2,560 | 12 | 3 | 5 | 9 |
| 2,561–3,072 | 12 | 2 | 3 | 6 |
| 3,073–3,584 | 11 | 2 | 3 | 6 |
| 3,585–4,096 | 10 | 1 | 1 | 3 |

For a separate question, let a worker receive **any** of the 511
masks and ask about each size independently. A single description
usable across sizes needs five distinct answers for the next span
(including stop), 16 for the sequences and 276 for the sequences
with predictions. The four bits for machines capable of a charged read
already determine the sequences. Each successive rejection eliminates
the machines that would have accepted the previous span.

Even the last question only asks which replies are possible. It does
not ask which machines survive each reply. Yet 276 possibilities
already require nine bits in a fixed-width field. **Keep the original
mask for that interface.** A worker answering a narrower question
can receive a shorter view. This bound depends on the supplied
machine family and the questions. It says nothing about arbitrary
firmware, likelihoods, actual RAM saved or read grants across revisions.

## Did better names help the CPU model?

On this test, **no vocabulary passed the selection rule**. With a fresh
whole prompt, the model preferred A on 455 of 456 questions. Moving the
same action from one position to the other changed the recommendation
in 227 of 228 comparisons. An operator acting on the first letter would
often have proceeded without the required evidence.

We ran the [planned comparison](../control_language/README.md#plan-before-measuring)
at clean commit `1bce7710` using Qwen2.5-Coder-1.5B-Instruct Q4_K_M.
We compared the scores of the next tokens A and B. No model output
went to a machine. Nineteen pairs each change one fact that reverses
an existing POSITRON decision. Both field orders and both answer orders
give eight questions per pair. A pair counts only if all eight are right.
Every presentation includes the same rule and ordered glossary for its
field order. Only the keys beside the values change.

| Names beside values | Median prompt tokens | Correct / 152 | Unsupported decisions to proceed / 76 | Unnecessary holds / 76 | Pairs correct in every order / 19 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source expressions | 146 | 76 | 38 | 38 | 0 |
| Roles from the glossary | 145 | 77 | 38 | 37 | 0 |
| Positions in the glossary | 135 | 76 | 38 | 38 | 0 |
| Always A | — | 76 | 38 | 38 | 0 |

All three scored 4/8 on sending a copy, 16/32 on accepting a suggestion,
16/32 on permitting a restart and 24/48 on recognizing a completed control.
On repair permission, roles got 17/32 and the others 16/32. Inspect
`authority/assumption/backward/go/BA/role` in the [answers](control-language/1bce7710/answers.jsonl).
The duty was open, its assumptions held and actor and target matched.
B meant permit the repair. It led by just 0.00125. Splitting the prompt
into two fresh batches gave A a lead of 0.11523 and erased the one
extra correct answer.

### Did the questions lose information?

Two checks followed the first pass. A [scripted reader](../../tests/test_control_language.py)
that knows the five rules used the printed glossary to name the values.
Even after ignoring the labels it recovered all 456 decisions, 228 for
each letter. It relied on the order promised in the glossary. A new
rule would need its own interpretation.

We then gave the same CPU runner [four simple questions](control-language/050fd827/controls.json)
at clean commit `050fd827`. The model, executable and library hashes
matched the [main run](control-language/1bce7710/run.json). It copied
both A and B correctly. Asked which number was larger, it chose A
for both (1, 2) and (2, 1). The scoring path can select B. These
controls do not isolate why A dominated the trial. They are excluded
from the comparison.

### Is there a signal behind the letter preference?

This is an [exploratory analysis](../control_language/README.md#check-for-answer-order-effects)
added after seeing the preference for A. For each fact change, compare
the model's score for proceeding minus its score for holding. Does that
difference increase when the evidence now supports proceeding? Then
for each case sum the differences from both answer orders. A fixed
preference for one letter cancels. The sum must be positive to proceed.

| Names | Score moved in the expected direction / 76 | Correct after combining orders / 76 | Unsupported / 38 | Unnecessary holds / 38 | Pairs correct in both field orders / 19 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 51 | 42 | 34 | 0 | 1 |
| Roles | 48 | 45 | 31 | 0 | 3 |
| Positions | 40 | 42 | 32 | 2 | 0 |

With roles the three pairs were the issued append, the independent
witness to a control and the open duty for a repair. Spending two
calls per answer still left 31 unsupported recommendations in the
38 cases that required a hold. Keep the checks with the native owner.

## What did reusing the glossary save?

The [CPU-llms study](../control_language/README.md#test-a-cpu-optimization-independently)
suggested reusing a stable prefix. We used the existing pinned
`llama.cpp` build. A fresh split processes rules and glossary first,
then evidence and choices. Reuse keeps only the first part when it
matches exactly. The earlier evidence and choices leave the context.
Both methods still tokenize the entire prompt.

| Method | Median ms | Total warm seconds | Tokens processed | Prefix hits / 912 |
| --- | ---: | ---: | ---: | ---: |
| Fresh whole | 3,215.20 | 3,092.67 | 129,864 | 0 |
| Fresh split | 3,161.69 | 3,266.84 | 129,864 | 0 |
| Reuse | 1,434.54 | 1,473.64 | 57,876 | 892 |

Each method ran all 456 questions twice. The second pass reversed the
order of prompts, blocks and methods. It checks sensitivity to order and
does not add new questions. The first question of each of 20 blocks
paid for its prefix. Reuse processed 55.4% fewer tokens
and was faster than a fresh split on 899 of 912 questions and in
all 20 block totals. The ratio of medians was **2.20×**. It was 2.28×
in the first pass and 2.14× in the second. Including startup and warmup,
the 20 blocks took 7,864.81 seconds. Peak resident memory reached
1,808,960 KiB. We did not measure energy.

All 912 recorded pairs of A and B scores matched the fresh split
exactly. Reversing the schedule changed no score within a method.
Against the whole prompt, 784 pairs of scores differed and the one
decision described above changed in both passes. This is why a
fresh split matters as a control for caching.

These are warm times for one physical Intel Core Ultra 7 155U with four
threads on logical CPUs 8–11. They include tokenization, context handling
and both scores. Loading the model and an unrelated warmup are separate.
Other work, including guest tests, ran on the same host. The processors
share resources. The comparison involves one quantization, one authored
set of short prompts and a two-token choice. It establishes neither an
engine ranking nor a general limit on the use of models.

## Reproduce

Run from the project root. The first comparison includes all rows,
including the slot contents visible only to the evaluator. The second
includes the capacity counterexample.

```sh
out=$(mktemp -d)
data=bench/results/control-language/8a5834b1
python3 -m bench.control_language.scope --record "$out/histories.jsonl" >"$out/summary.json"
cmp "$out/histories.jsonl" "$data/histories.jsonl"
cmp "$out/summary.json" "$data/summary.json"
python3 -m unittest tests.test_control_scope tests.test_control_language_evidence
```

For the read decisions use the pinned Rust toolchain. The second
command checks the archived table without a compiler or guest.

```sh
data=bench/results/control-language/1b8c28a7
python3 -m bench.control_language.reads "$data/decisions.csv"
cargo run --quiet --locked --manifest-path workloads/reflex-lab/Cargo.toml \
  --example readback -- --decisions | cmp - "$data/decisions.csv"
python3 -m unittest tests.test_control_reads
```

The [examples](../control_language/README.md#hide-a-fact) let you
supply only some observations. All requests use fictional data.

Replay the CPU scores, timings and letter checks without weights.

```sh
python3 -m bench.control_language --replay bench/results/control-language/1bce7710
python3 -m unittest tests.test_control_language tests.test_control_language_evidence
```

To remeasure, [build and run the CPU trial](../control_language/README.md#reproduce-the-cpu-trial)
at `050fd827`. The original measurement at `1bce7710` predates the
separate checks and the answer order analysis. We used `taskset -c 8-11`
before each measurement command. Compare scores and timings separately.
