# Local operator embodiments

This directory contains process/runtime glue above the POSITRON operator shell.
It does not add machine verbs or authority.

## Persistent machine bridge

`opctl.py serve` owns one shell session and one QEMU machine behind a Unix
socket. One-shot clients can come and go without rebooting the world. While no
client exists—or a local model is thinking—the bridge maintains the gate's
operator-reachability obligation and retains semantic events. `watch` provides
the event-to-invocation edge.

The client retries only before connecting. Once command delivery starts, a lost
reply is reported as uncertain and is never automatically repeated; blindly
retrying `run`, `poke`, or `park` would violate exactly-once reasoning.

## Local sovereign-agent experiment

`local_agent.py` runs one grammar-constrained inference per decision:

```sh
./positron bench local-agent experiment \
  --workdir run/local-agent-trial \
  --llama-cli /path/to/llama-cli \
  --model /path/to/model.gguf
```

The supervisor:

1. boots the real gate and loads the held-out `probe-repair` workload;
2. waits for its real load-fault trap;
3. gives the model only the mission, durable history, and a narrow shell
   authority set—never a host shell or the hidden answer key;
4. fsyncs each decision into a hash-chained journal before sending a command;
5. feeds a post-`run` trap back into the next deliberation;
6. destroys the first agent worker and starts a second without restarting QEMU;
7. checks the physical result record, journal, source/model identities, machine
   responsiveness, and transcript.

An uncertain read may be replayed after a worker crash. An uncertain mutation
is never replayed: the successor records live `hello`, register, and result
observations and chooses afresh. The final verdict has separate `task` and
`sovereignty` sections so weak intelligence cannot masquerade as failed
autonomy, or vice versa.

The model is invoked with a local path, `--offline`, no host tools, and a GBNF
action grammar. The experiment does not install inference inside the emulated
machine; it proves the location-transparent control path needed before an
onboard runtime is worthwhile.

## Live Unix worker

Start a [session with `--evolve`](../../worlds/unix/README.md#writing-behavior-after-login).
From a second terminal, attach a worker while the shell runs.

```sh
python3 -m bench.operator.unix_worker run/lab --steps 4 \
  --mission "Observe the next uname call. Preserve Linux and riscv64. Delegate if uncertain."
```

Default operation is local. Read one JSON observation from standard output
and write one JSON decision on standard input. The worker emits the result
and decision duration in microseconds, then observes again. For example,
send this line, then run `uname -r` in the guest.

```json
{"action":"watch","args":["160","5000"],"prediction":"The next uname request will be held for up to 5 seconds."}
```

Respond with an `answer` including the current request ID, or issue
`{"action":"cancel","args":[],"prediction":"The current provider will answer."}`.
Use `stop` with empty arguments to end the worker. An armed watch can outlive
its worker, with a bounded delay on the next matching call. A temporary
installation expires on its original schedule.

The [worker](unix_worker.py) binds each decision to the observed revision.
Arguments omit the revision. The available actions are `watch`, `answer`,
`cancel`, `stage`, `test`, `try`, `keep`, `revert`, `wait` and `stop`.
Unlike the control CLI, the worker takes raw little-endian code in hex
as the second argument to `stage`. It wraps the bytes at address 0x10000
in a single ELF segment. See the [ABI](../../worlds/unix/PROVIDER.md).
A response never supplies a host path, shell command or host Python code.

### Optional GPT-6.3 Astra connection

Add `--astra` with `OPENAI_API_KEY` in the worker environment to use
[GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)
through [structured Responses API decisions](https://developers.openai.com/api/docs/guides/structured-outputs).
This sends data to OpenAI and can incur charges. Each decision makes one
request. Start with a disposable session, a short mission and a small
`--steps` limit. The request includes the mission, aggregate counters,
provider metadata, the currently held register request if any, recent
outcomes and up to four previous decisions and responses. This can include
generated code and preview bytes. The API request uses `store: false`.
The worker omits the full transcript, terminal input and unrelated raw
register frames. Keep private data out of the experiment.

The offline tests supply structured responses and exercise code installation
against QEMU. Model behavior, access and inference latency require a separate
live run. Decision time includes network time or local input wait. The
supervisor measures how long a caller was held and how long each program
ran. A successful control operation is distinct from a client observation.
The worker currently has no independent client feed or durable memory.

The [first measurements](../results/UNIX-EVOLUTION-v0.md) separate the
time to supply new behavior from later execution costs and client latency.
Run `python3 -m bench.operator.unix_timing run/measure` for the scripted
comparison without an API key.

## DOS workers

[Improvisation](../../worlds/dos/LIVE.md) runs two independent copies
of [dos_worker](dos_worker.py) against an opt-in live DOS session.
Instinct receives the first opportunity to act. Operator sees what was
committed and can follow subsequent launches or reserve a later command.
Each process takes local JSON by default. Explicit `--model` selection
uses the shared structured decision adapter and sends projected guest
data to the API. See the [evidence and limits](../results/DOS-IMPROVISATION.md).

## Live optimization advisor

Use [tune](tune.py) to inspect a running learner, propose one additional
strategy or ask a model to propose it. The [guide](../../worlds/dos/OPTIMIZE.md)
covers timing, the local interface and what the opt-in API call shares.
Every trial is scored on subsequent calls.
