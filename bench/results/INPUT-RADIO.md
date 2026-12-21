# Does Bluetooth change what the input learner sees?

**21 December 2026.** The ThinkPad [observed the Predator](#on-the-predator)
and advanced a real trial over Bluetooth. In QEMU the two configurations
saw the same 30 mouse reports and made the same seven decisions.

## Long sessions and rapid movement

**22 December 2026, v0.13.14-lab.** The previous physical experiment
raised two separate questions. Why did the dashboard return after
roughly five minutes? How could the top of the screen appear frozen
after a working click? We used the actual signed trial images on
disposable QEMU disks, with the same confirmed v0.13.4 dashboard.

### Predator repeat

The [physical summary](input-radio/v0.13.14/physical.json) records
the one-use update, two matching menu receipts **317.24 seconds**
apart or more, a new calibration and the return. The ThinkPad timed
the disconnected interval with its monotonic clock from after the
first verification until before the next status command. No restarts
or keepalives were requested during that interval. The one-use trial
would no longer be eligible after a reset.

The owner unplugged the Logitech. The controller refreshed the list
and requested insertion while it was empty. When the owner plugged
it back in, callbacks delivered **572 reports**. The totals across
rest, right, down, two clicks, left, up and target were 0, 144, 259,
263, 386, 513 and 572. The 3,412-byte trace replayed all seven
decisions and reproduced the same X, Y and button assignment as
[the first physical pass](#learning-from-a-physical-mouse). The rule
averaged 0.499 µs per report. This excludes USB and display time.

The owner selected Processor, moved the Logitech quickly, selected
Bluetooth and pressed **R**. The header stayed intact. Two status
commands failed during the transition. A later status and the return
receipt agreed on **230 reports, 231 frames, Bluetooth selected and
an exit by refresh**. The largest batch was one. Only the owner
witnessed the first card on this run. The receipt retains the last
card. This test cannot attribute the improvement to batching or
establish uninterrupted Bluetooth coverage.

The lab acknowledged the finish request. The controller reconnected
to the original v0.13.4 dashboard and checked B's digest, sequence 2,
empty A record and no pending boot. The update used the reserved
SanDisk window. The controller did not open Windows storage. Firmware
activity on physical disks was not independently instrumented.

### Waiting at the input menu

The development host skipped the ordinary workspace and dashboard
startup code. Neither had a chance to stop the
[UEFI boot watchdog](https://uefi.org/sites/default/files/resources/UEFI_Spec_2_8_C_Jan_2021.pdf#page=299).
Firmware arms that timer for five minutes before starting a boot
option. The [trial host](../dev_cycle/host.c) now stops it after
checking the development context, before starting the input module.
If firmware refuses, the host returns to the selector.

After checking the image and menu, the controller disconnected and
watched QEMU for resets. The wait starts after firmware has already
spent several seconds starting the trial.

| Guest | [v0.13.13 control](input-radio/v0.13.14/dwell-control.json) | [v0.13.14](input-radio/v0.13.14/dwell.json) |
| --- | --- | --- |
| KVM | Reset after 296.45 s | Still available after 315.37 s |
| TCG | Reset after 295.41 s | Still available after 315.38 s |

Both controls reached B through a guest reset, without a return request.
Both new trials reconnected at the same cue and acknowledged a return
request. Both returned to B without a reset. The test checked the
consumed slot, confirmed sequence and separate internal fixture. The
timing fits the earlier Predator return. That boot had no independent
reset witness.

### Movement between clicks

The controller stayed connected while the virtual mouse calibrated,
selected Processor, made 512 alternating horizontal steps and clicked
Bluetooth. Each step requested an 8 ms pause. The USB device can group
steps into fewer reports. The observer read the last card after **R**.

| Guest | [Previous trial](input-radio/v0.13.14/motion-control.json) | [Current trial](input-radio/v0.13.14/motion.json) | Current map reports / frames |
| --- | --- | --- | --- |
| KVM | Both clicks | Both clicks | 331 / 277 |
| TCG | Processor only | Both clicks | 301 / 223 |

The previous trial serviced Bluetooth and redrew for each movement.
The new loop consumes up to 64 queued reports between polls, clipping
each position in order and ending the batch at every button change.
The largest batch observed was two. The [native test](../../tests/native/dev_map.c)
supplies a saturated queue, checks the 64-report bound and compares
each incremental frame with a complete 1920 × 1080 render on a padded
surface. A failed presentation must leave the card receipt unchanged.
The one missed guest click does not establish its cause or a failure rate.

### When the observer loses its radio

The old map retained the lab's repaint callback. If radio shutdown
needed to show progress, the lab drew just its changed rows over
the map. The map's own cached copy still showed its original header
so later pointer movement could leave the overwritten strip in place.
The new input module withdraws that callback while the map is active.

In a [separate test](input-radio/v0.13.14/display.json), QEMU removed
the simulated USB radio after Processor was selected. Its addressed
device list went from three devices to two. We compared full frames
three seconds apart without moving the mouse, clicked Bluetooth and
used **R** to reach the input menu. Both versions still handled the
click and the key. Only the older image lost the map header.

| Guest | v0.13.13 after removal | v0.13.14 after removal |
| --- | --- | --- |
| KVM | [Rows 57–77 overwritten](input-radio/v0.13.14/kvm/radio-removed-13.png) | [Zero changed pixels](input-radio/v0.13.14/kvm/radio-removed-14.png) |
| TCG | [Rows 57–77 overwritten](input-radio/v0.13.14/tcg/radio-removed-13.png) | [Zero changed pixels](input-radio/v0.13.14/tcg/radio-removed-14.png) |

These are physical pixel rows on the 1920 × 1080 virtual display,
counted from zero. The screenshots show a reproducible failure with
similar symptoms. There is no record of a USB disconnect or specific
radio error during the original physical freeze. An interrupted
Bluetooth read alone cannot establish either.

### Following the map live

The Predator run used separate trace and status commands. The new
[controller viewer](../dev_cycle/README.md#follow-the-trial-onto-the-map)
ran against the same image in [two guest cycles](input-radio/v0.13.14/watch.json).
It replayed the [KVM](input-radio/v0.13.14/kvm/watch.frames) and
[TCG](input-radio/v0.13.14/tcg/watch.frames) traces and switched to
the map on the existing connection. A keyboard selection earned no
click. After the mouse selected Processor the simulated peer lost
the reply to the viewer's read.

Both guests recovered the Processor receipt after reconnecting, with
five reports and eight frames. **R** closed the map, preserved the
last click and resumed input frames. Each lab then acknowledged a
single request to return to B. KVM used three connections, including
one extra reconnection before the map. TCG used two.

A [second pair of cycles](input-radio/v0.13.14/watch-full.json) used
the full firmware path and deliberately lost a read after insertion
as well as the click receipt. Both recovered the same result. KVM
used three observer connections and TCG used four. The viewer has
yet to run through this transition on the Predator.

### Rehearsals

Both [short-path cycles](input-radio/v0.13.14/cycle.json) and
[full-path cycles](input-radio/v0.13.14/reconnect.json) passed in KVM
and TCG. Each published the same trial, booted it once, verified the
30-report replay and a Processor click, then returned to the original
dashboard. KVM needed a second observer connection in the short-path
test. The full-path test deliberately lost a read after mouse insertion.
Both guests reconnected and finished without repeating a command.

The [portable](input-radio/v0.13.14/portable.json),
[handoff](input-radio/v0.13.14/handoff.json) and
[observer](input-radio/v0.13.14/rehearsal.json) comparisons passed
12, six and 18 boots respectively. An earlier standalone KVM observer
run timed out waiting for a cue reply. The complete observer comparison
passed on a fresh run. Bluetooth can still drop during a test. All
three comparisons use the same portable input module as the one-use
image. The rule, candidate layout and trial definition retain the source
digests of v0.13.7. See [reproduction commands](../dev_cycle/README.md#rehearse-without-the-laptops).

## Learning from a physical mouse

**21–22 December 2026, v0.13.13-lab.** On the Predator a guided,
untrained rule turned USB reports into a working pointer. The same
wired Logitech that produced zero samples in [the polling run](#development-cycle)
delivered **919 reports** with callbacks. After calibration the owner
used the mouse to select **Processor**. The application independently
recorded a press and release on card 2. The keyboard cannot set that
field. The controller read the receipt after **R** returned to the menu.

The [controller summary](input-radio/v0.13.13/physical.json) contains
the USB update, observed image, access result, counts, final assignment,
timing and the last selection. The ThinkPad put the new 80,896-byte
trial in the empty A slot over Bluetooth. The SanDisk stayed in place.
The operator sent 80,118 changed bytes, made 21 writes and three flushes,
verified the copy, requested one boot and reconnected to the expected
image. The controller armed the binding while no USB mouse was present.
The owner then plugged it in. The [USB provider](../input_lab/source.c)
requested callbacks on the single interrupt input endpoint. The owner
ended the first six prompts with Enter. The target release ended the last.

| Cue | New reports | What the rule did |
| --- | ---: | --- |
| Rest | 0 | Established a silent baseline |
| Right | 216 | Collected horizontal evidence |
| Down | 256 | Assigned X to bits 8–15 and Y to bits 16–23 |
| Two clicks | 4 | Assigned bit 0 to the primary button |
| Left | 189 | Checked the horizontal prediction without refitting |
| Up | 181 | Checked the vertical prediction without refitting |
| Target | 73 | Verified a press and release inside the target |

The controller recovered a 5,147-byte trace across Bluetooth
interruptions. A local re-execution of the same rule reproduced all
seven decisions. Mean processing time was 0.447 µs per report and
the maximum was 0.765 µs. These are counter-based measurements of
the rule alone. The 0.376 µs shortest gap is between foreground
deliveries from a queue. It cannot measure the mouse's report period,
screen latency or the rate of independent physical experiments.
The capture stops at the verdict. The later map click has its own
receipt. The private recording and session identifiers stay off Git.

**Limits.** The user reported a partial screen freeze and said **R**
worked. The first return request stopped during the initial status
check, before sending a finish command. The paired dashboard was
already available and reported its original B digest, sequence 2,
an empty slot A and no pending selection. Nobody witnessed a second
reset. Its cause and the screen issue were unresolved in this run.

The lab already knows how to recognize a standalone USB boot mouse,
ask firmware for interrupt reports and propose candidate fields.
No model was fitted on the Predator. The rule needed human cues. The
Bluetooth and boot programs contain laptop-specific support. This
does not demonstrate a driver-free boot, learning the USB protocol
or access to the built-in pad. The experiment changed the request
for a new plug to prefer callbacks. It did not decode the firmware's
earlier parameter error or establish a success rate across boots.

### Guest comparison

Both [complete guest cycles](input-radio/v0.13.13/cycle.json) ran
the same trial image as the Predator. [KVM](input-radio/v0.13.13/kvm/plug.frames)
and [TCG](input-radio/v0.13.13/tcg/plug.frames) captured 30 reports,
learned the same assignment, verified a mouse-only card selection and
returned to B. Earlier rehearsals lost observer progress during or
after calibration. In one such TCG run the guest still accepted a local
keypress and recorded a mouse movement. The successful runs were made
separately with additional host diagnostics. The KVM run used immediate
insertion and TCG paused 350 ms before plugging in. No guest result
establishes uninterrupted Bluetooth service.

The [12 portable boots](input-radio/v0.13.13/portable.json),
[18 observer boots](input-radio/v0.13.13/rehearsal.json) and
[six handoff boots](input-radio/v0.13.13/handoff.json) ran the same
input module. Compare their image manifests with the polling release.
Only `source.c` changed among the input module's C and header inputs.
The original [v0.13.7 learner](input-lab/rehearsal.json), layout
and trial definition have identical source digests.

## Development cycle

**Can an experiment give the machine back to the operator?** Yes.
The ThinkPad [launched and ended](../dev_cycle/README.md) a signed,
single-use v0.13.12-lab on the Predator. It checked the running image
and the returned v0.13.4 dashboard. No physical intervention was
required for the update, restart or return. The person supplied the
mouse. The USB interface opened but delivered **zero reports**.

### One Predator cycle

The [physical summary](input-radio/v0.13.12/physical.json) covers
the entry check, installation, receipts and three input attempts.
The earlier maintenance companion stopped at check 4 before a write.
The loaded path included the USB port. The active boot option began
with the same partition and named the removable loader, with six
bytes after the path. It contained **no port number**. The owner's
USB-C socket had not changed. The [development companion](../dev_cycle/partition.h)
checks this short form and binds the full option for the restart.
The controller observed logical port 18 on this boot.

1. B held v0.13.4, sequence 2. A held the earlier release candidate.
   The operator sent 80,120 changed bytes for an 80,896-byte trial,
   recorded 22 writes and four flushes, checked it and selected one boot.
   After the restart the radio reported the expected digest, slot A,
   sequence 3, trial kind and length.
2. The occupied mouse refused the open. The lab found a child consumer
   on a protocol starting with `31878c87`, consistent with
   [Simple Pointer](https://uefi.org/specs/UEFI/2.10/12_Protocols_Console_Support.html).
   The lab did not disconnect the driver. Unplugging the mouse removed
   one of three relative services.
3. With zero mice present the controller armed a new connection.
   [Normal binding](../input_lab/source.c) succeeded on insertion with
   endpoint 0x81. The first synchronous interrupt read returned
   `8000000000000002` (invalid parameter). No decision about axes or
   buttons was possible. After release the same bound condition was
   observed again. This does not prove motion through the other driver.
4. The trial acknowledged the return. The ThinkPad reconnected to the
   same confirmed B digest and verified an empty A record and no pending
   selection. It issued no second restart. Both dashboard transactions
   reported zero retries. Observer connections could still time out.

These are controller observations and self-reports. No independent
instrument watched the physical reset or the internal drive. Only the
SanDisk update file was targeted. Private sessions, identifiers, pairing
data and raw physical traces are omitted. The original paired installation
has a separate controller backup. The experiment never promotes A.

### Guest controls for v0.13.12

Run the [guest commands](../dev_cycle/README.md#rehearse-without-the-laptops)
on this revision. A [preview](input-radio/v0.13.12/preview.json) and a
[readback](input-radio/v0.13.12/readback.json) each passed five starts
under KVM and five under TCG, using test pairings. The matched Predator
profile opened the dashboard, the override and ThinkPad opened the
portable map and other guests covered an unknown machine and absent files.

Both [complete cycles](input-radio/v0.13.12/cycle.json) used the same
trial bytes as the Predator. Each guest consumed BootNext, reset once
and consumed A. The central requested a [new connection](input-radio/v0.13.12/plug.png).
The rule saw 30 reports, passed the [target check](input-radio/v0.13.12/pass.png)
and selected [Processor](input-radio/v0.13.12/processor.png) through the
inferred pointer. A keyboard selection did not count. The controller
reproduced the decisions from the [KVM](input-radio/v0.13.12/kvm/plug.frames)
and [TCG](input-radio/v0.13.12/tcg/plug.frames) recordings. Each guest
returned to B without another reset and preserved BootOrder. QEMU
measured 82,944 USB bytes written and 111,616 internal bytes read in
each cycle. It reported zero internal write or discard attempts and
the writable internal fixture remained byte-identical.

The [12 portable boots](input-radio/v0.13.12/portable.json),
[18 observer boots](input-radio/v0.13.12/rehearsal.json) and
[six handoff boots](input-radio/v0.13.12/handoff.json) exercised the same
input module. The layout, learner and trial definition still match
v0.13.7. The development profile includes laptop-specific code outside
this module. Only the portable control omits it across the entire boot.

## v0.13.11-lab

**Can the rule learn from a USB mouse already in use by firmware?**
In QEMU a local handoff worked with polling and with callbacks. In
each case the original driver also received input after the return.
The learner, layout decoder and trial definition still match v0.13.7.
The portable workspace now provides the lab's font, graphics primitives
and firmware metadata inspection. The input module owns the handoff.

The [six new handoff boots](input-radio/v0.13.11/handoff.json) use
QEMU 10.2.1 and pending changes on `8e5a0a30`. In each guest **2**
first showed a [refused open](input-radio/v0.13.11/offer.png).
A [guest-only owner](../input_lab/fixture_mouse.c) consumed the
emulated mouse interrupt stream before and after the successful trials.
The lab did not know the owner's identity in advance.

| Test on KVM and TCG | Result on each |
| --- | --- |
| **H** on the two-file lab | [Polling passed](input-radio/v0.13.11/passed.png). The guest selected Processor with the mouse on the map. After **R**, the [old driver returned](input-radio/v0.13.11/restored.png) and delivered five reports on a new stroke. |
| **J** with the observer | All four attempts to request the handoff remotely were ignored. After a local key, [callbacks passed](input-radio/v0.13.11/observed.png). The trace matched all 678 bytes on the display. **Esc** restored the driver, five reports arrived, and the observer read another trial. |
| Driver that requires an explicit bind | The return was [unconfirmed](input-radio/v0.13.11/warning.png). The lab did not claim recovery. |

In [KVM](input-radio/v0.13.11/kvm/) and [TCG](input-radio/v0.13.11/tcg/)
the two successful paths reproduced the same reports and decisions as
the free mouse. X started at bit 8, Y at bit 16 and the button at bit 0.
The two axes each occupied one byte. The original driver's five reports
came through a separate test collection after the lab closed the
USB interface. This checks more than seeing its handle again. The
guest driver was built for this test. A physical driver could still
decline, stall or reopen without delivering input.

| Mean processing time per report in a 30-report trial | KVM | TCG |
| --- | ---: | ---: |
| Free mouse, two-file lab | 1.309 µs | 25.747 µs |
| Previously occupied mouse, polling | 1.293 µs | 31.827 µs |
| Previously occupied mouse, callbacks with Bluetooth | 1.528 µs | 32.118 µs |

These are clock readings around the local rule. The handoff runs
changed both transport and observer and used spaced strokes. They
cannot isolate radio overhead or predict real sensor latency. In the
faster free-mouse control, 256 scripted movement steps reached the
rule as 65 reports on KVM and 66 on TCG. All 256 units of distance
arrived. A faster loop need not get more independent observations.

The [portable runs](input-radio/v0.13.11/portable.json) add 12 boots,
the [radio comparison](input-radio/v0.13.11/rehearsal.json) adds 18
and the [SanDisk readback](input-radio/v0.13.11/readback.json) adds
two using fresh guest keys. All 38 boots used disposable media with
unchanged images and zero recorded write operations. Firmware read
4,096 bytes from the guest internal drive before the first measurement.
The images record no physical drive activity. The 2,172,928-byte
assisted loader embeds the 30,208-byte control application. Both use
one 31,744-byte input module. An independent build of the two control
files from 27 staged sources and generated pins matched both digests.
The workspace, module and parent count 2,000, 1,990 and 1,419 lines.
Only the assisted parent contains Intel radio support.

[Reproduce the trials](../input_radio/README.md#reproduce-in-guests)
and run `python3 -m unittest tests.test_input_radio.HandoffEvidence`
to compare the archived decisions and drive counters.

### The occupied mouse on the Predator

The [physical attempt](input-radio/v0.13.11/physical.json) stopped
before the handoff. The operator pressed **2** locally. The ThinkPad
received a 54-byte observation with one USB mouse, three relative
services, one absolute service and no raw pad. The mouse had a driver
and the open returned `EFI_ACCESS_DENIED`. The operator saw the lab's
warning that it could not confirm the interface had no child devices.
No **H** or **J** was offered. The lab left the owner in place.

That warning can also indicate an exclusive open, missing information
or a failed query. The trace only identifies the original open failure.
It cannot establish why the offer was withheld. A console consumer
is plausible. For example, [EDK II's console splitter](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Universal/Console/ConSplitterDxe/ConSplitter.c)
registers the virtual input console as a child of a pointer service.
This example does not identify the Predator's firmware. The next
experiment should record which check failed and try a normal binding
when a mouse arrives after the lab starts.

## v0.13.10-lab

The previous build tried to start the radio on entry and stalled on
the Predator. This build starts on the local keyboard. **T** opens the
trace while the radio is off. **B** asks for synchronous interrupt reads.
**A** tries an interrupt callback. The parent opens one matching free
interface directly and shows progress before firmware calls. Several
things changed together. The blocking operation in the first build
is still unknown. A stalled firmware call after pressing **B** or **A**
can still block the keyboard.

The [second comparison](input-radio/v0.13.10/rehearsal.json) and
[stick readback](input-radio/v0.13.10/readback.json) repeat all nine
models and one readback per accelerator on pending changes to
`59882da0`. The 2,170,368-byte wrapper embeds the entire 27,648-byte
control application. Both load the same 28,160-byte input module.
The workspace, input module and observer count 1,843, 1,980 and
1,484 lines respectively. The learner and input adapters are unchanged.

On both accelerators the trace opened and closed before any modeled
radio command or interrupt request. **B** ran the cold model, including
2,729 upload blocks. **A** ran the ready model. Each matched the control,
including every input report and decision. The display matched all 670
bytes of the radio transcript in [KVM](input-radio/v0.13.10/kvm/)
and [TCG](input-radio/v0.13.10/tcg/). Both readbacks used a fresh guest
key. Stop reset the modeled controller, ended advertising and left
command and bulk counts unchanged during a visit to the map. The
USB redirection model's interrupt stream flag remained set after **B**
and cleared after **A**. These observations cannot establish that
all USB activity ceased.

| Mean local processing per report | KVM | TCG |
| --- | ---: | ---: |
| Control | 1.223 µs | 28.312 µs |
| Cold, polling | 1.419 µs | 34.006 µs |
| Ready, callbacks | 1.459 µs | 36.560 µs |
| Faster control | 0.916 µs | 4.282 µs |

For 256 unit steps the faster controls received 68 and 67 reports.
Both preserved the total movement in each direction. As in the
[first comparison](#how-fast-can-the-rule-learn), these single trials
cannot estimate the overhead on a real machine. A preliminary TCG
run timed out with a 2 ms foreground bulk read. These recordings use
12 ms. The original cause is uncertain.

## On the Predator

The ThinkPad received the inventory and requested the raw touchpad
over the air. The Predator reported no HID I/O and two I²C endpoints.
The raw source was unavailable. The firmware Bluetooth handle counts
were both zero even during a working link. The separate parent talks
to a USB interface.

The [seven outcomes](input-radio/v0.13.10/physical.json) came from
one boot. The ThinkPad selected six sources. The operator selected
the seventh locally. The raw USB attempt reproduced the earlier
[`OPEN BY DRIVER` refusal](INPUT-LAB.md#observing-the-predator).
The remaining five outcomes were complete, replayable trials. Each
stopped at the end of the first requested stroke with zero reports.

| Intended motion | Firmware service count | Empty polls including rest | Not ready replies |
| --- | ---: | ---: | ---: |
| Pad, external mouse attached | 3 relative | 9,090 | 27,270 |
| Pad | 1 absolute | 3,320 | 3,320 |
| Pad, external mouse absent on rescan | 2 relative | 5,728 | 11,456 |
| Mouse reattached, observer enabled | 3 relative | 2,398 | 7,194 |
| Mouse, observer switched off locally | 3 relative | 545 | 1,635 |

The external mouse disappeared and returned on rescans. The count of
relative services changed in step. An inventory is a snapshot. It
cannot date a change during a cue. The firmware returned
[`EFI_NOT_READY`](https://uefi.org/specs/UEFI/2.10/12_Protocols_Console_Support.html)
on all 50,875 reads. There were no stationary samples or read errors.
The first four decoded trials began with a Bluetooth advance from rest.
The final trial ran on the local keyboard and was retrieved after
restarting Bluetooth. All five rightward cues ended on a local Enter.
The mouse was silent even when monitoring was off. A single repeat
cannot exclude a persistent effect of earlier activity.

The learner received no reports and made no field assignment. It is
too early to measure physical learning speed. Operator descriptions
identify the gestures. The trace measures what the software received.
The public summary omits raw sessions, so an independent replay is
possible only for the guest recordings.

The radio link dropped during observation. When the connection
returned, the ThinkPad could ask for missing bytes and replay the
decision. A long watch also exhausted a reconnect budget. Fresh
snapshot requests worked on the same boot. The controller never
automatically repeats an action. This is evidence for intermittent
control and observation. It does not establish continuous delivery.

## v0.13.9-lab

[Reproduce the comparison](../input_radio/README.md#reproduce-in-guests).
The [build runs](input-radio/rehearsal.json) and [SanDisk readback](input-radio/readback.json)
use QEMU 10.2.1 and pending changes on `6572cb90`. Each accelerator
ran nine builds and one readback boot. The emulated radio exchanges
USB and ATT messages with the actual guest application. It models a
successful Intel firmware load. It does not transmit over the air.

The 27,648-byte control application appears byte for byte in the
2,169,856-byte assisted loader. Each uses the same 28,160-byte input
module. The observer contains the Intel code and six local firmware
files, the control contains none. The learner, field decoder, source
and inventory code still match the [prior trial](INPUT-LAB.md).
The workspace uses 1,842 counted source lines, the input module 1,979
and the observer 1,437, with common headers counted in each image.
These are separate modules in one address space.

| Per accelerator | Observation |
| --- | --- |
| Control | The keyboard advanced the mouse trial. A second trial used rapid movements. |
| Cold radio at startup | The model checked 2,729 blocks of revision 16 firmware and the configuration bytes. The controller advanced the same cues over Bluetooth. |
| Ready radio attached after startup | Local **B** opened it without a firmware download. The same scripted trial passed. |
| Missing key, missing firmware, unsupported device, no hardware randomness | Each returned to local input. Five rightward reports arrived in each case. |
| Radio removed | The monitor reported a failure and a fresh local trial still saw five reports. |
| AX211 model | The version event crossed multiple interrupt packets. The model accepted 3,333 firmware blocks and the configuration. |
| Readback | Both installed public files matched the build. Each guest used a disposable key in place of the private one and repeated the cold trial. |

The controller observed two connections in each full Bluetooth run.
Five requests yielded no trace page. Three commands with a stale
trial, a stale cue or an out-of-vocabulary key left the trial on its
expected cue. An authenticated reset started a different trial. Local
stop ended advertising and the interrupt transfer and stayed off
through a round trip to the map.

The [KVM](input-radio/kvm/) and [TCG](input-radio/tcg/) recordings include
the control, burst, cold radio, simultaneous display and readback
trials. For each cold run the optical and radio streams matched all
670 transcript bytes. The [test](../../tests/test_input_radio.py)
replays the assignments. Across separate runs it compares report bytes
in order, cues, choices, reasons and verdicts. Origins, timing and
idle polls may differ. Both axes and the primary button matched the
guest mouse at bits 8, 16 and 0.

## How fast can the rule learn?

| Trial | KVM mean per report | TCG mean per report |
| --- | ---: | ---: |
| Ordinary control | 1.054 µs | 30.659 µs |
| Cold radio | 1.219 µs | 29.068 µs |
| Ready radio | 1.257 µs | 32.903 µs |
| Faster control | 0.662 µs | 5.540 µs |

The four-byte mouse report gives the rule four candidate bytes and
32 candidate bits. It processes all of them in one call. The timing
includes clock reads around that call. The 120 ms pause after each
ordinary movement is deliberate. In the [faster control](../input_radio/burst.py)
the host submitted 128 unit steps right and 128 down with 2 ms pauses.
KVM delivered 34 and 33 reports, TCG 35 and 35. Both preserved exactly
128 units on each axis and passed the subsequent opposite directions
and new click. Nearby deliveries can be a queue draining in one poll.

The speed of a local computation, the speed at which the environment
changes and the number of informative observations are distinct.
These are single scripted timings. They establish neither an overhead
estimate for Bluetooth nor a ranking of native and simulated hardware.
The models do not establish real sensor rates. No report was produced
by the Predator in this experiment.

One preliminary TCG run lost an ATT request. The guest model had
offered new radio data to a waiting bulk read which could already
be expiring. Delivering queued data on the USB worker's next transaction
allowed the full comparison to finish. This leaves the original cause
uncertain. The recorded runs used that revised model.

## Physical limits

Both writable guest disks showed zero writes and discards. Firmware
had already read 4,096 bytes from the synthetic internal disk at the
first checkpoint. Its counters stayed unchanged thereafter. These
are guest observations. The EFI parent reads its key from the boot
volume and the lab reads its input module from that volume. They
make no request to the Windows volume. There is no independent bus
observation on the laptop.

The [first Predator attempt](input-radio/physical-0139.json) displayed
the menu before attempting Bluetooth initialization. **T** had no
visible effect. The last text precedes several firmware calls, so the
wait cannot be attributed to a specific operation. A timeout checked
between calls cannot bound a firmware call that never returns.
