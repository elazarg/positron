# A readback can succeed just before all the bytes disappear

**30 December 2026 · QEMU x86-64.** In both KVM and TCG the guest
read back `sun` and a checkpoint of `sunrise`. With the firmware block
driver and a volatile disk cache, **zero flushes reached the disk**.
Killing the guest and dropping that cache lost all six writes.
With POSITRON issuing SCSI cache synchronization on the same kind of
virtual USB device, a fresh guest recovered the draft, cursor and
confirmed revision.

[Try the two boots or reproduce all cases](../keep_media/README.md).
The [KVM](keep-media/kvm.json) and [TCG](keep-media/tcg.json) recordings
each cover 29 fresh VMs. Every boot uses new firmware variables, a
read-only boot image and no guest network or internal drive.

## Which evidence survived?

| Storage path in each accelerator | Write requests | Flush requests reaching the disk | Bytes lost from cache | Next boot |
| --- | ---: | ---: | ---: | --- |
| Firmware Block I/O, writeback | 6 | 0 | 26,112 | [Empty](keep-media/firmware-writeback-restart.png) |
| Firmware Block I/O, writethrough | 6 | 6 | 0 | Draft and revision recovered |
| POSITRON USB commands, writeback | 6 | 9 | 0 | [Draft and revision recovered](keep-media/direct-writeback-restart.png) |

The [first screen](keep-media/firmware-writeback.png) on the failing
path showed a readback and said to restart to check persistence.
The firmware returned success for its flush calls. The two firmware
cases differ in [QEMU cache policy](https://www.qemu.org/docs/master/system/invocation.html).
With writethrough the emulator flushes each write. POSITRON's direct
path synchronizes before changing a slot, after the 8 KiB prefix and
after the final 512 bytes. The three records were the initial journal,
the revision and a new journal checkpoint. This measures the boundary
at a particular emulated disk. We have no equivalent physical result.

[<img src="keep-media/direct-writeback-restart.png" width="640" alt="New boot showing sunrise, a cursor after sun, the earlier revision verified and a checked count of seven characters">](keep-media/direct-writeback-restart.png)

The last edit before power loss inserted a space. The previous
checkpoint alone restored `sunrise`, with the cursor after `sun`.
Inserting a space after boot yielded `sun rise`. Only `sun` occupied
the revision slot. The [screen and disk checks](../keep_media/witness.py)
decoded the boot labels, compared the visible text and cursor and
reconstructed the entire 1 MiB image from the inputs. The readback
on restart issued zero writes.

## A failed write, a lost reply and a failed read

The [harness](../keep_media/trial.py) asked the
[fault disk](../../harness/devices/faultdisk.py) to withhold a request
before applying it or withhold its reply afterward. Once the disk
reported that request held, the harness killed QEMU. Both accelerators
agreed on every case below.

| Interruption or change | What the workspace did |
| --- | --- |
| First checkpoint lost its final flush | Rejected the torn journal. The revision stayed empty. |
| Lost the first write of revision 1 | Recovered the request and showed a missing revision. |
| Lost the flush of the revision tail | Reported a [partial or damaged revision](keep-media/partial.png). |
| Lost the reply to that same flush after it applied | Rechecked `sun` under a new boot identity and verified it. |
| Interrupted the return of the revision read | A new boot verified the earlier publication without repeating it. |
| A revision read returned an I/O error | Accepted another typed character. **F5** read the ID sector and the revision again, with zero additional writes. |
| The final flush returned an I/O error | The [read still matched](keep-media/flush-error.png). Restart lost 512 bytes and revealed a partial revision. |
| Cut the third checkpoint before writing its tail | [Recovered the second](keep-media/fallback.png), waited for **F4**, then [restored the repair](keep-media/repair.png) with `sun rise` and the original `sun`. |
| A well-formed revision contained `sky` | Reported a conflict and issued no write. |
| Changed the volume ID before boot or between selection and confirmation | No writes. The replacement at boot received only sector-zero reads. |
| Moved the volume to another port or reported it as a fixed disk | No writes. Local typing still worked. |

## Independent local work

With the workspace volume absent, six [screen checks](../keep_media/worker/check.py)
covered an empty draft, a single character, a trailing newline, a second
line, insertion in the middle and deletion to empty. With storage
present, **F6** counted three characters, reused that result for the
extension to seven, then counted seven from scratch after reboot.
Each of these requests produced zero disk operations. The
[worker tests](../keep_media/worker/README.md) cover longer text,
misleading answers and stale replies.

## When the editor loses a checkpoint read

The disk accepted the writes and final synchronization. The very next
read of the checkpoint failed. The previous editor kept the old sequence
in RAM, so even a deliberate save could no longer advance the journal.
The [repeatable comparison](../keep_media/README.md#recover-a-failed-checkpoint-read)
continued typing, pressed **F5**, **F4**, **F3** twice and cut power.
Both accelerators recovered the same bytes in a new process.

| Read that failed | Text at exit | Previous editor after restart | Revised editor after restart |
| --- | --- | --- | --- |
| First checkpoint, before publishing `sun` | `sunrise` | `sun`, revision missing | `sunrise`, verified `sun` |
| Second checkpoint, after publishing `sun` | `sunrisex` | `sunrise`, verified `sun` | `sunrisex`, verified `sun` |

**F5** read sectors 0, 64, 0 and 96. Each identity check preceded
one checkpoint read. The editor accepted only its pending record and
retained the later edits. **F4** saved the new draft. In the first case
the live owner still knew it had never sent the revision, so **F3**
could publish the originally confirmed text. In the second case the
first publication already existed. Each revised run wrote the revision
once. No recovery boot wrote anything. A failed synchronization is
outside this repair, even when a read happens to match.

The [driver](../keep_media/recheck.py) checked the failed request,
visible text and cursor on restart and all 1 MiB of each volume.
With the newer live editor the driver waits for the checkpoint
readback before pressing **F3**, then checks that another **F3**
causes no disk access. Presses during **Waiting for USB storage**
can be ignored.
Each recording covers four boots. The control at `beb74cf3`
([KVM](keep-media/beb74cf3/before-kvm.json), [TCG](keep-media/beb74cf3/before-tcg.json))
measured 1,773 lines. The revision built on that checkout
([KVM](keep-media/beb74cf3/after-kvm.json), [TCG](keep-media/beb74cf3/after-tcg.json))
measured 1,817 lines and 38,400 bytes. The records include the source
digests. No physical USB device participated.

## Ending the session from the keyboard

In [KVM](keep-media/fe81d9ce/kvm.json) and [TCG](keep-media/fe81d9ce/tcg.json)
the guest restarted and powered off from its own keyboard. The
[driver](../keep_media/finish.py) observed QEMU's [power events](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html#event-shutdown)
and waited for the process to exit. Both events carried `guest: true`,
with reasons `guest-reset` and `guest-shutdown`. The guest used
[UEFI ResetSystem](https://uefi.org/specs/UEFI/2.11/08_Services_Runtime_Services.html)
after checking the journal and releasing its USB binding.

[<img src="keep-media/fe81d9ce/menu.png" width="640" alt="Guest showing the cursor after sun in sunrise with power off, restart and cancel choices">](keep-media/fe81d9ce/menu.png)

| Action | What happened |
| --- | --- |
| Press **F10** and **P** with unsaved edits | Kept `sunrise` and its cursor in the editor. Zero disk operations. |
| Checkpoint, open the menu and cancel | Returned to the same draft. Zero disk operations from the menu. |
| Fail the revision read on **R** | Stayed open and counted seven characters locally. A new confirmation rechecked both slots and the revision, then restarted. |
| Type a space at the recovered cursor and checkpoint | Saved `sun rise` with the cursor after the space. The original revision remained `sun`. |
| Fail the last synchronization on **P** | [Stayed open](keep-media/fe81d9ce/failed-sync.png). A new confirmation repeated the reads and synchronization and powered off. |
| Discard the cache and start another QEMU | [Restored the new edit](keep-media/fe81d9ce/power-on.png) and cursor and checked `sun` without a write. |
| Change the device marker while the menu is open | Read only sector zero, stopped USB access, refused power-off and accepted the next typed character. |

Each run used two QEMU processes and three guest boots. The first
process issued eight writes for four two-part records. The two traces
agree on all block operations, including one failed read and one failed
flush. The disk also sees flushes during emulator teardown. Their
count alone cannot establish that the driver stopped. The
[USB test](../../tests/native/keep_media_usb.c) separately checks the
release call and that no transfers follow it, including a failed
release. The [menu test](../../tests/native/keep_media.c) blocks an
unseen prompt, a stale draft or record and a failed close. It also
handles a firmware reset call returning unexpectedly.

[Try the interactive session](../keep_media/README.md#restart-from-the-keyboard)
or [repeat the faults](../keep_media/README.md#reproduce-the-power-cuts).
The image on `fe81d9ce` with these edits measured 1,905 lines and
39,936 bytes. The menu operates on the direct USB guest only. There
is no evidence here for physical power-off, radio shutdown or the
durability of a physical USB stick.

## Losing the store while input stays connected

With PS/2 disabled, one QEMU xHCI controller carried the read-only
boot stick, the workspace stick, a keyboard and a mouse. The
[test](../keep_media/unplug.py) saved `sunrise` with its cursor after
`sun`, clicked **Count draft**, inserted a space and pressed **F4**.
It delayed one disk reply by 800 ms. While **Waiting for USB storage**
was visible it sent `x` and moved the mouse, checked that the old frame
was still there, then requested removal of the workspace stick.

Both [KVM](keep-media/4ed5bec5/kvm.json) and [TCG](keep-media/4ed5bec5/tcg.json)
reported deletion of the selected device. The draft became `sun xrise`
and the pointer moved. The editor accepted `y`, another **F4** and
`z` without writing again. A [second mouse click](keep-media/4ed5bec5/prefix.png)
counted all 11 characters in `sun xyzrise`. The count before removal
was seven. Neither click touched storage.

| Reply delayed on checkpoint 3 | First saw the queued edit after key dispatch, KVM / TCG | New VM with the retained disk |
| --- | --- | --- |
| Read of the first slot | 1,528 / 1,520 ms | Recovered `sunrise` from checkpoint 2. |
| Write of the 8 KiB prefix | 1,521 / 1,502 ms | Rejected the torn slot and [recovered checkpoint 2](keep-media/4ed5bec5/prefix-restart.png). |
| Write of the final sector | 1,535 / 1,539 ms | [Recovered `sun rise`](keep-media/4ed5bec5/tail-restart.png) from checkpoint 3. |

These six timings include dispatch, waiting for removal and screen
sampling. They describe what the harness first saw. They cannot
identify the exact redraw instant. Every retained image matched
an independent reconstruction of all 1 MiB. On each fresh boot the
mouse counted the recovered draft and the keyboard powered off the
guest. The power request required the storage and mouse drivers to
stop. The original revision was always `sun`.

QEMU finished the delayed operation and issued a flush when releasing
the device. That explains why the final sector survived. Physical
pulls, losing power to a drive and a transfer that never returns
can have different outcomes. Only one key was queued during each
delay. Saving remained synchronous.

The [reproduction commands](../keep_media/README.md#reproduce-the-power-cuts)
build the direct adapter and the firmware comparison separately.
The image built on `4ed5bec5` with these changes measured 1,996
lines and 41,472 bytes for the direct path. The firmware control
used 1,915 lines. The 702-line, 8,704-byte pointer driver matched
the one from the portable build byte for byte. The [CI check](../../tools/ci_images.py)
compares both driver digests to the portable build and enforces the
2,000-line limit per image.

## Typing through a slow save

**One queued key hid a failure.** When the earlier editor finished a
slow but successful save it had lost much of the text typed during
the wait. In [eight cases per accelerator](../keep_media/README.md#type-through-a-slow-save)
the previous build retained 405 of 512 characters. The new one retained
all 512 in order. A separate check of every byte on the disk found only
the draft and cursor from the initiating key, or the previous checkpoint
when the save stopped before writing.

The [driver](../keep_media/typing_trial.py) sent `abcdefghijklmnopqrstuvwxyz012345`
through the USB keyboard, targeting one key every 125 ms. It sampled the
screen after key 16, added a separate `-` after the wait, decoded the text
and checked it against **F6**. Each row gives the number of those 32
characters in the final draft. Counts exclude the starting text and
marker. The first-to-last dispatch interval ranged from 3.877 to 4.265 s.
No guest reported its own keystrokes to the harness.

| Delay during save | Earlier KVM / TCG | Revised KVM / TCG | Reopened in the revised guest |
| --- | ---: | ---: | --- |
| No delay, type after **F4** completes | 32 / 32 | 32 / 32 | `sunrise` |
| **F3** on `sun`, eight reads at 550 ms each | 13 / 12 | 32 / 32 | `sun` |
| **F4** on `sunrise`, eight reads at 550 ms each | [13](keep-media/88aa6ec3/before-later.png) / 13 | [32](keep-media/88aa6ec3/after-later.png) / 32 | `sunrise` |
| **F4**, both writes and three flushes at 550 ms each | 21 / 21 | 32 / 32 | `sunrise` |
| One 800 ms read | 32 / 32 | 32 / 32 | `sunrise` |
| One 1.1 s read before writing | 31 / 31 | 32 / 32 | `sun` |
| Final flush applied, answer delayed 1.1 s | 31 / 31 | 32 / 32 | `sunrise` |
| Remove the store during an 800 ms read | 30 / 30 | 32 / 32 | `sun` |

[<img src="keep-media/88aa6ec3/after-halfway.png" width="640" alt="F4 still waiting for storage with sun confirmed and 15 new letters visible after sunrise">](keep-media/88aa6ec3/after-halfway.png)

In the three long saves the old editor showed zero new letters at
the halfway sample. The new one showed 12–15 while still waiting.
It freezes the draft and cursor before any transfer. After each
complete USB command it accepts up to 32 local keys. If a command
took at least 50 ms it gives the firmware up to 150 ms to deliver
reports. A timer failure leaves just the nonblocking reads. Another
storage or power request cannot run inside that turn.

**The tradeoff is a shorter timeout.** The direct driver requests
900 ms per bulk stage during editing, down from 1,500 ms. Discovery
and the final power checks still use 1,500 ms. A whole save can
take much longer than a single stage. Both 1.1 s delays
stopped access and left the [checkpoint unverified](keep-media/88aa6ec3/after-late-sync.png).
The earlier build completed both saves. With the revised build a
fresh boot found checkpoint 1 after the slow read and checkpoint 2
after the late flush. The confirmed revision remained `sun` in every
case. No recovery boot wrote to the disk.

The [KVM](keep-media/88aa6ec3/before-kvm.json) and
[TCG](keep-media/88aa6ec3/before-tcg.json) controls used `88aa6ec3`.
The revised [KVM](keep-media/88aa6ec3/after-kvm.json) and
[TCG](keep-media/88aa6ec3/after-tcg.json) runs used the changes on that
checkout, including a [scratchpad display](../keep_media/view.h) for
the fixed 1280 × 800 fixture. The direct image measured 1,803 lines
and 36,352 bytes. The firmware comparison remains synchronous throughout
each operation. These 64 boots used one scripted sequence and one timing
profile. Exact losses varied in development runs. The results cannot
identify which layer dropped reports or guarantee lossless physical input.

## When the store comes back

**The editor kept the newer text in RAM and checked which checkpoint
survived.** The old editor could still type after the loss, but the
only way to reopen storage discarded those edits. The new **F5** check
used the original port after firmware released the old binding. It
read the volume marker before each of the two journal slots and the
confirmed revision. **F4** then saved the live draft into the other slot.

The [test](../keep_media/return_trial.py) started from checkpoint 2,
`sunrise` with the cursor after `sun`. Inserting a space and pressing
**F4** proposed checkpoint 3. Each row below interrupted that
operation. In each case the same running editor reached `sun xyrise`
with the cursor after `y`. The table shows what a fresh VM found
after another explicit **F4**, a power cut and loss of volatile data.

| How the store was lost | Previous editor | Checkpoint found by F5 | Revised editor |
| --- | --- | --- | --- |
| 1.1 s read before writing | `sunrise` | 2 | `sun xyrise` in 3 |
| 1.1 s reply to the final flush | `sun rise` | 3 | `sun xyrise` in 4 |
| Removal during the first 8 KiB write | `sunrise` | 2, torn sibling | `sun xyrise` in 3 |

[<img src="keep-media/63885ba7/flush.png" width="640" alt="USB checked at checkpoint 3 with sun confirmed, later letters in the live draft and F4 available">](keep-media/63885ba7/flush.png)

The [next boot](keep-media/63885ba7/flush-restart.png) reopened the
later text at cursor 6 and verified the same `sun`. In the timeout
cases, **F5** on the stopped interface caused no disk operations.
After reinsertion **F4** and **F3** also caused none. The harness delayed
the last **F5** read by 550 ms and sent `y` while the wait message was
visible. The editor kept the key. The check issued six reads and zero
writes. Even when the timed-out flush reached the disk, reading its
record still left a new save due. Each subsequent **F4** issued three
flushes and read back the new checkpoint. The [archive test](../../tests/test_keep_media.py)
checks this sequence directly in the disk log.

In a separate test the stick returned twice with
identical text and cursor. Both power prompts warned of unsaved
work before the deliberate save.

Each accelerator also received four substitute images. We attempted
a save after each refusal. All four stayed byte-identical and saw
zero writes. The same editor subsequently checked the original stick
and saved its live draft.

| What changed | Starting sectors read during the rejected F5 |
| --- | --- |
| One byte in the volume ID | 0 |
| A failed read of the second journal slot | 0, 64, 0, 96 |
| [Only the cursor](keep-media/63885ba7/different-refused.png) in an otherwise valid checkpoint 3 | 0, 64, 0, 96 |
| A valid revision containing `sky` | 0, 64, 0, 96, 0, 128 |

The [comparison](../keep_media/README.md#check-a-returning-usb-store)
used six boots per accelerator at `63885ba7`
([KVM](keep-media/63885ba7/before-kvm.json), [TCG](keep-media/63885ba7/before-tcg.json))
and 16 each with these changes
([KVM](keep-media/63885ba7/after-kvm.json), [TCG](keep-media/63885ba7/after-tcg.json)).
Each trial reused the original backing file across disconnection.
The harness reconstructed all 1 MiB from the keystrokes and boot
label before reinsertion and after power loss. The substitute drives
had independent files and servers. The revised direct image measured
1,869 lines. An exact clone can pass these checks. The study assumes
one trusted writer and a firmware driver that releases the old handle.
It covers neither physical reattachment nor an interrupted first copy.

## Changing screens between boots

The same two USB images went through four fresh QEMU processes per
accelerator. The [driver](../keep_media/panels.py) read the text,
caret and previous boot label from the screen before typing. After
each edit it checked the new cursor, clicked **Count draft** without
storage traffic and requested **F10 P**. The last boot only read,
counted and shut down. All four showed the same confirmed `sun`
after the first save.

| Firmware mode | Action | Draft at shutdown | Cursor | Data writes |
| --- | --- | --- | ---: | ---: |
| 1280 × 800 | Keep `sun`, type `rise`, move left four, save | `sunrise` | 3 | 6 |
| [1920 × 1080](keep-media/023594f8/1920x1080.png) | Insert a space and save | `sun rise` | 4 | 2 |
| 1920 × 1200 | Move to end, type `s` and save | `sun rises` | 9 | 2 |
| [1024 × 768](keep-media/023594f8/1024x768.png) | Reopen without editing | `sun rises` | 9 | 0 |

The [KVM](keep-media/023594f8/kvm.json) and [TCG](keep-media/023594f8/tcg.json)
records agree. The harness reconstructed the full 1 MiB after each
shutdown from the keystrokes and boot labels. The direct image measured
1,890 lines with the study changes on `023594f8`. The [native test](../../tests/native/keep_media_ui.c)
also exercises odd margins, sixfold scaling, invalid dimensions and a
mode change before a save. [Reproduce the four boots](../keep_media/README.md#reproduce-the-power-cuts)
with OVMF. These are simulated modes. Neither laptop ran this image.

## Reading the records

The original power cuts ran with the study sources still uncommitted on `3d2c7904`,
using QEMU 10.2.1, Clang 21.1.8 and LLD 22.1.6. Both application
variants measured 37,888 bytes and 1,773 counted source lines including
the editor, owner, worker and both adapters. The recordings include OVMF
and source digests, public fixture IDs, whole-volume digests and block
traces. Each `io` entry names the operation, sector, length in sectors
and any injected result. The arrays have been condensed in the archive.
The bootstrap and recovery labels vary by run.

The [native controls](../../tests/native/keep_media.c) also cut each of
three records at all 18 sector boundaries. The
[USB controls](../../tests/native/keep_media_usb.c) check busy and
withdrawn ownership, a marker changing mid-write, malformed replies
and a failed synchronization before writing. These fixtures cannot
establish behavior on a physical Predator, on its USB stick, or with a
device that acknowledges persistence before retaining the data.
