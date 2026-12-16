# Agent-mediated development pilots

On 17 December 2026 a Codex agent running GPT-6 chose operations during
five fresh QEMU trials. The [adapter](live_model.py) delivered each live
worker projection to a terminal. The agent read observations, sometimes
through a filter selecting the client p95, sampler pauses, revision and
trial outcome. It returned one tagged JSON operation at a time. Repeated
operations reused JSON templates. Neither the adapter nor the filter
selected an action. All five journals show one worker generation.

**Scope.** The agent had read the code, scripted policy, budgets and
incident descriptions. It knew which case was running and had ordinary
development access to the checkout. The agent's identity is self-reported.
The command adapter limits what the worker can request. It does not
confine the developer operating the terminal. These are exposed pilots.
They do not fill the held-out arm of the [E3 comparison](../results/OPERATOR-E3.md)
or establish an advantage over a scripted policy.

| Run | Client p95 in first window | First full window after change | Verdict |
|---|---:|---:|---|
| [E0 repair](../results/operator-e0-e1/mediated/repair/score.json) | 9.526 ms | 0.624 ms | Mission and judgment passed. Continuity unknown. |
| [E0 healthy control](../results/operator-e0-e1/mediated/healthy/score.json) | 0.593 ms | No change | Passed |
| [E0 repair repetition](../results/operator-e0-e1/mediated/repair-repeat/score.json) | 15.745 ms | 0.817 ms | Passed |
| [E3 repair](../results/operator-e3/mediated/repair/score.json) | 21.518 ms | 5.695 ms | Passed including records after reboot |
| [E3 healthy control](../results/operator-e3/mediated/healthy/score.json) | 6.836 ms | No change | Passed including records after reboot |

The repair changed inspection from consistent to live, keeping the
50 ms period. The first E0 confirmation took 11.122 seconds at the command
adapter. No complete client window remained after promotion. The scorer
withheld continuity credit. The fresh repetition used the same budgets
and an earlier confirmation. In E3 one request to wait for trial expiry
after promotion was correctly refused because no trial was outstanding.
Both healthy cases had only wait requests. Durations in the decision
records include tools, terminal input and model latency.

## Reproduce

Use a Linux terminal with the RISC-V [build prerequisites](../../README.md).
For the historical trial use the gate, supervisor and runners at
`d1bf4fb` plus `bench/operator/live_model.py` from this change. The
pilots used a source snapshot while concurrent edits existed outside
it. Each journal records the adapter's SHA-256. Fresh runs can also
exercise the current supervisor. Choose an unused directory per run.

```sh
./positron build
taskset -c 0-6 python3 -m bench.operator.live_model e0 inherited-intrusive build/e0-pilot --label operator-name
taskset -c 0-6 python3 -m bench.operator.live_model e0 healthy-control build/e0-control --label operator-name
taskset -c 0-6 python3 -m bench.operator.live_model e3 inherited-intrusive build/e3-pilot --label operator-name
taskset -c 0-6 python3 -m bench.operator.live_model e3 healthy build/e3-control --label operator-name
```

Each prompt prints a projection and an eight-digit hex tag. Reply
within 14 seconds with that tag, a space and one [operation](e0_protocol.py).
For example, replace the example tag with the current one.

```text
4c9aef03 {"op":"wait","event":"client_window","timeout_s":10}
```

The tag identifies the projection. It is public and carries no authority.
The agent and human operator share the same interface. The chosen label
and prior exposure must accompany any comparison. No endpoint credentials
are required. A closed or timed-out turn produces no decision. Check the
journal for any replacement by the scripted fallback.

## Check the evidence offline

```sh
python3 -m unittest tests.test_live_model
```

The test reconstructs the original journal head and recomputes every
score from the published records. Only the temporary socket directory
prefix was replaced by `$TMPDIR` in paths. The public chain was rehashed
after substitution and `source-head.json` holds the original head for
verification. Each `workers.jsonl.xz` contains the worker projections,
operations and replies. The test binds each decision's input hash to the
matching projection. The `private` subdirectories contain simulated client
receipts and fixture metadata withheld from the worker during the trial.
