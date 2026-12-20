# A resident controller for the Predator

**Proposed experiment, 17 December 2026.** Can someone teach the running
machine a useful behavior, disconnect the ThinkPad and keep working while
the machine adapts to a second problem on its own?

> I'm comparing devices on the map. If the mouse disappears while I'm
> dragging, keep my selection, show me the last five seconds and let me
> finish with the touchpad.

Pick the final request **after** the starting image is frozen. The example
above is a rehearsal. On the first occurrence, let the ThinkPad investigate
and supply the missing behavior while the user continues. On the second,
disconnect it. Change which device fails, how long it stays quiet or when
the user releases the button. Finally replace the controller during the
interaction. A canned unplug demonstration would pass only part of this test.

**Ganglion** is the working name for the replaceable resident controller.
It keeps a short history, decides which evidence to seek, tries a remedy
and checks what happened. A **reflex** handles each input or redraw.
[Instinct](../../DESIGN.md#510-improvisation) already names the first response
to something new. Either the resident or the ThinkPad can supply it.
Test that the operator can remove this controller and leave the reflexes
running. Keep policy out of the gate and model inference on the ThinkPad
for now. The [capability priorities](GANGLION.md) explain which decisions
to move first and what evidence would justify a learned model.

The [disconnected CPU prototype](../results/GANGLION.md) runs the
redraw experiment in a QEMU-only dashboard. It uses synthetic edits,
measured intervals and a local display writer. Physical input under load,
teaching a new rule and replacing the complete runtime are separate tests.

## Keep the dashboard informed

Use the [progress protocol](../../protocols/progress.md) for any job.
Publish a short observation when work starts, when evidence changes
the plan, when blocked and when done. Say which machine produced the
evidence. Report a missing observation as unknown. Keep secrets and
raw input out of every field. If the job owns Bluetooth, use its
existing operator between trials. The [first measurements](../results/X86-BLE.md#ganglion-progress)
cover a writer on the ThinkPad. In the [x86 notebook](../results/WORKSPACE.md#a-disconnected-minute-on-x86)
a resident owner repaints Now and Next while the peer is disconnected.
Those updates and the decision workers share one dashboard runtime.

## Start three pieces in parallel

### 1. Record who may change the machine

The owner delegates arbitrary native experiments on **this dedicated
Predator** to the controller using the ThinkPad's existing lab key. No
per-build approval is intended. Keep the private key on the ThinkPad.
Label each run with the signing authority, receiver, source revision,
signed header and body digest, generation, reason, predicted effect and
recovery path. Keep secrets and raw user input out of published evidence.

This scope is an operating agreement. The [signed header](../../tools/live_x86.py)
has no target identity. Anyone able to use that account can authorize
native code, and any receiver trusting the same public key can accept it.
[Eight QEMU boots](../results/X86-BLE.md#native-release-signing-scope)
with disposable keys verified different-key rejection and same-key
replay after reboot over Bluetooth and USB. Keep the lab key off any
other trust list. An owner-only deployment would need an independent
signer and approval path. See [NIST's code signing guidance](https://nvlpubs.nist.gov/nistpubs/CSWP/NIST.CSWP.01262018.pdf#page=10).

### 2. Measure what judgment adds on RISC-V

Use the repaired supervisor for **all** arms. The [five pilots](MEDIATED.md)
were exposed. Keep the historical [batch runner](../operator_e3.py) and
[interactive adapter](live_model.py) separate. The [new runner](E3_BLIND.md)
freezes a [three-arm comparison](../results/OPERATOR-E3.md#frozen-comparison-on-the-revised-supervisor)
and attributes timeouts, replacements and scripted fallback by generation.

Freeze the supervisor, workload, scorer, budgets, model/version, effort,
prompt, tools and costs before scoring. Use a fresh worker context per
trial with only the mission, operation schema and live observations.
Enforce separation from the checkout, filenames, incident labels, answers,
previous trials and developer conversation. Test that boundary. Anyone
who has seen the cases is excluded from the blind worker role.

The [11 held-out E3 cases](e3_incidents.json) ran in shuffled matched blocks
with five fresh trials each for fixed policy, script and model (165 trials).
Keep the original 12 ms client p95 threshold. Include bridge loss, a second
cause after a correct repair and healthy controls. Report records, service,
continuity and judgment separately, including invalid trials and cost.
The cases are public. Validate any claimed gain on a newly sealed series
with unseen timings and fault combinations. Prefer the smaller controller
on a tie. Report the result even if the model loses.

**[Measured on 17 December](../results/OPERATOR-E3.md#result-on-the-revised-supervisor).**
Keep the script as the reference. It passed 40 of 55 client checks,
including all ten bridge interruptions. The model chose to wait on every
call. Its 45 degraded trials never triggered the intended disturbance.
Only the ten healthy controls matched across all arms. In the next
series measure the decision to start a repair separately and schedule
some disturbances independently of the worker. Keep the exact interruption
points for workers that start. Give both kinds of test a fresh sealed set.

### 3. Interrupt the real supervisor on the current dashboard

[Twelve trials](../results/X86-BLE.md#dashboard-supervisor-replacement)
on one Predator boot passed effect and decision checks. KVM and TCG also
passed the independent pixel and takeover checks. A witnessed physical
trial with concurrent user input remains open.

[Generation 10](../results/X86-BLE.md#cached-views-and-precision-input)
already has the display, input counters and authenticated receipt. The
[previous writer test](../ble_handoff.py) used a different VM image.
Use the current runtime, with no new release or reboot.

1. Start with a failing scorer test. Give it a valid receipt and one new
   edit, but suppress the visible change. The display verdict must fail
   when observed wrong and remain unknown when unobserved.
2. Adapt the [supervisor](e0_supervisor.py) to a single Bluetooth writer.
   Reuse intent, worker generations, owner holds, recovery and the
   [scorer](e0_score.py) checks that apply. Replace the RV64 profile and
   heartbeat checks with receiver identity, runtime digest, fresh authenticated
   status, edits, flips and input progress. Disk durability is outside
   this test.
3. Record the expected sequence and request tag privately before sending
   one uniquely marked event to the activity log. Keep using Tab and
   the pointer. In separate runs cut the writer before dispatch and
   the relay after delivery but before reply. In a third run interrupt
   recovery again. Include a healthy run, a stale worker and local takeover.
4. Have a fresh supervisor recover from the journal and authenticated
   NEXT, last receipt and edit count. Require the exact request tag
   and sequence advance before declaring success. Only a proven unsent
   action can be issued anew. On conflicting evidence, stop writes and
   report uncertainty. Preserve a later local Tab choice. Ctrl+Alt+Del
   ends the session. Never treat it as a transport retry.

Check the visible marker and retained view independently in QEMU. On
hardware use a separate observer of the display, initially one owner
spot check. A receipt proves acceptance. An edit count cannot identify
the text. Leave unobserved intervals unknown. Publish separate verdicts
for the user, the effect and the decision. The first deliverable is a
replayable lost-reply test with a successful and a misleading receipt case.

## Give the resident one job at a time

Prioritize the three checks above before expanding hardware coverage.
Develop the replay and screen interaction in parallel. Use the same
mission and scoring rules as responsibility moves inward.

**[Generation 11](../results/X86-BLE.md#interactive-map-and-panel-sleep)**
is the fixed local baseline. It reached the Predator over Bluetooth
without rebooting. The operator confirmed mouse and pad status, then
verified the backlight was off across reconnect. In two disconnected
QEMU runs a local selection survived Tab, a held reading aged visibly
and an absent source left a gap. The full interaction still needs a
physical witness. Nothing in this baseline learns or diagnoses faults.

| Step | What the user gains | Test that could disprove it |
|---|---|---|
| **Make the map usable** | Move beyond the pointer box. Click a device to pin its live graph, use the keyboard for the same action, and retain focus across Tab. Show the source and age of a reading, who controls input, the next action and how to cancel it. | Stop an observer while the device keeps working. The sample must age visibly. Lack of motion alone cannot establish failure. Compare selection time, wrong targets and redraw stalls with adaptation disabled. |
| **Teach a new behavior live** | Keep local input running while the ThinkPad supplies a missing rule for the actual request. Preserve the visible first response and let the user undo the rule. | Record what the frozen image could already do. Replay against fresh events, run the candidate without effects, then grant it one decision. Vary device and timing. A repeated answer, hard-coded branch or full scene resend earns no credit for generalization. |
| **Recover without the ThinkPad** | Keep the selection if the mouse vanishes. Cancel the incomplete drag without a drop. Offer the pad and keyboard, retain the graph and explain the evidence. | Disconnect Bluetooth before the incident. Compare quiet mouse, actual detach, stalled input and stale diagnostics. Check port and transfer state before attempting recovery. Reacquire the measured mouse only after slot release. If ownership is uncertain, leave USB alone. Verify the next deliberate selection exactly once. |
| **Change the resident while working** | Keep the graph, focus, learned rule and unfinished task when a replacement takes over. | Replace the decision worker first. Carry the last committed event, pending intent, rule revision and owner generation across the cut. Inject a late answer, invalid proposal and missed deadline. Reject stale effects, retain local fallback and show what remains uncertain. Repeat across a signed runtime handoff separately. |

### What actually moves inward

Freeze the input and display code first. For the rehearsal, the missing
decision is when to pin a trace. The ThinkPad sees a summary and proposes
a rule matching a detach during a drag. Put the rule, its evidence window
and the previous version in Predator RAM. A local decision can request
a sample, pin a trace, cancel a drag or abstain. One input owner checks
the current generation and event number before applying it. Initially
the external supervisor decides. Then compare a resident's proposals
without applying them. Finally let it decide during a real disconnect.
Log what changed, where it was computed and which host messages ceased.

Do one **new** adaptation entirely on the Predator. Give it a case where
its own monitoring slows input. Let it reduce optional redraws while
preserving one real graph sample per second, predict recovery and
measure the next window. Then introduce delay in the input
path while sampling is already cheap. A good controller keeps the useful
change and investigates the remaining delay. Let it learn a redraw
interval from measured draw cost and input deadlines, then reuse it on
an unseen load. Remove the learned state and replay the same load to
measure its value. Compare against a tuned fixed policy, the adaptive
policy on the ThinkPad and a resident with learning disabled. Include a
healthy run where intervention only hurts. Count every probe and
unnecessary reset.

## Decide whether to keep it

- **User experience.** Score the requested task from independent event
  and display observations. Proposed targets are zero phantom clicks,
  duplicate drops or lost committed selections, p95 input-to-draw below
  50 ms and p95 panel switches below 16 ms. Require at least one real
  sample per second of the pinned graph while its source is available.
  Missing samples must leave gaps. Report the maximum pause.
  Time from input receipt to framebuffer completion separately from
  human-perceived latency. The existing 6.2 ms result was one local draw.
- **Independence.** Require a 60-second disconnected interval with fresh
  work, a new disturbance and zero host calls. Count host processes,
  inference, bytes, manual interventions and time until a new behavior
  works. Distinguish adaptation from replay by withholding the learned
  rule on a matched run. If a fixed policy does as well more cheaply,
  keep it and publish the counterexample.
- **Evidence.** Start with synthetic input and fault injection, then
  use the actual pad and mouse. Repeat the physical sequence three times
  in one boot and across three separate boots before claiming repeatable
  startup. Report sample counts, per-run timings, failures, witness gaps
  and manual steps. Keep synthetic and physical verdicts separate.
- **Cost and recovery.** Publish base, transition, both live generations,
  generated bytes, RAM, host CPU and time spent polling. [Source accounting](../../DESIGN.md#4-the-gate)
  gives 1,999 base lines and 2,351 with transition. The [generation 13 build](../results/X86-BLE.md#wi-fi-card-and-pin)
  counted 3,740 resident lines with the installed receiver and 3,948
  during handoff from generation 12. Report each newly trusted dependency even if it
  lives outside the gate. Keep the loader unchanged for the first trials.

The x86 receiver and native runtime share privilege. The 20-second
Bluetooth rollback needs the runtime to return. A lost link, a rejected
proposal, a cooperative failure and a hung CPU are different experiments.
Keep destructive fault injection in emulation until an independent path
can recover the physical machine. Confirm takeover while the runtime is
responsive. Keep the radio, verifier and takeover path fixed.

The [RISC-V resident](../results/OPERATOR-E4-RESIDENT.md) has only shadowed
decisions. Close the loop there with the same decision records and stale
owner tests, under revocable authority. Move supervision, journal and boot
separately. The [E4 exit](OVERSIGHT.md#e4--move-one-dependency-at-a-time)
still requires a cold boot, an outside client and recovery with no host
worker, journal or keepalive. A disconnected dashboard proves less.
