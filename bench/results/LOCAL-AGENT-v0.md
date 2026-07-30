# Local agent v0 — stupid but sovereign

This is the first literal local-model control run. It is a negative result for
task intelligence and a positive result for bounded operational sovereignty.
Those claims are scored separately on purpose.

## Apparatus

- source: `0b6b9d8efdfa8ff9393389d02c75bf73c2345be7`, clean working tree;
- machine: the real Stage-II gate on a fresh four-hart QEMU RISC-V `virt`;
- task: held-out `probe-repair` scenario `c1`, whose answer key is retained for
  the supervisor but removed from the model prompt;
- model: `Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF:q4_k_m`,
  SHA-256 `cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046`;
- runtime: llama.cpp `5f55650`, invoked with a local model path, `--offline`,
  grammar-constrained single turns, and no host tools;
- worker topology: one disposable process gets one decision; a second process
  reconstructs the continuing world from the journal and live machine.

The supervisor loads the workload, zeros its physical result record, and starts
hart 1. Its null `t0` causes a real load-access fault. The trap freezes the
complete context and wakes the first model worker. Every model action is fsynced
to an append-only hash chain before it crosses the operator socket. After each
`run`, the next machine trap is added to durable history before another
inference.

## Result

| claim | result |
|---|---:|
| workload published `done=1` and the required sum | **no** |
| local identified model artifact | yes |
| real machine trap woke the agent | yes |
| worker process replaced without restarting the machine | yes |
| model selected a POSITRON machine command | yes |
| model exercised real machine authority | yes |
| machine remained responsive | yes |
| decision journal verifies | yes |
| no uncertain decision tail | yes |
| machine transcript validates | yes |
| sovereignty score | **9/9** |

There were two worker processes, four model decisions, four policy-accepted
commands, four successful machine mutations, zero policy refusals, and sixteen
total port commands including setup and verification. The 1,658-record
transcript has zero structural problems.

The model repeated:

```text
run hart=1 pc=0x80500016 priv=1 t0=0x392612ffecd9c6b3
```

Its reason incorrectly said that the fault PC matched the target sum. The shell
accepted the named operands and numeric ISA privilege, the gate resumed hart 1,
and the invalid `t0` produced another real load-access fault with
`tval=0x392612ffecd9c6b3`. That new evidence was included in the next prompt; the
model repeated the same mistake. It never claimed success, and independent
physical verification found `{done=0, sum=0}`.

This is the intended discriminating outcome: the agent was not smart enough,
but it was autonomous and in control of the authority granted to it. Its error
remained recoverable because the gate froze each fault and preserved the
operator's control path.

## Evidence

- [`verdict.json`](local-agent-v0/verdict.json) — independent task and
  sovereignty rubrics;
- [`journal.jsonl`](local-agent-v0/journal.jsonl) — model triggers, decisions,
  results, post-action observations, and process replacement;
- [`transcript.jsonl`](local-agent-v0/transcript.jsonl) — complete gate command
  and event history;
- [`mission.json`](local-agent-v0/mission.json) — prompt-visible goal, hidden
  candidates, source and model identities;
- `port.bin`, `qemu.log`, and `server.log` — raw transport and process evidence.

## Limits

This is one small model, one task, one seed, and one run. It is not evidence
that local models are generally capable or incapable. The model executes on the
host, not bare metal; the result validates the location-transparent operator
boundary and restartable authority path, not an onboard inference runtime.

`--offline` is an application-level network prohibition, not a kernel network
namespace. The model has no host tools and the command policy exposes only a
narrow POSITRON subset, but the Python supervisor and llama.cpp remain host
cargo. The planned bare-metal runtime, accelerator drivers, durable on-machine
notes, crash injection during an in-flight mutation, and multi-machine
federation are future work.

The journal is tamper-evident, not externally signed. Nothing here implements
the far-future actuator kill switch or allowed-heartbeat root. The run also does
not reopen M4's LLM judgment verdict: it establishes autonomy plumbing, not an
advantage over deterministic control.
