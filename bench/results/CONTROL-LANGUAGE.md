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

The [examples](../control_language/README.md#hide-a-fact) let you
supply only some observations. All requests use fictional data.
