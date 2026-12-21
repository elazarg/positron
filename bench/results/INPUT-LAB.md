# Can a portable session learn its own pointer?

**21 December 2026.** Yes in two emulated cases. With no pretrained model,
the same module used a USB mouse and a simulated touchpad to select
**Processor** on the portable map. The pad needed an extra cue. Changing
the cue to a longer press worked where repeating the original failed.
The SanDisk's two boot files matched the build and passed both USB
replays. **The physical pad has no result in these measurements.**

[Run the physical trial or reproduce the guests](../input_lab/README.md).
The [guest observations](input-lab/rehearsal.json) and [SanDisk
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
