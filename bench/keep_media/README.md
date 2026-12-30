# Recover a scratchpad on a second USB stick in QEMU

This opt-in study boots the [portable editor](../../worlds/portable/desktop.c)
and [revision owner](../../worlds/portable/keep.c) with a local CPU worker.
No companion computer, radio or inference service is available in the guest.
It can keep one confirmed revision and later checkpoints of a changing draft.

**Use invented text.** The two sticks are temporary images. The workspace
is plaintext. The [fault disk](../../harness/devices/faultdisk.py) runs
behind a local [NBD server](../../harness/devices/nbd_backend.py) on the host.
The guest sees USB. Closing the study erases both images. The commands
accept no physical device, existing disk image or mounted folder.

A [separate signed trial](../keep_file/README.md) uses the same editor
with a preallocated file on the boot image. It tests what happens when
both the note and boot selection share a volatile cache.

Both experiments share a [journal](journal.c). If both draft slots
read as all zeros and the separate revision passes its checks, the
editor can [show its text in RAM](../results/KEEP-FILE.md#when-only-the-revision-remains).
That warning means the later draft and cursor are missing. You can edit
and count this text. Storage and power requests stay disabled.

## Restart from the keyboard

On Linux, install the [portable build tools and QEMU](../../worlds/portable/README.md#try-it),
OVMF with the 4 MiB firmware pair and the QEMU GTK display. The test profile
needs an x86-64 CPU with RDRAND. Use `--accel tcg` for emulation.

```sh
python3 -m bench.keep_media.demo --session --accel kvm
```

1. Type `sun`, select the store with **F2** and confirm with **F3**.
   Add `rise` and press **Left** four times. **F10** should warn about
   unsaved changes. Press **Esc** to return and **F4** to checkpoint.
2. Press **F10** and **Esc** to cancel. Press **F10** again and **R**
   to restart the VM. The editor should show `sunrise`, the cursor
   after `sun` and the original revision verified on restart.
3. Insert a space at that cursor to make `sun rise`. Press **F4**,
   **F10** and **P**. Power-off ends this disposable demo and erases
   its images. The [automated test](../results/KEEP-MEDIA.md#ending-the-session-from-the-keyboard)
   retains the second image for one more boot before cleanup.

Only the direct driver offers this menu. It needs a checked revision
and checkpoint with no unsaved edits or unresolved write errors.
Accepting the prompt checks the store again. A failed check or flush
leaves the session open. Retry with **F10** when offered. A stopped
binding can no longer issue commands. The menu affects the VM only.

The interactive window uses a USB keyboard and mouse. Move the mouse
and click **F6  Count draft** to run the same local check as **F6**.
A click cannot select the store, write, restart or power off.

**Waiting for USB storage** means the direct driver can still accept
edits and **F6** between commands. A single transfer can still pause
the display. Wait for the message to clear before another storage or
power key. The editor ignores those keys during the save. **F3** and
**F4** take the draft and cursor as they stand when pressed. Press
**F4** again to keep later edits. **CHECKPOINT** shows the last
generation the editor could check. Zero means none.

If the screen says **Storage stopped**, keep the window open for
access to the current text. A timed-out request may have taken effect.
In the [removal test](#check-a-returning-usb-store) the editor offers
**F5** to check a reconnected store. The interactive demo has no
removal controls and erases its images on exit.

## Try two boots

To compare with an abrupt power cut, use the same prerequisites and
leave off `--session`.

```sh
python3 -m bench.keep_media.demo --accel kvm
```

1. In QEMU type `sun`. Press **F2** to select the empty USB store and
   **F3** to confirm the text. The header keeps the confirmed text visible.
   **F6** should report three characters and one line.
2. Add `rise`. **F6** now counts the extension. Press **Left** four times
   to put the cursor between `sun` and `rise`. Press **F4** to checkpoint
   the draft and cursor. Type a space and leave the editor open.
3. Press **Enter** in the terminal. It kills QEMU, discards unflushed
   writes and starts another VM. Check for a new **BOOT** label,
   **FROM** with the previous label, `sunrise` restored, and **Earlier
   revision verified on restart**. The uncheckpointed space should be gone.
4. Type a space again. The draft should now be `sun rise`. **F6** counts
   eight characters. **F4** can checkpoint it. Press **Enter** in the
   terminal again to discard the demonstration.

**F2** cancels a selection before confirmation. **F4** writes only the
checkpoint. **F5** checks an outstanding checkpoint first, otherwise
it requests a new read when the revision is unresolved. It cannot
recreate a missing or partial revision. **F6** checks the
[current draft](worker/README.md) in RAM. The keyboard and editor still
work without the second stick. Edits alone never write to it. If displaying
a frame fails, storage keys are ignored until a successful repaint.
Press the key again after the screen updates.

## Reproduce the power cuts

Use the same prerequisites. The measured runs are headless. Each needs
a new output directory and records `trial.json` and selected screens.

```sh
python3 -m unittest tests.test_keep_media tests.test_media_worker
out=$(mktemp -d)
python3 -m bench.keep_media "$out/kvm" --accel kvm
python3 -m bench.keep_media "$out/tcg" --accel tcg
python3 -m bench.keep_media.finish "$out/menu-kvm" --accel kvm
python3 -m bench.keep_media.finish "$out/menu-tcg" --accel tcg
python3 -m bench.keep_media.unplug "$out/unplug-kvm" --accel kvm
python3 -m bench.keep_media.unplug "$out/unplug-tcg" --accel tcg
python3 -m bench.keep_media.panels "$out/panels-kvm" --accel kvm
python3 -m bench.keep_media.panels "$out/panels-tcg" --accel tcg
```

The [screen test](../results/KEEP-MEDIA.md#changing-screens-between-boots)
starts four processes with the same two images. Look for the space
inserted after `sun` on the second screen. The cursor was saved there
at the end of the first boot. Each folder has four screenshots and
`trial.json` with the boot labels and storage requests.

Compare [the measurements and controls](../results/KEEP-MEDIA.md).
Firmware, accelerator and guest compiler versions matter. A new trigger
location or a different cache policy can change which request a numbered
fault hits. The harness checks the stopped request and the resulting
medium. Inspect both if it fails. The [removal test](../results/KEEP-MEDIA.md#losing-the-store-while-input-stays-connected)
disables PS/2, injects a keystroke and mouse motion during a delayed
checkpoint and requests removal of the data device. QEMU may flush
the disk before releasing it. Use the power cuts to test cache loss.

## Type through a slow save

The [keyboard comparison](../results/KEEP-MEDIA.md#typing-through-a-slow-save)
uses the same wired setup. Run the current test driver against both
checkouts, from the repository root with Git history available.

```sh
out=$(mktemp -d)
script=$PWD/bench/keep_media/typing_trial.py
export CLANG=$(python3 -c 'from tools.build_x86 import compiler; print(compiler())')
git worktree add --detach "$out/old" 88aa6ec3
for accel in kvm tcg; do
  (cd "$out/old" && PYTHONPATH=. python3 "$script" "$out/before-$accel" --control --accel "$accel")
  python3 -m bench.keep_media.typing_trial "$out/after-$accel" --accel "$accel"
done
git worktree remove "$out/old"
```

Compare the decoded text at key 16, the final count, the timed
keystrokes and the disk after each restart. The old build's missing
or repeated characters vary with timing. The current test requires
all 32 in order and a separate end marker. It also checks the
entire disk against the text and cursor from the initiating key.

## Check a returning USB store

A timeout ends access through the current binding. If the firmware
releases it and the original stick returns to the same port, press
**F5** when offered. The direct driver checks the returned device
without writing. **USB checked** means the original revision and
checkpoint history match. **F4** saves the live draft and cursor.
If **USB check failed** appears, keep editing in RAM. Only the
previously verified workspace can use this path. It cannot finish
an interrupted first publication.

Use the [scripted comparison](../results/KEEP-MEDIA.md#when-the-store-comes-back)
to remove and reinsert virtual USB devices. It reuses the original
image and server across the disconnect. Each substitute has a separate
temporary image. As above, run with Git history from the repository root.

```sh
out=$(mktemp -d)
script=$PWD/bench/keep_media/return_trial.py
export CLANG=$(python3 -c 'from tools.build_x86 import compiler; print(compiler())')
git worktree add --detach "$out/old" 63885ba7
for accel in kvm tcg; do
  (cd "$out/old" && PYTHONPATH=. python3 "$script" "$out/before-$accel" --control --accel "$accel")
  python3 -m bench.keep_media.return_trial "$out/after-$accel" --accel "$accel"
done
git worktree remove "$out/old"
```

## Recover a failed checkpoint read

When the screen offers **F5** for a checkpoint, you can keep typing.
Press **F5** to check both journal slots. If the check succeeds,
**F4** can save later changes, including a moved cursor. If the first
checkpoint held up publication, **F3** can now finish keeping the
text under **CONFIRMED**. Pressing **F5** alone never writes.

To [compare the same keystrokes](../results/KEEP-MEDIA.md#when-the-editor-loses-a-checkpoint-read)
with the previous editor, run from the repository root with Git history
and Clang on the path. The old checkout uses the current test driver.

```sh
out=$(mktemp -d)
script=$PWD/bench/keep_media/recheck.py
export CLANG=$(python3 -c 'from tools.build_x86 import compiler; print(compiler())')
git worktree add --detach "$out/old" beb74cf3
for accel in kvm tcg; do
  (cd "$out/old" && PYTHONPATH=. python3 "$script" "$out/before-$accel" --control --accel "$accel")
  python3 -m bench.keep_media.recheck "$out/after-$accel" --accel "$accel"
done
git worktree remove "$out/old"
```

## Scope of the write permission

The [fixture](fixture.py) boots a read-only USB image on the first port of
one QEMU xHCI controller. The [application](device.h) derives the second port from
the boot device's [UEFI device path](https://uefi.org/specs/UEFI/2.10/10_Protocols_Device_Path_Protocol.html).
It requires an exact [path match](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html)
and QEMU USB identity. The storage code never enumerates disks.
The [portable mouse driver](../../gate/x86/portable/mouse.c) scans
USB interfaces for a pointing device. Its file must match the digest
pinned in the workspace on the read-only boot stick. No internal drive is
attached. A fresh, public 16-byte trial ID pairs the app with a dedicated
1 MiB removable image. The ID is a routing check. It cannot authenticate a
device or distinguish a clone.

The [direct path](device.c) declines an existing block driver and asks
to open the free USB interface by driver. It never disconnects a competing
owner. It checks endpoints, removable status, capacity and the volume
header. Each record read and both parts of a write require the original
header. A mismatched marker drops the binding. POSITRON sends [USB bulk-only commands](transport.h) including
SCSI cache synchronization. A bad tag, short transfer or invalid status
ends access through that binding. A well-formed failed command discards the data
and leaves room for another check. The
[USB transport specification](https://www.usb.org/sites/default/files/usbmassbulk_10.pdf#page=14)
describes these status fields. The separate [comparison image](firmware.c) uses
[UEFI Block I/O](https://uefi.org/specs/UEFI/2.11/13_Protocols_Media_Access.html),
including `FlushBlocks`. There is no automatic switch between paths.

## What survives

| Starting sector | Contents |
| ---: | --- |
| 0 | `USBNOTE1`, trial ID and zero padding. Never written by the guest. |
| 64 and 96 | Alternating checkpoints. Both carry the confirmed snapshot and destination, a possible attempt at revision 1, the draft, cursor, sequence and writer's boot label. |
| 128 | Revision 1. Only the confirmed snapshot goes here. |

Each [record](journal.c) occupies 17 sectors of 512 bytes. An 8 KiB prefix
is followed by a final sector containing the SHA-256 digest of the preceding
bytes. A successful readback must agree with the intended bytes. On **F3**
the owner records a possible write in memory, writes and checks the first
checkpoint, checks the empty revision again and attempts the publication
once. A new **F4** requires the current checkpoint's digest to match the
one held by the editor. The other slot receives the update.

A fresh VM reads the two slots independently. A complete checkpoint can
outlive a damaged sibling. Two valid records must have consecutive
sequences and agree on the snapshot. An unreadable slot blocks recovery,
since it might be newer. The new owner restores the request as uncertain
and checks revision 1 separately. It acquires fresh handles and an empty
worker cache. No saved verdict, outstanding worker proposal or past grant
can dispatch a write. A new checkpoint still needs **F4**.

If the adapter reported success but readback failed, the editor retains
the expected digest. **F5** requires the exact record, boot label and
next sequence and an intact previous checkpoint when there was one.
It leaves the live text and cursor alone. A changed record, unreadable
slot or failed synchronization can still block the next save. Keep
the editor open if later edits matter. Restart loses work held only
in RAM and can never resume a withheld publication.

After a later write loses its binding, the running owner can still
recognize the exact proposed record. On reattachment it accepts the
last verified checkpoint or that one successor with its predecessor
intact. The revision record must still match in full. The owner keeps
the current text and cursor in both cases. Finding the proposed record
does not prove synchronization. The editor requests a new **F4** even
if its current text and cursor still match that record.

This study assumes one trusted writer and disposable media. A checksum
cannot detect a coherent rollback of the whole volume. The guest relies
on firmware USB services, graphics and keyboard input. Its [display](view.h)
uses the current mode, at least 640 × 360 and at most 16,384 pixels
on either axis. It stops accepting storage and power commands if the
mode changes during a session. Physical flash retention,
arbitrary unplug timing, other typing rates and a firmware call that
never returns remain untested.
The public portable release, the paired copy trial and the SanDisk
maintenance slots are unchanged.
