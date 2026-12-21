# Portable POSITRON

Boot a PC and work locally without pairing it to another computer. Inspect
the hardware the firmware presents, see which inputs actually worked, and
write a short note. The first adapter runs as an x86-64 UEFI application.
The [workspace](desktop.c) contains no firmware calls or laptop profiles.

![Portable POSITRON in an emulated 1280 by 800 display](../../bench/results/portable-boot/mouse-map.png)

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
to override the executable paths.
It needs no signing key, radio firmware, paired computer or Git history.
It creates these files under `build/x86/portable/`.

| File | Use |
| --- | --- |
| `positron-portable-v0.13.5.zip` | Copy the contents to a spare, empty FAT32 USB stick. |
| `EFI/BOOT/BOOTX64.EFI` | The standalone boot application in the ZIP. |
| `positron.img` | A 40 MiB GPT/FAT32 disk image for a virtual machine. |
| `manifest.json` | Source hashes, source count, image readback and kit hash. |

**If the internal disk must stay out of reach, use the preview above**
or a test PC without an attached internal disk. The application has no
disk operations. In a [firmware comparison](../../bench/results/PORTABLE-BOOT.md#firmware-and-disk-activity),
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

A successful graphical boot says **POSITRON · PORTABLE / V0.13.5**
and **Ready offline**. A text console shows **THIS COMPUTER**.
No radio or other computer is needed to get past startup.

| Key | Action |
| --- | --- |
| **1–8**, arrows | Inspect a card on the map. **0** clears the selection. |
| **Tab** | Switch between the map and [device list](../../bench/results/portable-boot/mouse-devices.png). |
| **Arrows**, **PgUp**, **PgDn**, **Home**, **End** | Navigate the device list. |
| **R** | Take a new sample on the map or list. Keep the view, selection and draft. |
| **Esc** | Open the scratchpad or return to the previous view. |
| **Arrows**, **Home**, **End**, **Backspace**, **Delete** | Move and edit in the scratchpad. **Tab** inserts spaces. |

Click the buttons or cards if a pointer is available. A click requires
a press and release on the same item from the same source. The keyboard
can do all navigation. A pointer alone can inspect the hardware.

**The note lives only in RAM.** It holds up to 4,096 printable ASCII
characters including spaces and line breaks. Typing at capacity has no
effect until you delete something. Esc keeps the note for this session.
Copy anything important before powering off. The standalone application
has no file service, network session, shell or shutdown command.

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
checks display geometry and polls input. It has no storage, network
traffic, firmware-variable or reset operations. Firmware itself loads
the boot file and can enumerate other disks.

The graphical presenter uses the current output at 640 × 360 or larger.
It handles RGB and BGR framebuffers with a row pitch. For other pixel
layouts it can ask firmware to copy pixels. Without usable graphics it
tries the firmware text console, laid out for 80 columns by 25 rows.
With neither output there is no interactive workspace. The application
does not change the display mode or choose an external monitor.

Input may come from the firmware keyboard, a relative or absolute
pointer, or one available USB HID boot mouse. The optional mouse path
checks the interface and endpoint before requesting boot protocol. It
respects an existing driver and never resets a port. A firmware notice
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

Only the [managed build](../../bench/BOOT-CYCLE.md) adds a
[profile matcher](../../gate/x86/touch/boot/profiles.c). It runs the
portable application first. A match offers **Space** to stay portable
or **Enter** to start the laptop dashboard immediately. After three
seconds the laptop dashboard starts automatically. The earlier **Esc**
prompt belongs to the USB selector and chooses the old rescue image.

An unmatched machine stays in the portable workspace. A failure after
a matched machine leaves firmware boot services has a smaller recovery
path. The local pad accepts keyboard input when the native keyboard
works. Restart and choose Space at the laptop prompt for the full
workspace. The [dedicated SanDisk](../../gate/x86/touch/README.md)
last ran v0.13.4 on hardware. These choices first appear in v0.13.5.

## Reproduce

With QEMU x86 and OVMF installed, try the software-emulated test or omit
`--accel tcg` to run both KVM and TCG.

```sh
python3 -m unittest tests.test_portable_boot
./positron bench portable-boot --accel tcg --screens build/x86/portable/screens
```

To check your built ZIP before using a real stick, install mtools and run
the following from the same checkout and toolchain. The test copies
the two files to temporary FAT32 volumes with and without a partition
table, checks their contents, boots each and exercises the keyboard.
It accepts no physical drive path.

```sh
./positron build --platform portable
./positron bench portable-boot --kit --accel tcg
```

If you already have the project's cached copy of mtools, you can
prefix the second command with `PATH="$PWD/build/dos-dev/mtools/usr/bin:$PATH"`.

The [boot report](../../bench/results/PORTABLE-BOOT.md) describes the
recorded checks and their limits. Physical boot, non-x86 systems, legacy
BIOS, firmware signature acceptance and real peripheral compatibility
remain unverified.
