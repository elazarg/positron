# Can a portable session learn its own pointer?

**21 December 2026.** Yes in two emulated cases. With no pretrained model,
the same module used a USB mouse and a simulated touchpad to select
**Processor** on the portable map. The pad needed an extra cue. Changing
the cue to a longer press worked where repeating the original failed.
The SanDisk's two boot files matched the build and passed both USB
replays. On the [Predator](#observing-the-predator) the raw pad was
unavailable. Firmware denied the lab access to the mouse interface.
That attempt stopped before assignment. A [later physical USB
trial](INPUT-RADIO.md#learning-from-a-physical-mouse) reached a map click.

## Which field reverses?

**30 December 2026, v0.13.16-lab.** On a straight stroke a position
and a distance counter can both increase. In a [paired comparison](input-lab/v0.13.16/sweeps.json)
the previous module stopped after ten reports. The new one saw the same
ten, kept both possibilities and asked for **Right and back**. One
field changed direction. The other kept increasing. Swapping the
ambiguous axis changed the question to **Down and back**.

[<img src="input-lab/v0.13.16/question.png" width="600" alt="Input Lab asks which of two fields reverses direction during a right and back stroke">](input-lab/v0.13.16/question.png)

| Simulated pad | Reports per guest | KVM and TCG outcome |
| --- | ---: | --- |
| Horizontal distance, [v0.13.15](input-lab/v0.13.16/kvm/fixed.frames) | 10 | Stopped with unclear axes. |
| [Horizontal distance](input-lab/v0.13.16/kvm/distance-x.frames) | 44 | Asked for a horizontal return. Passed and selected Processor. |
| [Vertical distance](input-lab/v0.13.16/kvm/distance-y.frames) | 44 | Asked for a vertical return. Passed and selected Processor. |
| [Second copy of X](input-lab/v0.13.16/kvm/mirror-x.frames) | 20 | Both reversed. No mapping installed. |
| [Wrong direction on a later check](input-lab/v0.13.16/kvm/wrong-way.frames) | 32 | Rejected the frozen mapping when the expected left stroke went right. |

The [rule](../input_lab/learn.c) asks first about the axis with more
candidates. It tries each ambiguous axis at most once. Count motion
in the original direction as positive. A candidate with at least six
positive changes and no negative change looks like a distance counter.
For a reversal, require at least three changes each way, no rebound
and total distances within a factor of three. A silent or inconclusive
candidate stops the attempt. The trial still needs a unique switch,
two new direction checks and a target click. Only the chosen X, Y and
button fields feed those checks and the live map. The successful
assignments used bit 31 for X, bit 19 with reversed sign for Y and bit
16 for the switch. All ten boots accepted the keyboard note `sun`.

In the [12 ordinary controls](input-lab/v0.13.16/control.json) the
existing mouse and pad cases needed no return stroke. Two [signed
rehearsals](input-lab/v0.13.16/cycle.json) recovered interrupted monitor
and map reads, selected Processor and returned to the confirmed B
dashboard. The virtual internal disk recorded no writes or discards.
The workspace, panel with provider and provider alone counted 1,939,
1,681 and 1,253 lines respectively. The earlier control came from
`3d2c7904`. We measured the new code before committing it.

The [native tests](../../tests/native/input_sweeps.c) vary field
positions, polarities and up to two distracting fields per axis.
All 12,096 layouts passed. On 774,144 later reports the three-field
handler agreed with a full scan. This checks their answers, without
measuring speed. The devices, keypresses and movements were simulated.
We have no raw Predator touchpad reports, no user error rate and no
evidence that these thresholds suit short or uneven real strokes.

Run the [guest comparison](../input_lab/README.md#reproduce), then
[replay the traces](../input_lab/MONITOR.md#read-a-recording-on-the-thinkpad).
The observer checks the candidate counts and which question was asked.
To repeat the two signed boots use the [development prerequisites](../dev_cycle/README.md)
and a new directory.

```sh
out=$(mktemp -d)
python3 -m bench.dev_cycle.rehearse --output "$out/cycle" --drop-read --drop-map-read
cc -std=c11 -Wall -Wextra -Werror -O1 -fsanitize=address,undefined \
  -fno-omit-frame-pointer -Ibench/input_lab tests/native/input_sweeps.c \
  bench/input_lab/learn.c bench/input_lab/layout.c -o "$out/sweeps"
UBSAN_OPTIONS=halt_on_error=1 "$out/sweeps"
```

## The panel renders the trace

**29 December 2026, v0.13.15-lab.** The study workspace had grown to
2,017 counted lines as it picked up changes to the portable map. This
blocked both the two-file build and its Bluetooth wrapper. The observer
now gives the input panel one 106-byte frame. The panel turns it into a
37 by 37 QR grid. USB and Bluetooth use the same frame encoder. The
rule, packet layouts, report sources and 2,000-line limit stayed the same.

| Image | Counted lines | Bytes |
|---|---:|---:|
| Study workspace | 1,939 | 29,696 |
| Input module including the embedded provider | 1,586 | 40,448 |
| Provider built as a separate image | 1,244 | 14,336 |

The [builder](../input_lab/build.py) charges the QR source to the
module. It counts shared headers in each image. The three builds use
3,882 distinct lines. The private interface has a new identifier so
that a component expecting a frame cannot bind to the former grid
writer. The workspace also checks the module's length and digest
before loading it.

Each of the following checks ran under KVM and TCG with QEMU 10.2.1.
The measurements used the changes to `c7a7c290` published with this
report. These were guest disks. No physical stick was refreshed.

| Exercise | Result per accelerator |
|---|---|
| [Two-file study](input-lab/v0.13.15/control.json) | Six boots. A 30-report mouse trial and 34-report pad trial passed. Empty, swapped and interrupted inputs failed as expected. Keyboard editing survived a missing or damaged module. The USB peer and display agreed on all 670 recorded bytes. |
| [Mixed application and module](input-lab/v0.13.15/mixed.json) | Two boots. Both combinations with v0.13.14-lab showed **File check failed** and accepted the note `ok`. The file check runs before the private interface lookup. |
| [Bluetooth observer](input-lab/v0.13.15/radio.json) | Nine boots including the control, cold and ready radio, and six negative cases. The two successful radio runs agreed with the control on all 30 reports and seven decisions. Each radio record matched its display. |
| [One-use development trial](input-lab/v0.13.15/cycle.json) | The guest learned the plugged-in mouse, selected Processor, consumed the trial and returned to the confirmed dashboard without another reset. The internal disk was unchanged. |

The [replay test](../../tests/test_input_radio.py) compares the archived
[USB](input-lab/v0.13.15/kvm/peer.frames) and [screen](input-lab/v0.13.15/kvm/peer-qr.frames)
records from KVM and the radio and screen records from
[KVM](input-lab/v0.13.15/kvm/) and [TCG](input-lab/v0.13.15/tcg/).
The timing footer and choice of transport can differ between trials.
Compare reports and decisions across trials and the complete bytes
within one trial. To reproduce, run the [control](../input_lab/README.md#reproduce),
[mixed pairs](../input_lab/README.md#check-a-mixed-pair),
[observer](../input_radio/README.md#reproduce-in-guests) with the pinned
firmware files and `python3 -m bench.dev_cycle.rehearse --output build/lab-cycle`.
No hardware result is claimed for this revision.

## The original v0.13.7-lab kit

[Run the physical trial or reproduce the guests](../input_lab/README.md).
For these original measurements check out `2244d255`. The [guest observations](input-lab/rehearsal.json) and [SanDisk
readback](input-lab/readback.json) came from pending changes on
`4e0c0c1f` with QEMU 10.2.1. Only public boot files went to the guests.

## What was held out

The [previous experiment](HID-TRANSFER.md) had already used the real
pad as a test case. Its descriptor, predictions, recordings and the
laptop drivers are **all excluded** from the [study build](../input_lab/build.py).
There are no training examples at all. The engineers knew the device
class and the earlier results. This is a test of an untrained runtime
on a held-out machine, with no claim of a blind engineering process.

A [rebuild test](../../tests/test_input_lab.py) copies just 21 C and
header files to an empty directory and compares the resulting binaries,
ZIP, media and manifest with a normal build. The workspace still uses
its usual optional driver ABI. A zero-length native pin makes it return
before opening a dashboard file. A length and digest pin binds the
experimental `MOUSE.DRV`. Neither the ordinary mouse implementation nor
the test-only HID producer is in either study binary.

| Study file | Bytes | SHA-256 |
| --- | ---: | --- |
| `EFI/BOOT/BOOTX64.EFI` | 24,064 | `931500fd90f9477a2558f208bf45d0f06f30209b66758f8d27e2cb553f3d2e7e` |
| `EFI/BOOT/MOUSE.DRV` | 17,408 | `19795822a4879da5a0a9e68ecc3150c30beb766f48f5b3d48c4d4cb32da85b42` |

Each image is below the project's 2,000-line per-image limit. The workspace
counts 1,540 lines and the lab 1,286, sharing 429. The experiment has
**2,397 distinct lines** across both images, above the ordinary portable
kit's combined 2,000-line target. It stays separate from that release.
Both programs run with firmware authority. There is no isolation between them.

## One session

The [module](../input_lab/session.c) selects one source for an attempt.
[Report structure](../input_lab/layout.c) supplies candidates. The
[estimator](../input_lab/learn.c) gets values and a user-supplied cue.
For each axis require at least three changes, over twice as many changes
in one direction as the other and greater motion than three times the
orthogonal and rest distances combined. The sign comes from the stroke.
Require one non-overlapping bit that stayed quiet during movement and
rest, then went high and low twice. If uncertain, try one held click.
That cue needs one complete press and release. The program does not
measure the user's hold duration.

Freeze the three fields. Require left and up strokes with the opposite
sign and low cross-axis motion. A target click must start and finish in
the box and remain there while pressed. A raw source that passes can
then drive the regular map. The [observer](../input_lab/run.py) sends
events through QMP, checks the rendered glyphs, selects **Processor**
using fresh movements, writes `d42` with the keyboard and checks that
the note survives resetting the trial. A file on the USB never records
the session.

## Ten boots from the build

Each row ran once under KVM and once under TCG. Both gave the same
outcomes. Counts in the two success rows cover the successful attempt
through the target click. Offsets start at bit zero after any report ID.

| Case | Observation in each guest |
| --- | --- |
| [QEMU USB mouse](input-lab/usb.png) | 30 reports. X at bit 8 and Y at 16, both 8 bits. Button at bit 0. No extra cue. Map click and note check passed. |
| [Invented HID I/O pad](input-lab/pad.png) | 34 reports. X at bit 31 and inverted Y at 19, both 12 bits. Button at bit 16. One extra cue. Map click and note check passed. |
| Controls | Neither absent raw source could start. Both empty firmware services failed to qualify. Two mice were ambiguous. Swapped calibration failed the left check. Unplugging during a held target click invalidated the trial. |
| Missing module | The map, Drivers and scratchpad worked without the lab. |
| Damaged module | One altered byte caused a file check failure. An extra valid EFI application under the native filename stayed unavailable. Keyboard editing still worked. |

![Confirmed fields in the synthetic pad trial](input-lab/pad.png)

In the pad guest, a [separate firmware fixture](../input_lab/fixture.c)
used the ordinary v0.13.6 USB decoder to turn QEMU mouse events into an
absolute report with a running count. It waited for 50 timer ticks before
setting the button. Both attempts started with two quick clicks. Repeating
two quick clicks on the extra cue gave no assignment. Holding instead
gave an edge and then a release. The fixture started the unchanged study
application from memory. Only the fixture was specific to this test.
The order was fixed. A repeated exercise of the same synthetic switch
gives little information about the variety of real switches.

The initial exploratory script moved three times on the target page.
An absolute input spends the first sample establishing its starting
position. The dot stopped short and the check correctly remained open.
The recorded script uses four movements for both sources. The earlier
screen reader also needed separate colour checks for dim separators.
Both changes were made before the reported runs.

The [native producer](../../tests/native/input_lab.c) also exercised 256
combinations of padding, order and polarity with misleading usages.
Checks cover ambiguous buttons and axes, changed lengths, drag cancellation,
truncated descriptors, [queue overflow and firmware controls](../../tests/native/input_lab_source.c).
Both native test programs passed under AddressSanitizer and UBSan.
The [test commands](../input_lab/README.md#reproduce) also run them with the host C compiler.
These tests and the guest rubric share an author with the estimator.

## What reached the stick

A private copy on the controller preserves all 16 paired POSITRON files
and the two Windows volume metadata files. The [switch](../input_lab/volume.py)
verified the POSITRON bytes before replacing the paired setup. The active
filesystem contains just the two study files and those metadata files.
The procedure leaves the partition table alone. It makes no claim about
deleted sectors. A disposable switch and restore verified original file
bytes. Restoring the actual stick and booting the restored system are pending.

Direct readback matched both published hashes. Two more boots used those
bytes repackaged into a guest image. The USB case repeated in KVM and TCG.
These boots checked file contents. They did not exercise the laptop's
firmware, its USB controller or the physical partition layout.

In all 12 guest boots both writable test disks stayed byte-identical, with
zero recorded write or discard operations or attempts. The emulated NVMe
drive had already returned 4,096 bytes by the first visible screen. No
further internal reads occurred during interaction. The
[firmware comparison](PORTABLE-BOOT.md#firmware-and-disk-activity) explains
why these observations cannot guarantee an untouched disk on a physical PC.

## What counts on hardware

The [source menu](input-lab/menu.png) separates access from inference.
A pad pass requires an available raw HID touchpad collection, the
opposite-direction checks and the target click with other pointers absent.
Record a subsequent map selection separately. The map also accepts
firmware pointer events. An unavailable or busy path leaves inference
untested. A firmware pointer pass establishes input through a decoded
service. A USB pass establishes the independent mouse control. None
establishes automatic controller discovery, raw I²C access, driver
generation or general intelligence. Misleading cues that stay consistent
through verification can still cause a wrong assignment.

## Observing the Predator

On 21 December the [first operator account](input-lab/v0.13.8/physical-0137.json)
reported zero HID I/O handles and two I²C I/O handles with external
pointers removed. The decoded controls stalled around the rightward
stroke. No report counts were recorded. With a wired mouse, the raw
route said the source was busy or unsupported. A stationary pointer
seen at one point establishes neither its source nor its ability to move.

The [second session](input-lab/v0.13.8/physical-0138.json) showed
v0.13.8-lab. The owner supplied two photographs. The firmware screen
showed two relative services, one absolute service and a partial
catalog. The visible I²C records shared the last PCI node `15.1` and
configuration 1. The record at `0x2C` was bound. The one at `0x15`
was unclaimed. No I²C transaction was submitted. Device identity and
the reason for the partial inventory are unknown.

The [monitor](../input_lab/MONITOR.md) decoded the second photo using
zxing-cpp 3.2.2. Its one QR frame passed the frame checksum. Visible
text agreed with the 54-byte record. There was one USB mouse candidate,
three relative services and one absolute service. The increase from two
to three relative services suggests a decoded route worth testing.
Neither screen identifies which device a service represents.

The USB mouse already had a driver. Firmware denied the lab's
`OpenProtocol` request with the by-driver attribute, status
`800000000000000F`. There were zero samples and zero polls before the
refusal. This establishes the cause of the **second** refusal. The first
boot could have failed at another step. The six monitored firmware link
counts were zero. None of these counts rules out an adapter or a usable
native driver. The original photos and volatile trial identifiers are
private. The measurements describe what the running program reported.

## Tracing a trial

[Run the current study](../input_lab/README.md#reproduce) and
[read a recording](../input_lab/MONITOR.md#read-a-recording-on-the-thinkpad).
The [v0.13.8-lab rehearsal](input-lab/v0.13.8/rehearsal.json) and
[readback](input-lab/v0.13.8/readback.json) used pending changes on
`2244d255`. The layout parser, estimator and trial types match the
original study byte for byte. The new adapter reflects the earlier
physical access failures. The engineering process had that feedback.
There was no training on it.

The builder takes 26 C sources and headers. The app contains 1,812
lines and the input driver 1,895. They share 448, giving 3,259 distinct
lines. The optional monitor is part of the experimental build. This is
still above the ordinary portable kit's combined target. The existing
paired files remained in the same private backup. Both new study files
matched direct USB readback. The test disk checks covered all 14 guest
boots, six cases per accelerator and one extra USB case per accelerator
from the stick. There were no writes, discards or additional internal
drive reads during the observed interactions. The initial internal read
was 4,096 bytes as before.

| Case | Observed outcome in KVM and TCG | Example KVM recording |
| --- | --- | --- |
| USB mouse | 30 reports and all seven decisions replayed. Map selection and scratchpad survived. | [USB](input-lab/v0.13.8/usb.frames) |
| Synthetic pad | 34 reports, extra hold and inverted Y reproduced. The fixture held the direct mouse binding. Two invented endpoint records matched a catalog in reverse order. | [Pad](input-lab/v0.13.8/pad.frames), [refused open](input-lab/v0.13.8/bound.frames), [catalog](input-lab/v0.13.8/records.png) |
| Controls | Both empty firmware services, swapped axes and losing a held button ended without a qualified pointer. | [Relative](input-lab/v0.13.8/silent3.frames), [absolute](input-lab/v0.13.8/silent4.frames), [swapped](input-lab/v0.13.8/swapped.frames), [lost](input-lab/v0.13.8/lost.frames) |
| Missing or damaged driver, two separate boots | Both allowed keyboard editing. Neither loaded a native package. | [Rehearsal](input-lab/v0.13.8/rehearsal.json) |
| Separate USB peer | Local opt-in, remote selection, six remote cue advances, successful click, remote restart, local stop and unplug recovery. Five stale, malformed or out-of-scope controls had no effect. | [Wire](input-lab/v0.13.8/peer.frames), [display](input-lab/v0.13.8/peer-qr.frames) |

![The trace from the USB guest](input-lab/v0.13.8/usb-trace.png)

The [peer](../input_lab/peer.py) supplied a synthetic SuperSpeed
diagnostic interface via QEMU usb-redir. The ordinary QEMU mouse
provided the pointing reports. Both used the guest xHCI controller and
OVMF. The [test](../input_lab/check_link.py) recovered the same 633
bytes via the display and bulk transfers within each run. Empty reads
timed out and completed cancellation 148 times under KVM and 147 under
TCG. These are counts from one scripted interaction each. They do not
measure sustainable throughput, physical cable support or radio support.
An early test treated the expected socket close on simulated removal
as a harness failure. The harness now accepts that close only after
requesting removal. Neither physical session used this cable path.

The [host replay](../input_lab/replay.c) shares the rule with the
guest. It checks consistency of the observed decisions. It does not
independently establish the meaning of the fields. The keyboard,
display, USB sender and recorder can all affect timing. Only pointer
samples consumed by the rule through the first verdict are retained.
The QR frames in this directory came from guests with invented inputs.
