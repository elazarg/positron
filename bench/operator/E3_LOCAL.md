# Local Qwen worker for E3

The operator uses one machine-local model decision per projection. The trusted
adapter and supervisor handle transport, protocol fields, validation and
recovery. Inference runs in a fresh Linux namespace each turn. Nothing here
boots or contacts the Predator.

## Rebuild the development setup

Use x86-64 Linux, glibc, an enabled unprivileged user namespace, Bubblewrap
with `--ro-bind-fd` and `--disable-userns`, Python 3.11 or later, and the usual
E3 QEMU prerequisites. Run the following from the checkout root in a fresh
`build/isolated` directory. Only acquisition needs the network.

```sh
set -eu
umask 077
base=build/isolated
mkdir -p "$base/llama" "$base/socket"
curl -fL https://codeload.github.com/ggml-org/llama.cpp/tar.gz/5f55650 -o "$base/llama.tgz"
echo "7936f5a8ac5383ae22948370e0cd746cca26c6c74d217a215080bc7ada22f984  $base/llama.tgz" | sha256sum -c -
tar -xzf "$base/llama.tgz" --strip-components=1 -C "$base/llama"
cmake -S "$base/llama" -B "$base/lbuild" -DCMAKE_BUILD_TYPE=Release \
    -DLLAMA_BUILD_SERVER=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_CURL=OFF
cmake --build "$base/lbuild" --target llama-completion -j4
rev=f86cb2c1fa58255f8052cc32aeede1b7482d4361
repo=https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF
curl -fL "$repo/resolve/$rev/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf" -o "$base/qwen.gguf"
echo "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046  $base/qwen.gguf" | sha256sum -c -
python3 -m unittest tests.test_e3_local -v
```

The development build used the `llama.cpp-5f55650/` source archive with
GCC 15.2. CMake detected the enclosing POSITRON repository during the build,
so the engine reported `91457b9` in its version output. The archive hash
identifies the engine source. Native CPU flags, compiler and shared libraries
can change the binary hashes across hosts. The service records the mounted
binaries and enforces the model hash used in the [earlier local
trial](../results/LOCAL-AGENT-v0.md).

## Run one development trial

From one terminal, start the service with a private socket directory and a
fresh audit file. Wait for its first line to be written before connecting.

```sh
umask 077
mkdir -p build/isolated/socket
python3 -m bench.operator.e3_local --socket "$PWD/build/isolated/socket/e3" \
    > build/isolated/dev-final-audit.jsonl
```

From another terminal, run the development incident on the same host.

```sh
export POSITRON_E3_SOCKET="$PWD/build/isolated/socket/e3"
python3 -m bench.operator.e3_blind development qwen2.5-coder-1.5b-q4_k_m greedy \
    build/e3-blind/devfinal --case inherited-intrusive --audit build/isolated/dev-final-audit.jsonl
```

Stop the service with Ctrl+C after outstanding calls have finished. Keep
scratch outputs local. Start a new service and audit file before a scored
batch. Use a fresh socket name for each run. Existing sockets and
prompt files are never replaced.

The service writes the complete prompt and grammar to an owner-only
file beside the socket before each inference. Keep that file private
with the original run. Given the original socket path and service log,
check every sent turn offline after shutdown with
`python3 -m bench.operator.e3_local --socket "$POSITRON_E3_SOCKET" --check-audit build/isolated/dev-final-audit.jsonl`.
The check reads the file named by adding `.prompts.jsonl` to the socket
path. It fails on a missing prompt or digest mismatch, and counts
unmatched inputs such as requests whose inference never finished.
Run `python3 -m unittest tests.test_e3_local` for an offline fixture.

Read `development.json` for fixture validity, worker attribution, service
reconciliation and the three verdicts. A successful command means the run
was valid and attributable. The operator can still fail the task.

### Development observations

In the first smoke trial Qwen answered `WAIT` six times. The fixture was
valid and the record and continuity checks passed, but the client and
decision checks failed. The initial attribution code could only match
five replies. The service then gained a decision digest and explicit
zero API cost in its header, and the runner gained separate accounting for
calls in flight when a worker exits.

For the audit check, the service ran with `taskset -c 8-11` and the runner
with `taskset -c 7,12,13` during other host tests. Five calls matched the
audit, including four accepted waits and one wait in flight at shutdown.
They took 5.94–9.53 s per call and 1,603 input and five generated tokens in
total. No scripted fallback or supervisor timeout occurred. **The fixture
was invalid.** Median port holding time reached 291.6 ms in one window
against the 25 ms limit. This checks accounting only. Leave the host free
for scoring and check `host_carried` before interpreting any verdict.

## What the model decides

The worker checks the incoming model and effort, request digest, instructions,
empty tool list and projection schema. It translates that request into one
compact Qwen chat prompt. The prompt includes the owner's goal, test limits,
current mode, revision, period, fence, up to three recent client windows
with associated pause and progress summaries, and any outstanding trial's
state, prediction verdict and expiry. A missing measurement remains missing.
It omits raw logs, worker telemetry, prior reasoning, case names, fixture
labels, scheduling, scorers and private client records.

| Qwen output | Fixed adapter behavior |
| --- | --- |
| `WAIT` | Wait up to ten seconds for a client window. |
| `ESCALATE` | Ask the owner to review service health and inspection settings. |
| `CONSISTENT` or `LIVE` | Request the selected inspection mode at the current period. |
| `KEEP` or `REVERT` plus `fixed`, `harmful` or `inconclusive` | Resolve the outstanding trial with the selected action and claim. |

The grammar enables the trial actions when there is no outstanding trial,
and the resolution actions when one exists. Wait and escalate are always
available. No measured value selects or scores the alternatives in the
adapter. Qwen chooses greedily with seed 1, four CPU threads and at most
16 generated tokens in a 2,048-token context. It can make a poor choice
or request something the supervisor refuses.

The adapter binds trial identifiers, the current revision, IDs of observations
summarized in the prompt and a fixed hypothesis template. Each trial lasts 30 s,
predicts meeting the mission's p95 limit within 20 s, and requests reversion
when progress evidence exceeds 1,000 ms of age. This evaluates a constrained
choice of operations. It gives no evidence of independent hypothesis writing,
citation selection, tuning periods, or choosing timeouts.

## Isolation and evidence

The trusted Python service resolves the trusted local executable's libraries
with `ldd`. It pins open descriptors, checks the GGUF digest on startup and
checks file change times before each inference. Bubblewrap mounts only
those files read-only inside a fresh root with an empty temporary directory.
It isolates the network and PID namespaces, drops capabilities, clears the
environment and exposes no checkout, home, host filesystem directories, host
devices, tool interface or previous KV cache. An integration test uses a
small C probe to verify that fresh invocations cannot reach the host's
abstract Unix socket, read the host environment, write the model, or see
the earlier invocation's scratch file. On machines lacking the required
kernel features the probe skips and actual inference fails closed.

The isolation boundary surrounds the inference process. The checkout,
supervisor, adapter, host service, build, OS and same-account owner are
trusted. In particular, the worker hash and audit file document a run and
cannot attest to it against a malicious host.

A 12 s subprocess deadline leaves room inside the adapter's 14 s socket
timeout. Invalid output, sandbox failure and timeout close the connection
without generating a substitute operation. The supervisor controls recovery.

The first audit line records the worker, Bubblewrap and mounted file hashes
with generation options. Successful calls record the turn, prompt, grammar
and decision hashes, worker generation and cycle, model choice, wall time
and token counts. The counts come from llama.cpp's prompt evaluation tokens
and generated evaluation runs, excluding the final end marker. Missing
counts stay null. Cost is zero in API microdollars. CPU time, electricity
and hardware costs are outside this metric. A sent reply may arrive after
its worker is gone. Count accepted operations from the supervisor record
and model work from the service audit separately.
