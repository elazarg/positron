# Portable POSITRON

Boot a PC and work locally without pairing it to another computer. Inspect
the hardware the firmware presents, see which inputs actually worked, and
write a short note. The first adapter runs as an x86-64 UEFI application.
The [workspace](desktop.c) contains no firmware calls or laptop profiles.

![Portable POSITRON in an emulated 1280 by 800 display](../../bench/results/portable-boot/v0.13.6/mouse-map.png)

The [input experiment](../../bench/input_lab/README.md) uses a separate
two-file control. On the lab's [development stick](../../bench/dev_cycle/README.md)
the Predator starts its dashboard unless you press **P** at startup.
Other machines start the portable map. Neither the published ZIP nor
the two-file control needs a controller.

## VM copy experiment

Use `./positron world portable --keep-in "$folder"` on Linux to try
the [one-revision preview](../../bench/portable_keep/README.md#try-a-note).
Choose an existing empty folder. The [recorded screens](../../bench/results/WORKSPACE.md#returning-to-the-selected-folder)
show what happens when a different folder appears at the selected path.
Only this option runs v0.13.16-vm. The ordinary launch and kit use v0.13.9.
An [optional read check](../../bench/portable_keep/README.md#require-a-storage-read)
can run an RV64 planner alongside the preview. It requires evidence
of a storage read as well as matching bytes.

## Try it

From the repository root, use Python, Clang and either the project Rust
toolchain or LLD. On Linux with QEMU x86 and OVMF, preview the actual
EFI application without rebooting. Choose one of these commands.

```sh
./positron world portable
./positron world portable --console
```

The first opens a window. Close it to finish. The second uses the
terminal. Press Ctrl-C to exit. Both create a disposable PC with a
read-only USB image, temporary firmware variables, no internal drive
and no network. You see the guest's hardware. Add `--accel kvm` for
hardware acceleration where available.

To create boot files for a real PC, run

```sh
./positron build --platform portable
```

The build uses the [x86 toolchain selection](../../tools/build_x86.py).
It recognizes `clang-21` and `clang`. Where Rust is installed it uses
the project's pinned linker by default. Without Rust it looks for
`lld-link` or `lld-link-21` on the path. Set `CLANG` and `LLD_LINK`
to override the executable paths. The [compiler comparison](../../bench/results/PORTABLE-BOOT.md#building-with-clang-18-and-21)
covers Clang 18 and 21. Use 21 to reproduce the v0.13.6 measurements.
It needs no signing key, radio firmware, paired computer or Git history.
It creates these files under `build/x86/portable/`.

| File | Use |
| --- | --- |
| `positron-portable-v0.13.9.zip` | Copy the contents to a spare, empty FAT32 USB stick. |
| `EFI/BOOT/BOOTX64.EFI` | The portable workspace. Can start on its own. |
| `EFI/BOOT/MOUSE.DRV` | Optional driver for one USB boot mouse or compatible absolute pointer. |
| `positron.img` | A 40 MiB GPT/FAT32 disk image for a virtual machine. |
| `manifest.json` | Source hashes, source count, image readback and kit hash. |

The separate historical laptop handoff embeds v0.13.5. Rebuilding
that receiver requires Git and its original source commit. In a
shallow clone of this repository, fetch the missing revision and
check the input hashes with

```sh
git fetch --no-tags origin e60b056d1d1e3c1dada08628344f1021cfb6095d
python3 -m unittest tests.test_portable_boot.Kit
```

Use a Git checkout for that reproduction. A source archive alone
contains only one version of the workspace.

**If the internal disk must stay out of reach, use the preview above**
or a test PC without an attached internal disk. The portable application
reads its optional files from its own boot volume. It has no file writes.
In a [firmware comparison](../../bench/results/PORTABLE-BOOT.md#firmware-and-disk-activity),
one firmware wrote a variable file to an emulated internal EFI system
partition even with no application present. USB boot alone cannot
guarantee an untouched internal drive.

For a physical trial, use a spare stick. Keep the managed SanDisk intact.
Extract the ZIP at the root of the spare so the path from the volume root
is `EFI/BOOT/BOOTX64.EFI`. Safely eject it. Choose its UEFI entry in the
one-time boot menu on a computer that already accepts unsigned x64
applications. If firmware declines the application, use the emulated
test below. There is no need to change the boot order, security settings
or internal disk.

A successful graphical boot says **POSITRON · PORTABLE / V0.13.9**
and **Ready offline**. A text console shows **THIS COMPUTER**.
No radio or other computer is needed to get past startup.

| Key | Action |
| --- | --- |
| **1–8**, arrows | Inspect a card on the map. **0** clears the selection. |
| **Tab** | Switch between the map and [device list](../../bench/results/portable-boot/v0.13.6/mouse-devices.png). |
| **Arrows**, **PgUp**, **PgDn**, **Home**, **End** | Navigate the device list. |
| **D** | Open [Drivers](../../bench/results/portable-boot/v0.13.6/mouse-drivers.png) from the map or list. **Esc** or **D** returns. |
| **R** | Refresh the map, list or drivers. Keep the view, selection and draft. |
| **Esc** | Open the scratchpad or return to the previous view. |
| **Arrows**, **Home**, **End**, **Backspace**, **Delete** | Move and edit in the scratchpad. **Tab** inserts spaces. |

Click the buttons or cards if a pointer is available. A click requires
a press and release on the same item from the same source. The keyboard
can do all navigation. A pointer alone can inspect the hardware.

**The note lives only in RAM.** It holds up to 4,096 printable ASCII
characters including spaces and line breaks. Typing at capacity has no
effect until you delete something. Esc keeps the note for this session.
Copy anything important before switching to the native dashboard or
powering off. The portable workspace has no save command, network
session, shell or shutdown command.

## Reading the map

| State | Meaning |
| --- | --- |
| Unknown | No usable observation. The hardware may still exist. |
| Reported | Firmware exposed an interface, descriptor or sample. A keyboard service can exist without a physical keyboard. |
| Working | There is evidence in this session, such as a keystroke, pointer motion or the running processor. |

A refresh forgets the earlier input evidence. The new device may be
different. Memory is free conventional memory at sampling time. USB
counts interfaces, so one device can contribute several rows. Under
U-Boot the USB keyboard worked even though the list was empty. The list
holds 128 PCI functions and USB interfaces in total. Failed enumeration,
malformed records and overflow mark it partial. Seeing a network adapter
or a USB Bluetooth interface does not establish a connection.

## Platform boundary

[The model](desktop.h) accepts an inventory and input actions. It owns
navigation, selections, the note and text layout. Two presenters consume
that same state. The [UEFI adapter](../../gate/x86/portable/main.c)
retains boot services. It reads PCI identification and USB descriptors,
checks display geometry and polls input. It has no storage provider,
network traffic, firmware-variable or reset operations. Firmware
itself loads the boot file and can enumerate other disks.

The [driver reader](../../gate/x86/portable/media.c) uses the boot
application's device handle. It opens only `MOUSE.DRV` and `NATIVE.DRV`
under `EFI/BOOT`, read-only. The expected length and digest are part of
the application. The public kit accepts only its own mouse file. The
paired SanDisk uses the same code with an additional fingerprint for
its native file. Keep files from each build together. Firmware still
decides whether to run the checked bytes. A driver runs with the same
authority as the workspace.

The graphical presenter uses the current output at 640 × 360 or larger.
It handles RGB and BGR framebuffers with a row pitch. For other pixel
layouts it can ask firmware to copy pixels. Without usable graphics it
tries the firmware text console, laid out for 80 columns by 25 rows.
With neither output there is no interactive workspace. The application
does not change the display mode or choose an external monitor.

On the [ThinkPad](../../bench/results/PORTABLE-BOOT.md#thinkpad-stick-boot),
keyboard navigation worked even when pointer tracking failed.
Under **D**, **USB mouse · Available** means the driver loaded. **Active**
means it has an interrupt request on a USB interface. On the map, **INPUT SERVICE** means
firmware offers pointer input. **USB BOOT MOUSE** and **USB ABSOLUTE**
show which USB input format the driver chose. **INPUT RECEIVED** records
a report.
Test actual movement and a click separately.

If a USB transfer fails, the driver [tries to restart input](../../bench/results/PORTABLE-BOOT.md#usb-transfer-recovery).
It cancels a press in progress. Release the button and move the pointer
before clicking again. If the driver shows **Available**, press **R**
to retry. You can still use the keyboard and keep editing. A pointer
that goes silent without reporting any error can still appear active.

To [compare pointer behavior](../../bench/results/PORTABLE-BOOT.md#pointer-diversity)
without rebooting, run this from the repository root on a Linux host
with KVM, QEMU, OVMF and the build tools. Use a fresh output directory.

```sh
out=$(mktemp -d)
python3 -m bench.portable_boot.pointers "$out/run"
python3 -m bench.portable_boot.replug > "$out/replug.json"
```

Inspect `runs.json` for the initial label, the label after input and
whether Bluetooth was selected. Two additional profiles use a test EFI
application to supply absolute coordinates. Compare a tap on Processor
with a release at zero in `origin.png`. These test files stay off the
portable stick. The [replug run](../../bench/results/PORTABLE-BOOT.md#usb-pointer-reports-in-v0137)
switches one virtual socket from mouse to tablet and back.

For [a second emulator and a firmware comparison](../../bench/portable_boot/README.md),
use the same ZIP on Bochs and QEMU. Bochs tests text interaction via a
serial console. QEMU tests graphical selection with OVMF and U-Boot.
A separate [Bochs graphics check](../../bench/portable_boot/README.md#bochs-tablet)
compares the kit with a test adapter that reads full tablet coordinates.

Input may come from the firmware keyboard, a relative or absolute
pointer, or one available USB HID pointer. Firmware relative movement uses
the reported counts per millimetre on each axis. If tracking jumps to
the edges, the [development trace](../../bench/dev_cycle/README.md#pointer-trace-on-the-portable-map)
shows the raw movement and the reported scale. The optional driver reads
the device's report description. It can use one mouse report with a
primary button and two absolute axes. If that layout is unavailable,
only an advertised boot mouse can fall back to relative movement.
It leaves existing bindings in place and never resets a port. A firmware notice
of a new USB interface triggers discovery. The mouse binding also asks
for a fresh inventory when it stops. Other changes can require **R**.
Firmware may omit the interfaces or notices. Proprietary touchpads
need a driver that makes their input available.

The adapter uses the UEFI [console protocols](https://uefi.org/specs/UEFI/2.9_A/12_Protocols_Console_Support.html)
and [boot services](https://uefi.org/sites/default/files/resources/UEFI_Spec_Final_2.11.pdf#page=254).
The optional mouse uses [driver binding](https://uefi.org/sites/default/files/resources/UEFI_Spec_2_10_Aug29.pdf#page=409)
so firmware can call Stop and let the driver
[cancel input](https://uefi.org/sites/default/files/resources/UEFI_Spec_Final_2.11.pdf#page=816)
before releasing the interface.
The offsets in [efi.h](../../gate/x86/portable/efi.h) cover the portions of
[PCI I/O](https://github.com/tianocore/edk2/blob/master/MdePkg/Include/Protocol/PciIo.h)
and [USB I/O](https://github.com/tianocore/edk2/blob/master/MdePkg/Include/Protocol/UsbIo.h)
used here.

## Optional laptop package

The [paired v0.13.6 kit](../../gate/x86/touch/README.md) starts at
the portable map after [restoration](../../bench/input_lab/README.md#switch-a-paired-lab-stick).
No countdown, pairing or second computer is needed.
Keep the stick inserted. Press **D** or click **Drivers**. Look for the
[laptop name and available services](../../bench/results/portable-boot/v0.13.6/native-drivers.png).

| What you see | What it means |
| --- | --- |
| USB mouse · Active | The driver has bound a mouse. The map marks the input working after an actual report. |
| USB mouse · Available | The driver loaded and is waiting for a usable free interface. Firmware input may already work. |
| Native dashboard · Available | The [matcher](../../gate/x86/touch/boot/profiles.c) recognized the display, CPU, keyboard service, controller and radio path. |
| No hardware match | The required interfaces were missing, incomplete or ambiguous. Stay local or try **R**. |
| Not installed | This build has no such driver or its file is missing. |
| File check failed | The file length or contents differ from the expected build. |
| Could not start | The file, firmware service or handoff failed. Try **R** with the stick inserted. |

Press **Enter** and then **Y** to open the native dashboard. With a
mouse click **Open dashboard** on the right, then **Confirm switch**
on the left. **Esc** cancels and keeps your work. A refresh also cancels
the pending confirmation. The package rechecks the hardware before
starting the [signed selector](../../bench/BOOT-CYCLE.md).

The native dashboard takes over the machine. **This ends the portable
session and discards its note.** It can run the Bluetooth operator link
and, on the Predator, the native touchpad and wired Logitech drivers.
These services still run together. A failure after native takeover can
leave just the local typing pad. Reboot from the USB stick to return to
portable. The last hardware run used the native v0.13.4 dashboard. The
new portable entry has been tested in guests.

## Reproduce

With QEMU x86 and OVMF installed, try the software-emulated test or omit
`--accel tcg` to run both KVM and TCG.

```sh
python3 -m unittest tests.test_portable_boot
./positron bench portable-boot --accel tcg --screens build/x86/portable/screens
```

To check your built ZIP before using a real stick, install mtools and run
the following from the same checkout and toolchain. The test copies
the three files to temporary FAT32 volumes with and without a partition
table, checks their contents, boots each and exercises the keyboard.
It accepts no physical drive path.

```sh
./positron build --platform portable
./positron bench portable-boot --kit --accel tcg
```

If you already have the project's cached copy of mtools, you can
prefix the second command with `PATH="$PWD/build/dos-dev/mtools/usr/bin:$PATH"`.

For the paired media procedure and the synthetic laptop tests, see
[portable startup on a provisioned stick](../../bench/BOOT-CYCLE.md#portable-startup-on-a-provisioned-stick).
The [boot report](../../bench/results/PORTABLE-BOOT.md) describes the
recorded checks and their limits. The ThinkPad boot is a partial observation.
Non-x86 systems, legacy BIOS, firmware signature acceptance and broader
peripheral compatibility remain unverified.
