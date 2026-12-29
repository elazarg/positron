# The first contact with a pointer

**Question.** Can a fresh portable POSITRON session turn one unidentified
stream of pointing reports into working input? The first physical target
is the built-in pad on the Predator. The [first physical attempts](../results/INPUT-LAB.md#observing-the-predator)
stopped before raw reports reached the learner. **v0.13.8-lab** added a
[monitor](MONITOR.md) to distinguish an unavailable source from a wrong
assignment. The [ordinary portable build](../../worlds/portable/README.md)
is separate from the study.

**v0.13.16-lab** is the two-file control for the
[Bluetooth experiment](../input_radio/README.md). A separate parent
application supplies the optional radio. These instructions describe
the control. The [assisted physical trials](../results/INPUT-RADIO.md#on-the-predator)
identified two access failures and five silent trials. The new
[mouse handoff](#borrow-a-usb-mouse) tests one way to get past a
refused open. The screenshot below shows the earlier menu.

The [panel](../results/INPUT-LAB.md#the-panel-renders-the-trace)
can ask for a [return stroke](../results/INPUT-LAB.md#which-field-reverses)
if more than one field could be the same axis. Its QR trace records
the surviving candidates. Use the current monitor and keep the
application and `MOUSE.DRV` from one ZIP together. This revision has
only guest and native test results.

The [development stick](../dev_cycle/README.md) runs the same input
module in a one-use trial. It has separate dashboard and radio support.
On that stick **Esc** returns to the dashboard. Use the development
guide for startup, return, recovery and restoration.

## Run it on a PC

Leave external pointing devices unplugged. Choose the UEFI stick in
the one-time boot menu (**F12** on the lab laptops). Leave the stick in.
Look for **INPUT LAB / V0.13.16-LAB**. A regular map without the lab means
the experiment did not start. Open **D** to check the module status. The
lab needs a keyboard and a working graphics service. It has no pairing,
network or automatic handoff to a laptop dashboard.

![Input choices in QEMU with a USB mouse](../results/input-lab/v0.13.8/menu.png)

1. Photograph the first screen. Use **I** to see firmware records.
   Press it again to page through them and return. A reported interface
   can still be silent.
   Press **1** for the raw touchpad. Record unavailable, multiple matches
   or busy as an access result. In those cases the pad inference is untested.
   **T** opens a live trace, including the last operation and EFI status.
   **T** returns to the task. If only one QR frame is shown, a photo
   with the square in focus is sufficient for the ThinkPad monitor.
   Capture the result before pressing **R** or choosing another source.
2. If a trial opens, follow **one prompt at a time**. Rest, move right,
   then move down. Use one long straight stroke per direction. Stop
   before pressing **Enter** after each prompt. If asked for **Right
   and back** or **Down and back**, make one long stroke out and one
   straight back, then press **Enter on this PC** once. Wait for **Click
   twice** before using the primary button. If asked, hold the button
   for two seconds and release. There is no wall-clock deadline.
   Each cue permits 8,192 reports and the trial permits 65,536 in total.
3. After the assignment freezes, move left, then up. At the target move
   the dot into the box and press and release inside. The target runs
   without an Enter press. Photograph **Check passed** or **No assignment**.
   Record the source, report counts and any extra cue or error.
4. After success, press **Enter** and try selecting **Processor** on the
   map using only that device. Record this separately. The ordinary map
   accepts firmware events too. It cannot attribute a selection on its own.
   **Esc** in the lab cancels and opens the map. A borrowed mouse gets
   a return result first. **R** on the map starts discovery over.
   It preserves the scratchpad.
5. Try **3** and **4** with the external mouse still disconnected if the
   firmware reports those controls. For a separate USB control, attach
   just one mouse, press **R**, then **2**. A USB or firmware pass cannot
   count as a raw touchpad pass. Keep the first attempt even when retrying.

The lab uses RAM. Powering off loses all observations and the note
unless the trace has already reached an outside observer. The optional
USB observer requires a dedicated physical link and local activation.
It cannot operate the map. It is independent of the mouse under test.
The application only reads a pinned file on its own volume. Firmware
can independently [access other disks](../results/PORTABLE-BOOT.md#firmware-and-disk-activity).
Use a diskless machine or the guest for a hard storage exclusion.

## Plug in a mouse during the trial

Unplug all USB mice, press **R**, then **W**. At **Plug in one USB mouse**,
attach a single standalone boot mouse. The lab registers a UEFI binding
for this insertion. It checks the interface again after enumeration.
**R** cancels the wait. If it expires, press **W** again. If firmware
already owns the mouse the lab cannot take it by this route.

Follow the prompts from REST. **T** distinguishes an open from the
first delivered report. On a new plug the lab requests
[asynchronous USB interrupt transfers](https://uefi.org/specs/UEFI/2.9_A/17_Protocols_USB_Support.html).
If registration fails it tries synchronous polling. A delivery error
after a successful registration invalidates the trial. On the Predator
the [polling trial](../results/INPUT-RADIO.md#development-cycle) stopped
at its first read and the [callback trial](../results/INPUT-RADIO.md#learning-from-a-physical-mouse)
passed through a real map click. Those physical trials used the
development profile.

## Borrow a USB mouse

1. Attach just one standalone USB boot mouse with the stick. Choose
   **2**. An available mouse goes straight to the first cue. If the
   interface is already in use, read the status at the bottom. Save
   that observation before starting a different trial.
2. Only if **H Borrow this mouse** appears, press **H** locally to ask
   firmware to stop the current mouse driver. The lab then tries
   synchronous interrupt reads with a 20 ms timeout. To try callbacks
   instead, choose **J** at the same offer in a separate trial.
   **T** shows the actual path taken. Leave the mouse connected.
3. Follow the prompts above. Before resetting, save the verdict.
   **R** or **Esc** in the lab returns the mouse and shows the result.
   **Enter** after a pass keeps the mouse for the map. Use **R** there
   to return it. **Original mouse driver restored** means firmware
   shows the previous owner again. Test movement separately.
4. If the return is unconfirmed or the lab stops responding, power
   off before the next trial. A firmware call can hang. The original
   driver may be unavailable until reboot.

![The local choice after a refused open in QEMU](../results/input-radio/v0.13.11/offer.png)

The [handoff](handoff.c) checks the current [USB configuration](https://uefi.org/specs/UEFI/2.10/17_Protocols_USB_Support.html),
interface and endpoint. It requires a single interface, one interrupt
input, one ordinary driver on USB I/O, no exclusive open and no recorded
child controllers on this handle. It checks again at the keypress.
Only this mouse handle and the recorded driver are named in the
[disconnect request](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html).
There is no port reset or request to stop a parent, hub or storage
driver. Firmware can consider other drivers during nonrecursive
reconnection. The lab checks who actually owns the interface afterward.
Matching handles and descriptors cannot prove physical identity.

## What the choices measure

| Key | What provides input | What the module knows before calibration |
| --- | --- | --- |
| 1 | A single touchpad application collection through [HID I/O](https://github.com/microsoft/mu_plus/blob/release/202511/HidPkg/Include/Protocol/HidIo.h) | Collection type, report framing, variable field boundaries, signedness and relative flags. Individual usage labels are hidden. |
| 2 | One available USB HID boot mouse through firmware USB I/O | Boot-capable interface class and the first packet length. Try every signed byte for motion and every bit for a switch. |
| 3 | UEFI Simple Pointer | Firmware has decoded X, Y and left button. It can combine devices. |
| 4 | UEFI Absolute Pointer | Firmware supplies coordinates, ranges and button flags. The control scales coordinates to 0–4095. |

A generic [I²C I/O](https://uefi.org/specs/PI/1.8A/V5_I2C_Protocol_Stack.html)
handle identifies an endpoint through platform-specific information.
On **I**, the [inventory](metadata.c) matches GUID, index and revision
against up to 32 firmware catalogs. It shows a single advertised address
only for a unique match in the records it could read. Check the partial
flag before drawing conclusions. The PCI node is a routing hint.
The lab sends no I²C requests, guesses no
addresses and performs no mode switch to enable raw contacts. HID I/O is
an optional firmware protocol. A working pad in another OS may have no
usable route here. A raw HID result identifies a collection. The transport
and physical device still require independent identification.

[Layout discovery](layout.c) accepts a bounded subset of [HID short
items](https://www.usb.org/sites/default/files/hid1_11.pdf). It needs a
single touchpad input report, at most 64 bytes including the ID, and at
most 80 candidate fields of 1–16 bits. Other report IDs are ignored.
The USB alternative requires a boot mouse with one interrupt IN
endpoint and stable reports of 3–8 bytes. It [listens](source.c) in the
existing protocol. If asynchronous interrupt setup fails, it tries a
synchronous read with a 4 ms timeout. Selecting **2** alone leaves
an existing driver in place. **BOUND** describes the driver recorded
before the attempt, even after a successful handoff. Check the operation
and EFI status together.

The decoded controls check up to 32 services with
[firmware input events](https://uefi.org/specs/UEFI/2.10/12_Protocols_Console_Support.html).
Each attempt sticks to the first one that delivers a change. Absolute
coordinates need an initial baseline. Try one physical pointer at a time.
A console that combines devices can still obscure which moved.

The [rule](learn.c) seeks selective motion with a consistent direction
and a separate switch that stayed quiet during movement. There is no
training corpus or stored calibration. If motion is ambiguous, try the
axis with more candidates first, with at most one return stroke per
axis. A missing or ambiguous click gets one different cue. A change
of packet size, overrun or source loss
invalidates the attempt. The baseline firmware services already know the
fields and remain in charge on returning to the map. Only the raw paths
can deliver a newly inferred mapping to the workspace.

## Reproduce

Use the [portable prerequisites](../../worlds/portable/README.md#try-it).
From the repository root, the following work with disposable files.
Choose a new output directory on each run. Use `--accel tcg` for a
single accelerator without KVM. The USB peer exercise needs QEMU
with `usb-redir`. Reading the emulated display uses no camera packages.

```sh
python3 -m bench.input_lab.build
python3 -m unittest tests.test_input_lab tests.test_input_monitor tests.test_input_sweeps
python3 -m bench.input_lab.run --output build/input-guest
python3 -m bench.input_lab.sweeps build/input-sweeps
```

The last command needs local Git history through `3d2c7904`. It
rebuilds the previous control using only its listed inputs and checks
the individual source hashes. The same simulated pad drives both
versions. See [the replay](MONITOR.md#read-a-recording-on-the-thinkpad)
for the individual reports and decisions.

The [builder](build.py) puts the two-file ZIP, manifest and guest image
under `build/x86/input-lab/`. Use the two files from the ZIP together
on a spare empty FAT32 volume. The module has the standard name
`EFI/BOOT/MOUSE.DRV`. The ordinary portable mouse driver cannot substitute
for it. The [emulated touchpad](fixture.c) and
[restartable driver](fixture_mouse.c) are confined to disposable
guest images. Never copy those test images onto the stick.

### Check a mixed pair

Use the pinned toolchain and Clang 21. The harness checks the complete
v0.13.14-lab manifest before trying the previous driver with the new
workspace and the new driver with the previous workspace on disposable
guest disks. Each should show **File check failed** under Drivers and
still accept `ok` in the scratchpad.

```sh
tmp=$(mktemp -d)
mkdir "$tmp/old"
git archive 077cebf5 | tar -x -C "$tmp/old"
python3 -m bench.input_lab.run --mix-with "$tmp/old" --output "$tmp/mixed"
python3 -m unittest tests.test_input_radio.PanelEvidence
```

## Switch a paired lab stick

For the existing paired v0.13.6 kit only, the [file switch](volume.py)
requires a mounted, writable removable USB FAT volume labeled
`POSITRON`. Set `USB` to its actual mount point and `SAVE` to a new
private directory on the controller outside the checkout. The backup
contains private pairing material. Keep it local, outside Git and off
the test medium. The example installation replaces the paired files,
including both update slots. Skip installation if the lab is already on
the stick.

```sh
python3 -m bench.input_lab.volume install "$USB" "$SAVE"
python3 -m bench.input_lab.run --readback "$USB" --output build/input-copy
```

The switch compares all 16 POSITRON files with the private copy before
writing. It leaves Windows volume metadata alone. The readback command
checks the two files against a fresh build and reboots their contents in
emulation. Safely eject before moving the stick.

To replace an installed study with the current version, use **update**
instead of installing again. The full previous study, the FAT
identifier and all 16 original file hashes must match the private record.
The command saves both sets of study hashes before replacing either
file. It retires the old study hashes after verifying the new media.
This keeps the original paired files available across lab revisions.

```sh
python3 -m bench.input_lab.volume update "$USB" "$SAVE"
python3 -m bench.input_lab.run --readback "$USB" --output build/input-updated
```

To restore the previous paired files, remount that same volume on the
controller and use the same private backup. This also covers a partially
completed switch where each surviving file matches a known
original, installed or pending file. Other changes stop restoration. An abrupt power loss may require
filesystem recovery. The backup preserves file bytes. FAT allocation and disk sectors can change.

```sh
python3 -m bench.input_lab.volume restore "$USB" "$SAVE"
```

Restoration does not rebuild any image. It verifies the saved bytes,
volume identity and final direct readback. The signed slots and the
[dashboard guide](../BOOT-CYCLE.md) apply again after restoration.
