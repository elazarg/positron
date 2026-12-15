# Let the running machine choose its implementation

The external operator has two timescales. A small online learner tests
implementation choices on real requests. A slower operator can read
telemetry and propose another choice without holding up the caller. Both
can leave the application's behavior alone. Learning is opt-in.

## Try it

With the normal POSITRON toolchain and QEMU on Linux, choose a fresh session.

```sh
./positron build gate dos-drive user-relay
./positron bench optimize --workdir run/first
./positron bench optimize --verify run/first
```

This starts one four-hart machine and a separate client process. The client
reads records and asks for classifications. It sends the same changing
workload twice over one Unix socket. The operator enables learning while
handling request 769. The client checks every sector against generated
data and every action against its own comparison. It times the whole
round trip, including exploration, checks and reporting. No DOSBox-X or
game data is needed for this experiment.

For a slower demonstration run the dashboard in another terminal. Start
the client with a delay between requests so you can follow the run.
The delay changes the workload and can expose the drive's idle behavior.

```sh
./positron dashboard --open
./positron bench optimize --live --workdir run/paced
```

Choose **Sessions**, select `run/paced` and open **Controller**. After the
fixed pass, the drive and decisions each acquire a history. Click a bar
for the measured window and the next choice. See the [recorded
measurements](../../bench/results/OPTIMIZE.md) for both traffic patterns.

The same learners work inside the DOS world. Rebuild the drive first.
The [DOS setup](README.md) and the prerequisites for [control
discovery](DISCOVERY.md) or [in-play decisions](EVOLVE.md) apply.

```sh
./positron world dos --optimize
./positron world dos --evolve --optimize
./positron bench discover --optimize
./positron bench in-play --optimize
```

The first command tunes disk reads on the persistent drive. It leaves
shell supervision off. The second also tunes installed declarative rules.
The two demonstrations use private disks. Add `--auto` to either demonstration
for automated input and independent screen checks on Xvfb.

## What the learner can change

[The bandit](../../harness/worlds/optimization.py) learns a separate cost
for each strategy and working set size. Every eight completions it counts
distinct keys. One or two keys, three or four keys and five to eight keys
have separate estimates. The last observed size predicts the next one.
An estimate starts at the first observation, then gives half its weight
to each new observation. Revisiting an earlier working set reuses its
estimates. The learner receives no phase boundaries or game names.

Each new choice gets two observations per context. This lets a cold cache
fill. The cheapest measured choice then serves by default. Every 16 windows
in a context the learner tries the least recently measured choice within
four times the best cost. Every 128 windows even the expensive paths are
eligible. It keeps learning during exploitation. An abrupt change can
take several windows to detect. Different inputs with equal cardinality
can still need different policies.

The score adds median elapsed time and mean host thread CPU time per call
in nanoseconds, plus a policy price of 0.25 ns per additional idle poll
above 500,000. This prices latency and busy waiting separately. Extra
polls count guest iterations before reads, with one interval of lag.
The price expresses a preference. Guest CPU time and energy remain unmeasured. Window
logging and training occur after sampling. The independent client includes
that overhead. The two learners optimize their own costs, so a combination
can still lose on end-to-end latency.

### Drive on hart 1

| Strategy | Slot index | Idle poll limit before waiting for an interrupt |
|---|---|---:|
| direct | Original block number | 500,000 |
| folded | Block number XOR itself shifted right by 9 | 500,000 |
| ready-direct | Original block number | 16,000,000 |
| ready-folded | Folded block number | 16,000,000 |

The file hash is mixed into each index. Each read names its placement and
the next idle policy. The [resident driver](../../workloads/dos-drive/src/main.rs)
discards the tags on a placement change. A fill or write uses the current
placement, so an old mapping cannot hide a stale copy. Reindexing leaves
the backing file, protection and counters intact. A longer wait before
sleep can occupy a host core. When optimizing, the single requester
publishes counters from the latest acknowledgement instead of issuing an
extra statistics request. Gate monitoring continues.

### Program decisions on hart 3

| Strategy | Work per request |
|---|---|
| fresh | Clear, load and republish the 2 MiB window, then run the rule |
| resident | Reuse the generated code, restore entry registers and replace all inputs |
| spin | Use resident execution and poll up to 25 µs before yielding |
| memo | Run resident code on a miss and remember 32 answers in LRU order |

The only code eligible for residency comes from the ordered rules compiler.
Its output loads input words, compares, branches and returns. Any change
that adds stores or stateful instructions needs to revisit this assumption.
The workshop clears its binding before running arbitrary code or attempting
an invocation. Only successful compiled execution restores it. A new
binding reloads the window and starts with empty answer caches. A memo
key includes every input field used on either side of any comparison.
Each cached answer originated on hart 3.

The operator independently interprets the rule to check each answer and
checks the current action mask even on hits. A bad optimized result
disqualifies the strategy and triggers fresh evaluation of the same call.
A failed fresh evaluation follows the existing rule withdrawal path.
Raw RV64 and Unix providers retain full clearing. DOS receipt tracking,
promotion and screen checks keep their original meaning. A genuine hart
timeout can still require recovery, which the benchmark counts as an
interruption.

## Let an external AI join

After the first eight adaptive calls, inspect recent telemetry for one
layer. A local process can submit one strategy per binding. These examples
can run in a second terminal during the paced experiment.

```sh
python3 -m bench.operator.tune run/paced drive
python3 -m bench.operator.tune run/paced drive --offer '{"spin_us":12,"cache":8}'
python3 -m bench.operator.tune run/paced decisions --offer '{"spin_us":25,"cache":4}'
```

`spin_us` is the host polling budget from 0 to 100. For the drive,
`cache` is the XOR shift from 1 to 32, or 0 for direct placement. The
advisor's drive profile uses the short guest idle budget. For decisions,
`cache` is a resident rule's LRU capacity from 0 to 128. The supervisor
validates these integers. The learner alone decides whether to use the
strategy again. Watch for `admission`, then `profile` equal to `advisor`.
A queued proposal can arrive too late. A new launch or rule binding gets a
new token. Keep write access to the session directory private.

Alternatively, explicitly select a model in place of a local offer.

```sh
python3 -m bench.operator.tune run/paced decisions --model "$MODEL"
```

This separate worker uses `OPENAI_API_KEY` and sends the layer and up to
twelve windows of aggregate measurements and profile costs to the OpenAI
API. It omits the binding token, rule, filenames, records and input values.
A slow or unavailable worker leaves the local learner running. No model
service is invoked by the benchmark itself.

## Synthesizing a new implementation

```sh
./positron build gate dos-drive user-relay
./positron world dos --synthesize
./positron bench synthesize --compare --seed 137 --workdir run/compare
```

Use `--synthesize` for the experimental drive compiler or `--optimize`
for the previous profile learner. Each needs sole control of placement.
The DOS switch learns indexing for ordinary reads. It leaves the game
and its decision interface alone. The benchmark adds a record service
whose contract permits executing a comparison inside a read.

The [synthesizer](../../harness/worlds/dos/synthesis.py) collects 32
completed requests. It estimates avoidable misses by replaying the first
16 keys through a cold simulated cache. When repeated keys collide, it
constructs an XOR of right-shifted block numbers. Each step chooses the
slice that reduces misses most, using greater slot occupancy to break
ties. Earlier expressions that failed a live trial stay excluded for
this binding. A candidate must reduce predicted misses on the remaining
16 calls. No recurring collision means no reason to change placement.

For the record service, if the separate decision consumes at least a
fifth of median service time, the optimizer can compile that decision
into the drive. Each input must bind to an aligned little-endian word
in the 512-byte record or to one supplied 16-bit parameter. Subtract
32,768 from unsigned inputs to obtain the signed rule domain. Each
comparison has a record field on its left. The right may also be a
constant or the parameter. Order and fallback are preserved. Every
action is checked against the original rule and the current mask. A bad
action or a superseding installation disables the fused path. A fresh
decision on the same bytes must pass the checks before publication.

The driver compiles in its own cell between requests. The new program
starts with cold tags. After another 32 requests, it must lower median
internal latency by at least 5% to remain active. Otherwise the operator
reinstalls the previous plan for subsequent reads. That trial can be
misleading when traffic changes. Client measurements include installation
time, which the internal median omits. The optimizer currently uses a
deterministic search and a local cost rule. No model API or submitted
machine code is involved.

Open **Live synthesis · 21 strategies** in the dashboard. The [measurement
report](../../bench/results/SYNTHESIS.md) includes the interrupted control,
three complete comparisons, how to check each installation and the
separate portability experiments.
