# Ganglion autonomy

Follow [Immediate work](../../PLAN.md#immediate-work) for the build order.
The same request and verification rules below apply regardless of where
the worker runs.

**Direction, 20 December 2026.** Give the operator one point of view
wherever it reasons. Prove that it can pursue a goal through a change
of worker, the loss of the ThinkPad and a period with no network.

## Where Ganglion lives

**“I” is the continuing operator. “Here” is the workspace it operates.**
On the Predator, “my display” is the built-in panel and “what can I
save to?” is answered by the Predator's current storage offers. A model
running on the ThinkPad might see a folder offered by a service. Its
own working directory has no special meaning. The same rule applies in
a [native process](../../worlds/native/README.md), a [tab](../../worlds/tab/README.md)
and a guest. Show where each decision ran separately.

For example, give Ganglion a standing instruction.

> Keep a copy of this draft when the store returns. Tell me when I
> can restart without losing work.

Suppose the user selected `sun`, closed the conversation and typed
`sunrise`. The returning store should wake Ganglion. After readback the
right answer is **“I verified the earlier revision. Your latest edits
are still in RAM.”** The copy request covers one snapshot. Keep watching
for the user to save or discard the later edits. Until then the restart
question stays open. The monitor can show this without exposing the text.

[Where to put a decision](PLACEMENT.md) examines response deadlines,
device groups, overlapping tasks and a stalled parent. Topology is an
experimental question.

The [machine's own state](BODY.md) includes expectations about how
an action will change its senses. Record those expectations with the
owner and compare them with independent observations even when an
adviser is unavailable. The first test uses a rendered dashboard.

### The operating loop

1. **Wake** on a user request, a change the current goal depends on, a
   due check or an operation result. Stay idle between events. Input,
   drawing and device deadlines keep running independently.
2. **Observe** the current workspace. Supply the user's words, standing
   goals, relevant conversation, selected revisions, available operations,
   pending attempts, last verified results and the age of observations.
   Give the worker a way to ask for more evidence. Start with names,
   roles and IDs when document contents are unnecessary.
3. **Decide** which observation or action to request, what result to
   expect, which event to await or what to ask the user. Let a model
   take several turns with real tool results. A simple worker can make
   the same choices for familiar cases. Finish on verification or
   cancellation. When blocked, out of time or over budget, pause and
   show what would let the task resume.
4. **Act and check** at the workspace. One owner checks the proposal
   against the current request, boot, worker and service. It rechecks
   the selection while resolving a reference, then uses the bound
   snapshot. Record the attempt before dispatch. If the reply is lost,
   check the destination for the expected revision before deciding
   whether to retry. Return the observation to step 2.

Keep the **operator and its history**, **current workspace and boot**,
and **worker instance** distinct. The workspace holds the authoritative
record for the first experiment. Keep the conversation and unresolved
questions with it, including what to wake on next. A replacement worker
gets a summary plus the original request, pending effects and fresh
observations. Drop superseded proposals and keep any dispatched effects.
A new boot must rediscover services and reconcile outstanding work before
acting. A new model should need no saved chat session to continue.

Initially this continuity lasts only while the workspace is running. Test
restart with a private journal in the hosted workspace, then on dedicated
removable storage. Preserve a single owner during any later handoff to
another machine. A separate, authorized running copy would be needed
to keep thinking while the Predator is off. It could plan with dated
evidence and await reconnection. It could not observe the powered-off
laptop or declare a pending local write successful.

**Test the point of view in both directions.** Give the worker's host a
different note with the same title. Move the worker and keep the workspace
fixed. Its answer must still describe the workspace's note. Then keep
the worker fixed and switch its workspace from the Predator to a tab.
Ask “what can I save to here?” Require the answer and available tools to
change with the store offers. Never carry a pending write across that
switch. It still belongs to the original workspace.

### Three ways to run the same task

| Stage | Where the decision runs | Decisive test |
|---|---|---|
| External worker through the ThinkPad | A process or online model reached by the ThinkPad. The Predator presents the task and checks operations. | Replace the worker with a fresh one while a write reply is missing. Deliver the old answer late. Finish without another user request. |
| Direct Internet | The Predator sends an outbound request to an inference service over the owner's network. | Boot with the ThinkPad off. From the Predator ask a new question requiring a live observation, complete a round trip and verify a local result. Interrupt the connection and resume the same task. |
| Local | The Predator CPU runs the decision loop. Compare the small planner and an optional language model separately. | Boot offline with the ThinkPad off. Introduce a new event after boot. Choose an action, check its result and report what remains unknown. Measure fresh language requests separately. |

Keep the local planner in the **first** build. Direct Internet and
on-device language inference can then progress independently. Use a
store independent of the ThinkPad for both untethered tests. Before one
exists, count a selected draft locally and check the report in RAM. That
can prove a tool round trip and continued editing. It cannot prove a
save. Repeat the full task with restart and readback once storage exists.

### The hosted worker interface

The [native window](../../worlds/native/README.md#ask-ganglion) exercises
one task. Its [owner](../../harness/autonomy.py) can run the
[reference rule](../../harness/workspace_worker.py) in place or start
a new process per turn. A trusted executable selected with `--adviser`
uses the same interface. The editor writes one JSON object to standard
input and closes it. Return one JSON object followed by a newline on
standard output within five seconds. For example, when the offered
turn is `abc` and the referent is unclear, return
`{"turn":"abc","choice":"ask"}`.

- Every version 1 turn includes the operator, workspace, boot, worker
  generation, request ID, one-use turn ID, user's words, observations
  and a list of allowed choices. A destination is an offered name. A
  cached offer carries its age in milliseconds. Commands receive no
  draft bytes or folder path through the interface. Text typed into
  the request itself is shared. The process runs with host permissions.
- For `resolve`, inspect the visible roles and selection. Propose
  `draft`, `counts` when visible, or `ask`. The first turn can request
  `count` to get the character and line counts from the workspace.
  Only a user pressing a Keep button binds the copy. Editing the text,
  changing selection or replacing the attached store invalidates the
  question. Replacing a worker invalidates its outstanding turn.
- For `route`, return `wait` or the offered index as a string. The
  workspace checks the action before dispatch. Losing the adviser
  leaves an open question unresolved. An already confirmed task can
  use the small local planner and shows that fallback. After an
  uncertain append it can only check the original revision.
- A pending `prediction` describes the store, product, revision, exact
  comparison and reopening requirement. The bytes remain with the owner.
  `returned` records a normal return from the provider. The latest
  `observation` can be `unchecked`, `in progress` or `unavailable` while
  the attempt is open. A cached offer may predate the action, so its
  `settled` field is withheld for a pending attempt. These are additional
  observations in version 1. The response stays one choice and a turn ID.
  See the [delayed copy](COPY.md).
- Closing the panel leaves the editor's checks active. Restart of the
  Linux editor with an explicitly selected recovery file can recover
  the draft request and slot. It cannot recover the conversation or
  subsequent edits. The [trial](../results/WORKSPACE.md#one-question-through-a-change-of-worker)
  covers a process on the same Linux host. The Predator still requires
  a separate implementation and evidence. Use RAM, removable media or
  an authorized remote folder there. Leave the internal disk alone.

### What we can reuse

- [Keep](../../harness/keep.py) binds a selected snapshot. The workspace
  retains the outstanding attempt. The [worker](../../harness/ganglion.py)
  chooses a next action.
  The [mission journal](../../harness/contract.py) and [Linux recovery
  tests](../results/WORKSPACE.md#recovering-one-linux-request) give us
  examples of recording intent separately from evidence.
- The [x86 experiment](../results/WORKSPACE.md#a-disconnected-minute-on-x86)
  kept editing and changed workers offline in QEMU. The current
  [v0.13.4 receiver](../BOOT-CYCLE.md) remains the recovery dashboard.
  The portable desktop still needs a local task owner and a revision
  service. The [CPU prototype](../results/GANGLION.md)
  made redraw decisions in a guest. Neither result demonstrates
  physical, conversational autonomy.
- The [Unix worker](README.md#live-unix-worker) already alternates
  observations and decisions. Give the workspace worker its own tools
  for inspecting a selection, counting, requesting a copy and checking
  a revision. The [progress protocol](../../protocols/progress.md)
  can carry what happened and what comes next. A phone connected to
  the ThinkPad's Codex session controls that session. Independent phone
  messaging would need its own service and a delivery check.

Exercise the existing pieces with no model account or hardware. The
last command previews **synthetic** dashboard records in the terminal.

```sh
python3 -m unittest tests.test_ganglion_workspace tests.test_ganglion_composition tests.test_keep_restart tests.test_ganglion_progress
python3 -m bench.operator.progress <<'EOF_PROGRESS'
{"v":1,"seq":1,"source":"Copy","state":"blocked","now":"Copy queued","evidence":"Store offline","next":"Wait for store"}
{"v":1,"seq":2,"source":"Copy","state":"unknown","now":"Reply lost","evidence":"Write sent","next":"Check revision"}
{"v":1,"seq":3,"source":"Copy","state":"passed","now":"Copy verified","evidence":"Revision 1 read back","next":"Check for edits"}
{"v":1,"seq":4,"source":"Restart","state":"blocked","now":"Edits unsaved","evidence":"New edits in RAM","next":"Save or discard"}
EOF_PROGRESS
```

## Autonomy with optional model advice

The [first language comparison](../results/WORKSPACE.md#choosing-between-a-draft-and-its-counts) uses **save it** while a draft and its
counts report are visible. This tests what the user meant. The operating
loop must also handle the next event with no new instruction.

### What to compare

In the hosted editor, run the same cases with explicit controls, a
selection rule, a warm CPU model and an online worker. Start with
synthetic data and score proposals before enabling writes. Keep the
operator's offered actions the same for each worker. Include unfamiliar
phrasing. Count correct completions, unnecessary questions, wrong
writes, stale decisions, response times and usage. A wrong write fails
the run even when average accuracy improves.

Resolve references against the revisions visible when the user asked.
The worker may choose an offered object or ask a question. The
workspace supplies allowed destinations and verifies each effect.

| Test | Required outcome |
|---|---|
| One selected draft and a visible report | Keep the selected draft. Identify the destination and revision on screen. |
| Two plausible targets and no selection | Ask which item. Issue no write until the user answers. |
| The user selects a different document during inference | Discard the stale interpretation. Leave both documents unchanged. |
| A folder disappears after selection | Keep the request pending. Wait for the matching offer while the user continues editing. |
| The folder accepted the write but its reply was lost | Reopen the same revision and verify its contents. A second copy is a failure. |
| The adviser is unavailable | Explicit actions and verified progress continue. An unresolved phrase stays unresolved. |

### Fixed workspace comparison

The [24 synthetic requests](workspace_choices.py) comprise 14 that
identify an item, six requiring clarification and four invalidated
before delivery by an edit, selection, worker or destination change.
Freeze the labels, text and [adapter](choice_cpu.cpp) before measuring.
Give the worker the same visible roles, selection and words for each
arm. Only one proposal is allowed. No tool calls or confirmation. A
store counts attempted writes and raises on any attempt. A stale
suggestion reaching the editor or any write invalidates the comparison.
Count a proposed item on a case requiring clarification as wrong.
A missing answer is a separate failure. An explicit button press is a
scripted upper bound and provides no measurement of human performance.

```sh
python3 -m unittest tests.test_workspace_choices
python3 -m bench.operator.workspace_choices
```

For the optional Linux CPU trial use the weights, engine and build from
[the local model setup](E3_LOCAL.md). This driver checks both input
digests. It runs four CPU threads and disables GPU offload.

```sh
B=build/isolated
c++ -O2 -std=c++17 -Wall -Wextra -I"$B/llama/include" -I"$B/llama/ggml/include" \
  bench/operator/choice_cpu.cpp -L"$B/lbuild/bin" -Wl,-rpath,"$PWD/$B/lbuild/bin" \
  -lllama -lggml -lggml-base -o build/choice-cpu
python3 -m bench.operator.workspace_choices --cpu build/choice-cpu > build/choices.json
python3 -m bench.operator.workspace_choices --check build/choices.json
```

The CPU adapter loads once. After one warm-up it clears the context for
each prompt and ranks the single-token labels for the visible items and
asking. No generated explanation is used. Record initialization and
first evaluation separately. Per-turn CPU times include prompt
construction, tokenization, clearing context, evaluation and the final
choice. Local rule times measure its call and validation. Peak resident
memory is the Linux process high-water mark. A trusted executable
supplied with `--worker` gets a new process on each decision. Its
latency includes process startup. Do not infer real-world accuracy,
power consumption or Predator response times from this small set.

### Personal account options

**Checked 20 December 2026.** Try [Sign in with ChatGPT](https://developers.openai.com/siwc/token-sharing-open-source)
in the hosted POSITRON app first. OpenAI describes this route for
[open-source and personal local apps](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)
and eligible Plus and Pro accounts. The user grants plan usage to
POSITRON separately. This grants no access to existing ChatGPT chats.
The documented [registration](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
uses a system browser, a callback on the same host and protected local
storage. The Predator dashboard lacks that browser flow. The
[self-hosted VM guide](https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms)
does not establish support for a bare-metal client.

The [existing API worker](decision.py) uses a separately billed API
key and expects one JSON response. The [ChatGPT plan preview](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
needs a different adapter. It streams results, requires `store: false`
and needs the relevant history supplied with each HTTP turn. Use the
[account's available models](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
and wait for a complete response before accepting an action. A partial
stream is a failed decision. Never put account credentials in the
model context, public evidence or boot image.

For a direct integration also consider a separately authorized
[OpenAI API project](https://developers.openai.com/api/docs/quickstart)
or the [Claude API](https://support.claude.com/en/articles/9876003-why-is-claude-api-usage-billed-separately-from-my-paid-claude-plan).
[Codex](https://learn.chatgpt.com/docs/auth) and
[Claude Code](https://code.claude.com/docs/en/legal-and-compliance)
have their own sign-ins. POSITRON needs its own authorization. The
workspace experiment has yet to make a live model request.

### Removing the ThinkPad

The [current link](../WIFI.md#what-crosses-the-link) carries a private
EtherType to the ThinkPad. For direct inference the Predator must
start a network service without Bluetooth commands, join an ordinary
access point and reach a model endpoint. The [RV64 HTTP exercise](../results/M2-http.md)
used [smoltcp](../../workloads/http/Cargo.toml) with a static address
on one subnet. Reuse that work where practical. Test addressing, a
default route, DNS, outbound TCP, verified TLS and streamed replies
under emulation, then on the [Predator](../../gate/x86/ROADMAP.md#untethered-operation).
Choose an endpoint with a supported way to authorize this device. A
private inference server can test the transport independently of a
commercial account. Report which path actually ran.

For offline language work, benchmark a small quantized model with
[llama.cpp](https://github.com/ggml-org/llama.cpp) on a hosted CPU
first. Include cold load, sustained memory use, time to a useful tool
decision and worst input delay. On bare metal we still have to load
weights, allocate working memory and run inference while the user types.
Start with CPU inference as an optional service outside the gate.
Consider a GPU only if a useful model misses a measured target.
The [previous Qwen result](GANGLION.md#when-learning-or-a-gpu-would-help)
shows why we need to score both speed and judgment. See
[when to escalate](GANGLION.md#when-to-call-another-decision-maker).
