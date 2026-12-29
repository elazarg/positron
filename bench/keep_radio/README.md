# One revision over Bluetooth

This is a separate one-boot study for the paired development machines.
The keyboard and draft stay on the Predator. A process on the ThinkPad
offers one empty directory and keeps it open across connections. A
second QEMU guest runs the [RV64 simulator](../readback/README.md#use-the-revision-itself)
to choose and check a fresh read. In the [physical trial](../results/KEEP-RADIO.md#predator-to-thinkpad)
the ThinkPad kept `sun` while the owner saw `sunrise` on the Predator.
The [study plan](PLAN.md) and [guest recordings](../results/KEEP-RADIO.md)
cover additional faults under KVM and TCG.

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
python3 -m unittest tests.test_keep_radio_evidence
python3 -m bench.keep_radio.cuts > "$out/cuts.json"
python3 -m bench.keep_radio.cuts --size 4096 > "$out/long.json"
python3 -m bench.keep_radio.score "$out/cuts.json"
python3 -m bench.keep_radio.score "$out/long.json"
./positron bench keep-radio "$out/radio"
./positron bench keep-radio "$out/plain" --case controller --seconds 0
./positron bench keep-radio "$out/teardown" --case teardown
./positron bench keep-radio "$out/read" --case read-error --seconds 0
./positron bench keep-radio "$out/combined" --case read-error
```

The guest commands each need a new output directory. Each writes
`trial.json`. The full run includes selected KVM screens.
Use `--accel tcg` without KVM, or select
`--case keep`, `lost`, `conflict`, `prefix` or `controller`. The separate
`teardown` case requires a positive pause. The optional `read-error`
case exercises the F5 procedure with or without a disconnect. For development
`--seconds 2` shortens the default 60-second outages.
The expected observations per accelerator are as follows.

| Case | What to check |
| --- | --- |
| keep | A cut inside ATT leaves typing live. A new directory at the selected name gets no text. After one publication, lose the receipt, keep editing, drop part of a read reply, retire the reader and refuse the old suffix. A fresh read verifies the earlier revision. |
| lost | Lose the write page before it reaches Linux. Type `rise`. Check that the same service rules out a write, rechecks the folder and receives only the original `sun`. Verify one publication. |
| conflict | After publication change `sun` to `sin` outside POSITRON. A successful storage read still leads to a conflict. |
| prefix | Interrupt a 96-byte note after the first 90 bytes of the write frame. Edit offline, change workers, reconnect and send the last 21 bytes. Reopen the 96-byte revision. |
| controller | Start at the confirmed dashboard, stage the signed image and reboot once. During an outage fail 14 consecutive scan attempts before reconnecting. Check the fallback after local exit. With `--seconds 0` skip the outage and failed scans. |
| teardown | Refuse to disconnect after publication. Type `rise` while the link is still up and the receipt is missing. Close on reconnection and verify under a new session. Lose confirmation of the final close. |
| read-error | Return `EIO` in place of the first storage transfer. Check the draft, confirmed bytes and F5 prompt on screen. Press F5 and require a fresh read on the same connection, one publication and an independent match. |

Compare the [two recorded outcomes](../results/KEEP-RADIO.md#when-closing-the-link-fails).
The controller can complete the copy in either case. Only a confirmed
disconnect tests an actual loss of the link.

For the [F5 comparison](PLAN.md#what-can-f5-settle-after-a-failed-read)
inspect `runs[].attempts` in each `trial.json`. The first attempt must
withhold the result. The second must use a new storage read. Compare
`read-error.png` with `after-f5.png` for the KVM screen transitions.
The error comes from the guest test harness at the transfer boundary.
This does not damage or disconnect the host disk.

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
The `Recovery` regression test repeats the sweep on the actual exchanges
that follow each cut, replacing the local decision worker on each loss.
It covers one-, two- and three-page writes.

The first [implementation](https://github.com/elazarg/positron/commit/f51864f54c9e44df41b23c99da3005507d50d542)
marked a write possible as soon as it prepared a request. To compare
that version and the [first handoff](https://github.com/elazarg/positron/commit/a14ef828b60e741142d5ddf08edb97b54337447b),
run the short sweep in each checkout. Look for
unresolved cases with zero handoffs. The editor now asks its current
worker at the first pull for the selected attachment. The request
buffer holds a 15-byte header. The confirmed text stays with the owner.

The [checker](score.py) derives the exchanges from the request and
response sizes. It predicts each outcome, including the number of reads
and the write bytes handed out. Use `--policy prepare` for the original
three-byte sweep, `--policy handoff` for the second implementation and
`--policy resume` for `60f21e07`. The default, `recheck`, expects the
editor to recover from every single cut with the same service. After
losing a page, count a second frame only after a negative answer from
that service. A frame start and a filesystem write are separate counts.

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
* During a write the editor retains its snapshot and the next unsent
  offset. Only the same live service can retain the received prefix.
  On reconnection a poll with flag 4 reports that offset in the reply
  cursor field. The service compares turn, attachment, length and offset.
  Its first pull includes `NEXT` and the little-endian CRC32 of the
  prefix, including the header. The editor checks the buffer against
  its snapshot before releasing the next page. Authentication still
  comes from the existing radio protocol. Within a frame the cursor
  only advances.
* A gap abandons the frame. On a new numbered read, only the same
  live service can answer `U`, meaning it never called `put`. The editor
  checks the turn, binding, slot, revision and read number. It invalidates
  the old offer, queries the folder again and can start a new frame
  with the frozen bytes if the slot is still free. Bytes may cross the
  radio again. The service spends its one publication attempt **before**
  entering `put`, even when that call raises an exception.
* A failed read (`N`), an empty directory and a missing receipt cannot
  substitute for `U`. After a receipt or a reported read failure the
  editor rejects a contradictory `U`. Disconnection discards partial
  answers. Restarting the service loses the attachment even when the
  path is unchanged.
* The RV64 worker sees lengths and results, never text or a host path.
  A useful read method can survive worker replacement. A partially
  delivered answer cannot supply evidence for the next read.

## On the paired laptops

To repeat the [30 December trial](../results/KEEP-RADIO.md#predator-to-thinkpad),
use the provisioned ThinkPad,
its private installation record, the matching checkout and the dedicated
development SanDisk on the Predator. The [development guide](../dev_cycle/README.md#run-a-cycle)
covers the matching dashboard, signing files, read-only **route** and
**inspect** checks and recovery. Keep the stick inserted. Start from
the confirmed dashboard with other USB accessories disconnected.
Use only a lab where the test text can be public.

Before moving the stick you can test the storage path with disposable
files under your home directory, a simulated radio and temporary keys.
Choose a new output directory. Neither command contacts a physical radio.

```sh
./positron build gate reflex-lab
out=$(mktemp -d)
./positron bench keep-radio "$out/controller" --case controller --disk "$HOME"
```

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
The controller retries link failures until completion or **Ctrl-C**.
It authenticates the trial again on every connection. An identity
mismatch still stops the test. If the folder cannot be inspected, keep
the original directory open and press **F5** when it is available.

```sh
folder=$(mktemp -d "$HOME/positron-radio.XXXXXXXX")
uv run --no-project --with bleak==3.1.0 python -m bench.keep_radio.controller serve --keep-in "$folder" --offline-for 60
```

1. Check the folder shown on the ThinkPad. Type `sun` on the Predator.
   **F2** selects the folder. **F2** again cancels. **F3** confirms.
2. The ThinkPad requests disconnection after publication and withholds
   the receipt. During the pause add `rise` to the draft. Watch for
   **Earlier revision verified** and **Current edits in RAM** after
   reconnection. F4 replaces the local decision worker. Keep later
   edits on screen. If the ThinkPad asks for [a fresh check](../results/KEEP-RADIO.md#when-the-first-read-fails),
   press **F5** on the Predator to request another read on the current
   connection. Keep the same controller running.
   **Bluetooth disconnect unconfirmed** means the link may still be
   up. The controller waits just as long and retries the close before
   connecting again. Record this separately from an observed outage.
   A warning after verification applies to the final disconnect only.
3. Look for **two** ThinkPad messages. First the editor reports
   verification of revision 1. Then a [separate process](verify.py)
   must find only revision 1 containing `sun` in the selected folder.
   If that check fails, keep the draft open and inspect the folder.
   Record the Predator text and status separately. No ThinkPad message
   establishes what appeared on the physical screen.
4. **Esc** twice on the Predator discards the draft. Check that the
   dashboard returns and repeat **inspect**. Keep private keys,
   installation files and session logs off Git.

If the controller exits early, inspect the original directory for a
possible copy. A missing receipt cannot justify another write. Keep
the editor open until you have taken care of the unsaved changes.

### What the second process checks

The service holds its original directory open. The child gets the path
and expected device and inode. It opens the directory by name, checks
that identity and looks for exactly one entry, `positron-00000001.txt`.
It requires a regular file with exactly three bytes and compares them
with `sun`. It checks the file and directory identities and change times
again. A second folder with the same name and text could pass a simple
`cat` check. It cannot pass this one while the original folder is held.

This is an independent observation at a later time. It can fail after
a successful editor check. It cannot publish, prove who wrote the file
or guarantee survival through power loss. The KVM and TCG controller
cases run the same check. To try the replacement, extra entry, changed
bytes and missing reader cases without a guest, run
`python3 -m unittest tests.test_keep_radio.IndependentCheck`.

The [BlueZ backend](https://github.com/hbldh/bleak/blob/v3.1.0/bleak/backends/bluezdbus/client.py#L378-L390)
can lose its own connection before it knows whether the peripheral
disconnected. Run `python3 -m unittest tests.test_x86_ble.ProtocolTests tests.test_keep_radio.Mailbox`
to exercise the error paths, including a failed close during cancellation
or rejection of the wrong trial. These tests need no radio.
