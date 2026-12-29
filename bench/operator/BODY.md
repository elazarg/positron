# What the machine can predict about itself

The operating question is “if I do this here, what should I sense next?”
An action can affect several observations. A second route to the same
observation might belong to the user. A successful command, an effect
in the machine and the effect reaching a person are three different claims.

Consider a mouse. A change in the USB report count, movement of the
pointer in the compositor and actual changed pixels are different kinds
of evidence. With a touchpad available, losing the mouse need not remove
pointing or change the selection. The [physical samples](../results/x86-touch/desktop-inputs.json)
contain reports, taps, view switches and aggregate selections. They omit
the timing and direction of individual motions, independent frames and
paired interventions. They cannot teach the full relationship or prove
what the person saw.

## Learning a new device

The [first holdout](../results/HID-TRANSFER.md) uses the Predator's
Synaptics touchpad. Hide its usage labels and predict them from other
devices. Then change the evidence. Give the controller anonymous field
boundaries, cued movements and the resulting packets. A rule that picks
the cue with the most changes tied models trained on synthetic devices.
Reversing the movement cues fooled them all. When a simulated switch
required two consecutive matching samples, holding it longer changed
what was observable. [Generate and replay the trials](../hid/README.md).

[Input Lab](../input_lab/README.md) puts the rule on a portable PC.
The [first physical recordings](../results/INPUT-LAB.md#observing-the-predator)
show a distinction a controller should learn to make. A busy interface
can explain an empty stream before any predictions have been tested.
Extra calibration strokes cannot resolve that. Ask which service owns
the input, look for an already decoded route, and keep the physical
assignment unknown. The [monitor](../input_lab/MONITOR.md) can
replay packets through the rule on another computer.

The [return stroke](../results/INPUT-LAB.md#which-field-reverses) is one
question the machine can choose. A position and a distance counter both
grow as the user moves right. On a return stroke only the position
should reverse. The learner asks for that movement only while there is
a tie. Two fields that keep moving together still leave it unresolved.
The owner checks the frozen assignment on later strokes and a target
before using it on the map. A silent switch remains a different problem.
It could be absent, filtered or confused with a different control.

## What changes in the design

Keep the small gate, installed reflexes and the owner of an operation.
A driver translates a particular device's signals. What should persist
across driver replacement is the ability to predict and test consequences,
with the provenance and uncertainty of those predictions. A new attachment
can invalidate an association even if its command names survive. An old
prediction cannot authorize a new effect.

* **Use the actual modalities.** Keep samples, events, acknowledgements,
  queue pressure, marks in memory and changes in a rendered surface in
  their native forms with sequence, source and scope. A language
  description is a view of that evidence. It can omit information.
* **Keep a record of intent.** Preserve the issued operation, the bound
  target and what was expected to change or remain still. Distinguish
  a change while idle from a consequence consistent with an issued
  command. Simultaneous causes can be indistinguishable.
* **Learn where the uncertainty is.** Start with the firmware contract,
  version and grants. Learn which effects are reliable together, in what
  context, the expected delay and what remains possible when a route
  disappears. Test surprising observations against another source. When
  sources conflict, retain both and identify the missing measurement.
* **Separate learning from permission.** Local code must meet device
  deadlines independently of inquiry. Controlled calibration belongs on
  disposable surfaces. Predictions can guide the next observation or
  proposal. They confer no new access and cannot prove publication.
* **Make the point of view portable.** A local rule, an accelerator and
  a remote adviser can use the same history of actions and observations.
  The workspace where the action occurs owns its reconciliation. The
  hardware hosting a worker is a different object of observation.

There is precedent for asking this question. In [a robot experiment](https://pubmed.ncbi.nlm.nih.gov/17110570/),
a machine inferred aspects of its structure from motion and adapted its
behavior after damage. [Predictive representations of state](https://proceedings.neurips.cc/paper_files/paper/2001/hash/1e4d36177d71bbb3558e43af9577d70e-Abstract.html)
study state in terms of predictions conditional on future actions.
[Autonomic computing](https://research.ibm.com/publications/unity-experiences-with-a-prototype-autonomic-computing-system)
has also explored coordinated self-management. Neither anatomy nor the
physical layout of buses determines how to place a controller. Use
[task deadlines and shared state](PLACEMENT.md) to evaluate that choice.

## First trial, specified before guest collection

Use the generation 13 POSITRON dashboard in isolated KVM and TCG guests.
Leave physical inputs, networks and storage out. Restrict the test
operator to five disposable display controls. Each boot has a different
ordering, given below. Offer opaque indices to the learner. The fixture
can select a card, use Tab and set up a starting surface. These are
external events and must stay outside the operator's action set.

| Physical control | Canonical index |
|---|---:|
| Switch between the map and performance | 0 |
| Put ZERO in NOW | 1 |
| Put ONE in NOW | 2 |
| Put ZERO in NEXT | 3 |
| Put ONE in NEXT | 4 |

The opaque slots map to canonical indices `[2, 4, 0, 1, 3]` for KVM
and `[3, 0, 4, 2, 1]` for TCG. This is test wiring, independent of the
accelerator. Record three independently readable binary features of the
surface, in order view, NOW and NEXT, plus the pin. Compare the view
and pin with the runtime's report. Retain the change in edit and view
counters and the action sequence. The learner gets no field names or
control semantics. A human supplies the feature extractors, goals and
the assumption that each binary output depends just on that feature
and the action. A camera here means a QEMU framebuffer read, which
cannot establish presentation on a physical monitor.

1. **Calibrate.** Try every slot from 000 and 111 with card 2 selected.
   Learn a separate two-entry transition table per output and the
   counter changes. Never train on setup, unsolicited changes or missing
   evidence. Predict the effect of each action on the six remaining
   starting configurations. Compare with all 30 observed transitions
   per boot on a different card. Report both exact joint predictions
   and the fraction covered.
2. **Act.** For each of those six held-out starts, reach each of the
   eight goals on the actual dashboard with card 6 selected. Choose a
   shortest sequence using only the learned changes. Reobserve after
   each action. Score final pixels, pin, counters, one receipt per
   command, and excess commands over an oracle with the correct wiring.
   Compare with a table that remembers only entire calibration states
   and with a fixed canonical wiring. Recompute comparisons from the
   held-out transitions, including all six orderings of features
   in the learner and all 120 actuator permutations in replay.
3. **Disagree or lose contact.** Apply an external Tab during idle,
   disconnect the observation link, withhold one framebuffer sample,
   substitute one earlier frame while counters advance and hide an
   acknowledgement after the effect. Each disturbance has a separate
   witness. Require an unsolicited change to remain unclaimed, an
   outstanding effect to wait for agreement and no extra dispatch to
   cure an ambiguous outcome. On rebinding, require fresh calibration
   before investing a prediction with a new meaning. Compare identical
   incomplete observations from different causes. Correctly withholding
   a diagnosis counts here.

The test can falsify a small compositional model. A fixed driver that
knows the true wiring should do just as well on stable hardware from
the first action. Deliberately hiding the binding tests adaptability.
It says nothing about whether real firmware changes this way, or
whether a neural network would help. A full trial of input loss would
also need an independently observed input path and a live alternative.

## Follow-up with a real dependency

The first trial succeeded on all 48 goals in each guest. It selected
independent features. The dashboard itself suggests a counterexample.
Under [the existing input handler](../../gate/x86/touch/observer.c)
pressing P can hold or release a chart, depending on which card is
selected. The card's action label is an independently readable cue.
We inspected that code before choosing the problem. This test addresses
the value of context. It cannot show automatic discovery of the cue.

Use fresh generation 13 KVM and TCG guests. Present two P key events
per card, only in the disposable test fixture. Use live values from the
hold bit, selection report and rendered label. Leave user keyboard input
outside the model's available actions. Count a prediction only if it
was made before that event. Check that selection and the last command
receipt survive every event.

Train a table on the two opposing transitions on card 2 in the map.
Ask for its first prediction on card 4. Keep that error if it fails.
Then add the two card 4 examples. Compare three models on cards
1, 3, 5, 6, 7 and 8 in both views. The first keeps the original
bit-only rule. The second withholds predictions for contradictory
inputs. The third conditions the same bit on whether a hold or live
control is visible. Also report a baseline that always predicts no
change. Require counts of correct, wrong and unknown answers. Compare
the same readings with the visual cue omitted. No held-out example
may update a model.

## What survived the tests

The [guest measurements](../results/GANGLION.md#learning-the-effects-of-controls)
support testing predictions with several sources and retaining the
observation that explains a change in behavior. Directly knowing the
binding was equally effective in the first test. A contextual prediction
also transferred between the old dashboard and v0.13.4. It was trained
on the earlier build and made no decisions on the later one. Its cue
was hand selected. Deciding which context matters remains open.

The [pointing test](POINTING.md) now separates three things that can
look alike to an operator. A transfer failed, an observation was lost
or a different route produced the expected pixels. The same local
planner that chose dashboard edits used learned movement effects.
It chose an alternative only after the simulator guaranteed that the
first operation had settled. A missing reading kept the action open.
The two observations share a process and could fail together.

In the [workspace experiment](../results/WORKSPACE.md#whose-copy-did-i-see)
one publication could still finish after a change of worker. The operator
knew the store contract. It had to retain the prediction, wait for the
right observation and distinguish the selected copy from subsequent
edits. Two publishers produced identical evidence. In that case the
operator could verify the goal while leaving authorship open. This is
an important difference from the pointer, where another observation
actually distinguished the two causes.

## When a true report is old

Use the current sequenced receiver in a disposable desktop build. Keep
the installed v0.13.4 image, firmware layout, desktop program and both
laptop profiles intact. Boot each profile under KVM and TCG. Require the
visible version, profile, report protocol, runtime digest and every fixed
service address to agree before testing. No boot manager or hardware
update is part of this test.

In each guest, use the [earlier calibration](../results/GANGLION.md#learning-the-effects-of-controls)
for that accelerator without fitting any new examples. Read the current
card, action label and hold bit. Predict the result of pressing P on the
Processor card twice and the Keyboard card once, making each prediction
before its key event. The last event should leave the hold bit unchanged.

For every event, lose the reply to a selection report after the receiver
has produced it. Inject the local key *between* that reply and the
operator's normal retry. The retried report must return the original
sample and advance the receiver sequence only once in all. Passive status
must preserve its receipt. Require a new report to advance once more,
agree with the prediction and agree with the newly rendered control.
Count how often using the retried report as a current observation would
have been wrong. The keyboard event is external to the controller.
The caller owns the report request. Neither owns the other action.

The [four-guest result](../results/GANGLION.md#when-a-true-report-is-old)
shows how a reliable channel can still give the operator an old view.
Use the receipt to settle the request and the new sample to decide
what is happening now.

## Can an action tell us where to look

The earlier comparison gave the predictor the location of a label
and a font decoder. Try hiding both. Keep the command and the bit it
can affect known. Can an ordinary key press teach the operator which
part of a picture predicts the effect? We already know there is a cue
on this dashboard and which cards support the action. This tests
feature selection on a known problem.

### Plan before sampling the screens

* Use two new disposable generation 13 guests, one under KVM and one
  under TCG. Collect the MAP view on cards 2 and 4. Press P twice on
  each in the fixture. Sample the normalized viewport and read the
  held bit from the guest before, between and after the two events.
  Sample every eighth physical pixel in each direction starting at
  (0, 40) in the 1,920 by 1,080 viewport, excluding both 40-pixel
  strips. This gives 30,000 RGB samples per screen. Keep the grid,
  readings and predictions. Supply no card identity, glyphs, label
  coordinates or words to the learner.
* At each grid position, try to associate pre-action colors with
  ordered bit pairs (before, after). Retain all positions where the
  correspondence runs both ways across the four actions, at least
  one action changes the bit, one leaves it unchanged and each pair
  of presses restores the starting color and bit. Freeze the
  associations. For a new picture look up each retained color in
  its own table. Ignore unrecognized colors. Predict only when
  at least one table answers, all answering tables agree and the
  inferred starting bit agrees with the separate reading. Pixels
  can be highly correlated. They get no majority vote.
* Use the matching accelerator's frozen table in the sequenced desktop
  preview on both laptop profiles. In MAP, then STATS, visit cards
  1, 3, 5, 6, 7 and 8 in order. Predict before each of two P events.
  Count correct, wrong and unknown for those 24 events per boot.
  Compare with leaving the bit unchanged, the earlier bit-only
  learner and the hand-selected label. Keep the card and view fixed
  through each pair. Record every disagreement, including a failure
  to find any useful pixel. Use fresh guests, simulated input and
  memory-backed or disposable media throughout.
* On replay remove the learned pixels. Also substitute the preceding
  card's last picture for the current card's first, starting with
  the second card in each boot. Keep the new bit. Count mistakes
  with just the bit check and with an additional comparison of
  the picture's original selection to the current one. That last
  guard requires independently available provenance. A time stamp
  or a successful read alone cannot provide it.

Only the fixture can press keys. Even a perfect score cannot establish
that the colors cause the behavior, that the mapping survives a
redesign or that the operator can discover which goal matters.

The [result](../results/GANGLION.md#finding-a-cue-from-the-consequences-of-an-action)
found one such sample. The fresh pictures were predictive on all four
test boots. Stale pictures gave eight wrong answers per boot. Retain
what a sample was taken from along with the sample itself. The next
test of this method should change the layout while preserving the
action contract, then measure how much recalibration it needs.

## Which program answered

A reply to a driver request can survive the driver. Test this separately
from a change of selection. Use the sequenced desktop from the earlier
report test on both laptop profiles in KVM and TCG. Use the original
version 27 Wi-Fi loader in its ordinary exclusive trial. Each guest has
a disposable signing key and no modeled Wi-Fi device. Require the current
preview receiver, boot image metadata, service layout and confirmed
generation 13 runtime before each series. Keep the physical allowlist
and installed build unchanged.

* In a control, request the loader's report pages 24, 25, 26 and 27
  in order. The firmware loader should stay at stage zero. Require the
  signed loader to be active for each reply and the original dashboard
  to return at the end.
* In a fresh activation for each of those pages, follow the same
  prefix. Withhold that page's completed reply from the caller once.
  Allow the operator's normal retry and reconnection. Check for the
  same request and response in memory. Count sequence advances,
  transport reconnections and retries. Read back the current resident
  program and preserve the original observation separately. Stop the
  sequence at the interrupted page. Report if the program still runs,
  has reverted to the dashboard or cannot be determined.
* Verify a fresh dashboard report and selection after every trial.
  Keep observations and counters only. No packet, pairing data or
  signature belongs in the recording.

A single receipt establishes the receiver's account of the operation.
Use the native callback counter tests to check dispatch counts separately.
This exercise has no working radio. A zero stage cannot establish
how a live device stops, what was in flight, or whether a page is safe
to reuse.

In the [result](../results/GANGLION.md#when-the-reply-outlives-the-driver)
the receipt remained valid after all 16 service changes. An independent
query to the resident program separated a recovered answer from the
ability to keep asking that program for work. The caller stopped at
that boundary in all 16 repeats.
