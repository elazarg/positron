# One revision over Bluetooth

This is a separate one-boot study for the paired development machines.
The keyboard and draft stay on the Predator. A process on the ThinkPad
offers one empty directory and keeps it open across connections. A
second QEMU guest runs the [RV64 simulator](../readback/README.md#use-the-revision-itself)
to choose and check a fresh read. The [study plan](PLAN.md) separates
what we can demonstrate in a guest from what needs the two laptops.

**Use invented text only. The link is authenticated and unencrypted.**
Anyone able to observe the traffic could learn the confirmed text.
The physical controller accepts only `sun` for this test. It checks the
word after transmission. The ordinary portable kit has no such service.

## Repeat the guest trial

Use a Linux machine with the [readback tools](../readback/README.md#run-it),
the [signed guest prerequisites](../dev_cycle/README.md) and the six Intel
firmware files used by [the radio fixture](../input_radio/README.md).
Choose a disk filesystem that supports direct I/O and charges the reader.
The test makes private temporary subdirectories under `build/`. Override
that parent with `--disk`. It never needs a mounted stick, enrolled keys,
a host Bluetooth connection or a real internal drive in the guest.

```sh
./positron build gate reflex-lab
out=$(mktemp -d)
python3 -m unittest tests.test_keep_radio
python3 -m bench.keep_radio.cuts > "$out/cuts.json"
python3 -m bench.keep_radio.cuts --size 4096 > "$out/long.json"
./positron bench keep-radio "$out/radio"
```

The last command needs a new output directory. It writes `trial.json`
and selected KVM screens. Use `--accel tcg` without KVM, or select
`--case keep`, `lost`, `conflict` or `controller`. For development
`--seconds 2` shortens the default 60-second outages.
The expected observations per accelerator are as follows.

| Case | What to check |
| --- | --- |
| keep | A cut inside ATT leaves typing live. A new directory at the selected name gets no text. After one publication, lose the receipt, keep editing, drop part of a read reply, retire the reader and refuse the old suffix. A fresh read verifies the earlier revision. |
| lost | Lose the write page before it reaches Linux. Leave the result unknown through a second check and the directory empty. |
| conflict | After publication change `sun` to `sin` outside POSITRON. A successful storage read still leads to a conflict. |
| controller | Start at the confirmed dashboard. Stage the exact signed image, reboot once, use the same controller loop as on Linux and return to the dashboard after local exit. |

Each boot checks the consumed slot and the fallback. The simulated USB
can change at startup as the selector clears the trial and firmware
updates the FAT timestamps for that file. Once the editor opens the
whole image must remain identical through return. An independent
writable NVMe fixture must retain its bytes and show no attempted writes
or discards. Firmware can read that disk during boot. We check for
additional reads separately while the user edits.

The fast [cut sweep](cuts.py) compiles the actual C mailbox for Linux.
It interrupts each application command once before delivery and once
before its answer reaches the controller. Each run has a new directory,
a new editor and at most one interruption. The sweep excludes Bluetooth
timing, authentication and the RV64 reader. The guest tests cover those
paths with an emulated USB controller.

The first [implementation](https://github.com/elazarg/positron/commit/f51864f54c9e44df41b23c99da3005507d50d542)
marked a write possible as soon as it prepared a request. To compare
the two versions, run the short sweep in each checkout. Look for
unresolved cases with zero handoffs. The editor now asks its current
worker at the first pull for the selected attachment. The request
buffer holds a 15-byte header. The confirmed text stays with the owner.
For the 4,096-byte sweep a transfer spans 46 pages. A disconnect between
those pages currently ends that attempt even when the controller
received the entire prefix.

## What crosses the link

The one-use parent embeds the editor and reuses the observer's USB, ATT
and authentication code. F6 starts the USB interrupt callback. The
controller checks the running signed image, length, sequence, slot and
role on each connection. This profile accepts an initial identity
request (`0x82`) and revision pages (`0x84`). It has no remote key, cue,
return or boot command. A local double **Esc** discards the draft and
returns to the confirmed dashboard.

* The editor owns a single request, numbered across connections. A poll
  returns status and length. A pull names the attachment and copies at
  most 90 bytes from the pending [folder frame](../portable_keep/service.py).
  The live draft never enters this interface.
* Linux dispatches a complete frame only. Replies arrive in consecutive
  16-byte blocks. The editor checks the request number, attachment,
  revision, read number, length and bytes. A receipt can request a read.
  Only a complete comparison can verify a revision.
* Disconnection discards partial frames. A confirmed request keeps its
  snapshot and selected attachment. Once a write may have reached the
  folder, reconnecting or pressing F5 can only query and read. A new
  service on the same path has a different identity. Restarting the
  controller loses the open attachment.
* The RV64 worker sees lengths and results, never text or a host path.
  A useful read method can survive worker replacement. A partially
  delivered answer cannot supply evidence for the next read.

## Later, on the paired laptops

This path still needs a physical trial. Use the provisioned ThinkPad,
its private installation record, the matching checkout and the dedicated
development SanDisk on the Predator. The [development guide](../dev_cycle/README.md#run-a-cycle)
covers the matching dashboard, signing files, read-only **route** and
**inspect** checks and recovery. Keep the stick inserted. Start from
the confirmed dashboard with other USB accessories disconnected.
Use only a lab where the test text can be public.

The following **start** command writes the inactive trial slot on that
stick and requests one restart. It retains the existing installation,
volume, dashboard and boot checks. It does not change the confirmed
version. Never repeat a start with an uncertain outcome. Inspect the
machine first.

```sh
SAVE="$HOME/.local/share/positron/sandisk-v0.13.6-before-input"
./positron build gate reflex-lab
uv run --no-project --with bleak==3.1.0 python -m bench.keep_radio.controller start --backup "$SAVE"
```

When the scratchpad appears, press **F6**. On the ThinkPad run the
following in the same checkout. Keep the process and directory alive.

```sh
folder=$(mktemp -d "$HOME/positron-radio.XXXXXXXX")
uv run --no-project --with bleak==3.1.0 python -m bench.keep_radio.controller serve --keep-in "$folder" --offline-for 60
```

1. Check the folder shown on the ThinkPad. Type `sun` on the Predator.
   **F2** selects the folder. **F2** again cancels. **F3** confirms.
2. The ThinkPad closes the connection after publication and withholds
   the receipt. While offline add `rise` to the draft. Watch for
   **Earlier revision verified** and **Current edits in RAM** after
   reconnection. F4 replaces the local decision worker. **F5** checks
   again if a read was unavailable. Keep later edits on screen.
3. Once the controller reports verification, independently run
   `cat "$folder/positron-00000001.txt"` on the ThinkPad. Expect only
   `sun`. Record the visible result separately. No controller message
   can establish what appeared on the physical screen.
4. **Esc** twice on the Predator discards the draft. Check that the
   dashboard returns and repeat **inspect**. Keep private keys,
   installation files and session logs off Git.

If the controller exits early, inspect the original directory for a
possible copy. A missing receipt cannot justify another write. Keep
the editor open until you have taken care of the unsaved changes.
