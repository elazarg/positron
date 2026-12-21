# Updating the Predator from the ThinkPad

**20 December 2026.** The [physical run](results/BOOT-CYCLE.md)
installed **v0.13.4** on the SanDisk without moving it. The owner watched
the restart. The ThinkPad reconnected over Bluetooth and confirmed the
image in slot B. The previous working copy remains in A. Both use the
generation 13 dashboard protocol. The version on the screen identifies
the release. The protocol generation identifies the commands it understands.

**21 December 2026.** The new `update` and `cycle` target is the optional
[v0.13.5 package](results/PORTABLE-BOOT.md#optional-laptop-package).
The last physical installation remains v0.13.4. The standalone
[portable ZIP](../worlds/portable/README.md) is for spare media.
It cannot replace a managed update slot.

In v0.13.5, leave the laptop prompt alone for three seconds or press
Enter to let the native dashboard start. Space requests a local-only
session. The same local session opens if firmware does not expose
the expected hardware. Without the dashboard the controller cannot
confirm a trial. Use a normal USB reboot to return to the previous
confirmed image. In either case the selector already consumed the
one-shot record. The v0.13.5 receiver uses maintenance service 87.
The older receivers retain 86.

## Operate the provisioned laptop

Leave the SanDisk in the same direct SuperSpeed socket. It was port 17
on the Predator PH315-52. Use the built-in screen and leave the dashboard
on MAP. Stop any Wi-Fi companion first. Keep the stick inserted through
confirmation. During USB access the wired mouse pauses while the second
USB controller slot is in use. Bluetooth keeps the first slot.

From the paired ThinkPad, use the same checkout and signing key that
built these images. The controller reads its provisioning material locally.
A normal boot needs neither a microphone nor an F2 keypress.

```sh
python3 -m tools.boot_cycle --build
uv run --no-project --with bleak==3.1.0 python -m bench.boot_cycle --predator inspect
```

Inspection temporarily takes the USB slot and reads the medium. It makes
no disk writes. Check for zero fault, matching USB ports and 120,126,720
blocks. Slot 0 is A, 1 is B and 2 is recovery. The boot record describes
how this session **started**. The fields `kind_a` and `kind_b` describe
the signed records **now on the stick**. A kind of 0 means no signed
entry, 1 means try once and 2 means confirmed. After a successful cycle,
the running record still says 1 while the matching slot says 2. The
next normal USB boot starts with kind 2.

To restart the current installation, use the following command.
**A reboot loses work held only in RAM.** A previously staged trial
takes priority for one boot. Inspect the result before confirming it.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.boot_cycle --predator reboot --countdown 15
```

For a different, reviewed release, run the full operation instead.
The countdown is optional and runs on the Predator after firmware selection.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.boot_cycle --predator cycle --countdown 15
```

`cycle` stages the release, reads it back, requests one USB boot,
restarts, checks the return and confirms the copy. It refuses a
byte-identical candidate. For separate steps substitute `update`,
`reboot`, `inspect` and `confirm` in that order. `confirm` accepts only
a known, running one-shot image whose record was consumed. The controller
prints the USB receipt to standard error before attempting a reset.
Save only the public JSON result. Transport errors can contain device
identifiers.

## Recovery

- If the link drops, reconnect with `inspect` before reissuing anything.
  An unfinished write leaves the active slot intact. A signed trial
  may already be ready if the final reply was lost.
- If the new boot starts and the controller disappears, the trial is
  still in RAM. Reconnect and check the release before confirming.
  Rebooting without confirmation normally returns to the previous
  confirmed image, or to recovery if no confirmed image exists.
- If a trial hangs, a person at the laptop may need to power it off.
  Select the SanDisk with F12. Press **Esc** at the early POSITRON prompt
  to use the base dashboard for this boot. This prompt lasts about a
  second. Esc on the later dashboard opens local typing.
- Leave the stick inserted if the firmware selection was acknowledged
  but the reset was cancelled. The one-time selection may still be set.
  A different pending selection blocks the operation. The permanent
  order is left alone. A missing or damaged drive can still cause firmware
  to try another device. There is no remote power switch.
- For a damaged selector, ambiguous entries or damaged filesystem,
  use the ThinkPad to inspect the stick. The installer refuses unrelated
  contents and preserves existing slots. There is no repair-by-formatting
  path in the controller.

## What changes on disk

For first installation on Linux the controller requests direct file
reads with O_DIRECT. It compares the synchronized staging files and
checks the installed arena and rescue bytes before switching the boot
entry. If direct I/O fails, the installer stops. These reads do not
prove power-loss durability or rule out caching by the drive. Keep the
read-only remount and separate verification in the setup procedure.

The [UEFI selector](../tools/boot_cycle/manager.c) opens files through
the device that loaded it. Both the selector and its pinned recovery
image stay fixed during remote updates. The selector gives firmware
the source device and path for [LoadImage and StartImage](https://uefi.org/specs/UEFI/2.10_A/07_Services_Boot_Services.html).
A failure to launch any valid dashboard stops at the selector.

| Object | Purpose |
|---|---|
| `EFI/BOOT/BOOTX64.EFI` | 7,168-byte selector bound to the provisioning public key, recovery digest and volume markers |
| `EFI/POSITRON/RESCUE.BIN` | [v0.13.3 base](results/x86-touch/managed-v0.13.3.json), displayed as V13.3 by that archived image |
| `POSBOOT.UPD` | Preallocated 8 MiB file with two matching 512-byte markers, two signed records and two 4,190,208-byte payload windows |
| `SHA256SUMS` | Static public files only. Excludes the evolving update file and private pairing material |

The [temporary signed service](boot_cycle/service.c) accepts changes to
the running image in a separate RAM buffer. It checks the owner's signature
over the slot, sequence, role, length and whole-image digest. There is
no command for an arbitrary disk, block address, path or boot option.
[USB transport](boot_cycle/usb.h) uses the measured controller and
selected boot port. The [volume reader](boot_cycle/volume.h) checks the
single MBR partition, FAT32 geometry and both FATs on the traversed
chains. It bounds the root walk and permits up to 256 extents. It
checks both volume markers. The reader assumes a correctly provisioned
volume. It does not check unrelated files for cross-linked clusters.

The [publisher](boot_cycle/slots.h) verifies the candidate in RAM,
synchronizes the drive and invalidates any older inactive record before
reusing its payload. It writes and synchronizes the new payload, reads
back every byte, then publishes, synchronizes and reads back the signed
trial record. No directory or allocation changes are needed by this
service. Firmware handles file metadata when the selector clears a
trial record. The selector reads the cleared sector back before starting
the candidate. An unreadable or unconsumable trial falls back to a valid
confirmed image or the base. Confirmation reads back the image again
and publishes a separately signed record.

## Restart checks

The [firmware check](boot_cycle/restart.h) matches the active
[UEFI device path](https://uefi.org/specs/UEFI/2.10/10_Protocols_Device_Path_Protocol.html)
against the SanDisk that supplied the dashboard. It rejects an unknown
entry or a generic USB class. It selects that entry once through
[BootNext](https://uefi.org/specs/UEFI/2.10/03_Boot_Manager.html),
reads it back and compares the permanent boot order before accepting
a separate reset request. The last check repeats immediately before
reset. The service uses only the measured [ACPI reset description](https://uefi.org/specs/ACPI/6.5_A/05_ACPI_Software_Programming_Model.html)
for each of the two tested controllers. The [operator](boot_cycle/physical.py)
requires a fresh boot challenge and the predicted role, sequence, slot
and complete image digest on return.

## Reproduce without a laptop

The current [portable rehearsal](results/PORTABLE-BOOT.md#reproduce)
tests confirmed boots, an omitted confirmation and a complete upgrade
from the v0.13.4 layout. It builds a disposable selector and guest
signing key. The older commands below reproduce the earlier trials.

```sh
python3 -m bench.portable_boot.managed
```

On x86-64 with a C compiler and OpenSSL, run
`python3 -m unittest tests.test_boot_manager`. The host test passes
temporary signed records to the actual selector with in-memory UEFI
services. It checks slot ordering, ties, Esc, damaged records and
payloads, failed writes, flush and readback errors, and a second
selection after consuming a trial. The image start callback records the
choice without executing the payload. Use QEMU for a real EFI launch.

Use a full Git checkout, the [pinned toolchain](../gate/x86/touch/README.md#dedicated-screen),
the Intel firmware inputs and QEMU with OVMF. These commands use
temporary keys and disposable disks. They require no physical device.

```sh
python3 -m unittest tests.test_boot_cycle tests.test_touch_desktop tests.test_touch_media tests.test_usb_programs
python3 -m unittest tests.test_boot_stall
python3 -m bench.boot_cycle.stall --accel both
for accel in kvm tcg; do
    python3 -m bench.boot_cycle.rehearse --accel "$accel"
    python3 -m bench.boot_cycle.recovery --accel "$accel"
done
```

The [stall rehearsal](boot_cycle/stall.py) uses a temporary signing key,
two dashboard builds, the selector and an [inert trial](boot_cycle/stall.c)
compiled only for QEMU. Starting on confirmed A, it publishes B and
requests a one-shot USB boot through the normal maintenance service.
The host reads four snapshots of the guest's temporary OVMF variable
store. It checks the exact Q35 USB path, BootNext and BootOrder before
selection, after selection, during the stall and after recovery.
The test port marks entry. Two QEMU register samples must show the CPU
halted at the same instruction. The host checks the update file, resets
the guest with QMP and requires confirmed A to return on the same media.
This test cannot restart a hung physical machine.

See the [measurements](results/BOOT-CYCLE.md) for the observed boot
sequence, reset failures, recovery checks and internal disk counters.

## One-time installation on the controller

The dedicated stick is already prepared. These steps document the
conversion from a verified v0.13.2 stick. They require its existing
provisioning and both reviewed controller builds. Use the actual mount
point of the removable POSITRON FAT partition in `USB`. The
[installer](../tools/boot_cycle/release.py) checks the old files, creates
the update file, verifies recovery and changes the removable loader last.

```sh
python3 -m tools.touch_desktop
python3 -m tools.boot_cycle --build
for accel in kvm tcg; do
    for profile in Predator ThinkPad; do
        python3 -m bench.boot_cycle.readback --accel "$accel" --profile "$profile"
    done
done
lsblk -o NAME,MODEL,SIZE,TRAN,RM,FSTYPE,LABEL,MOUNTPOINTS
python3 -m tools.boot_cycle --install "$USB"
```

Remount the same volume read-only before the next commands. The
[installed readback](results/x86-touch/boot-cycle-usb.json) matched
all four preinstallation runs. The cold readback command requires
empty slots and is only for the initial installation.

```sh
python3 -m tools.boot_cycle --verify "$USB"
(cd "$USB" && sha256sum --check SHA256SUMS)
for accel in kvm tcg; do
    for profile in Predator ThinkPad; do
        python3 -m bench.boot_cycle.readback --readback "$USB" --accel "$accel" --profile "$profile"
    done
done
```

For a new release, recheck the [service addresses](../tools/boot_cycle/build.py),
release manifest, catalog and receiver identities before running the
signed service. Review the size of both the selector and dashboard.
