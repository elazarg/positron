# A local workspace before laptop drivers

**21 December 2026 · v0.13.5.** In 52 standalone QEMU boots POSITRON
drew a map or text view, accepted local input and kept working without
a radio. Six firmware controls ran separately. The laptop package passed 14 cold boots and two
five-boot upgrade sequences. All observations here come from emulation
or native tests. The physical SanDisk last booted v0.13.4.

## Portable image

The [record](portable-boot/portable.json) identifies the sources, EFI
application, removable disk and ZIP. The application was 20,992 bytes.
Two builds of the application, kit and disk were byte-identical.
A third build in a temporary tree without Git history, laptop code,
firmware or signing keys also matched, including the manifest.
In a clean source archive with only Python, Clang 21 and Ubuntu LLD
21.1.8 on the path, all four outputs also matched. The original build
required an explicit linker path on that setup. The [regression test](../../tests/test_x86_gate.py)
checks automatic linker selection when Rust is absent.
The [map](portable-boot/mouse-map.png) and [list](portable-boot/mouse-devices.png)
are unedited KVM captures from the 1280 × 800 USB keyboard and mouse test.

| QEMU hardware | Display | Local interaction | KVM | TCG |
| --- | --- | --- | --- | --- |
| Q35, xHCI | VGA 640 × 480 | i8042 keyboard, no RDRAND | Pass | Pass |
| Q35, xHCI | VGA 1024 × 768 | USB keyboard | Pass | Pass |
| Q35, xHCI | VGA 1280 × 800 | USB keyboard and mouse, no RDRAND | Pass | Pass |
| Q35, xHCI | VGA 1920 × 1080 | i8042 keyboard | Pass | Pass |
| Q35, xHCI | VGA 1920 × 1200 | USB keyboard | Pass | Pass |
| Q35, xHCI, 20 additional root ports | VGA 1280 × 800 | USB mouse only, no RDRAND | Pass | Pass |
| i440FX, PIIX3 UHCI | Bochs 1280 × 720 | USB keyboard and mouse, no RDRAND | Pass | Pass |
| i440FX, EHCI | VirtIO VGA 1280 × 800 | USB keyboard and mouse, no RDRAND | Pass | Pass |
| Q35, xHCI | Firmware text over serial, VGA removed | USB keyboard | Pass | Pass |

The [guest](../portable_boot/guest.py) attaches temporary, writable USB
and NVMe images. The harness reads QEMU block statistics and compares
both images with their starting bytes. **Zero writes or discards** were
observed on either drive across the 24 disk-image boots. This includes QEMU's
failed and invalid request counters. It makes no claim of zero reads.
Firmware can inspect devices before handing control to the application.

The [screen reader](../portable_boot/observe.py) tests specific glyphs in
QEMU framebuffer captures. It checks the title and footer before sampling
the cards. An earlier check could read a half-painted frame on TCG.
A keyboard test selects the CPU, edits `cad` into `code` with insertion
and backspace, checks the selection on return, opens the inventory,
refreshes and checks the note again. Mouse cases verify actual clicks.
Without a keyboard, the mouse reaches entry 13 in the inventory and
returns to the selected card. In text mode the harness checks synthetic
text on the serial console. It never uses an application debug channel.

### Keeping a note while replacing the mouse

Six additional boots used an i8042 keyboard and 1280 × 800 graphics.
On each accelerator the harness typed a note, attached a USB mouse,
clicked Bluetooth, unplugged the mouse, connected a replacement and
clicked Processor. It observed the inventory grow from one to two USB
interfaces, return to one, then reach two again. The selected card
survived removal. The replacement produced a fresh input report and
the note still contained `42`. No refresh key was sent.

On xHCI and EHCI the mouse moved from virtual socket 2 to socket 3.
PIIX3 UHCI offered only two sockets, one occupied by the boot medium,
so the replacement used socket 2 again. These are QEMU socket numbers.
An earlier build left the removed interface visible and missed the
replacement. The [mouse driver](../../gate/x86/portable/mouse.c) now
registers a stop callback that cancels polling and releases the claim.

Native tests separately exercise padded RGB and BGR rows, firmware
pixel transfers, output failure, missing inputs, a full note, bounded
discovery, interrupted gestures and independent USB interfaces.
Firmware doubles cannot establish whether any particular PC provides
the expected services.

### Copying the ZIP to FAT32

The [kit test](../portable_boot/kit.py) starts with the actual ZIP on
disk and checks it against a separate build. It copies both files
using mtools, reads them back and boots from the copy. The project
disk builder does not participate in this test.

The [four boots](portable-boot/kit.json) cover two 64 MiB virtual
USB layouts under KVM and TCG. One has FAT32 starting at sector zero.
The other has a single MBR partition starting at sector 2,048. All
four reached the 1024 × 768 map, accepted the same USB keyboard edits
and retained them through refresh. The USB and NVMe images remained
unchanged with zero observed writes or discards during the boots.
The ZIP and EFI hashes match the standalone record. Formatting and
copying took place before each pair of boots.

## Firmware and disk activity

**The portable application makes no disk requests. Booting it cannot
guarantee a write-free machine.** A particular U-Boot build created
`ubootefi.var` on a simulated internal EFI system partition (ESP), even
when both disks had no boot application. The disposable preview excludes
the internal disk. No physical computer or Windows installation took
part in these tests.

The [comparison](../portable_boot/firmware.py) used the same 256 MiB
i440FX PC with VGA, EHCI and a USB keyboard on KVM and TCG. Both disks
were writable temporary files. A simulated NVMe contained either test
bytes or a GPT with an empty FAT32 ESP. Each [firmware and accelerator
pair](portable-boot/firmware.json) booted all three USB layouts with
both NVMe configurations. The same USB bytes went to each pair.

All 24 application boots reached the 1280 × 1024 map. The USB keyboard
selected Processor, entered `42`, opened the device list and asked for
a refresh. Both selection and note survived. OVMF showed PCI entries.
U-Boot reported no device records at all. A working input and a
discoverable description of its hardware are independent observations.

| Simulated disks | OVMF | U-Boot 2025.10-0ubuntu2.2 |
| --- | --- | --- |
| USB whole FAT32 or MBR, unformatted NVMe | Both unchanged | Both unchanged |
| USB GPT with an ESP, unformatted NVMe | Both unchanged | 8 writes totalling 9,216 bytes on USB |
| Any of the three USB layouts, NVMe with an ESP | Both unchanged | 14 writes totalling 17,408 bytes on NVMe |

These counts cover startup through the end of the input check. Every
changed volume acquired a 528-byte `ubootefi.var` file. The write counts
include filesystem traffic. QEMU recorded no additional write, discard
or failed request between the first visible map and the last input
check. The screen does not identify the exact instant of handover.

Two U-Boot controls per accelerator repeated the GPT cases with an
empty USB ESP. Firmware found zero bootable entries and still wrote
the same number of bytes to the same drive. This matches U-Boot's
[file-backed EFI variables](https://github.com/u-boot/u-boot/blob/v2025.10/lib/efi_loader/efi_var_file.c#L46-L82).
In a third control the GPT image contained POSITRON but VGA was absent.
U-Boot stopped during video setup before loading the application.
OVMF's earlier serial-only boot shows why a text presenter helps only
if firmware reaches it.

## Optional laptop package

The [managed build](x86-touch/managed-v0.13.5.json) contains the portable
application with [a laptop matcher](../../gate/x86/touch/boot/profiles.c).
Its receiver is `7d99ef0b660487db`. The signed release keeps generation
13. [Guest rehearsals](portable-boot/managed.json) used newly generated
test keys and copies of the selector, rescue image and update file.
Guest signatures differ from the provisioned release. No owner session,
physical radio or host block device participates.

| Cold boot, once on each accelerator | Observation |
| --- | --- |
| Ordinary PC with USB keyboard and no radio | The portable note accepted `42`. |
| Predator or ThinkPad profile | The panel identified the right laptop and version. A simulated peer confirmed the receiver and generation. |
| AX211 on the wrong port, 1200-row display on the Predator, or Space during the prompt | Portable mode received `42` and the modeled radio received zero commands. |
| Predator with its Bluetooth firmware file removed | After two radio commands the native startup error was `00000421`. The recovery pad received `42`. |

The confirmed cold boots left both test disks unchanged. In a second
experiment on each accelerator the starting layout was the rescue
image v0.13.3, v0.13.4-rc.1 in A and v0.13.4 in B. The [upgrade
test](../portable_boot/upgrade.py) observed four guest-initiated resets.

1. Stage v0.13.5 in A, sending 49,955 changed payload bytes.
2. Boot it once and deliberately withhold confirmation.
3. Observe automatic fallback to B. Stage v0.13.5 again.
4. Confirm the running trial after reading back all 1,939,968 bytes.
5. Observe the confirmed v0.13.5 in A and verify the previous B copy.

An initial rehearsal exposed a missing compatibility check. The old
maintenance service knew the earlier receivers alone. The controller
now uses service 87 for the v0.13.5 receiver. Service 86 still builds
with the original header for the older receivers. Both final sequences
had zero retries and zero NVMe write or discard attempts. During the
update the only intended writes are on the temporary USB image.

The standalone workspace counts 1,340 lines. The optional workspace
with matching logic counts 1,422. Its other two independently built
images count 3,995 for the dashboard and 566 for the selector. After
deduplicating shared code, the three total **5,725 distinct lines**.
That exceeds the 4,000-line combined target. The per-image checks
pass. These figures exclude firmware and the separate maintenance task.

## Reproduce

Follow the [portable guide](../../worlds/portable/README.md) for build and
preview instructions. The commands below run from the repository root.
The guest commands need QEMU and OVMF. The ZIP and firmware tests also need mtools.
The optional managed test needs full Git history, the pinned compiler,
the laptop firmware inputs and OpenSSL. It generates its own test keys.

```sh
./positron build --platform portable
./positron bench portable-boot --screens build/x86/portable/screens
./positron bench portable-boot --kit
python3 -m bench.portable_boot.firmware
python3 -m bench.portable_boot.managed
python3 -m unittest tests.test_portable_boot tests.test_boot_cycle
python3 -m tools.kloc --root gate/x86 --stage stage1
python3 -m tools.kloc --root gate/x86 --stage stage2
```

The firmware command above runs the OVMF cases. To include the second
firmware and its controls, use the [x86-64 QEMU ROM](https://docs.u-boot.org/en/latest/board/emulation/qemu-x86.html)
from Ubuntu's `u-boot-qemu` package. The following commands unpack it
locally without installation. The harness also checks the ROM hash.

```sh
mkdir -p build/x86/firmware-test
(
  cd build/x86/firmware-test || exit
  apt-get download u-boot-qemu=2025.10-0ubuntu2.2 &&
  echo 'ac050a654bc606cc408a33575dcf7396c3f12f32dd7a86b1d1b6bab077eaf802  u-boot-qemu_2025.10-0ubuntu2.2_all.deb' | sha256sum -c - &&
  dpkg-deb -x u-boot-qemu_2025.10-0ubuntu2.2_all.deb files
) &&
python3 -m bench.portable_boot.firmware \
  --uboot build/x86/firmware-test/files/usr/lib/u-boot/qemu-x86_64/u-boot.rom
```

Run `python3 -m tools.ci_images` for the two-build comparison, which
also checks the four x86 gate images. To repeat the isolated build,
copy the paths listed under [inputs](portable-boot/portable.json),
`worlds/portable/START-HERE.txt` and
`tools/{portable,build_x86,live_x86,kloc,x86_media}.py` into an empty
directory, keeping their relative paths. With the same Clang and LLD,
run `python3 -m tools.portable` there. Compare the four outputs in
`build/x86/portable/` with those from the full tree.

To repeat the standalone LLVM check on Linux with Clang 21 and LLD 21
installed, run the following in a clean source archive. This limits
the program search path to three executables for that build.

```sh
mkdir -p build/llvm-only
for name in python3 clang-21 lld-link-21
do
    ln -s "$(command -v "$name")" "build/llvm-only/$name"
done
PATH="$PWD/build/llvm-only" ./positron build --platform portable
```

These two firmware builds cannot establish how a laptop vendor stores
variables or exposes peripherals. A physical boot is still needed on an
unfamiliar PC and each laptop. The laptop match requires firmware to
publish the expected USB path before leaving boot services. Missing
evidence keeps the machine in portable mode. After native takeover only
the reduced pad is available on startup failure. Persistent notes, HDMI
selection, a portable radio driver and real mouse hotplug remain open.
