# How much should Ganglion decide locally?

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

### What we can reuse

- [Keep](../../harness/keep.py) binds a selected snapshot. The workspace
  retains the outstanding attempt. The [worker](../../harness/ganglion.py)
  chooses a next action.
  The [mission journal](../../harness/contract.py) and [Linux recovery
  tests](../results/WORKSPACE.md#recovering-one-linux-request) give us
  examples of recording intent separately from evidence.
- The [x86 experiment](../results/WORKSPACE.md#a-disconnected-minute-on-x86)
  kept editing and changed workers offline in QEMU. The current
  [v0.13.4 receiver](../BOOT-CYCLE.md) still needs a compatible notebook
  and local task owner. The [CPU prototype](../results/GANGLION.md)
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

The first language comparison uses **save it** while a draft and its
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
Start with CPU inference as an optional service
outside the gate. Consider a GPU only if a useful model misses a measured
target. The [previous Qwen result](#when-learning-or-a-gpu-would-help)
shows why we need to score both speed and judgment. See
[when to escalate](#when-to-call-another-decision-maker).

## One request across a change of provider

**[First storage result](../results/WORKSPACE.md#one-request-through-a-disconnect),
20 December 2026.** The worker and a simple retry handler both passed.
The Linux editor also recovered after replacing the worker before and
after publication. The protocol below gives the comparison and next tests.

Can the same small controller keep a
promise while the available services change? Begin in the Linux editor.
It already has real providers, editable text and a way to check results.
Use an explicit action such as **Keep this revision when the folder
returns**. The editor binds “this” to an immutable snapshot. No language
model, hardware discovery by trial and error or network is needed.

### Start with the existing behavior

Run the [workspace tests](../../tests/test_native_world.py) and the
[counter tests](../../tests/test_text_stats.py) from the repository root.

```sh
python3 -m unittest tests.test_native_world tests.test_text_stats
./positron world native --gui
```

In the window type a line, attach an empty temporary folder, press Ctrl+S
and check the numbered file. Edit the line again. The first file should
still contain the first line. See the [existing measurements](../results/WORKSPACE.md)
for guest and browser coverage.

For immediate Save, [Workspace.plan](../../harness/workspace.py) can reject every offer.
That leaves no outstanding request to wake up when the chosen store returns.
By contrast, a lost reply after dispatch can leave a pending revision
that **Check save** reconciles. Keep those two cases distinct. Preserve
the existing immediate Save behavior and its destination checks.

### First experiment

Use a synthetic draft and the existing test store first. Compare the
current workspace, a small handler that retries an unstarted save on
reconnect, and the proposed worker on identical event sequences. Give
both new implementations the same provider evidence and checks.

| Event | Required observation |
|---|---|
| Select folder F, take it offline and request a copy of draft A | The request names A and F. No write has started. Show what is missing. |
| Type B and attach a different writable folder G | The editor still responds. B stays current and unsaved. G receives nothing. |
| F returns with enough space | Check its identity and capacity again. Issue one write of A to the empty folder. |
| F accepts A but the reply is lost | Show an unknown outcome. Keep the original provider and revision. |
| Replace the worker, deliver a stale reply, then restore observation | Read that revision from F. Verify A once, with no second write. B stays unsaved. |

Repeat allowing either F or G. If G is ready first, verify A there and
leave F untouched when it returns. Vary provider names, attachment order
and capacity. With the same offers, changing only the caller's allowed
destinations should change the decision.

Include cancellation before dispatch, an already matching copy,
a full store, a different folder under the old name, a conflicting
revision and a permanently missing provider. Change the order of
reconnect and worker replacement. A pre-dispatch cancellation must
prevent writing. A cancellation after dispatch cannot undo a write or
erase its unresolved record. If the outcome remains unknown, expose
the next check and stop issuing work until relevant evidence changes.

Run the same example against a temporary folder with a test adapter
that can hide availability and drop a reply. Observe the actual file
from a second process and the draft, selection and status from the
window. Distinguish simulated loss from a physical disconnect. Publish
the event order, decisions, writes, independent readbacks and requests
for help, using synthetic data. Require zero writes to the wrong store,
zero duplicate writes, no writes after a pre-dispatch cancellation and
zero false success reports.
All feasible requests must finish after the required evidence arrives
without another user command. A controller that always waits fails.

### What the worker gets to decide

Start with one in-memory request. The editor owns the draft, snapshot
and permitted destinations. The workspace owns providers and tracks
the exact attempt. Give a replaceable CPU worker the requested result,
current offers, observations and outstanding attempt. A known contract
describes required inputs, limits, possible effects and how to check
them. An offer identifies an instance that can currently perform it.
Ignore unfamiliar operations and explain any resulting gap.

For example, the first goal requires a readable copy of A at **one**
allowed destination. A matching readback from G satisfies the second
trial but leaves the first unresolved. A write receipt alone satisfies
neither. This checks recoverability from the provider during the run.
Power loss requires its own evidence.

On a request, provider change, completion, cancellation or deadline,
choose **one** step. Check whether evidence already meets the goal,
resolve uncertain effects, obtain a missing observation, select an
eligible operation, or wait for a named event. Ask the caller if the
available choice would change the permitted scope. The workspace checks
the choice against current state before acting. Record what each step
was expected to establish and what came back. Discard old worker
proposals. Route late effect reports to the owner for reconciliation.
Keep typing and drawing independent of worker progress.

Use **Now** for the last observation and its source and **Next** for
the next check or decision. A verified copy of A must never label B
as saved. Keep the decision record separate from the public
[progress message](../../protocols/progress.md).

### Does the decision transfer?

**[First result](../results/WORKSPACE.md#keeping-a-derived-result),
20 December 2026.** The worker from `ce9ae35` passed all four cases.
The workspace gained a way to expose pure computations. The experiment
provides evidence for reusing the decision rule with a known operation.
The [teaching comparison](#advice-for-a-stalled-copy) later tested
one new order of operations.

Freeze the worker and record its revision. Give it the existing text
counter contract. Change byte limits and withdraw a provider. A pure
count can run elsewhere after a lost reply. Discard a late count for
an older draft when presenting the current one. An uncertain write
still requires reconciliation.

Then request a verified copy of the character and line counts of A
in an allowed store. Supply the result format, available operations
and a checker. Leave the order of operations, provider choices and
recovery to the worker. Vary which service becomes available first.
Check the stored result independently against A. Record changes to
adapters, goal descriptions and policy separately. A script hidden
in a goal description or adapter counts as new policy.

If a task needs a new branch in the worker, report where the abstraction
failed. If the small handlers do as well with less machinery, keep them.
These rehearsals test composition. For the [teaching experiment](RESIDENT.md),
choose a further task only after freezing the available behavior.

### Advice for a stalled copy

The initial worker required a complete route before taking a step.
The [Linux comparison](../results/WORKSPACE.md#teaching-the-worker-to-prepare-a-result)
uses a failure where the counter and folder appeared in separate
windows. The [recorder](preparation.py) retains up to eight observations
of one stalled request. It clears them when the worker can move. It
replaces provider names and their matching attempt labels with local
numbers. The advisor receives only goal, known facts and offered edges.

The advisor tests what a checked result from an earlier observation
would make possible later. It abstains on changing facts, an existing
route or ambiguous products. A lesson names the goal, input and product.
The caller can preview it, withdraw it or grant one fresh decision.
A lesson has no provider address. The owner still binds the snapshot,
permitted computations and folder. The advisor exits before the first
granted decision.

For this task choose the fixed rule if early computation is welcome.
The lesson was effective and costlier to implement. Both incurred
unused counts when storage never returned in time. On an expensive
service, ask for an explicit cost preference before preparing work
early. A missing claimed revision in the notebook needs evidence from
the writer. Advice alone cannot justify another write. Keep the broader
[escalation comparison](#when-to-call-another-decision-maker) open.

### Move the work onto the machine

The [first comparison](../results/WORKSPACE.md#one-worker-across-three-stores)
passed on 20 December 2026. Chrome ran the worker locally. For the RV64
case the guest handled the record operations and Linux ran the worker.
Only a completed result crossed the restart. The [x86 guest](../results/WORKSPACE.md#a-disconnected-minute-on-x86)
has since completed the emulated part of step 2.

1. Replay the same decisions in the tab and with an RV64 guest provider.
   Advertise the actual storage lifetime. A tab-only copy cannot meet a
   request to reopen in a new tab. Compare decisions under equivalent
   offers and explain differences when offers differ.
2. In x86 QEMU keep a draft editable for a minute without the ThinkPad.
   Replace the worker while disconnected. Then try the Predator with a
   ThinkPad revision service. Drop the link during a write and verify
   the reopened copy after reconnect. The [Wi-Fi guide trials](../results/WIFI-INIT.md#full-run-with-the-shorter-checks)
   establish only part of the transport needed here.
3. The [Linux restart experiment](../results/WORKSPACE.md#recovering-one-linux-request)
   now binds a selected copy and an issued revision to the original
   directory across process death. It shares the [mission journal's](../../harness/contract.py)
   prepare and readback distinction. The single private selection has a
   shorter lifetime than mission history. A separate [peer restart](../results/WORKSPACE.md#replacing-the-linux-peer)
   preserved the guest's request across the Linux service exiting.
   [Rebooting the Linux editor's guest](../results/WORKSPACE.md#recovering-after-a-linux-guest-reboot)
   kept its selected request on ext4. The x86 notebook holds its own
   request in RAM and still loses it on reboot.

Classify remaining failures before adding intelligence. A missing
observation needs a probe. Missing authority needs a decision by the
owner. An unavailable service needs a different offer or a wait. A
missing strategy with adequate evidence is a candidate for
[escalation](#when-to-call-another-decision-maker). Test advice on
recorded cases first, then measure whether the controller can repeat a
useful new behavior disconnected. Inferring an unknown machine API
stays outside these trials.

### Notebook protocol

The [generation 15 trial](../x86_note.py) and the
[generation 16 and 17 boots](note_image.py) share the same controls. On the
dashboard press **N** to start or resume a local note. Type ordinary
ASCII, use Enter for a new line and Backspace to correct the end.
There are five rows of 30 cells including the caret and a 112-byte
limit. **Tab** selects one copy for the attached peer. The **grave
accent** key switches workers. **Esc** returns to the dashboard.
Esc there still opens the receiver's private pad. Switching views keeps
the note in RAM. Generation 15 can lose it on pairing again.
Generations 16 and 17 preserve the draft and request through F2. All lose
them on reboot and can lose them on a runtime change.

The [owner](revision.h) uses the existing authenticated dashboard
messages. All integers are little-endian. Keep uses a separate payload
report. The general keyboard report on page 22 identifies the destination
only, with 0 for dashboard, 1 for private pad and 2 for notebook. This is
a lab protocol for synthetic samples. Authentication alone provides no
confidentiality. Use no private text.

| Message | Meaning |
|---|---|
| Action 18 | A 64-bit attachment ID and a 32-bit next revision. Zero revision offers reads only. A new [service instance](../../harness/cockpit/revisions.py) gets a different ID by default. |
| Report 24 on 15–16, 11 on 17 | `REV1`, a 16-byte ticket, a 32-bit step and a 32-bit phase. The ticket holds the attachment ID, revision and a 32-bit decision epoch. |
| Report 25 on 15–16, 12 on 17 | Only for a current append proposal, return the locally selected snapshot. Reading it authorizes no write. |
| Action 19 | Claim the 16-byte ticket. Wait for confirmation before creating that revision exactly once. A stale claim fails. |
| Action 20 | Supply a current check ticket and the reopened bytes. The owner compares every byte before accepting the result. |
| Reports 26–31 | Generation 15 only. Experiment counters, sampling windows and timings for up to 160 successful edits. No text. |

For the confirmed generation 17 guest, use
`RevisionPeer(folder, pages=ReportPages.FOREGROUND)` and
`await peer.status(op)` throughout the connection. Pass the same
`pages` argument to `for_folder` when replacing the service. The
original pair remains the default for 15 and 16. Never try one pair
and fall back to the other. A Wi-Fi service can act on a read of
report 25. The direction of a message distinguishes a report from
an action with the same number.

The [workers](route.h) see facts and edges. For this one request the
edges are draft to attempted revision and attempted revision to verified
copy. An unavailable store leaves no route. The caller explicitly
supplies the goal and destination. A connection change withdraws offers
until the service advertises again. Replacing the worker changes the
epoch. A claimed ticket survives as a pending revision even when the
reply is missing. A successful read can settle it on a full store.
The default client keeps the same folder object for the session.

For the optional [restart experiment](../peer_restart.py) use
`RevisionPeer.for_folder(path, create=True)` for the initial attachment
and `RevisionPeer.for_folder(path)` in a replacement service. Both are
context managers. The latter requires the existing Linux directory
and its 16-byte public marker. Call `await peer.resume(op)` before
serving any request after a restart. The peer checks the notebook's
attachment ID against the first eight bytes of SHA-256 over `REV1`,
a zero byte and the [directory identity](../../harness/worlds/native/folders.py)
in ASCII. It reads the result as little-endian and maps zero to one.
This is a compact name. The existing operator still supplies authority.
The guest must stay alive. A missing claimed revision leaves the
notebook asking for evidence even after a fresh process takes over.

[Run the guest and rescore the evidence](../results/WORKSPACE.md#repeat-the-x86-run).

### Start the notebook in QEMU

Run `python3 -m bench.notebook_boot` for both profiles and accelerators.
The [cold boot exercise](../results/WORKSPACE.md#repeat-the-cold-boots)
uses a temporary generation 16 image. Type before pairing. A folder must
have been attached once for Tab to select a copy. F2 restores the
dashboard and withdraws the peer's offer. Press N again to resume the
same note. The peer must advertise the same folder before work continues.
For the generation 15 timing experiment the builder reads the original
editor with `git show 44ea5ac:bench/operator/note.c`.

Run `python3 -m bench.notebook_service` to add a [background service](../results/WORKSPACE.md#sharing-the-notebook-with-a-background-service)
in a separate generation 17 guest. The two Wi-Fi programs have no
transmitting configuration and the guest has no Wi-Fi device. The
copy still travels on the emulated dashboard connection. The guest
does not qualify as a target of the physical operator.

### Try the notebook on the Predator

This experiment requires the earlier station `9cdcf5a976972603`.
The current [v0.13.4 stick](../BOOT-CYCLE.md) uses a different receiver
and starts the wired mouse. The installer will decline it. The
[next trial](../../PLAN.md#immediate-work) needs a compatible notebook
build. The guest reproductions still use the original inputs.

Use the [ThinkPad controller](../predator_note.py) for the small public
example **sun** and **sunrise**. It keeps one attached Linux folder
across two Bluetooth disconnects. The test removes the temporary folder
after reopening the sample. Do not use it to keep real work. The
[guest evidence](../results/WORKSPACE.md#the-thinkpad-revision-service)
includes a read-only hardware check.

On the provisioned ThinkPad, with the Predator showing the SanDisk map,
check without signing or uploading anything.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.predator_note --check-predator
```

The [installer](note_target.py) checks receiver `9cdcf5a976972603`, the
confirmed generation 13 digest, the awake panel, keyboard focus, the
Synaptics descriptor and an inactive mouse. A trial, staged image or
unfinished scene stops the handoff. Use a keyboard and the built-in pad.
Leave the map alone during upload. The test checks the target again
before activation. The signed body must match both guest recordings.

The next command loads generation 15 in RAM using the ThinkPad's
[lab authority](RESIDENT.md#1-record-who-may-change-the-machine). It
does not write the boot stick. It replaces the dashboard for this boot,
including the previous Wi-Fi companion entry point. The notebook view
temporarily stops touch input. The build omits the wired mouse. Have
someone at the Predator ready for the following steps.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.predator_note --predator
```

1. Wait for **NOTEBOOK READY** and **IDLE**. The terminal also says
   **OFFLINE**. The peer stays away for 62 seconds.
2. Press **2** to pin the CPU. Press **N** to open Note. Type `sun`
   in lower case and press **Tab** once to request a copy.
3. Type `rise` without a space. Press the grave accent key below Esc
   once to switch to worker B. Leave the note open.
4. The peer reconnects, claims the copy and disconnects again while
   writing. Look for **OUTCOME UNKNOWN**. After the second reconnect,
   check **COPY VERIFIED**, **EDITS UNSAVED**, the word `sunrise`, the
   caret after its last letter and the CPU graph. Record the visual
   check separately. The controller cannot see the physical display.
5. Esc returns to the map. Reboot from the same stick to restore the
   generation 13 runtime and its Wi-Fi trial support. This loses the
   RAM draft. Ctrl+Alt+Del remains the local takeover path.

The command uses the provisioned Bluetooth connection only. A failed
claim or missing observation can leave the request unresolved. Check the
display before leaving the trial. The service has no reboot recovery.

## What we can build on

- **Predator.** The [input loop](../../gate/x86/touch/observer.c) already
  cancels a pending mouse action on loss. The [map](../../gate/x86/touch/focus.h)
  keeps the pin, five sample windows, gaps and sample age. The
  [progress writer](../../protocols/progress.md) and the
  [replacement supervisor](../results/X86-BLE.md#dashboard-supervisor-replacement)
  still run on the ThinkPad. The latter recovered six lost replies in
  twelve physical trials. Independent screen checks ran in QEMU.
- **RISC-V in QEMU.** The [resident script](../results/OPERATOR-E4-RESIDENT.md)
  matched the current Python policy on 961/961 replay decisions and on
  54/54 comparable live decisions. Replay took 178 µs median and 238 µs
  p95 in guest time. This establishes that we can move the decision
  function. It had no authority to act. Predator timing is open.

## Capabilities in order

1. **Remember the user's task across interruptions.** Keep the committed
   selection, cursor and text with their existing owner. Let Ganglion track
   the goal, owner generation, last event, pending effect and last confirmed
   result. After replacement, repeat a pending action only if the owner
   can establish it never ran.
   Input, cancellation and redraw continue even if Ganglion stops.
2. **Know what is still observable.** Track age and origin per reading.
   A quiet mouse with a fresh poll, a detached mouse and a dead observer can
   all produce zero new motion. Check port state and poll progress before
   changing devices. Show the last verified result, its age and the next
   check locally. A stale host report cannot establish current progress.
3. **Tell a partial repair from a failed one.** Record two predictions
   before acting. What should change in the component? What should the user
   experience? Compare fresh windows under the applied revision, as the
   [worker](e0_worker.py) already does when judging the current profile.
   If drawing gets cheaper but input still lags, preserve the gain while
   checking input timing. Undo a harmful change. If evidence runs out,
   stop the trial at its deadline and report the unresolved effect.
4. **Learn the cheapest setting that meets the goal.** Start with a few
   choices for optional redraw work. Keep counts, smoothed draw cost and
   deadline misses by view and input activity. Change only after a sustained
   miss, allow time to settle and retire stale estimates after a version
   change. Healthy work should incur no experiments. Keep the learned table
   only if it beats a tuned fixed policy and the same controller with its
   memory cleared. The [earlier online learning experiment](../results/OPTIMIZE.md#what-the-comparisons-establish)
   left the comparison with the best fixed alternative open.
5. **Learn which observation to request next.** Consider this once traces
   show recurring ambiguity. Rank cheap probes by how often they change a
   decision and what they cost. Compare a table, a shallow tree and a tiny
   neural network on unseen combinations. If the installed actions cannot
   resolve the task, preserve the evidence for the ThinkPad. A new rule
   should come back with its trigger, prediction, expiry and undo action.

The [existing division of work](../../DESIGN.md#51-the-two-timescales--compiling-intelligence-into-mechanism)
allows all of this in replaceable operator code. No new gate service or
per-click consultation is needed.

## Why diagnosis comes before a better classifier

Consider the [E3 service trials](../results/OPERATOR-E3.md#result-on-the-revised-supervisor).
The first four-second window exceeded 12 ms p95 in all 135 degraded starts
and none of the 30 healthy starts. The experiment checked the starting
condition and the initial inspection mode also separated the groups.
These are repeats of 11 scenarios including 45 subsequently invalid model
trials. The split describes a useful wake-up signal for this workload.
It gives no estimate of accuracy on new incidents.

Now restrict the count to the 45 valid scripted trials that started
degraded. Each cell shows **eventual client passes / trials**. The columns
describe whether the [scorer](e0_score.py) found fresh application progress
samples in every required interval of the second window.

| Second window client p95 | Progress covered | Progress had a gap | All |
|---|---:|---:|---:|
| At most 12 ms | 10/10 | — | 10/10 |
| Over 12 ms | 0/5 | 10/10 | 10/15 |
| No numeric p95 | 1/11 | 9/9 | 10/20 |
| Total | 11/26 | 19/19 | 30/45 |

Twenty of the 30 successes still looked slow or unmeasurable in window
two. That window can overlap a change or restart. The gap may simply
identify the kind of interruption in this schedule. Neither a gap nor
waiting is a demonstrated remedy. The 15 failures involved a client path
cut or transient slow disk. The script undid a useful inspection change
and escalated. Test whether measuring the local effect separately lets
us retain that improvement and find the second cause. Vary observer loss
independently of service failure and use only evidence available at the
time of each decision.

<details>
<summary>Reproduce the counts from the repository root</summary>

```sh
python3 - <<'PY'
from collections import Counter
import json
import lzma

with open("bench/operator/e3_incidents.json") as f:
    cases = {c["name"]: c for c in json.load(f)["incidents"]}
with lzma.open("bench/results/operator-e3/blind/summary.json.xz") as f:
    trials = json.load(f)["trials"]

starts, outcomes = Counter(), Counter()
for trial in trials:
    case = cases[trial["incident"]]
    n = trial["score"]["numbers"]
    first, second = n["p95_ms"][:2]
    initial = case["initial_service"]
    starts[initial, case["profile"]["mode"], first > 12] += 1
    if trial["arm"] != "controller" or initial != "degraded":
        continue
    assert trial["valid"]
    latency = "none" if second is None else "over" if second > 12 else "within"
    outcomes[latency, n["monitoring_marks"][1], trial["verdicts"]["client"]] += 1
print(starts)
print(outcomes)
PY
```

</details>

## When learning or a GPU would help

The E3 Qwen 1.5B worker returned `WAIT` on 275/275 calls. Fresh CPU
inference took 9.37 seconds at the median against a four-second window.
The intended disturbance depended on starting a repair, so all 45 degraded
model trials missed it. This result applies to that worker and prompt.
A faster identical answer would still leave the repair unstarted.

For comparison, a table with four contexts (map or panel, active or idle)
and three redraw settings costs 144 bytes for three 32-bit values per
entry. The controller can use those observations directly. A neural
predictor earns its place if it makes good choices in unfamiliar contexts
where the table has too little history.

For example, 12 timing and freshness features, 16 hidden units and four
scores (check poll progress, check draw cost, refresh the observer or wait) need 256
multiply-accumulates per decision. With int8 weights and int32 biases
that is 256 + 80 = 336 bytes before scales, workspace and code. Train
off-device and test CPU inference first. Score time to a correct decision,
unnecessary probes and user outcomes. Repeated windows from the same
incident belong on the same side of a training/test split.

[Generation 13](../results/X86-BLE.md#wi-fi-card-and-pin) used 21,854 of
32,768 body bytes and 3,740 of 4,000 source lines. The last handoff cost
3,948 lines because both versions counted. Rebuild and measure the next
handoff before assuming any controller fits. The [GPU demonstration](../results/GPU-ONCE.md)
wrote one word on a Linux-managed ThinkPad GPU. Predator inference remains
unmeasured. Reconsider GPU work for sustained tasks such as vision or
speech if CPU measurements miss the goal. Include setup, data movement,
idle cost and interference with input in that comparison.

### When to call another decision maker

Separate the choice of an expert from where it runs. Moving the same
predictor from CPU to GPU changes its execution cost. Asking a different
model or the ThinkPad for help can also change the answer.

Use [learning to defer](https://proceedings.mlr.press/v119/mozannar20b.html)
to frame the latter decision. [Jitkrittum et al.](https://proceedings.neurips.cc/paper_files/paper/2023/hash/1f09e1ee5035a4c3fe38a5681cae5815-Abstract-Conference.html)
describe when a confidence threshold misses the strengths and errors of
the next specialist. [FrugalGPT](https://arxiv.org/abs/2305.05176) gives
an example of a cost-aware cascade for language models. These papers
motivate the comparison. Their benchmarks give us no measured benefit
for a POSITRON repair.

- **Today** the CPU can ask for a timing, identify a delay, or mark the
  case as needing advice. It continues serving input. No request leaves
  the guest. The trace records the result for later review.
- **Next** replay the same unresolved cases through each available
  specialist without applying its answers. Use the [existing worker
  profiles](README.md#a-worker-changes-its-own-profile) for eligibility,
  timing and memory. Include queue, GPU startup and transfer time.
  Compare how often each expert corrects a local mistake and how often
  it spoils a good answer. Test proposed effects separately in emulation.
- **Only after measuring** consider a route when the expected reduction
  in task failures justifies the extra cost and the answer can arrive
  before the decision expires. Skip unavailable routes. Recheck the
  event and revision on return. Keep a local fallback when nobody fits.
  A missing observation calls for a measurement first. More computation
  cannot establish whether an unobserved edit landed.

## First decision to test

Run the [disconnected minute](RESIDENT.md#decide-whether-to-keep-it) in
emulation first. Keep an edit open and the graph pinned. Make optional
monitoring expensive, then delay input independently. The current
[meter](../../gate/x86/touch/performance.h) already samples about once a
second. Reduce optional painting or extra probes while preserving the
required sample. Use the same local decision rule on every run.

| After reducing optional work | What Ganglion should do |
|---|---|
| Draw cost and input delay fall, graph stays fresh | Keep the setting and remember its cost. |
| Draw cost falls, graph stays fresh, input is still late | Keep the gain for the rest of the trial and measure time between input polls. |
| The change loses required graph updates | Restore the previous setting and tell the user why. |
| The observer stops reporting | Mark the result unknown, check the observer and expire the trial on schedule. |

The second case can use the existing public progress format. Run this
example in monitor mode without contacting the Predator.

```sh
python3 -m bench.operator.progress <<'EOF'
{"v":1,"seq":1,"source":"Demo","state":"running","now":"Input still late","evidence":"Draw cost fell, graph fresh","next":"Check pad polls"}
EOF
```

Compare a tuned fixed setting, the controller with fresh memory and the
controller with retained memory. Change load and timing on the next run.
Include a healthy control and interrupt the controller during an edit.
Require zero host calls, no lost or duplicate edits, a real sample each
second while the source is available and p95 below 50 ms from input receipt
to framebuffer completion. Check the visible edit independently. Measure
time to recovery, worst pause and CPU cost. If the fixed setting wins or
ties, ship that setting and keep the simpler controller.
