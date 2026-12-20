# How much should Ganglion decide locally?

**Direction, 20 December 2026.** Start with a small CPU controller
that can handle a new combination of familiar problems while disconnected.
Give it one active goal, a short history and the ability to test one change
at a time. Let it learn which setting works here. Keep the ThinkPad for
interpreting new requests, developing new actions and testing candidate rules.
The [first CPU prototype](../results/GANGLION.md) runs inside the x86
dashboard in QEMU. It makes the redraw decision below. The wider
[resident experiment](RESIDENT.md) remains open.

## Autonomy with optional model advice

**Next experiment, 20 December 2026.** Give the user one place to make
a request. Let Ganglion carry it through a change in services. The first
test is interpreting **save it** while both a draft and a report exist.
We already have [verified copies](../results/WORKSPACE.md) and a
[decision worker](#one-request-across-a-change-of-provider). We still
need evidence that an adviser can resolve the user's intent reliably.

### Where decisions happen

1. **On the Predator**, keep the editor, selected object, pending request,
   current service offers and evidence of completion. Use known operations
   with declared inputs and effects. Continue already understood work
   when the adviser disappears. Never wait for inference on an input turn.
2. **On the ThinkPad**, offer a replaceable adviser. Compare a small rule
   using explicit selection, a warm CPU model and one online provider on
   the same examples. Bluetooth is enough to test small structured
   requests. A local [llama.cpp](https://github.com/ggml-org/llama.cpp)
   process would use the ThinkPad CPU and work without Internet. The
   [earlier model result](#when-learning-or-a-gpu-would-help) makes
   accuracy and time to a useful answer separate questions.
3. **On the phone**, let the user review work and resolve ambiguity.
   The ThinkPad stays powered and online near the Predator. Phone access
   to a coding conversation and an adviser available to POSITRON are
   independent capabilities. Losing either one must leave the editor
   usable. Keep account sign-in on the provider's client.

A request should identify the user's words, the selected item, candidate
objects and their revisions, the destination the user chose and available
operations. Start with synthetic examples. Omit document text when object
IDs and role labels suffice. Ask for a choice among offered objects
or a clarification. The executor checks the reply against the request
and available operations. A proposal cannot introduce a new destination
or manufacture evidence that a write completed.

Resolve the request against the revision visible when the user asked.
Later edits do not change what was requested. A late reply about a
withdrawn offer, cancelled request or replaced selection needs a fresh
decision. For an already issued write, check the destination for the
expected revision before considering a retry.

| Test | Required outcome |
|---|---|
| One selected draft and a visible report | Keep the selected draft. Identify the destination and revision on screen. |
| Two plausible targets and no selection | Ask which item. Issue no write until the user answers. |
| The user selects a different document during inference | Discard the stale interpretation. Leave both documents unchanged. |
| A folder disappears after selection | Keep the request pending. Wait for the matching offer while the user continues editing. |
| The folder accepted the write but its reply was lost | Reopen the same revision and verify its contents. A second copy is a failure. |
| The adviser is unavailable | Explicit actions and verified progress continue. An unresolved phrase stays unresolved. |

Test in the hosted editor first. Run advisers without applying their
answers. Count correct completions, unnecessary questions, wrong writes,
late advice, response times and provider usage. A wrong write is a
failure even if aggregate accuracy improves. Include examples with
unfamiliar phrasing and compare against the simple rule. Only promote
an adviser for decisions where it helps. See [escalation](#when-to-call-another-decision-maker).

### Personal account options

For a personal experiment on the ThinkPad, [Codex sign-in](https://learn.chatgpt.com/docs/auth)
supports eligible ChatGPT accounts. [Non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode)
supports a structured final response and the CLI's own authentication.
Plan limits apply. For an independent application using the OpenAI API,
[API billing is separate](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform).

[Claude Code](https://code.claude.com/docs/en/legal-and-compliance)
also offers personal sign-in through its unmodified client. For a product
integration use the supported API or cloud provider.
[Claude API billing](https://support.claude.com/en/articles/9876003-why-is-claude-api-usage-billed-separately-from-my-paid-claude-plan)
is separate and some plans include credits. No provider credentials
belong on the boot stick or in a request. The adviser comparison has
not run yet. No Internet connection from bare-metal POSITRON is required
for these ThinkPad routes.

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
