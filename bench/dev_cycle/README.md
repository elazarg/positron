# One trial between two dashboard sessions

The development stick has a permanent way back to the paired operator.
On the Predator it starts the signed selector automatically. Hold **P**
at the two-second prompt for the ordinary portable map. Other machines
start portable. Keep the SanDisk inserted during a session.

The enrolled stick carries [portable v0.13.9](../results/PORTABLE-BOOT.md#usb-transfer-recovery).
It retries failed USB pointer transfers. Release the button, move the
pointer and press **R** if it remains still. This applies to the
portable map. The native dashboard and signed trials own their input.

The confirmed generation 13 dashboard is **v0.13.4** in slot B. The
current builder prepares **v0.13.16-lab** for slot A for one boot.
It [returned to B in two guests](../results/INPUT-LAB.md#which-field-reverses).
The latest [physical input trial](../results/INPUT-RADIO.md#predator-repeat)
used **v0.13.14-lab**. The controller
publishes a signed trial and requests one restart. Before execution the
selector clears the trial record and verifies that it is empty. Returning
from the trial starts B in the same boot. A later boot selects B if the
clear persisted. In the [volatile-cache guest](../results/KEEP-FILE.md)
an abrupt power loss restored the signed header and A ran again.
After an interruption, check what actually booted before issuing a new
request. A trial never becomes confirmed by running it. Its bytes can
remain in the reusable window until overwritten.

The [copy study](../keep_radio/README.md) uses the same one-use slot
for a separate keyboard workspace. It has its own start and folder
commands. Only the Predator keyboard can leave that editor. The
[physical copy](../results/KEEP-RADIO.md#predator-to-thinkpad) used
v0.13.20-link once and returned to the same confirmed B.

This is the [paired development profile](../results/INPUT-RADIO.md#development-cycle).
The [two-file control](../input_lab/README.md) remains the right experiment
when the entire boot must exclude laptop-specific code. Both execute the
same input module. In development the USB selector, Intel Bluetooth
support and laptop dashboard are outside that module. The dashboard
does not continue running underneath it.

## Pointer trace on the portable map

On the development SanDisk, press **T** on the map. The view starts
a fresh observation. It does not include activity from before **T**.
For a touchpad test, leave external pointers disconnected.

1. Sweep one finger diagonally across the pad and lift it.
2. Click once near each corner in reading order, lifting between clicks.
3. Press **Space** to hold the display and photograph the whole screen.
   **R** clears the sample and continues. **Esc** returns to the map.

The [example screen](../results/portable-boot/v0.13.8/development/held.png) uses
invented reports. EFI POSITION shows firmware coordinates before scaling.
Compare them to the firmware bounds below the panels. EFI MOVEMENT shows
signed changes before scaling. **EFI counts/mm X Y** gives the relative
resolution for each axis. Zero means missing or zero. Keep this row in
the photo. Absolute bounds describe a separate interface. On the map,
try a slow diagonal stroke, lift and click Processor, then Bluetooth.
Check that the cursor stays put on lift and each selection matches the
card under it. USB DRIVER reports either relative movement or positions
normalized by the portable driver. Multiple panels can be active for a
single gesture. They identify interfaces, not physical devices.

**Now** is the latest pair. **Nonzero** retains the last pair where at
least one axis was nonzero. **Min** and **Max** include releases. **Distinct**
counts different values on each axis up to ten, with 10+ for more.
**Buttons** shows the current flags. The table pairs primary presses
with releases from the same source, newest first. A held display ignores
new reports. Exiting refreshes the map and retains the scratchpad.
No trace is saved to disk.

### I2C inventory

From Pointer Trace press **I** to inspect the existing firmware records.
**R** rescans, **I** returns to the same trace and **Esc** returns to the
map. While the inventory is open the trace ignores new pointer events.
To collect both observations on a single boot, hold the trace with
**Space**, photograph it, press **I** and photograph the inventory.

The [example screen](../results/portable-boot/trace-v2/inventory.png)
shows a simulated endpoint. Match the **HOST** number across both
tables only within one scan. The upper table uses UEFI host child
relationships and device catalogs. **BOUND** and **EXCLUSIVE** mean an
existing driver or exclusive opener. **CHILD** indicates child handles.
**NO CLAIM** only describes the recorded opens. An unknown address
or missing host means the firmware records could not establish a match.

The lower table lists PCI class 0C80 (other serial bus controllers).
A host number appears only if the PCI function and I²C host share a
handle. **D0** means the PCI function reports full power, **D3hot**
means a low-power state. Neither tells us whether a pad is powered.
Each table shows up to five rows. **PARTIAL** warns of missing or
truncated data. The inventory never sends a pad command or changes
power, ownership or the boot order.

To repeat the [guest experiment](../results/PORTABLE-BOOT.md#touchpad-interrupts-and-firmware-inventory)
with the enrolled development stick, set `USB` and `SAVE` as in the
[refresh guide](#refresh-the-enrolled-sandisk). Run the following from
the repository root with KVM, QEMU, OVMF and the EFI build tools.

```sh
TMP=$(mktemp -d)
python3 -m bench.dev_cycle.trace_test "$TMP/before" --candidate --backup "$SAVE"
python3 -m bench.dev_cycle.trace_test "$TMP/after" --readback "$USB" --backup "$SAVE"
diff -qr "$TMP/before" "$TMP/after"
```

## Run a cycle

Use the paired ThinkPad, its existing provisioning files and signing key.
Use the same private backup directory as at installation. Run from the
repository root with the EFI build toolchain on PATH. Leave the Predator
on the dashboard with the mouse and other USB accessories unplugged.
The USB stick stays connected.

```sh
SAVE="$HOME/.local/share/positron/sandisk-v0.13.6-before-input"
python3 -m bench.dev_cycle.build
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle route
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle inspect
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle start --backup "$SAVE"
```

**route** reads the loaded path and the single active firmware entry.
It reports comparisons and counts, excluding disk identifiers and load
options. **inspect** also checks the USB volume, signed records, reset
method and eligibility for a one-time boot. Neither requests a disk write.
**start** builds the lab from this checkout. It checks the installation
record, running image, inactive slot and boot eligibility again. It writes
the inactive slot on the SanDisk, reads it back and selects the current
firmware entry once. Watch the 15-second countdown. Wait for the controller
to verify the new image digest, slot, sequence and trial cue over the
separate observer connection.

If a command is interrupted, check what is running before sending anything
else. On the input screen use **status**. On the dashboard use **route**
and **inspect**. A pending trial prevents an overwrite. The ordinary
[boot-cycle inspection](../BOOT-CYCLE.md) can also show both slot records
without selecting a boot. Do not treat a countdown or restart receipt
alone as a successful restart.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle status
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle watch --control --reconnects 30
```

## Follow the trial onto the map

**watch** follows the paired trial until interrupted. Without **--control**
it only reads. The optional **--save** takes a new path for private
input frames. The map counters go to the terminal and stay out of the
recording. Use **--details** for raw reports. Keep recordings and terminal
logs on the controller. An ordinary assisted boot uses the
[stand-alone monitor](../input_radio/README.md) instead.

With zero USB mice in the inventory, send **2** from this controller.
Wait for **Plug in one USB mouse** and connect just one standalone USB
boot mouse. A local **W** starts the same wait. **R** cancels. The
[cue guide](../input_lab/README.md#run-it-on-a-pc) covers the task.
**Right and back** and **Down and back** need one local **Enter**
after the whole movement. The controller can observe those prompts.
After a raw USB pass, press **Enter** and click **Processor** on the map.
Leave it selected until the viewer reports Processor. Move the mouse
quickly, click Bluetooth, then press **R** to return to the input menu.
The viewer displays changed map readings after replay and resumes
input frames on refresh. Only a press and release through the inferred input
on the same card can set the last-card field. The map records it after
presenting the selection. The last click remains visible in **status**
after **R** until the next map starts. Keyboard navigation does not earn
a pointer result.

**Reading the map receipt.** With the current trial, `on_map` indicates a
live map. `last_card` is 0 before a click, 1 for Bluetooth, 2 for
Processor. The `map` object counts accepted pointer reports and successful
frames and gives the largest batch. Press and release each end a batch.
The exit field distinguishes **refresh** (R), **input_lost** and
**display_failed**. A receipt can show input and drawing progress even
if the panel looks stale. It cannot verify the pixels on the real screen.
The controller also accepts older receipts that lack this object.

If a read is interrupted, the viewer rechecks the image identity on
reconnection. It can miss clicks during a gap. A changed image stops
the viewer. A cue with an uncertain outcome is never sent again
automatically. Type **quit** when running with **--control**, or press
**Ctrl+C** in read-only mode, before using **status** or **finish**.

The [first physical pass](../results/INPUT-RADIO.md#learning-from-a-physical-mouse)
included a partial screen freeze and an unexpected return to the
dashboard. The [timeout test](../results/INPUT-RADIO.md#long-sessions-and-rapid-movement)
reproduces the reboot in guests. The new host stops the firmware boot
timer before waiting for input. Read the trace before refreshing or
ending the experiment.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle status
uv run --no-project --with bleak==3.1.0 python -m bench.dev_cycle finish
```

**finish** reads the current trial, names the image, trial identifier
and cue in a single authenticated return request, then checks the original
dashboard and consumed slot over the paired link. It can also return from
an unsuccessful trial. Locally press **Esc** in the lab. If a driver is
borrowed, first check its return status. From the map use **R** first.
A stopped radio can be restarted with **B** from the lab. A hung trial
cannot service commands. Power off and select the SanDisk with F12 for
recovery. The selector's **Esc** prompt remains available for the rescue
dashboard.

## Why the firmware path matters

[UEFI boot options](https://uefi.org/specs/UEFI/2.10/03_Boot_Manager.html)
can name the USB controller and port directly or start at a partition.
The latter form omits the socket number. The development companion
compares the entire MBR partition node against the partition actually
loaded over USB and requires the exact removable loader
`\EFI\BOOT\BOOTX64.EFI` and one end node. Bytes after the declared
path list are optional image data. The entry ignores them. The companion
binds the complete option, including those bytes, and BootOrder into the
comparison before selection, after it and just before reset. It never
rewrites BootOrder or creates an option. The older companions continue
to expect their full paths.

The existing maintenance service also checks the live stick, partition,
volume markers and signed slots. Only that stick's reserved file can be
updated. Firmware resolves a short MBR path by disk signature and partition
number. Keep clones disconnected. Firmware can choose arbitrarily if
several drives match. The operator does not inspect Windows storage to
look for duplicates. Firmware itself can enumerate other drives, and boot
failure or removal of the stick can lead to the next firmware boot choice.

## Refresh the enrolled SanDisk

The ThinkPad stages a tested development build for one USB partition.
Its user service listens for desktop mounts. It verifies the USB
by-id link, removable FAT volume, label, filesystem UUID, private
inventory, pairings and signed slot layout before writing. The staged
package freezes the updater and the four permitted files. A later edit
to the checkout cannot change the queued release. Keep the package
private on the controller. It includes local identifiers and checksums.

For an enrolled controller, use the same private backup as above.
The following commands work even while the stick is away. A release
is ready to stage after all ten candidate boots pass. On the ThinkPad
the service checks an already mounted stick on startup or waits for
the next mount. Building the ordinary public ZIP alone does not queue
a release.

```sh
SAVE="$HOME/.local/share/positron/sandisk-v0.13.6-before-input"
TMP=$(mktemp -d)
python3 -m bench.dev_cycle.preview --candidate --backup "$SAVE" --output "$TMP/candidate"
python3 -m bench.dev_cycle.refresh --backup "$SAVE" --checks "$TMP/candidate/checks.json"
systemctl --user restart positron-portable-refresh.service
journalctl --user -u positron-portable-refresh.service -n 5
```

First enrollment requires the paired development profile already on
the mounted SanDisk. On Linux with systemd and Python GIO, set `DEVICE`
to its persistent `/dev/disk/by-id/usb-…-part1` symlink. Run the candidate
command above, then use the following commands in place of the final
three lines. This is a one-time setup for the dedicated controller.

```sh
python3 -m bench.dev_cycle.refresh --backup "$SAVE" --checks "$TMP/candidate/checks.json" --device "$DEVICE"
install -Dm644 bench/dev_cycle/positron-portable-refresh.service "$HOME/.config/systemd/user/positron-portable-refresh.service"
systemctl --user daemon-reload
systemctl --user enable --now positron-portable-refresh.service
```

Wait for a fresh **verified** journal line before ejecting. Set `USB`
to the mount path to verify the actual files and repeat the
[readback tests](../results/PORTABLE-BOOT.md#development-stick-refresh).

```sh
python3 -m bench.dev_cycle.medium check "$USB" "$SAVE"
python3 -m bench.dev_cycle.preview --readback "$USB" --backup "$SAVE" --tablet --output "$TMP/readback"
```

A current installation requires no writes. If a power cut left the
controller's temporary `.input-lab.json.next`, resume with the same
tested package. A new updater locks the private directory before
replacing a partial inventory. Only `.input-lab.json` can identify
the authorized installation. A second writer or a linked temporary
file stops the inventory change. This lock covers the inventory update only.
Run one update at a time. Older staged packages retain their original
updater. Rebuild and stage a tested candidate to pick up the change.

Run `python3 -m unittest tests.test_input_lab.Switch tests.test_dev_cycle.Media`
to exercise interrupted updates and restoration in disposable folders.
These tests do not simulate a power failure inside a physical FAT drive.

Only the portable mouse driver, guide, checksum list and EFI entry
are eligible for replacement,
in that order. The entry is last. A pending trial or an unexpected
change stops the update. If interrupted between file replacements,
reconnect the same stick with the same staged package to resume.
The four files do not change atomically as a group. Do not boot a
partially updated volume. For a refused change, inspect the journal
and keep the private backup. To suspend automatic updates or before
restoring the old profile, run
`systemctl --user disable --now positron-portable-refresh.service`.

## Prepare or restore the stick

This installer is specific to the existing paired lab SanDisk. It expects
the [assisted files](../input_radio/README.md), the original v0.13.6
backup and both private pairings on the ThinkPad. Its one-time setup
installs the current startup program, mouse driver and guide, restores the signed selector and
preserves both original confirmed images. Use a fresh output directory
for each rehearsal. Set `USB` to the mounted POSITRON SanDisk on the
controller and `SAVE` as above. Do not point this at a system volume.

```sh
TMP=$(mktemp -d)
python3 -m bench.dev_cycle.preview --preview "$USB" --backup "$SAVE" --output "$TMP/preview"
python3 -m bench.dev_cycle.medium install "$USB" "$SAVE"
python3 -m bench.dev_cycle.medium check "$USB" "$SAVE"
python3 -m bench.dev_cycle.preview --readback "$USB" --backup "$SAVE" --output "$TMP/readback"
sync -f "$USB"
```

Safely unmount the volume before moving it. Choose the UEFI SanDisk
with **F12** on the Predator. Leave it in the same socket. Run later
trials from the controller without remounting the volume there.

To restore the original paired files, return the stick to the controller
and use the same private backup. A consumed trial can leave bytes in the
reusable A window. The restore checks for an empty A record and unchanged
B, header, footer and surrounding files, or accepts the original unmodified
slots. An outstanding trial, new confirmation or unrelated edit stops it.
The original backup never contains the observer key.

```sh
python3 -m bench.dev_cycle.medium check "$USB" "$SAVE"
python3 -m bench.dev_cycle.medium restore "$USB" "$SAVE"
sync -f "$USB"
```

## Rehearse without the laptops

Use the [boot cycle prerequisites](../BOOT-CYCLE.md). These commands
create disposable disks, firmware variables and test pairings. The first
checks five startup cases per accelerator. The second exercises the USB
update, guest reset, hotplug, input replay, map click and return. It
constructs a short firmware path with six bytes of optional data.
Add `--full-path` to exercise the original full-path form.

```sh
python3 -m unittest tests.test_dev_cycle tests.test_boot_cycle tests.test_input_lab tests.test_input_monitor tests.test_input_radio
python3 -m bench.dev_cycle.preview --accel both --output build/dev-preview
python3 -m bench.dev_cycle.rehearse --accel both --output build/dev-cycle
python3 -m bench.input_lab.monitor --frames build/dev-cycle/kvm/plug.frames --details
```

The extended checks use the same disposable disks. The full-path
rehearsal deliberately drops one read after insertion. The controller
can reconnect to read a frame. It never retries an uncertain command.
The motion check sends 512 relative steps between two card clicks.
The default idle check disconnects the central and waits 315 seconds
per guest before reconnecting and asking the lab to finish.

```sh
TMP=$(mktemp -d)
python3 -m bench.dev_cycle.rehearse --full-path --drop-read --output "$TMP/reconnect"
python3 -m bench.dev_cycle.rehearse --drop-map-read --output "$TMP/watch"
python3 -m bench.dev_cycle.rehearse --full-path --drop-read --drop-map-read --output "$TMP/watch-full"
python3 -m bench.dev_cycle.dwell --motion --seconds 2 --output "$TMP/motion"
python3 -m bench.dev_cycle.dwell --output "$TMP/dwell"
```

The [viewer rehearsal](../results/INPUT-RADIO.md#following-the-map-live)
drops the read after the Processor click. It checks that the viewer
recovers the card through a fresh connection and follows **R** back
to the menu before requesting a return to the dashboard.

For a paired control, rebuild the earlier source with the same toolchain.
The harness checks the entire earlier build manifest before booting.
It records an unexpected reset or missed second click in the reference
run. The current image must remain available and pass both clicks.

```sh
mkdir "$TMP/old"
git archive 07511d5b | tar -x -C "$TMP/old"
python3 -m bench.dev_cycle.dwell --reference "$TMP/old" --motion --seconds 2 --output "$TMP/motion-control"
python3 -m bench.dev_cycle.dwell --reference "$TMP/old" --output "$TMP/dwell-control"
python3 -m bench.dev_cycle.display --reference "$TMP/old" --output "$TMP/display"
```

The last command removes the simulated USB radio from each guest while
Processor is selected. It checks the change in the USB device list,
compares screen rows before and after removal, clicks Bluetooth and
presses **R**. It needs no radio or physical input on the host.
