# A power cut can bring a signed trial back

**30 December 2026 · QEMU x86-64.** In the same boot, the selector read
back an empty A record and the editor read back `sunrise` at cursor 3.
After a simulated loss of power, **both observations could be wrong
about the next boot**. The result depended on the USB cache policy.

| USB model | Data after the cut | What ran on the next boot |
| --- | --- | --- |
| Volatile until flush | Original empty notebook and signed trial A | A ran again. It opened an empty scratchpad and wrote no notebook data. |
| Write through | `sun` confirmed, `sunrise` at cursor 3 and empty A | Confirmed B started. A fresh signed trial recovered the draft. |

[Reproduce the runs](../keep_file/README.md#run-the-comparison) ·
[Measurements](keep-file/ebc21767/trial.json) ·
[Before the cut](keep-file/ebc21767/saved.png) ·
[After recovery](keep-file/ebc21767/recovered.png)

## What changed on the stick

The two cache modes started with byte-identical USB images. The selector
cleared the 512-byte record for A. The editor filled three 8,704-byte
records in `POSNOTE.BIN`. OVMF also wrote the root directory sector
seven times. The 15 writes totalled 30,208 bytes including repeated
sectors. The harness allowed only the respective FAT date fields and
checked every other byte against the expected disk. No other file or
boot payload changed during editing.

In writeback mode the backend saw **zero flushes** before the cut.
Discarding its cache restored every byte of the initial USB. In the
write-through control the backend saw 15 flushes and lost zero bytes.
The [UEFI file interface](https://uefi.org/specs/UEFI/2.10/13_Protocols_Media_Access.html#efi-file-protocol-flush)
provides a flush call. One relevant implementation,
[EDK2 UsbMassFlushBlocks](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Bus/Usb/UsbMassStorageDxe/UsbMassImpl.c#L319-L340),
assumes no device write cache and immediately returns success.
The traces measure what reached this virtual disk. They cannot identify
a physical firmware build or the SanDisk's cache policy.

## After a cold boot

Each new VM received the surviving USB and fresh OVMF variables.
On replay there was no new signature, controller request or automatic
save. On the write-through path the simulated dashboard signed and
staged a new trial with its controller, then restarted once. The
editor verified the earlier `sun`. Inserting a space at the restored
cursor produced `sun rise`. Saving before selection and after cancelling
selection produced zero writes. Selecting again and requesting a checkpoint
produced generation 3 at cursor 4. The [offline test](../../tests/test_keep_file.py)
reconstructs all 128 KiB from the input and boot labels.

Eight additional VMs per accelerator tried a missing file, wrong length,
different notebook ID, different selector binding, bad end marker, changed
reserved byte, missing revision and torn second checkpoint. The last two
opened `sunrise` and `sun` respectively. Each editor accepted more text
and a local count, wrote zero bytes and returned to B at sequence 2.
The writable internal disk was unchanged in every run. Firmware read it
during boot. Its counters showed zero reads during editing and zero
write or discard attempts throughout.

The study ran on `ebc21767` with the new sources present, using QEMU
10.2.1 and both KVM and TCG. Each accelerator ran two cuts, two cold
boots and eight refusal cases. One cold boot also included a guest reset.
The EFI image measured 33,792 bytes and 1,860 counted lines. The
[record](keep-file/ebc21767/trial.json) includes source and firmware
digests. Each I/O tuple gives operation, sector and sector count.
Only writes and flushes are listed. These cuts followed a successful
readback. They do not test every interruption point, real flash,
a corrupt FAT chain or multiple writers.

## After returning to the dashboard

An ordinary **Esc D** returned the editor to B. It left every write in
the simulated USB cache. The [second experiment](../keep_file/README.md#ask-the-dashboard-to-finish)
then tried a signed program on B, with the original selector and editor
unchanged. [KVM and TCG](keep-file/06474412/trial.json) agreed in all four cases.

| Case | Device flushes | Bytes discarded | State after losing power |
| --- | ---: | ---: | --- |
| Return to B | 0 | 30,208 | Empty file, signed trial A back |
| Check B and synchronize once | 1 succeeded | 0 | `sunrise`, cursor 3, A empty |
| Refuse that flush at the disk | 1 failed | 30,208 | Empty file, signed trial A back |
| Start B with an older confirmed A still present | 0 | 0 | Original disk unchanged |

In the success case a fresh VM booted the surviving USB straight to the
confirmed dashboard with no writes. An independent reader checked the
earlier `sun`, the draft and the cursor. The program itself wrote no new
blocks. Its selector checks ran on both sides of the successful flush.
The injected error stopped it before the second check (fault 17).
The nonempty A control, labelled `pending`, stopped before the flush
(fault 39). All three program cases released the USB device. No internal
disk read accompanied the program and no write or discard was attempted
on that disk in any boot.

The [driver](../keep_file/finish.py) used the study code on `06474412`
and a fresh synthetic identity. The editor remained at 1,860 lines.
The native program and its resident dependencies totalled 4,318 lines
under the [dashboard count](../predator_inventory.py). Each accelerator
ran four cases and one independent restart. The simulated controller
signed and loaded the temporary program after reconnecting. A machine
without that controller still needs a local way to finish. A cut before
the device acknowledges synchronization remains unresolved.

## Power off from the editor

**F10 P** synchronized the one-stick notebook without a controller.
In both KVM and TCG the guest reread all 131,072 bytes after the sync,
released the USB device and requested shutdown. An independent reader
recovered `sun`, `sunrise` and cursor 3. The next guest booted straight
to the dashboard. The signed editor still needs a fresh trial to return.

[Reproduce](../keep_file/README.md#power-off-from-the-keyboard) ·
[Measurements](keep-file/034f4a6d/trial.json) ·
[Confirmation](keep-file/034f4a6d/menu.png) ·
[Editing after a failed sync](keep-file/034f4a6d/stopped.png)

| Observation after **P** | Guest requested shutdown | Bytes discarded on cache loss | Surviving state |
| --- | --- | ---: | --- |
| Both comparisons and sync succeeded | Yes | 0 | Draft intact, A empty |
| Direct USB read differed from the file | No | 30,208 | Empty notebook, A pending |
| Backend refused the sync | No | 30,208 | Empty notebook, A pending |
| First read after the sync failed | No | 0 | Draft intact, A empty |

**What the guest could tell.** Each fault left the editor open.
Typing, moving the cursor and counting worked. Even the sequence
**Esc D** left the session open and inserted the `d`. The screen
showed `sunrisexd` and nine characters. No subsequent key sent any
disk traffic. Blank and dirty drafts and cancellation before the
handoff also caused zero I/O.

**What the observer could tell.** QEMU issued a second flush while
stopping. The [observer](../keep_file/power/trial.py) hashed the
entire backing file before servicing the first flush and again before
replying. The first hash matched the original USB and the second
matched the complete edited image in both successful sync cases.
The two fresh boots per accelerator started with exactly those
images and changed neither. The editor and helper made no internal
reads after startup, and no internal write or discard attempts occurred.
The helper issued no block writes.

The study used the sources on `034f4a6d` plus this change, QEMU 10.2.1,
OVMF and an independently generated key and notebook ID. Each accelerator
ran four cases and two fresh boots. The editor measured 1,972 lines and
44,032 bytes including the embedded helper. The helper measured 959
lines and 8,704 bytes. The [native mock](../../tests/native/keep_file_power.c)
also refused wrong devices, conflicting owners, unexpected transfers,
FAT disagreements and failures during release. No measurements here
cover a physical power cut or a real driver disconnect.

## Five boots without a radio

The notebook can reopen from one virtual boot stick with the controller
absent. The [keyboard route](../keep_file/README.md#open-the-notebook-without-a-controller)
uses a different boot file on a disposable USB. Pressing **N** leaves
both signed boot slots intact. The experiment started each new VM with
the exact USB bytes that survived the previous one, fresh firmware
variables, a USB keyboard and a writable internal disk. No Bluetooth
device was present.

[Measurements](keep-file/073f6da8/trial.json) ·
[Boot menu](keep-file/073f6da8/menu.png) ·
[Old draft](keep-file/073f6da8/old.png) ·
[New draft](keep-file/073f6da8/new.png) ·
[Final boot](keep-file/073f6da8/reopened.png)

| Boot | Opened at the keyboard | Action | Surviving checkpoint |
| ---: | --- | --- | --- |
| 1 | Blank | Keep `sun`, extend to `sunrise`, move left four, checkpoint and power off | 2 · `sunrise` at 3 |
| 2 | `sunrise` at 3 | Insert a space, checkpoint, refuse the device sync | 2 · `sunrise` at 3 |
| 3 | `sunrise` at 3 | Insert a space, checkpoint, fail the first read after sync | 3 · `sun rise` at 4 |
| 4 | `sun rise` at 4 | Append `s`, checkpoint and power off | 4 · `sun rises` at 9 |
| 5 | `sun rises` at 9 | Count nine characters and return to the portable map | Unchanged |

The confirmed text stayed `sun`. The cursor counted characters from
the start of the draft. Each fresh editor showed the boot label of
the surviving writer. Neither the earlier selection nor pressing
**F4** alone caused a write. After the two failures both screens
showed the same uncertainty. Both editors kept typing and counted
`sun risexd`. The extra `xd` was never checkpointed. Losing the cache
discarded 9,728 bytes on boot 2 and zero on boot 3. The next boot
settled which edit survived.

**This build waits for shutdown to sync.** A separate cut after the
first **F4** readback discarded 29,184 bytes, including repeated
directory writes. The backing file matched the original blank USB.
In this profile the boot selection does not depend on consuming a
trial. The entire 8 MiB update file stayed byte-identical on all five
boots. No internal write or discard attempt occurred.

The [controls](../keep_file/local/controls.py) also checked **Enter**,
a changed inactive payload, a different byte returned only after **N**
and a mismatched notebook ID. They reached the portable map without
writes. The last case allowed RAM editing and counting. With simulated
Bluetooth restored, a timeout on the final disk reached confirmed B
at sequence 2. A separate disk with a signed pending A ran that trial
without offering **N**, cleared A and returned to B. The
[signed power comparison](keep-file/073f6da8/power/trial.json)
also repeated all four previous outcomes with the shared source changes.

The study used the sources on `073f6da8` plus this change, QEMU 10.2.1
and OVMF. Both KVM and TCG ran five consecutive boots and seven controls
each. The boot file was 95,744 bytes including two applications. The
chooser measured 1,457 lines, the editor 1,989 and the sync helper
976. The local option is bound to the fixture's initial update file.
It has no upgrade procedure. None of this establishes flash retention,
a safe handoff on physical firmware or offline saving in the public kit.

## Cut power with the editor open

A fresh VM reopened **`sunrise` at cursor 3 after F4**, with no power
menu, controller or radio. A space inserted during the sync appeared
in the live draft at cursor 4. After the cut it was gone. The editor
had checkpointed the text and cursor from the keypress. The confirmed
revision remained `sun`.

[Reproduce](../keep_file/README.md#save-without-ending-the-session) ·
[Measurements](keep-file/2c145677/trial.json) ·
[Sync checked](keep-file/2c145677/saved.png) ·
[Later edit](keep-file/2c145677/typing.png) ·
[Stopped](keep-file/2c145677/stopped.png)

Each row below started with a new **F3** checkpoint of `sun`. The
observer saw those bytes in the backing file before replying to the
first sync. The second key, **F4**, added a draft checkpoint. A new
VM got only the USB bytes that survived the cut. The guest and an
independent [reader](../keep_file/reader.py) agreed in all 18 pairs.

| What happened at the second sync | Live session | Lost cache bytes | New boot |
| --- | --- | ---: | --- |
| Normal reply, edit after the check | `sun rise` in RAM | 0 | `sunrise` |
| Space typed while the reply was pending | `sun rise` in RAM | 0 | `sunrise` |
| Cut before applying, no reply | Cut immediately | 9,728 | [`sun`](keep-file/2c145677/before.png) |
| Cut after applying, no reply | Cut immediately | 0 | [`sunrise`](keep-file/2c145677/after.png) |
| Refuse sync | Storage stopped | 9,728 | `sun` |
| Delay reply by three seconds | Storage stopped | 0 | `sunrise` |
| Fail the first direct read after sync | Storage stopped | 0 | `sunrise` |
| Change one inactive payload byte on remount | Storage stopped | 0 | `sunrise` |
| Change the last notebook byte on remount | Storage stopped | 0 | `sunrise` |

In the last two rows the fault changed only the bytes returned by
firmware. The saved file stayed intact. In all five stopped sessions
per accelerator the editor accepted more input, counted `sunrisexd`
and issued no further storage requests. A withheld reply is a different
test. We cut at the backend and make no claim that a permanently
blocked device would let the editor regain control.

Every **F4** in the table issued one sync after writing 8,704 journal
bytes and two 512-byte directory updates. A direct read covered the full
128 KiB file before the sync. Returning to editing also required a
second direct read, a fresh 8 MiB boot file comparison and a complete
notebook match through the new filesystem. QEMU can read ahead into
the notebook when reading the boot file. Partial sector coverage there
does not establish that the editor accepted a file.

The fresh editor started read-only. In the first two cases the test
reinserted the space, selected the file again and saved `sun rise` at
cursor 4. **Esc D** reached ordinary startup in one run. **F10 P**
requested guest shutdown in the other. The 36 VMs in the table had
no internal disk reads during editing and no internal write or discard
attempts. The update file stayed byte-identical. Twelve separate
controls covered the other startup choices, including a signed pending
trial and the confirmed dashboard with simulated Bluetooth.

The [previous local build rerun](keep-file/2c145677/local/trial.json)
still lost all 29,184 bytes before **F10**. The [signed power
rerun](keep-file/2c145677/power/trial.json) also reproduced all four
outcomes. Both used the revised common sources. The resident boot
file measured 93,184 bytes, including the normal startup and 35,328-byte
editor. The chooser and editor measured 1,839 and 1,939 lines. The
study used `2c145677` plus this change with QEMU 10.2.1 and OVMF on KVM
and TCG.

One queued space says little about extended typing. Slow USB commands
can still overflow the firmware input queue. This study establishes
neither general input reliability nor physical media retention.

## Typing through a driver change

**The original one-stick editor lost or repeated input in 10 of 16
runs.** A checkpoint could survive while the person typing saw a
different draft from the one they typed. The revised editor kept all
32 keys in order, plus the end marker, in every measured case. In
both builds, every fresh boot opened only the checkpoint requested
before those keys arrived.

[Reproduce](../keep_file/README.md#type-through-a-save) ·
[Control](keep-file/e01270a7/before/trial.json) ·
[Revised](keep-file/e01270a7/after/trial.json) ·
[Second sample of the revised build](keep-file/e01270a7/repeat/trial.json)

Each row ran once on KVM and once on TCG in each comparison. Each
VM had a USB keyboard, the boot disk and no other USB device. The
keyboard sent `abcdefghijklmnopqrstuvwxyz012345` at a target interval
of 125 ms. The test then sent a hyphen and requested the count. The
correct live length was 36 for **F3** and 40 for **F4**. The lengths
include the starting text and the hyphen.

| Delay | Control characters, KVM / TCG | Revised characters, KVM / TCG | Text on next boot |
| --- | ---: | ---: | --- |
| None | 40 / 40 | 40 / 40 | `sunrise` |
| Eight 550 ms reads during **F3** | 27 / 31 | 36 / 36 | `sun` |
| Eight 550 ms reads before the **F4** sync | 29 / 34 | 40 / 40 | `sunrise` |
| Eight 550 ms reads after the sync | 25 / 33 | 40 / 40 | `sunrise` |
| Five 550 ms reads of the open notebook | 28 / 29 | 40 / 40 | `sunrise` |
| Eight 550 ms reads of the boot file | 49 / 48 | 40 / 40 | `sunrise` |
| 650 ms sync delay | 40 / 40 | 40 / 40 | `sunrise` |
| 1,100 ms sync delay | 40 / 40 | 40 / 40 | `sunrise` |

[Before the change](keep-file/e01270a7/before/raw.png) ·
[After the change](keep-file/e01270a7/after/raw.png) ·
[Repeated input](keep-file/e01270a7/before/bank.png) ·
[Same boot-file delay with keyboard service](keep-file/e01270a7/after/bank.png)

The reader decoded the visible draft after 16 keys and sampled it
again 600 ms after sending **F6**. It used the current screen height
for wrapped text. The control even missed the count on one KVM boot.
Exact errors can change with scheduling. In all ten multi-read cases
the revised screen showed part of the new text while still waiting
for storage. The local count agreed with the final text.

The resident program now lets the editor handle input between complete
USB commands and 64 KiB reads of the boot file. The [editor](../keep_media/editor.h)
also checks the keyboard between closed notebook operations. A slow
call gives the firmware up to 150 ms to deliver queued input. Only
edits and counts are available during this time.

**The shorter timeout has a cost.** USB bulk transfers during editing
get 900 ms. A 1,100 ms sync stopped storage on both revised guests.
The model applied the write before delaying the answer. Only the cold
boot established which draft survived. Terminal power actions keep
the previous 1,500 ms limit. An indefinitely blocked firmware call,
faster input and physical USB behavior remain open.

The [cut and restart comparison](keep-file/e01270a7/cuts/trial.json)
also repeated all nine outcomes and six startup controls on each
accelerator. The resident boot file measured 94,208 bytes, including
the 35,840-byte editor. The programs measured 1,861 and 1,955 lines.
The comparison used `e01270a7` and the changes here on QEMU 10.2.1 and
OVMF. The two revised samples used independent disposable kits.

## Retrying a sync

**F5 recovered an interrupted save without rewriting the notebook.**
The editor had checked `sunrise` at cursor 3 and then lost confirmation
from the virtual USB. In one case the device had refused the sync. In
two others the bytes were already on disk. Pressing **F5** worked in
all three cases. A space typed in the meantime stayed in RAM. A separate
**F4** saved `sun rise` at cursor 4. A fresh boot opened that draft and
showed `sun` as the confirmed text.

[Reproduce](../keep_file/README.md#retry-a-checkpoint-sync) ·
[Device and boot records](keep-file/85fa087a/trial.json) ·
[Offer](keep-file/85fa087a/error-offer.png) ·
[After F5](keep-file/85fa087a/error-retry.png) ·
[After F4 and a cold boot](keep-file/85fa087a/reopen-retry-error.png)

Each row ran on both KVM and TCG. The observer dropped the cache while
the editor was still open. A second VM received only the surviving
disk bytes and had to open the same text and cursor through **N**.

| What happened | Result of F5 | Next save | Next boot and cursor |
| --- | --- | --- | --- |
| Sync refused | Checked | F4 | `sun rise` · 4 |
| Reply three seconds late | Checked | F4 | `sun rise` · 4 |
| First read after sync failed | Checked | F4 | `sun rise` · 4 |
| Sync refused twice | Refused, then checked on a second F5 | F4 | `sun rise` · 4 |
| First F3 sync refused, then typed `rise` | Checked | F4 | `sunrise` · 7 |
| Sync refused, no edit | Checked | None | `sunrise` · 3 |
| Space typed during F5 | Checked, space in RAM | None | `sunrise` · 3 |
| Cache dropped before F5 | [Stopped](keep-file/85fa087a/lost-retry.png) | Blocked | `sun` · 3 |
| Last notebook byte changed through firmware | Stopped | Blocked | `sun` · 3 |
| Inactive boot payload byte changed through firmware | Stopped | Blocked | `sun` · 3 |
| Last notebook byte changed on the direct read | Stopped | Blocked | `sun` · 3 |

There were **24 F5 presses and zero data writes during those presses**.
Fourteen reached a new successful sync, two reached a second refusal
and eight stopped before issuing a sync. A successful attempt read all
128 KiB of the notebook through firmware and through the independent FAT
walk, both before and after the sync. Firmware read the entire 8 MiB
boot file on each mount. Each attempt required its own keypress.
The simulator changed only the returned data in the three mismatch
tests. The lost-cache case actually discarded 9,728 bytes before **F5**.

The [original cuts](keep-file/85fa087a/cuts/trial.json) and
[typing comparison](keep-file/85fa087a/typing/trial.json) also passed
again. The two studies with startup controls each included 12 checks
of other boot choices. The guest made no internal write or discard
attempt. Measurements used the notebook sources at `85fa087a` with
the retry changes here. No real device was attached. A successful
retry cannot identify which sync made the bytes durable or establish
power-loss behavior on the physical SanDisk.

## Two restarts in one VM

The resident guest recovered a refused sync, restarted twice from the
keyboard and powered off. KVM and TCG each ran the full sequence in a
single QEMU process with the same virtual USB, internal drive and OVMF
variables. A separate series exercised the graphical window.

[Try the window](../keep_file/README.md#try-the-window) ·
[Reproduce the checks](../keep_file/README.md#check-the-restart-in-one-vm) ·
[Power events and storage traces](keep-file/00842219/trial.json)

| Boot | Action | Draft at end | Total guest USB writes |
| --- | --- | --- | ---: |
| 1 | Confirm `sun`. Save `sunrise`, retry the refused sync with **F5** and choose **F10 R**. | `sunrise` · cursor 3 | 29,184 B |
| 2 | Press **N**. Insert a space. Check that **F4** waits for **F2**. Select, save and restart. | `sun rise` · cursor 4 | 38,912 B |
| 3 | Press **N**. [Read the new draft](keep-file/00842219/boot-3.png), count it and choose **F10 P**. | `sun rise` · cursor 4 | 38,912 B |

The screen showed a different boot label each time. **FROM** identified
the writer of the recovered checkpoint. The revision stayed `sun`.
QEMU reported two `guest-reset` events and a `guest-shutdown`. Each
power action included a fresh sync and a direct and firmware readback
before the guest requested it. Dropping the cache after each event
lost zero bytes. A reset cannot by itself demonstrate what survives a
power cut. The [cut comparison](keep-file/00842219/cuts/trial.json) and
[F5 cases](keep-file/00842219/retry/trial.json) used fresh VMs.
All 16 runs of the [typing test](keep-file/00842219/typing/trial.json)
kept all 32 characters in order and counted the live draft correctly.

The boot order stayed `2, 3, 0, 1, 4`, with USB at 2 and no BootNext.
The 8 MiB update file was unchanged. The internal drive recorded 55,808
bytes read per startup, 167,424 in total. There were no internal reads
during editing and no internal write or discard attempts.

**When restart must stop.** A missing or dirty checkpoint blocked
restart. Cancelling the prompt issued no device request. In ten further
runs, the final check met a [refused sync](keep-file/00842219/error-stopped.png),
a reply delayed by three seconds, a failed read after the sync or a
changed byte on either file's final read. The guest stayed in RAM with
editing and counting available. No reset, power off or retry followed.

**Graphical check.** The 1280 × 720 [window](keep-file/00842219/window/kvm/ordinary/menu.png)
received keyboard events through XTest on a private Xvfb display.
Each session saved, [restarted](keep-file/00842219/window/kvm/ordinary/restart.png),
[reopened](keep-file/00842219/window/kvm/ordinary/reopened.png) and powered
off. The ordinary [KVM](keep-file/00842219/window/kvm/ordinary/trial.json)
and [TCG](keep-file/00842219/window/tcg/ordinary/trial.json) runs each
wrote 29,184 bytes. With [one refusal](keep-file/00842219/window/kvm/refusal/retry.png),
[KVM](keep-file/00842219/window/kvm/refusal/trial.json) and
[TCG](keep-file/00842219/window/tcg/refusal/trial.json) wrote the same
amount. The window records include QEMU's own flushes as it exits.
Closing the window removes the temporary files.

The comparison used QEMU 10.2.1, OVMF and `00842219` with the restart
changes here. The resident boot file measured 95,744 bytes and 1,922
lines. Its editor measured 36,352 bytes and 1,991 lines. No physical
keyboard, stick or Predator firmware was used.

## When USB was a one-time choice

**31 December 2026 · QEMU x86-64.** The earlier notebook saved the
right draft and restarted into the wrong program. Its original test
had USB first. On the [Predator](BOOT-CYCLE.md#physical-sequence) the
matching USB entry was below first place. We reproduced that difference
with an inert program on a disposable internal drive.

[Try the window](../keep_file/README.md#try-the-window) ·
[Reproduce both runs](../keep_file/README.md#check-where-restart-goes)

| After a one-time USB boot | Earlier [menu](keep-file/bee208de/before/restart.png) | Revised [menu](keep-file/bee208de/after/power-only.png) |
| --- | --- | --- |
| **F10 R** after saving `sunrise` | Guest reset. Internal program signalled entry and halted. | Returned to the draft. **F6** counted seven characters. |
| Further power action | None | **F10 P** synchronized the file and powered off. |
| Internal bytes read at startup | 55,808 | 55,808 |
| Additional internal bytes read | 205,312 | 0 |
| Next deliberate USB boot | `sunrise` at cursor 3, `sun` confirmed | Same |

KVM and TCG each gave these results [before](keep-file/bee208de/before/trial.json)
and [after](keep-file/bee208de/after/trial.json). Both builds wrote
29,184 bytes to the simulated USB. All four runs recorded zero internal
write and discard attempts. The marker was the [same EFI program](../boot_cycle/stall.c)
on the same virtual NVMe image in every run. It sent `STALL` over a
debug port. This distinguishes running the program from firmware
reading the disk during discovery. A fresh VM received only the
surviving USB image to check recovery.

The [test fixture](../dev_cycle/guest.py) set `BootNext` to the
partition and file entry 225. OVMF consumed it before launching the
guest. The remaining order was 3, 225, 2, 0, 1, 4. Entry 3 was NVMe
and 2 was the USB device. The hashes of the active entries and order
matched before and after the power action. The [UEFI boot manager](https://uefi.org/specs/UEFI/2.10/03_Boot_Manager.html)
can follow a one-time choice and then return to its usual order.

The [new check](../keep_file/active/route.h) uses only
[GetVariable](https://uefi.org/specs/UEFI/2.10/08_Services_Runtime_Services.html).
It requires a matching active USB option first, a well-formed order
with no repeated number and no pending `BootNext`. The complete option
and order must still match the observations at editor entry. The
[native test](../../tests/native/keep_file_route.h) supplied 26 changed
or invalid answers at three points. A change at **F10** withheld
restart. A change at **R** blocked it before storage access. A change
during the final sync left the editor in RAM without a reset.

With [USB first](keep-file/bee208de/ordinary/trial.json), both guests
again reopened the notebook twice in the same VM, then powered off.
A refusal, late response, failed read after synchronization or changed
readback of either file blocked the restart on both accelerators. Each
of the three series also ran six startup controls per accelerator.

**Try both boot orders.** We sent keys to the GTK window on a private
Xvfb display. With `--usb-once`, the [KVM](keep-file/bee208de/window/kvm/once/trial.json)
and [TCG](keep-file/bee208de/window/tcg/both/trial.json) windows kept
the [draft open after R](keep-file/bee208de/window/tcg/both/after-r.png).
With USB first, the [KVM](keep-file/bee208de/window/kvm/refusal/trial.json)
and [TCG](keep-file/bee208de/window/tcg/ordinary/trial.json) windows
restarted. One window in each pair also used `--refuse-once`. Both
retries wrote zero data bytes.

These experiments used `bee208de` and the revision here. The boot
application grew by five sectors to 98,304 bytes and 1,976 lines.
The editor measured 36,864 bytes and 2,000 lines. Each series used its
own synthetic kit. This check cannot guarantee which device a firmware
implementation will try if the USB disappears or fails later. It does
not establish how the physical Predator would boot today. The guest
never sets a boot variable. The portable release and the paired
SanDisk have no notebook.

## Two drafts in one cluster

**31 December 2026 · QEMU 10.2.1.** The earlier 40 MiB disk allocated
one sector per cluster. The [physical probe](x86-touch/boot-cycle-physical.json)
recorded 64. On a [synthetic disk of that size](../keep_file/README.md#try-the-recorded-disk-dimensions),
both drafts fit inside one FAT cluster. A checked save still survived
a power cut. A separate test zeroed that one cluster and lost both drafts.

The [record](keep-file/0bea203f/trial.json) covers 12 boots each under
KVM and TCG. Each row here ran once on each accelerator.

| Event after typing `sunrise` | What the next USB boot showed |
| --- | --- |
| Drop the cache after the checked **F4** | [`sunrise` at 3](keep-file/0bea203f/reopen-cut.png). The next space produced `sun rise`. |
| Hold the sync before applying it, then cut power | [`sun` at 3](keep-file/0bea203f/reopen-before.png). The cache lost 9,728 bytes. |
| Apply the same sync, withhold the answer and cut power | [`sunrise` at 3](keep-file/0bea203f/reopen-after.png). The cache lost zero bytes. |
| Choose USB once, press **F10 R**, then **F10 P** | [Power off only](keep-file/0bea203f/power-only.png). **R** left the draft open. The next USB boot found `sunrise` at 3. |

**Damage after a checked save.** We copied the disk from the first
case twice. The first copy lost the last 512 bytes of draft 2.
The [editor](keep-file/0bea203f/sector.png) recovered draft 1 and checked
`sun` against the separate revision. On the second copy we zeroed all
32 KiB covering sectors 64–127 of `POSNOTE.BIN`. Those include both
17-sector drafts, starting at 64 and 96. The [editor](keep-file/0bea203f/cluster.png)
reported an inconsistent journal. An independent decoder could still
read `sun` from sector 128, but no draft or cursor remained. Both
editors accepted new typing in RAM and refused writes. These are
injected byte losses. FAT allocation tells us nothing about the flash
controller's failure unit.

**Scope.** The disk advertised 120,126,720 sectors of 512 bytes.
Partition 1 began at sector 2,048 and took 120,124,608 sectors, with
two FATs and root cluster 2. We chose 64 reserved sectors, 14,688
sectors per FAT and contiguous files. The [model](../keep_file/geometry/layout.py)
held only a 40 MiB prefix. In the eight save and reopen pairs QEMU
never accessed the zero tail. Each save pair wrote 29,184 bytes,
including writes to the notebook directory entry. Only that entry's
date fields and the expected records could change. The 8 MiB signed
slot file and the simulated internal drive remained unchanged. No
internal write or discard was attempted.

Each chooser also booted once on the other layout per accelerator.
Both went straight to usual startup without writing. The large chooser
measured 98,304 bytes and 1,985 lines. Both choosers embedded the same
36,864-byte editor. The guest still requires QEMU's USB identity and
controller path. No physical firmware, port, file allocation or flash
behavior was reproduced by selecting these dimensions.

## When only the revision remains

**31 December 2026 · QEMU 10.2.1.** After losing both drafts, the
[earlier editor](keep-file/0bea203f/cluster.png) left the scratchpad
empty. The [revised editor](keep-file/3e5e8014/cluster.png) recovered
`sun` from the separate revision. It showed **Unverified revision
copied to RAM**, the old writer's label and checkpoint zero. It put
the caret at the end of the text. Neither `rise` nor a cursor position
survived in the revision.

The [new run](keep-file/3e5e8014/trial.json) repeated the four save
and restart pairs and both mismatched disk controls above. The results
were unchanged. All four damage controls below started from copies
of the first successful save in that run. KVM and TCG each ran every
case once, 14 boots per accelerator. [Reproduce both versions](../keep_file/README.md#try-the-recorded-disk-dimensions)
with synthetic kits.

| Bytes changed after saving | Text on opening | Evidence available to the editor |
| --- | --- | --- |
| Last sector of the newer draft zeroed | `sun` | The earlier checkpoint and revision still match. Confirmation is visible. |
| Both drafts zeroed in one cluster | [`sun`](keep-file/3e5e8014/cluster.png) | One intact revision. No checkpoint to compare with it. |
| Same loss, with one nonzero byte at the start of draft 1 | [Empty](keep-file/3e5e8014/residue.png) | Unexplained draft bytes block recovery. |
| Same loss, with one changed bit in the revision digest | [Empty](keep-file/3e5e8014/digest.png) | The surviving record fails its own check. |

We pressed **F2** through **F5**, then **F10 R**, typed `x`, tried
the same storage keys again and pressed **F10 P**. The editor kept
running in all eight damaged boots. It counted the edited text with
**F6** and issued zero storage operations after opening. The
[RAM draft](keep-file/3e5e8014/typing.png) read `sunx` when the
revision alone survived. The underlying file never changed.

The [journal](../keep_media/journal.c) leaves the request empty. The
[native test](../../tests/native/keep_media.c) also checks failed reads,
one stray byte in either slot, an invalid owner, a repeated boot label,
malformed records and a full 4,096-byte revision. The [independent
reader](../keep_file/reader.py) still refuses to report a recovered
checkpoint in the absence of one. The keyboard editor measured
36,864 bytes and 1,997 lines. This recovers readable text in a guest.
It cannot authenticate that text, establish freshness, repair the
file or preserve edits to the RAM copy across a power loss.
