# A constrained model arm for E3

Can a model keep the record store within the 12 ms p95 budget while
preserving the records and recovering control? Use the same RISC-V
supervisor, workload and [three scorers](e3_score.py) as the
[scripted experiment](../operator_e3.py). The [resident plan](RESIDENT.md)
calls for 11 held-out incidents × 3 arms × 5 repetitions.

## Rehearse without scoring held-out incidents

From a Linux checkout with the [RISC-V prerequisites](../../README.md),
use a fresh output directory. The tests need neither QEMU nor a model.
The smoke run boots QEMU and sends the existing scripted policy through a
temporary Unix socket. No independent judgment is measured by this run.

```sh
python3 -m unittest tests.test_e3_blind tests.test_e3_local
./positron build
python3 -m bench.operator.e3_blind smoke build/e3-blind/rehearsal
```

For a real development run, follow the [offline worker guide](E3_LOCAL.md).
Both rehearsal modes reject held-out incidents. The historical E3 batch
and [mediated pilots](MEDIATED.md) keep their original commands.

## Freeze and run the comparison

Keep the machine idle, use the same CPU sets for all arms, and choose
disjoint CPU sets for the runner and inference. The examples use a host
with CPUs 0–11. Adjust both sets before freezing on a smaller host.
Start a fresh service on the pinned engine and weights from the worker
guide. Its directory must be private and its log empty before startup.

```sh
umask 077
mkdir -p build/isolated/socket build/e3-blind
taskset -c 8-11 python3 -m bench.operator.e3_local \\
    --socket "$PWD/build/isolated/socket/matrix" > build/isolated/matrix-audit.jsonl
```

In another shell, wait for the service to emit its header. Freeze before
running the first scored case. Keep the plan with the published evidence.

```sh
export POSITRON_E3_SOCKET="$PWD/build/isolated/socket/matrix"
audit=build/isolated/matrix-audit.jsonl
plan=build/e3-blind/plan.json
taskset -c 0-6 python3 -m bench.operator.e3_blind freeze \\
    qwen2.5-coder-1.5b-q4_k_m greedy "$plan" --audit "$audit"
sha256sum "$plan"
```

The plan pins the service audit header, including generation options,
mount digests, worker code and zero API cost. It also records the model,
effort, instructions, tool access, timing limits, supervisor, adapter,
workload images, incident file, scoring code, host versions and order.
The order is a deterministic shuffle within each repetition. Each block
contains every held-out case once per arm with that case's workload seed.

The following command runs **all 165 trials**, one at a time. Allow
several hours. Use the same service and leave the audit header alone
between freezing and starting. Stop the service with Ctrl+C after the run.

```sh
taskset -c 0-6 python3 -m bench.operator.e3_blind batch \\
    "$plan" build/e3-blind/matrix --audit "$audit"
```

The runner recomputes the plan before starting, refuses drift or an
existing destination, and updates `summary.json` after each trial.
An interrupted batch is partial. Preserve the incomplete results and
their audit. Start any repetition of the full comparison in a new
directory with its own audit. Keep raw trial folders private until
reviewed for publication.

Keep the new private `matrix.prompts.jsonl` file beside the socket with
the service audit. Verify it without starting a model after the run.

```sh
python3 -m bench.operator.e3_local --socket "$POSITRON_E3_SOCKET" --check-audit "$audit"
```

This compares the recorded input for each sent turn with the service's
hashes. The public historical comparison below retains only hashes and
the earlier reconstruction counts. The input text cannot be recovered
from those files alone.

## Recount the published comparison

The [frozen run](../results/OPERATOR-E3.md#frozen-comparison-on-the-revised-supervisor)
used commit `6d2a3f5`. Recreate its checkout and build to repeat the
batch. The plan hashes the operator modules, including modules the
workload does not call. Use the current checkout to recount the archive.

```sh
evidence=bench/results/operator-e3/blind
python3 -m bench.e3_comparison "$evidence/summary.json.xz" \
    --audit "$evidence/service.jsonl.xz"
python3 -m unittest tests.test_e3_comparison
```

The recount checks slot order against the frozen plan hash, compares the
stored scores with their summaries, and checks the service log header,
digest, turn uniqueness, call count and usage. `valid` uses each arm's
own usable trials. `matched` drops the entire incident and repetition
when any arm has an invalid fixture. `all` includes unusable trials for
diagnosing coverage. Never use that group to claim recovery from an
undelivered fault. A successful recount checks the archive's consistency.
Read the fixture, service match and attribution fields for experimental
outcomes.

Use the full set of local trial logs to prepare a new archive from this
protocol. Run the frozen scorer and model adapter with a fresh output
directory. Review both decompressed outputs before publishing.

```sh
python3 -m bench.e3_comparison build/e3-blind/matrix/summary.json \
    --audit build/isolated/matrix-audit.jsonl --archive build/e3-reviewed
```

Before writing the archive the tool repeats the score from each raw
trial, repeats model attribution and checks the full service reconciliation.
It also reconstructs prompts, available actions and returned decisions
from private projections and compares their hashes to the service log.
`prompt_check` counts the last client window visible on each linked call,
including replies still in flight at shutdown. This diagnostic was added
after freezing. It has no role in scoring. The archive contains per-trial
terms and measurement summaries, the diagnostic counts and the service
audit. It omits raw projections, machine logs and disk images. Readers
can recount outcomes but cannot repeat the raw checks from those
aggregates alone.

## Evidence boundary

The supervisor and Python adapter are trusted. A new adapter process
opens one local connection per decision. The wire message contains the
model and effort labels, operation instructions, no tools, one live
projection and its turn digest. The projection includes the mission,
boot, generation, cycle and observations. The adapter checks observation
sources and allowed fields recursively. This prevents an accidental new
field carrying the filename, incident or answer. It relies on the trusted
supervisor for the contents of approved text fields.

The service gives the inference process a compact rendering and
grammar from that turn. Its isolated process starts afresh even between
turns within a trial. History can enter through live observations, such
as the supervisor's record of a previous decision. No developer chat,
checkout, trial path, incident labels, evaluation, previous session or
tool interface enters the inference process. The [worker guide](E3_LOCAL.md)
describes the restricted action menu and the operating system boundary.
A socket alone provides no isolation or model attestation.

The adapter rejects wrong turns, extra fields, duplicate keys, oversized
messages, malformed usage, out-of-scope operations and attempts to supply
a boot, generation or request id. The host applies the existing worker
protocol and supervisor checks. On failure the adapter records a category
and emits no decision. The existing worker can insert a short wait or
exit after three consecutive errors. The supervisor handles replacement
and scripted fallback. Its 20 s silence limit is separate from the 12 s
inference, 14 s socket and 15 s command limits.

## Reading a result

- Check fixture validity first. Inspect each trial's `score.json` for
  records, client service, continuity and judgment. A zero CLI status
  means the valid run can be attributed. It does not mean the model passed.
- `attribution` reports policies and start causes by generation. A
  scripted fallback is listed explicitly even when the service recovers.
  Compare model and scripted results using all trials, counting missing
  evidence, failures and replacements separately.
- Accepted and refused operations require the journaled observation hash,
  adapter input, turn and corresponding supervisor request digest to agree.
  A missing answer while the supervisor ends the run is marked
  `end-in-flight`. A recorded answer without a forwarded request at
  shutdown is `end-before-forward`. Neither counts as a model action.
  Missing evidence elsewhere stays unknown. Timeout, invalid output or
  unavailability makes attribution incomplete.
- Per-worker usage becomes unknown when any turn lacks a count. With
  `--audit`, `service` additionally checks the expected turns and returned
  decision hashes and counts **all** logged inference, including a final
  reply after shutdown. API microdollars exclude compute and electricity.
  A missing or mismatched audit prevents a successful batch exit.
- These incidents are public. A fresh, isolated worker limits exposure
  during inference. The host, evaluator and adapter authors can see the
  cases. Any gain needs confirmation on a new sealed series.
