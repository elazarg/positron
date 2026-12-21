# Boot the x86-64 gate self-test

**Looking for the local workspace?** Start with
[portable POSITRON](../../worlds/portable/README.md). Use
`./positron world portable` to preview it or `./positron build --platform portable`
for a spare USB stick. It retains firmware services and supports
local interaction. The self-test below ends on its result screen.
On an x64 UEFI PC that accepts unsigned applications, extract the ZIP
under `build/x86/portable/` to the root of an empty FAT32 stick.
Use the one-time USB boot option. **Tab** opens the portable inventory,
**D** opens Drivers, **R** samples again and **Esc** opens a RAM-only note. Power-off clears it.

**Using the prepared SanDisk?** Press F12 and select the UEFI USB entry.
The [input lab](../../bench/input_lab/README.md) starts before the map.
Only after restoring the paired setup can either laptop use
**D**, **Enter**, **Y** for the optional
[generation 13 dashboard](touch/README.md#dashboard-boot). Use a spare for
the [Bluetooth console](ble/README.md), the [numeric operator](OPERATOR.md)
or the `x86-uefi` self-test described below.

This is an experimental, unsigned EFI application for a single processor.
It leaves UEFI boot services, installs its own page tables, runs short
programs in ring 3 and reports on the framebuffer. It ends at a stationary
result screen. It has no keyboard driver, Unix shell, network or storage
driver. A successful virtual boot is the prerequisite for a physical test.

## What works offline

UEFI loads one file from USB. That file contains the gate, the test
programs, the order in which to launch them, the checks and a bitmap
font. The boot CPU can handle the page fault, interrupt the loop and
start the next program on its own. After handoff the display is the only
operator feedback on a physical machine. Photograph the last screen
before powering off. The test saves no log to disk.

There is no AI inside this image. The local sequence makes no requests
for decisions. A live external operator would need a transport. The
QEMU challenge exercises a test UART that the standalone path skips.
Linux and any controller it was hosting stop when the laptop reboots.

## Build

On Linux use Clang with the x86-64 COFF backend and LLD. The tested pair
was Clang 21 and the LLD shipped with the project's pinned Rust toolchain.
Set `CLANG` or `LLD_LINK` to override the paths to Clang or lld-link.
For the portable C workspace, a machine without Rust can use
`lld-link` or `lld-link-21` directly from the path.
The C and assembly are freestanding. No Windows SDK, EFI SDK or Rust UEFI
target is required.

```sh
./positron build gate --platform x86-uefi
python3 tools/kloc.py --root gate/x86
```

The size command checks all Stage I builds and the touch base against
2,000 lines. It also reports the total with the transition engine, checked
against 4,000 lines. The builder produces three files under `build/x86/`.

| File | Purpose |
|---|---|
| `EFI/BOOT/BOOTX64.EFI` | The complete executable for a prepared removable FAT32 EFI partition |
| `positron.img` | A 40 MiB virtual disk for QEMU with a protective MBR, two GPTs and a FAT32 EFI system partition |
| `manifest.json` | Source hashes, tool versions, size and SHA-256 of both artifacts |

The builder reads the boot path back out of the image and validates it before
publishing. It has no device destination. The harness checks that the sources,
boot file, media and manifest still agree. This detects stale local artifacts.
The manifest carries no signature. Only run a build you trust.

## Display build

With the same Python, Clang and LLD prerequisites, run these from the
repository root. The additional Rust target supplies the shared renderer.

```sh
rustup target add x86_64-unknown-uefi
cargo xtask display-efi
```

The build uses `python -m tools.build_x86 --display` on Windows and
`python3` on Linux. It writes a separate `build/x86/display/` tree
with `EFI/BOOT/BOOTX64.EFI`, `positron.img` and `manifest.json`.
Other variants keep their existing display paths. No USB media is written.

[Discovery](outputs.h) first tries the console, then checks up to 64 GOP
handles. It keeps two independent active RGBx or BGRx surfaces of at
least 640 × 480 and at most 48 MiB each including page rounding. The
Philips gets priority for the second slot. Matching requires a valid
128-byte EDID base block on the graphics handle. Missing EDID leaves
the generic FIRMWARE label. There is no mode switch or hot-plug handling.

Keep the current lab kit intact. For a standalone
display test use separate media. Save work and shut down the Predator.
Turn on the Philips, select HDMI and connect it before power-on.
Insert the test drive, press F12 at startup and select its UEFI entry.
Leave the internal screen open. The display
test stops on its result screen. It has no keyboard, Bluetooth or disk log.
Photograph both screens before powering off. Record any change between
the firmware logo and the POSITRON result, including a signal loss.

- **PHL 273V5** means the firmware supplied matching monitor identification
  on that graphics handle. **FIRMWARE** means no match there.
- **FRAMEBUFFERS 2** means two distinct surfaces were selected. One
  framebuffer can drive two mirrored screens. Record which actually lit up.
- **PASS** and **43** cover the six gate checks. The display labels and
  physical observation answer the HDMI question separately.

The [SanDisk restoration](../../bench/results/DISPLAYS.md#receiver-restored)
used the [replacement procedure](#reusing-an-installer-drive) with
the then-current receiver backup. The [dedicated USB refresh](touch/README.md#refresh-the-dedicated-stick)
has since removed that backup.

## Test without restarting Linux

Install QEMU for x86-64 and the OVMF 4 MiB firmware pair. The runner expects
`qemu-system-x86_64` on PATH and `OVMF_CODE_4M.fd` and `OVMF_VARS_4M.fd`
under `/usr/share/OVMF/`. KVM is optional for individual boots.

```sh
./positron bench x86-boot --standalone --screenshot build/x86/first.ppm
./positron bench x86-boot
./positron bench x86-boot --accel kvm
./positron bench x86-boot --accel kvm --standalone
```

Use a new filename for each screenshot. The runner boots a read-only
virtual USB device with a disposable copy of the firmware variables.
It attaches no host drives or network. The standalone profile omits
both serial and diagnostic devices and hides the hypervisor flag.
The other profile injects a fresh 64-bit challenge over COM1 after
the six checks. Both read the result from the display. See the
[recording and limits](../../bench/results/X86-BOOT.md).

## First physical boot

Use a spare, prepared FAT32 USB EFI system partition on a machine you
can shut down. The test takes over the boot CPU and requires a power
cycle to leave it. Save work and shut down normally before trying it.
Use a system whose firmware already permits this unsigned test image.
Leave the internal EFI partition and permanent boot order alone.

1. Locate the **removable** volume by model and capacity. The commands
   below assume an already mounted volume and an unused fallback path.
   If a fallback loader already exists, use another drive. The 40 MiB
   virtual disk has its backup GPT at its own last sector. Use the EFI
   file on a physical volume with different geometry.
2. Set `USB` to the mount point of that removable EFI partition. Confirm
   its source with `findmnt --mountpoint "$USB"`. Copy the file with the
   [UEFI removable media name](https://uefi.org/specs/UEFI/2.10/03_Boot_Manager.html#removable-media-boot-behavior).
   These commands create no partitions and refuse to replace an existing file.

   ```sh
   (
     set -eu
     : "${USB:?Set USB to the mounted removable FAT32 partition}"
     test "$(findmnt -n -o FSTYPE --mountpoint "$USB")" = vfat
     dst="$USB/EFI/BOOT/BOOTX64.EFI"
     test ! -e "$dst"
     mkdir -p "$USB/EFI/BOOT"
     cp --no-clobber build/x86/EFI/BOOT/BOOTX64.EFI "$dst"
     sync -f "$dst"
     cmp build/x86/EFI/BOOT/BOOTX64.EFI "$dst"
   )
   ```

3. Eject the volume cleanly. At power-on select the USB device from
   the one-time boot menu. The [ThinkPad X1 Carbon Gen 12 guide](https://download.lenovo.com/pccbbs/mobiles_pdf/x1_carbon_gen12_ug_en.pdf#page=42)
   describes F12 at the logo, then selecting the startup device.
4. Record a photo of the screen, hardware model, firmware version and
   the loader hash. A successful standalone run shows six checks, **PASS**
   and `0X000000000000002B`. Power off, remove the stick and start normally.
   This test does not install a boot entry.

![Expected standalone result captured in QEMU](../../bench/results/x86-boot/standalone.png)

### Reusing an installer drive

Replacing an existing fallback loader changes what boots from that
drive. Only do this on a drive selected for that purpose. Preserve the
old loader off the USB if it may be needed. Stage the new executable in
the same directory, verify it and replace only the fallback file.
The old volume label may remain visible even after the boot path changes.

After a clean unmount and read-only remount, compare the bytes at the
fallback path with the built executable. Use the new mount point for
`USB`. The following test repackages only the bytes read back from USB
for an offline QEMU run. It never exposes the physical disk to QEMU.

```sh
python3 - "${USB:?Set USB to the remounted USB partition}" <<'PY'
from pathlib import Path
import sys
from harness.x86_boot import run
from tools import build_x86, x86_media

image = x86_media.build((Path(sys.argv[1]) / x86_media.PATH).read_bytes())
if image != build_x86.verified_image():
    raise SystemExit("USB executable differs from the verified build")
print(run(image, standalone=True)["screen"])
PY
```

Eject the volume again before the one-time boot. A matching file and a
virtual boot still leave firmware detection of the physical USB untested.

## Diagnose the last visible state

A firmware message before handoff indicates an unsupported environment.
The loader needs four-level paging, a loaded image with accessible PE
headers, a memory map within 256 KiB and a linear RGB or BGR framebuffer
at least 640 × 480. A red band indicates that handoff failed after an
attempt to leave boot services. If a check stalls, record the last
completed row. A missing timer interrupt can leave the test loop spinning.

| Fault detail | Check |
|---|---|
| `FF` | Unhandled interrupt, supervisor fault or fatal exception |
| `101`–`107` | Mapping alignment, table capacity, collisions, PE headers or permissions |
| `108` | Embedded program extent |
| `110`–`112` | Local APIC, NX or enabled APIC base |
| `201` | Test UART receive timeout |
| `202`–`203` | Active page table root or privilege transition frame |
| `211`–`216` | Return, fault, timer, successor, challenge or phase order |
| `301` | Operator image observed an unexpected user result, fault or timer return |

The [operator image](OPERATOR.md#user-execution-errors) can also display
**DIVIDE ERROR** or **INVALID OPCODE** during a user arithmetic call.
These messages leave VALUE unchanged. Check NEXT before continuing.
Supervisor faults, NMI, double fault, machine check, unexpected interrupts,
startup failures and inconsistent return frames remain fatal.

The code uses the local APIC mode already selected by firmware. It
assumes normal x86 memory types, an available interrupt vector and
an operational local timer. A screen alone cannot establish the full
physical [gate platform contract](../PLATFORM.md). The next physical
step is a witnessed cold boot, then a transport enabling a second
machine to park and resume work.
