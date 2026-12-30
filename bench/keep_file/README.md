# Keep a draft on the boot stick in QEMU

Can the Predator save locally with just its boot stick? In a disposable
[development kit](../dev_cycle/README.md), the editor kept a revision,
a later draft and the cursor in one preallocated file. **A readback
can still disappear.** One simulated power cut also restored the signed
trial record, so the next boot ran the editor again without another
request. [Compare the two cache policies](../results/KEEP-FILE.md).
A [separate startup option](#open-the-notebook-without-a-controller)
can reopen the notebook without a radio or another trial.
The [resident version](#save-without-ending-the-session) synchronizes
each checkpoint and can [retry an uncertain sync](#retry-a-checkpoint-sync).

This is a guest experiment. It takes no device, image or notebook as
input. It generates its own signing key, USB, EFI variables and internal
drive. The portable release and the paired SanDisk have no such notebook.
Leave the existing installation and its file inventory intact.

## Try the window

Use the [development build prerequisites](../BOOT-CYCLE.md#reproduce-without-a-laptop)
on Linux and QEMU with the GTK display. Building the synthetic kit
still uses the pinned Intel firmware inputs. The notebook VM has no
radio. Use invented text. **Closing QEMU discards the whole trial.**

```sh
python3 -m bench.keep_file.active.demo
```

The [demo](active/demo.py) defaults to software emulation. For KVM on
a host with RDRAND, add `--accel kvm`. To try recovery, add
`--refuse-once`. After the build, use the QEMU window for every step.

1. Press **N** within five seconds of the [boot menu](../results/keep-file/00842219/window/kvm/ordinary/menu.png).
   Enter or the timeout continues to the usual startup.
2. Type `sun`. Press **F2** to select the notebook, then **F3** to
   confirm this revision. With `--refuse-once`, the first sync fails.
   Press **F5** when [offered](../results/keep-file/00842219/window/kvm/refusal/retry.png).
3. Wait for **USB sync checked**. Type `rise`, press the left arrow
   four times and press **F4**. Wait for the check again.
4. Press **F10**, then **R** in the [power menu](../results/keep-file/00842219/window/kvm/ordinary/restart.png).
   Press **N** at the next boot. Look for [the recovered draft](../results/keep-file/00842219/window/kvm/ordinary/reopened.png)
   `sunrise` with the cursor just after `sun`. The confirmed text is
   still `sun`.
5. **F6** counts the draft. To save a new edit, insert a space,
   select with **F2** and press **F4**. A previous boot's selection
   expires. After the sync, **F10 R** restarts again or **F10 P**
   ends the demo. **Esc** cancels a power prompt.

If the final storage check fails after releasing the volume, the
editor stays open for typing and counting. A failed power request
cannot retry the transfer or resume startup on an old volume handle.
Only a failed interactive checkpoint can offer [F5](#retry-a-checkpoint-sync).

By default the demo puts USB first. To try a [one-time USB boot](#check-where-restart-goes)
with the internal drive first, run the following command.

```sh
python3 -m bench.keep_file.active.demo --usb-once
```

Follow steps 1 to 3. You can add `--refuse-once` to test recovery too.
At **F10**, [USB boot unverified](../results/keep-file/bee208de/after/power-only.png)
means the guest cannot establish that the same USB entry will be tried
first. Press **R**. The prompt closes and the draft stays open. **F6**
still counts the text. **F10 P** requests a checked power off.

## Run the comparison

Use the [development guest prerequisites](../dev_cycle/README.md#rehearse-without-the-laptops),
an x86-64 host with RDRAND for KVM and a new output directory.
The guest uses OVMF, a simulated USB radio and a writable NVMe control.
The [fault disk](../../harness/devices/faultdisk.py) serves temporary
images through loopback NBD. Only synthetic text is used.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file "$out/notebook" --accel both
python3 -m unittest tests.test_keep_file tests.test_keep_media
python3 -m tools.ci_images --studies
```

Use `--accel tcg` to run just the software emulator. The [driver](trial.py)
checks the screen, the boot target and the entire USB before and after
each cut. Look in `trial.json` for the digest of `durable` and the next
boot's `original`. They must match. Compare `saved.png` and `recovered.png`
in each accelerator folder. The [independent reader](reader.py) checks
the two markers, reserved bytes, hashes, text, cursor, sequence and
revision on the bytes that survived.

## Keyboard procedure exercised by the driver

1. Start the signed A trial. Type `sun`. **F2** selects
   `POSNOTE.BIN` on the boot USB. **F3** keeps that text and cursor.
2. Type `rise`, move left four places and press **F4**. **F6** counts
   seven characters locally. The confirmation still says `sun`.
3. The harness drops all unflushed disk writes. A fresh VM boots the
   surviving stick. If B starts, the simulated controller requests a
   fresh signed trial. If A runs again, the harness makes no such request.
4. On a valid recovery, insert a space. Check that **F4** alone cannot
   write. Press **F2** to select the file again, then **F4** to save
   `sun rise`. **F2** can cancel the selection before saving.
5. **Esc** opens the exit prompt. **Esc** cancels. **D** at the prompt
   returns to B and discards unsaved edits. Neither key asks for a
   restart. The guest checks that B is still confirmed and A reads empty.

## What the editor can touch

The [file adapter](file.c) requires a selector ticket for A, sequence 3,
a matching parent and loaded device, and the same direct USB partition
path. It opens only the existing root file `POSNOTE.BIN` (128 KiB).
A 16-byte notebook ID in the signed image and a 32-byte selector binding
must match at both ends of the file. These values are public identifiers.
The editor checks the filename, attributes, size, allocation and every
reserved byte before opening the [journal](../keep_media/journal.c).

Each write compares the entire file with the previous observation on
the writable handle. Only an 8 KiB prefix and a 512-byte tail may change
in a record at sector 64, 96 or 128. The file is flushed and closed
after each piece. A separate read compares the result. A changed file,
short transfer or error stops the adapter for the rest of the session.
A damaged checkpoint can leave an earlier draft readable. An incomplete
history blocks additional writes. The [native tests](../../tests/native/keep_file.c)
exercise the boundary with fake EFI services.

The study assumes a trusted selector, one writer, a correctly allocated
FAT filesystem and cooperating firmware. It cannot detect a complete
rollback or protect against a filesystem that aliases data clusters to
boot files. Firmware may date the directory entry. The editor contains
no block writer, driver installation, boot selection or radio command.
The separate selector clears A before entering the editor. The simulated
controller stages a new A only after observing a cold dashboard.

## Ask the dashboard to finish

The [second comparison](../results/KEEP-FILE.md#after-returning-to-the-dashboard)
keeps the same volatile cache and lets the signed editor return normally.
A temporary program on the native dashboard can ask the USB device to
synchronize once. The simulated controller starts the program. The editor
has already exited. This does not help a power cut while it was open.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.finish "$out/return" --accel both
python3 -m unittest tests.test_keep_file
```

Look at `flush_replies`, the five fields in `result` and `cold` in
`trial.json`. The [program](flush.c) verifies the measured receiver,
boot path, USB device, FAT mapping, both selector markers, empty A and
the signed B header matching the running image. It requests one
SCSI SYNCHRONIZE CACHE, reads the markers and records again and
releases the device. There is no command to accept sectors, upload
contents, change the boot order or restart. A successful reply covers
the device's entire cache. The program has no independent view of
what the flash retained. The harness checks that separately.

## Power off from the keyboard

The [keyboard variant](power/option.h) embeds an EFI application that
can take over **one simulated QEMU USB device** at the very end. Start
the same one-use trial with a volatile cache. Complete steps 1 and 2
above, press **F10** and review the prompt. **Esc** cancels without
device traffic. **P** asks for a final check, device sync and shutdown.
A blank or dirty draft cannot pass. Ordinary **Esc D** remains available
before the handoff and does not perform this sync.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.power "$out/power" --accel both
python3 -m unittest tests.test_keep_file_power
python3 -m tools.ci_images --studies
```

The [helper](power/owner.c) checks the parent, ticket, device path,
MBR signature, geometry and USB descriptors. It requires one firmware
driver on the same USB and block handle. It disconnects that driver
only, checks that the block protocol is gone and opens USB I/O with
`BY_DRIVER`. A competing driver blocks that open under the
[UEFI protocol rules](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html#efi-boot-services-openprotocol).
The [transport](power/usb.h) accepts only readiness, capacity, read and
synchronize commands. The [FAT reader](power/verify.h) checks the two
tables, both selector markers, empty A, the shape and sequence of B
and the entire notebook digest before and after the sync. The selector
still handles signature verification. This reader does not check the
B payload or all possible filesystem aliases.

Once a disconnect starts, **Esc D**, retries and storage keys stay
disabled. Firmware may already have released a handle even if its
reply reports an error. A later failure leaves the text, cursor and
**F6** available in memory. The helper has no command to turn power
off. Only the editor can request it after a checked release.

Compare `first_sync.before_reply` with `live` in the
[results](../results/KEEP-FILE.md#power-off-from-the-editor). The
harness checks the backing file inside the NBD request, before it
replies to the guest. A later QEMU flush cannot explain that result.
There is no real stick, firmware driver handoff on the Predator or
power-loss guarantee in this test.

## Open the notebook without a controller

The [local study](local/__main__.py) uses the same guest prerequisites.
It builds a disposable boot file containing the keyboard editor and
the original development entry. The first five VMs per accelerator
have one USB disk, a USB keyboard and a writable internal disk. They
have no Bluetooth device, network adapter or connection to a controller.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.local "$out/local" --accel both
python3 -m unittest tests.test_keep_file_local tests.test_keep_file_power
```

The [driver](local/trial.py) supplies the keys. At the
[boot prompt](../results/keep-file/073f6da8/menu.png), **N** opens the
notebook. **Enter** or five seconds without input continues normal
startup. **N** does not grant write permission.

1. Type `sun`, press **F2 F3**, add `rise` and move left four times.
   Press **F4** and then **F10 P**. The first pair of function keys
   keeps `sun` as the confirmed revision. The later draft has its own
   checkpoint and cursor.
2. On the next cold boot, press **N** again. Check **FROM**, the
   earlier revision, `sunrise` and the cursor after `sun`. Insert a
   space. Use **F2 F4** to save the change. **F4** alone cannot save it.
3. The driver injects two different failures of **F10 P** on two
   successive boots. Each time it keeps typing before discarding the
   simulated cache. A fresh VM then opens just the surviving bytes.
4. On the fourth boot, go to the end of `sun rise`, append `s` and
   save and shut down. On the fifth boot, count the recovered draft
   with **F6**. **Esc D** continues ordinary startup. With the radio
   absent this reaches the portable map.

In [the measurements](../results/KEEP-FILE.md#five-boots-without-a-radio),
compare each row's `durable` and `file_durable` with the next row's
`original` and `file_opened`. The two dashboard controls use a
separate simulated radio to identify the confirmed slot. They supply
no data to the five cold boots.

This profile is specific to a disposable QEMU image. The notebook
is built into neither dashboard slot. The first boot file is part
of the trusted fixture. A digest inside it cannot authenticate a
replacement of that same file. The [builder](local/build.py)
accepts the two known synthetic confirmed slot headers and clears
the older record in memory before building the disk. The loader
itself never edits a slot. Do not copy these files to an enrolled USB.

## Save without ending the session

The [resident version](active/) uses the same disposable image layout,
keyboard and five-second boot choice. The first EFI program stays in
memory while the notebook runs. It can give the boot USB back to
firmware after checking a synchronization. This is the only variant
here that attempts that handoff on **F3** and **F4**.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.active "$out/active" --accel both
python3 -m unittest tests.test_keep_file_active tests.test_keep_file_local
```

The [test](active/trial.py) sends every key. Each pair of VMs begins
with a blank notebook. Open with **N**, type `sun`, select the file
with **F2** and confirm with **F3**. Type `rise`, move left four times
and press **F4**. **USB sync checked** means the editor closed the file,
the device reported success, a direct read matched and the reopened
filesystem returned the expected file. Subsequent edits clear the hint.

The [observer](active/probe.py) records the backing bytes before the
device sync and again before its reply. It checks the full logical USB
against the expected file and permitted FAT timestamps. It discards
cached writes before QEMU can flush them on exit. A new VM with fresh
firmware variables gets only the surviving USB bytes. Compare its
`cold.opened` with the first VM's `survived` in
[the record](../results/KEEP-FILE.md#cut-power-with-the-editor-open).

* In `cut` and `typing`, press space after the check or while the reply
  is pending. Reopen, insert the space again, select with **F2** and
  save with **F4**. One run returns to startup with **Esc D**. The
  other cancels one power prompt, then uses **F10 P**.
* In `before` and `after`, cut power with the request unanswered.
  A permanently blocked device can also stall the emulator. These
  runs make no claim about typing after a permanent stall.
* In `error`, `late`, `postread`, `bank` and `file`, check the warning,
  type more text and count it with **F6**. The first three offer a
  separate **F5** retry. The cut test leaves that offer unanswered.
  The last two must ignore **F5** too.

A device-wide sync can commit other cached writes on the same device.
Use only the generated fixture. This study cannot establish how an
actual boot disk or its firmware handles a driver change or power loss.

## Type through a save

Compare the resident editor with its predecessor. The old checkout
uses the current screen reader so both measurements can read a line
that wraps on the 1920 × 1080 display. Only the test driver and screen
reader come from the new checkout.

```sh
out=$(mktemp -d)
script=$PWD/bench/keep_file/active/typing_trial.py
export CLANG=$(python3 -c 'from tools.build_x86 import compiler; print(compiler())')
mkdir "$out/old"
git archive e01270a7 | tar -x -C "$out/old"
cp bench/keep_media/typing_trial.py "$out/old/bench/keep_media/"
(cd "$out/old" && PYTHONPATH=. python3 "$script" "$out/before" --control)
python3 -m bench.keep_file.active.typing_trial "$out/after"
python3 -m unittest tests.test_keep_file_active tests.test_keep_file_typing
```

The [driver](active/typing_trial.py) sends the same 32 keys as the
[two-stick comparison](../keep_media/README.md#type-through-a-slow-save),
aiming for a key every 125 ms. The screen reader decodes the draft
after the sixteenth key. After the save, the driver sends a hyphen
and **F6**. The reader checks each character, its position and the
local count. The record includes the actual key times and any missed
count. Every run cuts power and checks the saved text on a fresh boot.

While **Edit and count only** is visible, the test expects draft edits
to stay separate from the saved snapshot. Even a successful **F3** or
**F4** cannot include input received after the keypress.
[Compare the before and after runs](../results/KEEP-FILE.md#typing-through-a-driver-change).

## Retry a checkpoint sync

When the bottom line offers **F5  Retry last sync**, keep editing or
press **F5** once. The editor checks the bytes from the last **F3** or
**F4**. If the check succeeds and the draft has changed, press **F4**
to save the newer text and cursor. **F6** counts the live draft even
when storage has stopped. A second failure may offer **F5** again.
There is no automatic retry.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.active.recheck "$out/retry" --accel both
python3 -m unittest tests.test_keep_file_retry tests.test_keep_file_active tests.test_keep_file_typing
```

The [driver](active/recheck.py) presses all the keys in two disposable
VMs per case. In the first, it interrupts a save and observes the next
**F5** from the simulated device. Each entry in `attempts` records the
regions read, the flush result and how many bytes the guest wrote.
Compare `failed.live` with `attempts[-1].durable` for a successful retry.
The second VM sees only the bytes that survived a cache cut. Compare
`cold.opened` with `later.saved` if another **F4** followed.

The [boot application](active/remount.c) allows this only on the
fixture's USB interface after a complete direct check and release.
After a timeout it follows [Bulk-Only Transport §5.3.4](https://www.usb.org/sites/default/files/usbmassbulk_10.pdf#page=16)
through [UEFI USB I/O](https://uefi.org/specs/UEFI/2.10/17_Protocols_USB_Support.html).
It sends a class reset, then clears halt on the bulk input and output
endpoints in that order. A reported command failure needs no reset.
The editor checks the whole notebook again through firmware before
handing it back for the usual boot-file, FAT and sync checks.

Without an offer, the session stays in RAM. The [comparison](../results/KEEP-FILE.md#retrying-a-sync)
includes a lost cache and three mismatches. It cannot establish whether
a real stick retained a write, or recover from a call that never returns.

## Check the restart in one VM

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.active.restart "$out/restart" --accel both
python3 -m unittest tests.test_keep_file_local tests.test_keep_file_restart
```

The [test](active/restart.py) keeps the original QEMU process, OVMF
variable store and both disks. It checks for a guest reset event,
rereads the boot selection and compares the next editor's text,
cursor and writer with an independent reading of the disk. The two
successful resets use **R**. The last boot ends with **P**. Five more
VMs per accelerator inject one fault each on the final check.

The [results](../results/KEEP-FILE.md#two-restarts-in-one-vm) distinguish
firmware startup reads from reads while editing. They also include
the [earlier cuts](#save-without-ending-the-session) and
[retry cases](#retry-a-checkpoint-sync) repeated with the new editor.

## Check where restart goes

The [driver](active/destination.py) starts with a one-time USB choice
in a disposable copy of the OVMF variables. It gives the virtual NVMe a
single [inert EFI program](../boot_cycle/stall.c) that signals entry on
the emulator's debug port and halts. No host drive is exposed to QEMU.
Run from the repository root with the same prerequisites as the window.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.active.destination "$out/after" --accel both
python3 -m bench.keep_file.active.restart "$out/ordinary" --accel both
python3 -m unittest tests.test_keep_file_destination tests.test_keep_file_local
```

To repeat the earlier behavior, use the three Python test files
from `0bea203f` in an archive of `bee208de`. The EFI sources and builders
come from the earlier revision. Keep the same compiler, QEMU and firmware.

```sh
export CLANG=$(python3 -c 'from tools.build_x86 import compiler; print(compiler())')
mkdir "$out/old"
git archive bee208de | tar -x -C "$out/old"
git archive 0bea203f bench/portable_boot/guest.py bench/keep_file/active/destination.py \
  bench/keep_file/active/restart.py | tar -x -C "$out/old"
(cd "$out/old" && python3 -m bench.keep_file.active.destination "$out/before" --control)
```

In each `trial.json`, compare `seed` with `selection` to see the
one-time choice disappear. Check `power.event`, `marker` and the
internal read counts. A reset alone cannot say which loader ran.
The [measurements](../results/KEEP-FILE.md#when-usb-was-a-one-time-choice)
also compare the saved file with `cold.opened` on a separate USB boot.
The [native test](../../tests/native/keep_file_prompt.c) changes the
firmware's answers while the prompt is open and during synchronization.

## Try the recorded disk dimensions

Use the same Linux prerequisites and a new output directory. This
[driver](geometry/__main__.py) takes no disk or image argument. QEMU
sees the [recorded capacity and FAT cluster size](../results/x86-touch/boot-cycle-physical.json)
on the same artificial USB device as in the smaller VM. The two
choosers are compiled separately. Each expects its own partition
length and checks the full device capacity before synchronizing.

```sh
out=$(mktemp -d)
python3 -m bench.keep_file.geometry "$out/large" --accel both
python3 -m unittest tests.test_keep_file_geometry
```

The [disk model](geometry/layout.py) keeps a 40 MiB prefix. All files
fit in that prefix. The rest reads as zeros and any write to it fails
the test. The disk hashes in `trial.json` cover the prefix. Compare
`visits` with `geometry` for the advertised size and tail accesses.
For each run, check `second.sync`, `durable` and `cold.opened`. Each
new VM receives only the bytes that reached the backing file.

Four [damage controls](../results/KEEP-FILE.md#when-only-the-revision-remains)
use copies of a successful save. In `sector.png` the editor can still
verify `sun` against the surviving checkpoint. In `cluster.png` both
checkpoints are blank. The editor shows **Unverified revision copied
to RAM**. The insertion point is at the end of `sun`. You can type and
count, but you cannot save, restart or power off from this state.
Compare `residue.png` and `digest.png` to see the refusals. The file
reader's `lone_revision` checks for this limited recovery separately
from `recover`, which requires a checkpoint for a nonempty file.

To repeat the [earlier refusal](../results/KEEP-FILE.md#two-drafts-in-one-cluster)
on a missing pair of drafts, use the same prerequisites in an archive
of `3e5e8014`.

```sh
export CLANG=$(python3 -c 'from tools.build_x86 import compiler; print(compiler())')
mkdir "$out/previous"
git archive 3e5e8014 | tar -x -C "$out/previous"
(cd "$out/previous" && python3 -m bench.keep_file.geometry "$out/before" --accel both)
```

These controls describe the file format.
A FAT cluster is an allocation unit. Its size says nothing about how
many bytes the physical device might lose together.
