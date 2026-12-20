# Bluetooth control of a programmable x86 boot image

On 16 December 2026, the same [EFI binary](x86-ble/manifest.json)
left boot services, took over QEMU's xHCI controller and exchanged
commands with models of both laptops' Bluetooth devices. An installed
program accepted local keyboard input while a remote operator remained
connected. A [subsequent Predator boot](#predator-over-bluetooth)
ran programs sent from the ThinkPad over the physical Bluetooth link.

![Synthetic text in the program console after authentication](x86-ble/console.png)

## Measurements

The [controller model](../../bench/ble_usb.py) implements the USB redirection
wire format on a private Unix socket. It returns a full-speed device on
port 14 or 10, checks firmware transfers and delivers HCI events and ACL data.
The guest runs the real loader, USB driver, Intel startup sequence,
GATT server, authenticator and interpreter. No debug UART, radio
passthrough, host disks or host network are attached to the VM.

| Boot | Intel Secure Send fragments | USB bulk requests | Operator connections |
|---|---:|---:|---:|
| [TCG, already running](x86-ble/warm.json) | 0 | 533 | 4 |
| [TCG, revision 0](x86-ble/tcg-0.json) | 2,527 | 5,587 | 4 |
| [KVM, revision 0](x86-ble/kvm-0.json) | 2,527 | 5,587 | 4 |
| [TCG, revision 16](x86-ble/tcg-16.json) | 2,729 | 5,991 | 4 |
| [KVM, revision 16](x86-ble/kvm-16.json) | 2,729 | 5,991 | 4 |
| [TCG, AX211 ECDSA](x86-ble/tcg-ax211.json) | 3,333 | 7,199 | 4 |
| [KVM, AX211 ECDSA](x86-ble/kvm-ax211.json) | 3,333 | 7,199 | 4 |
| [KVM, AX211 RSA](x86-ble/kvm-ax211-rsa.json) | 3,335 | 7,203 | 4 |

Each row is one boot on the same ThinkPad with QEMU 10.2.1. Cold runs
place the EFI and six hash-checked local Intel files in a disposable FAT
tree. The model reassembles the header, public key, signature and body
and compares all four with the selected input. It also compares the DDC
configuration. The AX211 fixture splits a version event across two USB
packets and models both signature choices. Thousands of transfers exercise
multiple ring wraps. The test host uses its own PCI ID. The first build used the
port to choose the profile. It cannot validate physical PCI selection.
The model supplies successful firmware events. It cannot validate
device acceptance, timing, firmware behavior or radio delivery.

Each [trial](../../bench/x86_ble.py) read the key from the private virtual
display and checked that the screen hid it after authentication. A wrong
key and a stale sequence failed. The peer disconnected after one fragment,
then checked that a continuation failed and NEXT had not moved. It loaded
296 bytes and attempted two invalid replacements. The original loop still
summed four RAM bytes to 91. The peer lost the first Run reply, reconnected
and repeated the identical request. NEXT advanced once and RAM held 91.

An endless loop yielded with 32,768 and then 65,536 in r0. An instruction
falling off the end of a replacement produced a fault. A further replacement
used the saved byte to paint a rectangle. Three sampled pixels in the QEMU
display matched RGB 5bafff. The last 128 bytes of RAM round-tripped. A loaded
probe read the QEMU xHCI identity.

The operator loaded [type.seed](../../gate/x86/ble/type.seed). QEMU sent
Shift+A, b, Backspace and 1 through its keyboard. The screen showed A1.
The operator read a count of four while the program waited. Enter halted
it with a count of five. F2 changed the key. The old key failed and a new
operator read the saved count and original RAM inputs. The JSON field
`next` is the final value before local key rotation.

An [unsupported USB product](x86-ble/unsupported.json) produced detail
00000223. The controller received zero HCI commands and the pad echoed
A1. A [separate demo](x86-ble/console.png) shows the default graphics and
the same program echoing synthetic text. The capture checks that the
private key area is blank before writing a file.

An [interoperability boot](x86-ble/interop.json) used Bumble 0.0.236 to generate and
parse ATT messages through the same USB model. It negotiated MTU 23,
discovered three services and three characteristics, then wrote and read
128 verified bytes. Both clients share the application protocol. The
reported durations include the scripted actions after first connection.
They give no estimate of over-the-air throughput. No private key,
Bluetooth address, boot key screen or firmware is in the records.

## Reset and connection timing

The original reset waited 50,000 processor ticks. At the ThinkPad's
2,688 MHz time stamp counter frequency that is about 18.6 microseconds.
The [Linux Intel xHCI workaround](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/host/xhci.c#L199-L212)
requires a millisecond before any further access to the host controller.
The loader now measures three calls to [UEFI Stall](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html#efi-boot-services-stall)
with a one-millisecond request before exit. The shortest elapsed count
sets the time scale. The USB driver orders the reset store before timing
two milliseconds and polling the reset and ready bits. On a controller
with a legacy capability it also masks the [legacy interrupt enables](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/host/pci-quirks.c#L1127-L1133)
after firmware releases ownership. A host unit test checks these register
writes in RAM. Actual firmware handoff remains open.

The [timing bench](../../bench/ble_timing.py) enables timestamped QEMU
register reads and writes. It finds the last HCRST write, checks the
very next access and verifies the one-slot configuration that distinguishes
the guest from OVMF. Each cell holds three independent boots of the
already-running controller model. Values are host microseconds.

| Accelerator | [Earlier EFI](https://github.com/elazarg/positron/commit/5f5ed3e2e3440994b05e41e2083d1ea5e0ba9681) | Calibrated EFI |
|---|---|---|
| KVM | [58, 33, 51](x86-ble/before-kvm.json) | [2020, 2022, 2024](x86-ble/time-kvm.json) |
| TCG | [69, 59, 71](x86-ble/before-tcg.json) | [2058, 2060, 2056](x86-ble/time-tcg.json) |

Scheduling, trace overhead and emulation affect these observations. They
show the gap in the compiled path. QEMU cannot reproduce the rare Intel
hang or measure a physical controller's timing. The bench rejects a gap
under 1,000 microseconds. For the historical measurement, build the earlier
revision in a separate checkout and call `bench.ble_timing.measure` with
those disk image bytes and the accelerator name.

In the first corrected run on each accelerator the peer made eight public
name reads at two-second intervals. The target requested disconnect after
15.030 seconds under KVM and 15.202 under TCG. The authenticated operator
then reconnected at sequence one. This checks one connection per accelerator.
Repeated reconnects or replay of captured valid requests can still deny service.

## Reproduce

```sh
./positron build gate --platform x86-ble
./positron bench x86-ble --accel tcg
for accel in tcg kvm; do
  for rev in 0 16 ax211; do
    ./positron bench x86-ble --accel "$accel" --revision "$rev"
  done
done
./positron bench x86-ble --accel kvm --revision ax211-rsa
./positron bench x86-ble --accel tcg --revision unsupported
python3 -m bench.ble_timing --accel kvm --idle
python3 -m bench.ble_timing --accel tcg --idle
./positron bench x86-ble --accel kvm --preview build/console.ppm
ffmpeg -i build/console.ppm -frames:v 1 build/console.png
uv run --no-project --with bumble==0.0.236 python -m bench.ble_interop
python3 -m unittest tests.test_x86_ble tests.test_x86_gate
```

The first benchmark requires QEMU with usb-redir and OVMF. The loop also
needs KVM and the [local firmware inputs](../../tools/x86_ble_kit.py).
The optional Bumble check uses only the modeled controller. A failed
earlier run delivered ACL data before the USB interrupt carrying the
connection event. The guest now waits for that event before consuming
the pending ACL data. The bench sends both immediately.

## Removable media

The 57.3 GiB SanDisk had the working numeric operator as its fallback
loader. Its SHA-256 is
`3eb34cdb0ff9fee1a82cdd0373e01bcf2b3cd09cc8246da901344472c2b33f1a`.
The local backup and `EFI/POSITRON/LINK2.EFI` on the volume matched that
digest. The combined [EFI](x86-ble/manifest.json) became the default at
`EFI/BOOT/BOOTX64.EFI`. No partitioning or installation was needed.
The operator files are in `POSITRON/BLE`.

After a flush, unmount and read-only remount, the loader, six radio files,
four examples, client and short guide matched the kit. The backup was
compared again. The [Predator profile](x86-ble/readback-16.json) and
[ThinkPad profile](x86-ble/readback-ax211.json) each completed the operator
trial using files read from this volume. The bench verifies the EFI against
the build and every firmware hash. QEMU boots those bytes from a temporary
FAT tree. This does not test the stick's boot sector or physical hardware.

With the same build, set USB to the read-only mount point and run

```sh
sha256sum "$USB/EFI/POSITRON/LINK2.EFI" "$USB/EFI/BOOT/BOOTX64.EFI"
./positron bench x86-ble --accel kvm --revision 16 --readback "$USB"
./positron bench x86-ble --accel kvm --revision ax211 --readback "$USB"
```

### Ubuntu removal

On 16 December 2026 the Predator automatically reached an Ubuntu GRUB
menu. The screen alone did not identify the boot device or mode. The
[earlier inspection](X86-LINK.md#read-only-inspection-of-the-prepared-stick)
had found both the Ubuntu installer and legacy GRUB on the SanDisk.

After verifying a private backup of all 1,066 files, we removed the 973
installer files, including GRUB, MokManager and the Windows autorun files.
We saved the original boot code, cleared the first 440 bytes of the MBR
and sectors 1 through 84, then labeled the FAT32 volume `POSITRON`.
An independent read confirmed that the disk identifier, partition table
and boot signature were unchanged. The entire gap before the partition
was zero. Only `BOOTX64.EFI` remained in `EFI/BOOT`.

The [measurements](x86-ble/ubuntu-removal.json) cover two different checks.

* **Disk layout.** We copied the boot sectors, FAT metadata and allocated
  clusters to their original offsets in a sparse file the size of the disk.
  Free clusters were omitted. To repeat, use that file in place of `usb.img`
  in the read-only QEMU drive for [bench.ble_usb.boot](../../bench/ble_usb.py).
  Skip the temporary FAT tree and supply the pinned firmware bytes to the
  controller model before connecting the peer. Run the [operator
  exercise](../../bench/x86_ble.py) with KVM revision 16 and TCG AX211.
  OVMF started POSITRON directly in both runs.
* **Final file contents.** The volume had arrived with the FAT dirty flag
  set. On a partition copy, `fsck.fat -a` changed only that flag. UDisks
  repaired the unmounted volume and its follow-up check passed. On a
  read-only remount, all 93 remaining files matched their saved SHA-256
  hashes, including the numeric backup. Both `--readback` commands above
  passed again. The stick was then unmounted.

All four trials reached four connections, computed 91 and accepted local
typing while connected. The following boots used the physical stick.

## Predator over Bluetooth

On 16 December 2026 the Predator displayed `LINK DOWN 00000233` and
echoed local typing. The original driver rejected more than 32 scratch
pages, a missing 4 KiB page size or too few ports with one code. The
next boot reported 34 buffers. This exceeds the original limit and
matches the default `14200054` in the [Intel 300 series PCH datasheet,
volume 2, pages 997–998](https://www.intel.com/content/dam/www/public/us/en/documents/datasheets/300-series-chipset-pch-datasheet-vol-2.pdf#page=997).
The firmware can change this register. Only the count was transcribed.

The [revised image](x86-ble/caps-manifest.json) supports the entire
ten-bit request. See [xHCI sections 4.20 and 5.3.4](https://www.intel.com/content/dam/www/public/us/en/documents/technical-specifications/extensible-host-controler-interface-usb-xhci.pdf#page=334).
The zero-filled storage costs about 4 MiB of RAM. The EFI file occupies
70,656 bytes. A [host test](../../tests/test_x86_ble.py) supplied the
Intel defaults in RAM, exercised counts 0 through 1,023, checked the
pointer array and rejected invalid registers, page size and port count.
The test also checks interrupt endpoint contexts. The driver converts
the full-speed polling interval to a microframe exponent using the same
rounding as [Linux](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/host/xhci-mem.c#L1131-L1165).

The [new trials](x86-ble/caps.json) include a synthetic AX211 on the
other port with configuration 3, class on interface zero, a 16-byte
interrupt packet and a seven-frame interval. Both accelerators passed.
The unsupported radio exposed the three capability words on screen,
received no HCI command and retained local typing. The preview checks
the minus at the center and the plus on the orbit. To repeat the extra
cases, run the commands above plus

```sh
for accel in kvm tcg; do
  ./positron bench x86-ble --accel "$accel" --revision ax211-alt
  ./positron bench x86-ble --accel "$accel" --revision unsupported
done
```

The SanDisk received the revised loader and short guide. A read-only
remount verified both replacements and 91 unchanged files. The two
readback boots passed. The operator on the ThinkPad discovered one
advertisement for the POSITRON service. The next [physical trial](x86-ble/predator.json)
used Bleak 3.1.0. An authenticated status reply showed an empty machine.
The probe returned `A36D8086`. A replacement program added four bytes
to make 91. The operator read `5B` from address 36, disconnected, then
read the same byte after reconnecting. It replaced the sum program with
the keyboard echo program. The user reported seeing local text and a
return to LOCAL PAD after Enter. The connected operator observed the
program change from waiting to halted with a count of four. The entire
trial took zero automatic retries. This is one run on one pair of laptops.

To repeat, use the [physical procedure](../../gate/x86/ble/README.md#first-physical-round-trip).
Run the probe, sum and typing examples in that order, reconnecting after
the first read of the sum. Skip the bars demo to keep the emblem visible.
The record contains public observations and test results. The image hash
comes from the stick readback. There was no in-guest attestation.

## Boot key QR

The physical operator run above used manual entry. The [next EFI
build](x86-ble/qr-manifest.json) displays a QR and the same 32 uppercase
digits. Its [encoder](../../gate/x86/ble/qr.c) uses a single version 2-M
alphanumeric block with fixed mask 0. See the [block sizes](https://www.thonky.com/qr-code-tutorial/error-correction-table)
and [format bits](https://www.thonky.com/qr-code-tutorial/format-version-tables).
Anyone with a clear view can obtain the secret. This changes key entry
only. Traffic is still visible and the operator is authorized for one boot.

The [bench](../../bench/ble_qr.py) decoded the initial key and an F2
replacement from the virtual display in memory. Both matched the digits,
authenticated and disappeared from the screen. The old key failed after
rotation. The [results](x86-ble/qr.json) include 256 public test matrices
compared against an independent encoder, 256 matching reads by ZXing and
32 reads with simulated perspective and blur. Run after the EFI build.

```sh
for accel in kvm tcg; do
  uv run --no-project --with opencv-python==5.1.0.95 --with zxing-cpp==3.2.2 \
    --with qrcode==8.2 python -m bench.ble_qr --accel "$accel" --vectors
done
```

The SanDisk received the new loader, operator and guide after a local
backup. The remaining 90 files matched the previous inventory. Both
read-only USB file trials passed again.

### Physical QR scan

On 16 December 2026, the ThinkPad found one POSITRON advertisement.
Its integrated camera scanned the Predator’s screen once and closed.
The [operator](x86-ble/qr-predator.json) verified a fresh status reply,
disconnected, waited a second, reconnected and verified another reply
using the same in-memory key. Both returned `next=1 empty` with zero
retries. This run issued no program loads or RAM writes. The hash is
from media readback. The key, frames and Bluetooth address were discarded.

To repeat on a fresh boot at ADVERTISING, run this from the checkout on
the operator with the QR in camera view. The second request gets a fresh
challenge. A different boot or F2 requires a new scan.

```sh
uv run --no-project --with bleak==3.1.0 --with opencv-python==5.1.0.95 \
  --with zxing-cpp==3.2.2 python - <<'PYTHON'
import asyncio
from harness.x86_ble import Bluetooth, Operator, camera_key

async def trial():
    link = Bluetooth(None)
    client = Operator(link, camera_key(0))
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(1)
        try:
            await link.reconnect()
            print(await client.request(), "retries", client.retries)
        finally:
            await link.close()

asyncio.run(trial())
PYTHON
```

## Audio pairing

The [original audio build](x86-ble/audio-manifest.json) adds a local F3 key for
paired boots. The [procedure](../../gate/x86/ble/README.md#audio-pairing)
uses a shared 16-byte key provisioned separately from the public kit.
The guest sends a fresh challenge and a short check in 52 audible notes
at 1–2.5 kHz, 80 ms each. F3 repeats the current challenge until the
operator authenticates or F2 changes the session. The PIT programming
follows the [Linux PC speaker driver](https://github.com/torvalds/linux/blob/v6.12/drivers/input/misc/pcspkr.c#L20-L58).

On 16 December 2026 the SanDisk received the loader, guide, client and
a new pairing secret. The prior three public files were backed up locally.
The two private copies matched after read-only remount. The other 90 files,
including the numeric loader, were unchanged. The readback benches below
use the EFI and six firmware files only.

The [physical run](x86-ble/audio-predator.json) took two boots. The first
reported **00200504** at **LOADING RADIO 000A4EAC**. This is an xHCI
transaction error on bulk IN, endpoint 0x82. The phase detail is 675,500
bytes, the size of the verified revision 16 file. It identifies the
selection, not the offset reached or the cause of the error. The next
boot reached ADVERTISING with F3 after a request to restart via Windows.
The ThinkPad matched one challenge from the default PipeWire microphone,
closed it and authenticated two independent BLE connections a second apart.
Both returned `next=1 empty` with no retries. No program or memory was
changed. No recording, key, address or private screen is included.
This one success leaves range, noise tolerance and repeatability open.

To repeat the two status checks, follow the physical QR trial above with
`numpy==2.3.5` in place of the camera packages, import `audio_key` and
`audio_path` in place of `camera_key` and use `audio_key(audio_path())`.
Press F3 on the original build or F4 on the ultrasonic build. To repeat
the original simulated trials at `abf9fd4`, run

```sh
./positron build gate --platform x86-ble
for accel in kvm tcg; do
  uv run --no-project --with numpy==2.3.5 python -m bench.ble_audio --accel "$accel"
done
```

The [bench](../ble_audio.py) uses a disposable random key and QEMU’s
PC speaker WAV backend. The decoder reads 16 kHz PCM from a temporary
file. On each boot it matched the key on the virtual screen twice,
rejected a wrong pairing key and authenticated before and after F2.
The first key failed after F2. Local typing continued during both frames.
Four other boots per accelerator covered missing, short, uniform and
overlong keys. Each accepted typing and manual authentication without
playing F3. The [results](x86-ble/audio.json) also include two QR trials,
seven normal operator trials including two readbacks, and two unsupported
device checks on this build.

## Bulk receive recovery

The [fault bench](../ble_retry.py) returned a USB I/O error instead of
the next revision 16 firmware acknowledgement. It kept the acknowledgement
queued. The prior audio EFI stopped at 00200504 on the first error.
The [recovery build](x86-ble/retry-manifest.json) waits for xHCI to report
a halted bulk IN endpoint, then issues Reset Endpoint with Transfer State
Preserve and rings the same endpoint after backoff. See the [Linux bulk
retry](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/host/xhci-ring.c#L2389-L2398)
and [command construction](https://github.com/torvalds/linux/blob/v6.12/drivers/usb/host/xhci-ring.c#L4106-L4119).
The delays are 10, 20 and 40 ms. A completed read restores the retry budget.

[Both accelerators](x86-ble/retry.json) recovered from three failures on
fragment 1 and one each at 255, 256 and 2,729. The model checked the exact
firmware and configuration and authenticated a status reply. Four failures
on the first read gave 00200504 and a working local keyboard. These tests
reproduce a completion code. They cannot identify what caused the physical
error or guarantee that a real radio keeps the reply available.

After building x86-ble with the local Intel files available, run
`python3 -m bench.ble_retry --accel kvm` and repeat with `--accel tcg`.
For the baseline use this bench with the source and build of the audio
EFI at `abf9fd4` and add `--baseline`.

## Ultrasonic pairing

On 16 December 2026 one [physical F3 trial](x86-ble/ultrasonic-predator.json)
reached ADVERTISING. The ThinkPad matched the ultrasonic frame, closed
its microphone and authenticated two BLE connections with zero retries.
The user heard a sequence of fast clicks. This proves reception on this
pair at one placement. It does not establish silent operation or show
whether the new USB retry ran.

The [new image](x86-ble/ultrasonic-manifest.json) uses PIT divisors
59 through 56 for approximately 20,223, 20,572, 20,933 and 21,307 Hz.
F3 sends two bits every 40 ms. F4 keeps the 80 ms audible notes.
The 48 kHz receiver checks both patterns. For a physical repeat, use
the [audio instructions](../../gate/x86/ble/README.md#audio-pairing)
with F3 alone. To check a reconnect in one process, follow the two
status checks in the audible experiment with the current receiver.

[QEMU’s speaker](https://github.com/qemu/qemu/blob/v10.2.0/hw/audio/pcspk.c#L37-L39)
has a 16 kHz ceiling. The [bench](../ble_audio.py) instead checks the
104 channel 2 divisors and the speaker enable and disable writes.
It synthesizes the corresponding sinusoidal fundamentals at 48 kHz,
delays the start by 12,017 samples, extends each note from 1,920 to
1,932 samples and adds Gaussian noise with standard deviation 2,500
to a signal with peak 4,000. This checks the codec independently of
speaker routing and audible transients. F4 uses QEMU’s own WAV backend.

The [KVM and TCG runs](x86-ble/ultrasonic.json) each authenticated
via both modes with an F2 between them and repeated the pairing fallback,
USB fault, QR and radio profile checks. Use the same build and commands
as above with the current checkout. The EFI, operator and guide were
backed up and replaced on the SanDisk. The other 91 files were unchanged
on read-only remount, including the pairing key. Both USB readback boots
returned 91. The separate self-test and numeric operator builds share the
drawing code and passed their boot and link checks.

### Continuous timer

The [next EFI](x86-ble/continuous-manifest.json) sets square-wave mode
once at the start of F3. It then writes only the channel 2 divisor.
The [8254 mode 3 description](https://www.scs.stanford.edu/20wi-cs140/pintos/specs/8254.pdf#page=13)
specifies when the next count takes effect at a half-cycle boundary.
F5 keeps the earlier behavior for a comparison on the same boot.
F4 remains the explicit audible fallback.

The [new trace checks](x86-ble/continuous.json) compared F3 and F5
before authentication. The same 104 timer divisors appeared in the same
order. The mode register received one write on F3 and 104 on F5.
Both QEMU accelerators passed the noise, typing, rekey, QR, USB retry,
unknown radio and normal operator checks. The EFI and guide were backed
up and replaced on the SanDisk. Read-only verification matched the other
92 files, including the pairing key. Both readback profiles returned 91.
Six additional reset traces measured 2,017–2,055 µs until the first register
read. Unauthenticated peers making public reads disconnected after 15.041
and 15.187 seconds. Both reconnected. Use the timing bench above with
`--idle` on KVM and TCG.

To reproduce, build x86-ble and run the audio, QR and retry benches above.
For a listening comparison press F3 and then F5 while the operator is
closed and the key is visible. To verify a mode independently, run
`--audio` and press only its function key. F2 starts a fresh challenge
after authentication. Speaker clicks and room acoustics require hardware.

### Physical reception

On 16 December 2026 the Predator started Windows first. The user restored
the boot order and reported POSITRON running. The [F3 trial](x86-ble/reception.json)
used the continuous timer. The listener reported no clicks. The first two
30-second microphone windows timed out. During the second, a local check
found all four carriers and matched 15 of 16 opening notes. There was no
verified frame. No room audio was retained for replay.

The receiver update kept the original decoder first. A second pass sums
energy over three frequency bins and five overlapping windows, normalizes
per carrier and considers four likely alignments. At each it checks the
strongest symbols and up to 33 alternatives at six uncertain positions.
This compensates for a weak or missed note. The four-byte check remains a
filter. The operator still verifies the full BLE status authentication tag.

With the Predator left on the same boot, the new ThinkPad receiver matched
the next F3 attempt and authenticated. The operator saved the verified
boot key privately and two separate invocations reconnected without the
microphone. All six status reads reported `next=1 empty`. No program or RAM
changed. Different microphone windows prevent a controlled comparison of
the two decoders on physical audio. This run establishes one successful
pairing, with no estimate of error rate or range.

For the [repeatable comparison](../ble_reception.py) run
`uv run --no-project --with numpy==2.3.5 python -m bench.ble_reception`.
Each of 16 synthesized frames has unequal carrier amplitudes, Gaussian
noise and one erased payload note. The original decoder recovered 10,
the two-pass decoder recovered 16 and the wrong key matched none.
The KVM and TCG audio benches produced the same results as the prior
[continuous timer tests](x86-ble/continuous.json). For the physical test
use the [session commands](../../gate/x86/ble/README.md#audio-pairing)
and repeat the second command after disconnect.

## Automatic ultrasonic pairing

The [17 December build](x86-ble/automatic/manifest.json) uses 1,982 of
2,000 lines. On a provisioned boot the challenge starts about two seconds
after key setup and repeats every 12 seconds while pairing is visible.
One frame takes 4.16 seconds. A listener opening partway through a frame
has time for another complete one in a 30-second window. F3 can start
early. F4 and F5 remain manual. Any start resets the repeat interval.
The controller never opens a microphone just because the target is on.

| Model | First start after advertising | Start interval | Quiet after authenticated disconnect | Quiet in LOCAL ONLY |
|---|---:|---:|---:|---:|
| [KVM](x86-ble/automatic/auto-kvm.json) | 2.015 s | 12.014 s | 13 s | 13 s |
| [TCG](x86-ble/automatic/auto-tcg.json) | 2.035 s | 12.136 s | 13 s | 13 s |

The [test](../ble_audio.py) polled QEMU speaker traces about every
20 ms. It reconstructed the first frame from PIT divisors with noise and
drift, checked local typing and used the derived key to authenticate
during the next frame. That stopped playback. F2 generated a new key
and armed the timer again. Ctrl+Alt+Del silenced that frame. The
[manual KVM](x86-ble/automatic/manual-kvm.json) and
[manual TCG](x86-ble/automatic/manual-tcg.json) tests checked F3, F4, F5
and four missing or invalid provisioning cases each. These tests used
temporary keys. QEMU cannot measure acoustic reception on the laptops.

The SanDisk's previous default matched the
[display build](x86-ble/surface-manifest.json). It was backed up as
`EFI/POSITRON/BLE3.EFI`. After replacing the default, guide and operator
helper, a read-only remount verified the backup, new files, artwork,
existing pairing and six firmware files. Three KVM runs booted the EFI
and firmware read back from the stick with simulated radios
[BT16](x86-ble/automatic/read-16.json), [BT0](x86-ble/automatic/read-0.json)
and [BTAX](x86-ble/automatic/read-ax211.json). The readback harness
excludes the actual audio key.

On the [physical Predator](x86-ble/automatic/predator.json) the owner
reported AUTO 12S alternating with ULTRASONIC. No manual playback
was requested. The first 30-second window closed without a match.
The next window used the same decoder with extra measurements. It
recovered the challenge and authenticated twice on one connection.
The ThinkPad saved the verified session in private runtime storage.
A new process then reconnected without using the microphone and
checked the signed diagnostic record. Source fingerprint
`72f35205915a09c2` matched this build. NEXT was 1, the program slot was
empty and the fast transfer capability check passed. No upload or RAM
write occurred. This establishes one successful automatic pairing.
The timeout is unexplained. Physical reliability and the absence of
sound after authentication were not measured.

For a physical repeat, follow the [audio guide](../../gate/x86/ble/README.md#audio-pairing)
and do not press F3 through F5. Capture only aggregate measurements.
On the second attempt the diagnostic sampled 20 ms Hann windows every
5 ms from the same in-memory PCM as the decoder. For each of the four
carriers it summed the nearest FFT bin and its neighbors in power,
then kept the maximum ratio of the 98th to the 30th percentile
across rolling windows, in dB. The best independent header check
matched 15 of 16 notes using the strongest normalized carrier at
each position. The audio tag and authenticated status determine success.

To repeat on Linux with NumPy and QEMU, use the first loop. The second
loop requires a matching mounted volume in `USB`.

```sh
./positron build gate --platform x86-ble
for accel in tcg kvm; do
    python3 -m bench.ble_audio --accel "$accel" --automatic
    python3 -m bench.ble_audio --accel "$accel"
done
for rev in 16 0 ax211; do
    python3 -m bench.x86_ble --accel kvm --revision "$rev" --readback "$USB"
done
```

## Remote program replacement

On 16 December 2026 a fresh ThinkPad process reused the verified session
from the [F3 trial](#physical-reception). The [measurements](x86-ble/remote.json)
cover two runs on the same Predator boot. Neither needed an additional
pairing, USB move, reboot, manual recovery or automatic transport retry.

| Observation | First run | Repeat |
|---|---:|---:|
| PCI identity before and after rejection | A36D8086 | A36D8086 |
| NEXT across rejected install | 5 → 5 | 27 → 27 |
| NEXT across planned reconnect | 13 → 13 | 35 → 35 |
| Byte 36 across reconnect | 5B → 5B | 5B → 5B |
| Discovery and connection | 6.632 s | 6.580 s |
| First status through RAM restoration | 12.318 s | 12.947 s |
| Print result on target | Separate upload, untimed | 5.580 s |

The [operator](../ble_remote.py) staged the sum program but supplied the
probe's SHA-256 digest. A verified rejection left the prior receipt intact.
After RESTART cleared r0 and the program counter, the original probe read
the same PCI identity. The correct digest then installed the staged bytes
without a second upload. The four inputs and zero output marker survived.
The sum was 91 in r0 and at offset 36. A fresh status after disconnect
matched the last command receipt. The operator restored and reread the five
original RAM bytes. These checks exercise rejection before installation.
Recovery from a faulty program that has already run is a separate question.

The first run left the radio advertising with no local output. We sent
a 564-byte program to print the verified results. The user confirmed the
report on the Predator. The second run included this step automatically,
taking about 25.1 seconds from discovery through the last RUN reply.
An independent status read found NEXT 45, a halted display program at
instruction 141 and no staged bytes. The program prints a summary assembled
by the operator. It does not independently verify the measurements.

Follow the [visible experiment instructions](../../gate/x86/ble/README.md#run-a-visible-remote-experiment)
and use the reported final NEXT for a repeat. The [QEMU runs](x86-ble/remote.json)
checked all five lines by reading the framebuffer after disconnect on KVM
and TCG. The model reports PCI identity 000D1B36. The EFI hash comes from
the earlier SanDisk readback. The guest offers no running image attestation.

## Control map and diagnostics

On 16 December 2026, the ThinkPad sent a [PCI probe](../../gate/x86/ble/map.seed)
and [control map](../../harness/ble_monitor_screen.py) over the existing
Predator connection. The user confirmed both the map and earlier program
results on the physical display. The [record](x86-ble/monitor.json)
separates this boot of the [existing EFI](x86-ble/continuous-manifest.json)
from tests of the [diagnostic build](x86-ble/monitor-manifest.json).

![Control map rendered from the Predator PCI measurements in a simulated framebuffer](x86-ble/map.png)

The preview shows the VM canvas rendered locally from the two measured
identities. Only those PCI rows use hardware readings. The other rows
describe available commands and limits. The probe and the drawing run
agreed on all six PCI words.

| PCI function | Identity | Class and revision | Subsystem | Operator access |
|---|---|---|---|---|
| 00:14.0 | A36D8086 | 0C033010 | 13431025 | USB host dedicated to Bluetooth |
| 00:14.3 | A3708086 | 02800010 | 15521A56 | Identity only |

The first probe advanced NEXT from 45 to 53. The map run repeated the
probe, checked an empty workspace, uploaded 1,363 bytes of tiles and a
400-byte program, and took four execution slices to draw. The complete
run including discovery, cleanup and a verified reconnect took 37.114 s.
The operator needed zero automatic retries, new pairings, reboots or USB
moves. A fresh status check and three watch samples found the 44-byte
workspace check halted at PC 9 with NEXT 90 and zero staged bytes.
The screen is a snapshot. No status polling is needed to keep it visible.
See the [operator procedure](../../gate/x86/ble/README.md#monitor-the-target).

### Diagnostic build in QEMU

The [monitor bench](../ble_monitor.py) ran four controller states under
each of KVM and TCG. These eight boots used the same EFI. Each returned
source ID `64fa1921c7064fb7`, reported the expected firmware selection
and matched the cached PCI values to a later VM probe. The bench checked
the two header labels, all nine rows and access markers in the guest
framebuffer after disconnect and again after program replacement. It also
checked local typing and read back the cleared workspace.

| Virtual radio at startup | Firmware reported | USB receive retries | Lost replies | VM faults |
|---|---|---:|---:|---:|
| Operational | already running | 0 | 1 | 1 |
| Revision 0 | BT0 | 0 | 1 | 1 |
| Revision 16 with injected receive errors | BT16 | 6 | 1 | 1 |
| AX211 | BTAX | 0 | 1 | 1 |

Every run began with zero VM faults. A program fell off the end at PC 1.
That fault remained visible after installing a valid program. The model
then dropped the reply to RUN. One operator retry recovered the cached
response with a single sequence advance. A fresh operator verified the
expected receipt at NEXT 55. The USB counter changed only on the two
boots with errors injected during firmware transfer. In a separate
recovery check, four consecutive errors produced local 00200504 and a
working keyboard on both accelerators. The independent Bumble client
read all 88 diagnostic bytes over an ATT MTU of 23.

Rebuild and run the following commands from the checkout. The cold paths
and the recovery bench need the [local firmware files](../../gate/x86/ble/README.md#prepare-a-spare-stick).

```sh
./positron build gate --platform x86-ble
for accel in kvm tcg
do
  python3 -m bench.ble_monitor --accel "$accel"
  for revision in 0 16 ax211
  do
    python3 -m bench.ble_monitor --accel "$accel" --revision "$revision"
  done
  python3 -m bench.ble_retry --accel "$accel"
done
uv run --no-project --with bumble==0.0.236 python -m bench.ble_interop
```

The richer diagnostic payload has only run in emulation. The source ID
helps match reports to source inputs and provides no running image
attestation. Neither the historical USB retry count on the physical boot
nor cold radio recovery can be inferred from this experiment.

## Recoverable RAM replacement

On 16 December 2026 the [version 2 build](x86-ble/rollback-manifest.json)
passed three KVM and three TCG boots with a simulated operational radio.
Every boot ran the same [11 failure cases](../ble_rollback.py), resumed
the previous program, confirmed two replacements and exercised local
typing. The [record](x86-ble/rollback.json) stores the identical checks
once alongside the six individual timings. A [later hardware run](#predator-ram-trial)
reported the same source ID, `e37bb5e5da1e2624`.

| Failure during the experiment | Evidence on every boot |
|---|---|
| Disconnect mid-APPEND | Only the authenticated prefix remained staged. Continuation on the next connection failed. |
| Wrong digest or invalid branch | Both candidates were rejected before starting. |
| Infinite loop, instruction fall-through or early console output | The gate reported fuel, fault or early I/O respectively. The old RAM contents survived. |
| Wrong startup result | The operator sent ABORT and verified the prior digest. |
| Lose the TRY reply | The exact retry returned a cached reply. A fresh query found the restored program. |
| Disconnect after the extended query | The previous reply tag could no longer confirm the trial. |
| No confirmation | The RAM TRIAL heading returned to OPERATOR without further protocol traffic. The pad accepted A1 during the wait. |
| F2 during the trial | The old key failed. A fresh operator using the new key found the original program. |

After each failure the operator checked the previous program's SHA-256,
its yielded state at PC 3, r0 of 41 and sentinel bytes at RAM offsets 0
and 65,535. The runnable candidates first wrote to both offsets in their
own RAM. Resuming the original program added a saved register to r0 and
returned 42. The [host tests](../../tests/test_x86_ble.py) separately
compare all 65,536 bytes after rejecting each of the four I/O instructions
and check missing, expired and superseded confirmation tags.

| Five-second timeout, elapsed seconds | Boot 1 | Boot 2 | Boot 3 |
|---|---:|---:|---:|
| KVM | 5.057 | 5.043 | 5.075 |
| TCG | 5.088 | 5.084 | 5.096 |

Host timings include staging, the initial run, screen sampling every
50 ms and capture overhead. They measure observed recovery, with no
hard real-time claim. The loader checks its calibrated clock from the
keyboard loop and on new commands. The interpreter limits each startup
slice to 65,536 instructions independently of that clock.

The first successful replacement ran [sum.seed](../../gate/x86/ble/sum.seed)
and wrote 91 at offset 36. Losing the CONFIRM reply caused one transport
retry. NEXT advanced exactly three steps, from 5 to 8, for BEGIN, TRY
and CONFIRM. The second replacement ran the startup slice of
[ready.seed](../../gate/x86/ble/ready.seed). A new operator verified the
second hash and the preserved sum, resumed the program and saw it echo
B after the local A1. The independent Bumble client read all 128
diagnostic bytes. On a virtual boot of the [original Predator image](x86-ble/continuous-manifest.json)
the new operator declined replacement at NEXT 1 with no bytes staged.

**Trust and limits.** The loader adds 53 counted lines to the previous
1,946. A second VM bank costs 69,708 bytes for 64 KiB of data, 4 KiB of
code, 16 registers, PC, state and size. The same privileged image owns
USB queues and DMA buffers, the radio, keyboard, clock and display. The
candidate has no DMA capability or native instructions. This isolation
depends on the interpreter, loader and trusted device. The gate cannot
recover from a wedged controller or a fault in its own privileged code.
The guarantee ends at confirmation. Application state is volatile.

The [separate ring 3 probes](X86-BOOT.md) also ran on KVM and TCG.
Both trapped a user access to the supervisor root, interrupted a loop
with the APIC timer and resumed replacement code returning 43. This is
an independent control. The BLE image uses interpreter bounds and
retains the firmware page tables.

Run the [operator example](../../gate/x86/ble/README.md#try-a-program-in-ram)
on a disposable version 2 session. To reproduce the virtual trials run

```sh
./positron build gate --platform x86-ble
./positron build gate --platform x86-uefi
for accel in kvm tcg
do
  ./positron bench x86-boot --accel "$accel" --timeout 45
  for i in 1 2 3
  do
    python3 -m bench.ble_rollback --accel "$accel"
  done
done
python3 -m unittest tests.test_x86_ble
uv run --no-project --with bumble==0.0.236 python -m bench.ble_interop
```

## Version 2 SanDisk

On 16 December 2026 the 57.3 GiB removable SanDisk labeled POSITRON
received the [guarded VM build](x86-ble/rollback-manifest.json). The old
default matched the [continuous F3 image](x86-ble/continuous-manifest.json).
We verified the pairing secret against its separate operator copy and
compared all 94 original files before changing anything.

The [readback record](x86-ble/rollback-usb.json) covers 97 files after
a read-only remount. Of the original files, 91 stayed identical, including
the six Intel firmware files, pairing secret and numeric keyboard loader.
The EFI default, operator script and operator guide changed. The new files
were `map.seed`, `ready.seed` and the old Bluetooth loader at
`EFI/POSITRON/BLE1.EFI`. A separate local backup retained the three
replaced files. No partition or firmware setting changed.

The update used the [local kit](../../gate/x86/ble/README.md#prepare-a-spare-stick).
On this previously provisioned volume, the operator saved and verified
the old files, wrote each replacement to a fresh temporary file, flushed
and checked it, then renamed it into place. The boot file was last.
Use the [manual fallback](../../gate/x86/ble/README.md#restore-the-numeric-operator)
if needed. Power loss during a FAT update remains untested.

Two KVM boots used just the EFI and pinned radio files from the read-only
mount. Revision 16 received 2,729 firmware fragments and AX211 received
3,333. Each run authenticated, exercised four connections and returned
91 with the expected single retry. A third readback boot on revision 16
passed all 11 rollback cases, both confirmations and keyboard echo.
The pairing secret stayed outside the emulator. The volume passed a
second read-only comparison and was unmounted.

The [visible trial](../../gate/x86/ble/README.md#run-a-visible-rollback-trial)
also ran on local images under KVM and TCG. Both checked the map and
five report lines after disconnect. These virtual boots preceded the
physical trial below.

## Predator RAM trial

On 16 December 2026 the Predator booted the [updated SanDisk](#version-2-sandisk)
and paired once with the ThinkPad using F3. The [operator record](x86-ble/rollback-predator.json)
shows source ID `e37bb5e5da1e2624`, USB radio 8087:0AAA, 34 scratchpad
buffers and zero USB receive retries. The radio reported firmware already
running. This run provides no evidence of physical cold firmware recovery.
The EFI digest comes from removable media readback. The running image
reports its own source fingerprint.

The [visible test](../ble_trial.py) began with a fresh program slot and
five unused bytes. It drew the control map, checked that the temporary
tiles were cleared and ran the following sequence over Bluetooth.

| Step | Observed result |
|---|---|
| Confirm the sum program | 7 + 13 + 29 + 42 yielded 91 in r0 and at offset 36. |
| Trial writes 1 at 36 and loops | The instruction limit restored the prior code, register and data. The operator verified the fuel outcome. |
| Trial writes 2 at 36 and yields | The operator verified the pending version, then disconnected before confirming. Reconnect returned the prior program hash, 91 and the link down outcome. |
| Confirm the report program | It loaded the preserved result, cleared the five test bytes and yielded. After reconnect the operator verified its identity and cleared bytes, then ran the display code. |
| Check a fresh connection | The display program remained halted at PC 154 with NEXT 50. The user confirmed the map and the five report lines together. |
| Confirm two more programs in sequence | The first stored 21 at offset 36. Its successor read that value, doubled it and cleared the byte. NEXT advanced from 54 to 57 for the second replacement. |
| Reconnect and check the handoff | A fresh operator verified the confirmation receipt, program hash, r0 of 42 and zero at 36. A separate status check found NEXT 58, halted at PC 4, with no pending trial or upload. |

The visible run took 59.073 seconds and the follow-up took 19.294 seconds,
measured after initial connection and including the planned reconnects.
Both reported zero automatic retries. Across nine connections the session
needed no additional pairing, reboot, USB move or local recovery.
The two follow-up programs leave the canvas and pad alone. The report
on the pad describes the first two confirmations. The active 16-byte
program is the later one that returned 42.

Follow the [operator guide](../../gate/x86/ble/README.md#run-a-visible-rollback-trial)
on a fresh version 2 boot to repeat both parts. KVM and TCG also verified
the map and report after the last program change. This experiment covers
VM application startup. It cannot replace the privileged EFI or radio
driver, and it does not preserve application state across a power cycle.

## Live shell

On the same Predator boot, the [controller](../../harness/live/bridge.py)
checked the halted program at NEXT 58 and installed a 1,944-byte
[terminal](../../harness/live/terminal.seed) with 2,216 bytes of assets.
After a deliberate reconnect the controller verified the active hash
and receipt. The program waited at PC 124 with NEXT 98. The
[measurements](x86-ble/live.json) cover one physical session on the
ThinkPad and Predator and four QEMU configurations. PCI labels affect
the tile layout, so the generated programs have different hashes.

| Predator keyboard | Screen confirmed by the user | ThinkPad observation |
|---|---|---|
| `6*7` | T 42 | One submitted line, one installed rule. READ, WRITE and RUN took NEXT from 98 to 101. |
| `7*8` | P 56 | The local count rose to one. NEXT stayed at 101. |

The authenticated link was open during both answers. Status polls
continue without consuming NEXT. The remote request took 1,710 ms
from detecting the yield through receiving the RUN reply. That excludes
the initial polling delay. We have no timing measurement of the local
answer. There were no transport retries, USB moves, reboots or additional
pairings. During a 45.008 s sample covering those two inputs, the
ThinkPad service used 0.126 s of CPU time (0.28% of one core) and ended
at 38.2 MiB of memory. This includes the launcher, excludes system
Bluetooth services and measures mostly waiting. No model was running
in the controller.

To reproduce, follow the [live shell guide](../../gate/x86/ble/README.md#live-shell)
with a fresh version 2 target. Supply `--status-file` with an unused
path in the private runtime directory and read the aggregate counters
after each prompt. For the resource sample run the operator with
`systemd-run --user --collect --unit=positron-live --working-directory="$PWD"`
before the absolute path to `uv` and its arguments. Sample
`systemctl --user show -p CPUUsageNSec -p MemoryCurrent positron-live.service`
twice, 45 seconds apart. Divide the CPU counter difference by elapsed
monotonic time in nanoseconds. Avoid recording the session key, receipts
or user submissions. The running service used the initial wording of
`help where`, subsequently shortened to fit the five response lines.

![QEMU display after the first two expressions](x86-ble/live-shell.png)

The [QEMU test](../ble_live.py) uses a simulated radio and the real
keyboard path. After `6*7` and `f(x)=x*x+1` the peer disconnects.
New operands, two function call spellings, Tab recall and a Backspace
edit yielded 56, 50, 50, 65 and 15 on screen. NEXT remained 47.
The test verifies the three meter lengths, drops a reply, recovers with
one retry, checks a downloaded uppercase rule and confirms that `exit`
leaves all 8 KiB zero. After building the BLE image, run

```sh
python3 -m bench.ble_live --accel tcg
python3 -m bench.ble_live --accel kvm
```

Add `--cold` to each command with the pinned Intel firmware available
locally to simulate revision 16. The illustration is a separate KVM
capture using synthetic input. Only QEMU tested disconnected execution
and the new function with this shell. Power loss and controller process
exit still end the shared workspace.

For a separate capacity check, run
`python3 -m unittest tests.test_x86_ble.MachineTests.test_live_terminal_compiles_rules_and_reuses_them_locally`.
The [host test](../../tests/test_x86_ble.py) compiles the C interpreter,
checks refusal with one occupied workspace byte and restarts the shell
after an orderly exit. It fills all 32 slots with degree 10 functions
and compares 1,000 calls against Python integer arithmetic reduced to
32 bits. Each call must leave NEXT unchanged.

## Operator line

The user reported a flickering **OPERATOR** line on the Predator during
the live shell session. Every authenticated poll cleared a 496 by 36
rectangle before drawing the same content. The [console](../../gate/x86/ble/console.c)
now updates the label only on a phase change. A new number replaces
the pixels of the digits directly, including their background.
Neither change affects the authenticated timeout or the polling rate.

The [host test](../../tests/test_x86_ble.py) marks a simulated framebuffer
and counts distinct logical pixels overwritten at scale 1. It compares
the complete row with a reference rendering through a counter carry and
two phase changes. A final screenshot alone would miss a clear followed
by a repaint. [Measured results](x86-ble/operator-line.json) follow.

| Operation | Original version 2 | Updated |
|---|---:|---:|
| 100 identical authenticated display updates | 17,856 | 0 |
| Increment NEXT, left of the digits | 14,472 | 0 |
| Increment NEXT, total | 17,856 | 1,120 |

Run `python3 -m unittest tests.test_x86_ble.MachineTests.test_operator_status_does_not_blank_during_polls`.
Use the test from `c350b7e` for the table above. That test with the
console from `3f1f40f` fails the zero-write check.
After building the BLE image, run `python3 -m bench.ble_live --accel tcg`
and repeat for `bench.ble_monitor` and `bench.ble_rollback`, then use
`--accel kvm` for all three. Both modes verified the shell, diagnostics
and the transition from RAM TRIAL back to OPERATOR after timeout.
The standard TCG run, unsupported radio and a revision 16 KVM monitor
run also passed. The next build included the fix on the physical stick.

## Controller display and local recovery

The Predator booted the [new loader](x86-ble/surface-manifest.json) and
the user confirmed a steady status bar. They also reported that the
shell itself was still narrow. The first controller layout fills the
background, title and footer, but uses the old 19-column, seven-row
pad for typing and results. The [capture](x86-ble/wide-shell.png)
shows this limitation with simulated data.

The [measurements](x86-ble/surface.json) cover the following checks.

* The previous loader was saved on the ThinkPad and as
  `EFI/POSITRON/BLE2.EFI` on the SanDisk. After the update a read-only
  remount verified all 100 files, including 94 unchanged files. The
  optional `START.PIX` contains 7,277 points. The two KVM readback boots
  loaded the revision 16 and AX211 models and each returned 91.
* The first 30-second F3 window timed out. The next matched. The
  authenticated Predator reported source `e5fc1a5b8c5e0b03`, 34 USB
  buffers, an already running radio and zero USB retries. The ThinkPad
  installed 3,804 program bytes and 3,231 asset bytes. After reconnect
  it verified the program digest and last receipt at NEXT 64. The first
  remote request installed one rule in 1.62 seconds with zero transport
  retries. This times the controller's handling of a single request.
* The host test above measured zero writes on 100 unchanged polls.
  Incrementing the smaller counter touched 280 logical pixels at scale
  one, all inside the counter. Both keyboard scan sets recognized left
  and right modifiers and ignored a held Delete key.
* KVM and TCG each exposed a 640 by 384 drawing area on a 1280 by 800
  framebuffer at scale two. A program repainted every logical pixel
  below the reserved 16 rows and a key painted an entire scan line.
  Both modes separately ignored a partial record and an oversized
  artwork file and still paired. The wide layout also ran the five
  offline answers from the [live test](#live-shell).
* Each recorded recovery boot exercised Ctrl+Alt+Del during a keyboard
  read and a provisional replacement. The local screen accepted typing
  and refused command fragments. After F2 the old key failed, a new
  operator verified the original program and RAM, and the pending
  trial had rolled back. The paused program resumed after the first
  takeover. The physical session was left active, so hardware recovery
  remains unverified.

To reproduce this first layout use commit `f6cc3b0`. Build `x86-ble`
and run the following with each accelerator.
Use the [kit readback procedure](../../gate/x86/ble/README.md#prepare-a-spare-stick)
for the USB comparison. The emulator uses a synthetic peer.

```sh
python3 -m bench.ble_surface --accel tcg
python3 -m bench.ble_live --accel tcg --wide
```

## Full-width terminal

The [new program](../../harness/live/wide.seed) draws the prompt,
draft and output with horizontal spans. The [first layout](#controller-display-and-local-recovery)
used the loader's 19-column pad for those. The new shell combines a
downloaded [font](../../harness/live/font.py), a 12 by 20 character
cell and 16-pixel side margins. At the bottom, output continues at the
top with a blank line ahead. `clear` clears the transcript and retains
the installed rules. The [measurement file](x86-ble/terminal.json)
separates hardware, emulation and host checks.

![Synthetic QEMU transcript with a long remote and local answer](x86-ble/terminal.png)

The user ended the first program with `exit`. The ThinkPad checked
that the expected version was halted at NEXT 70 with no staging or
pending trial. The four-instruction probe below returned 960 by 524
usable logical pixels on the physical Predator. The corresponding
terminal fits 77 columns and 21 rows. These dimensions come from the
VM and the layout calculation. The illustration above uses a separate
QEMU boot at 50 columns and 14 rows.

```text
set r0 2026
yield
screen r0
halt
```

The [scripted run](../../bench/ble_typing.py) replaced the halted probe.
The same program ran under KVM, TCG and on the Predator. It substitutes a
fixed byte stream for the keyboard instruction. The ThinkPad answered
one `upper` request and sent the rule. The program corrected an error
at the physical line boundary, submitted 80 bytes, recalled with Tab
and submitted again. The controller verified the final 74-byte result,
two local answers, one installation and an orderly exit. It reconnected
at NEXT 134 with the expected program and receipt. There were zero
transport retries and zero new VM faults on the physical run. The
interactive program then took over the same boot by Bluetooth. The
controller sent 3,156 code bytes and 2,216 asset bytes, reached the
keyboard read at PC 322 and verified the digest and receipt on reconnect
at NEXT 181. No transport retries were needed. The sequence required no
new pairing, disk write on the target or USB move. At NEXT 190 the
interactive controller reported three remote answers, three local
answers, two rules and zero retries. Only aggregate counters were
recorded. The physical display still needs an independent check.

For a repeatable keyboard and framebuffer test, run these commands
after building `x86-ble`. Repeat each QEMU command with `--accel kvm`.

```sh
python3 -m bench.ble_live --accel tcg --wide
python3 -m bench.ble_live --accel tcg
python3 -m bench.ble_typing --accel tcg
python3 -m unittest tests.test_x86_ble.MachineTests.test_full_width_input_and_output
```

The two wide QEMU boots read 42-cell answers directly from the
framebuffer, checked five local answers while disconnected, recovered
a dropped reply and checked `clear` and `exit`. The original pad ran on
both accelerators. The host test exercises the C VM at four viewport
sizes, including the reported Predator size. It checks glyph pixels
before and after editing and repeats Tab and Enter twelve times per
size without advancing NEXT. The [live procedure](../../gate/x86/ble/README.md#scripted-terminal-check)
requires a known disposable halted program on the current loader.

## Physical Bluetooth throughput and latency

The ThinkPad delivered about **101 useful bytes per second** when
installing the [full-width terminal](#full-width-terminal) on the
Predator. The [measurements](x86-ble/link-rate.json) include startup
checks, program and asset uploads, drawing, reconnect and verification.
The timer starts with an authenticated connection. Bluetooth discovery
and pairing precede it.

| Physical shell | Code + asset bytes | Install to ready | Useful bytes/s |
|---|---:|---:|---:|
| [Original](x86-ble/live.json) | 1,944 + 2,216 | 45.670 s | 91.1 |
| [First controller layout](x86-ble/surface.json) | 3,804 + 3,231 | 69.115 s | 101.8 |
| [Full-width terminal](x86-ble/terminal.json) | 3,156 + 2,216 | 53.140 s | 101.1 |

With the last shell running, the ThinkPad sampled Bluetooth packet
counters for 24 seconds. The adapter had one connection at both ends
of the sample. NEXT, remote and local counts stayed constant. No
transport retries occurred. Times below use the ThinkPad clock.

| Interval | Samples | Median | Range |
|---|---:|---:|---:|
| One outgoing ATT request to incoming reply | 204 | 89 ms | 69–134 ms |
| First request to final reply of an authenticated status poll | 34 | 523 ms | 519–569 ms |
| Start of one poll to start of the next | 33 | 675 ms | 672–721 ms |

In that run the [operator](../../harness/x86_ble.py) sent 19 payload bytes per
acknowledged write. A 39-byte status request takes three writes.
The [target](../../gate/x86/ble/att.c) returns at most 22 bytes per
read, so the 52-byte reply takes three reads. The [controller](../../harness/live/bridge.py)
waited another 150 ms after polling. A 128-byte upload block needs
eight writes and three reads for the acknowledgment. These sequential
exchanges explain why small payloads take appreciable time.

At 11 remote commands, the last service time was 1.350 s and the
maximum was 1.889 s. This measures reading a submitted line, answering
it and receiving the RUN reply. It excludes initial detection by
polling. Learned commands can run locally without waiting for that
exchange. The sample gives no direct measurement of Enter to display,
one-way delay, reverse bulk throughput or peak radio capacity.

### Repeat the measurement

1. Start the [live shell](../../gate/x86/ble/README.md#live-shell) with
   an aggregate status file in a transient user unit as described
   [above](#live-shell). Read the monotonic timestamps of `installing`,
   `drawing` and `ready` in `journalctl --user -b -u positron-live.service -o short-monotonic`.
   Divide code plus asset bytes by the time from installing to ready.
2. Leave the prompt idle with one Bluetooth connection. Read the Linux
   HCI adapter's `acl_tx` and `acl_rx` counters using `HCIGETDEVINFO`
   about every millisecond. Timestamp changes with a monotonic clock.
   The longest sampling gap here was 3.7 ms. No packet contents were
   collected. Check that status counters and NEXT stayed constant.
3. Pair each transmit increment with the following receive increment.
   When both counters advance together, the previous response and the
   next request share a sample. Separate groups at idle gaps over 100 ms.
   Discard partial groups at the two edges. Verify six pairs per poll.
   Each JSON row holds alternating transmit and receive times in ms
   since the start of the sample. Subtract the first value from the last
   for poll latency and consecutive first values for polling cadence.

## Shorter connection interval

On the same physical Predator boot the ThinkPad requested a 15 ms
connection interval. The running shell and loader stayed unchanged.
The [second 24-second sample](x86-ble/interval.json) used the same
packet counters as the [baseline](x86-ble/link-rate.json). Both had
one connected peer at each end, NEXT 214, 11 remote commands, 3 local
answers and zero transport retries. No command contents were recorded.

| Median | Original interval | After request |
|---|---:|---:|
| ATT round trip | 89.22 ms (204) | 29.68 ms (432) |
| Authenticated poll | 523.36 ms (34) | 178.37 ms (72) |
| Poll start to next poll start | 675.09 ms (33) | 330.10 ms (71) |
| Host pause | 151.80 ms | 151.94 ms |

To repeat with the earlier loader, first verify that the local controller
and connection handle belong to the connected POSITRON service. With local
administrator authorization run `hcitool -i hci0 lecup HANDLE 12 12 0 500`
for that connection, substituting its current handle. The two interval
values are in 1.25 ms units, latency is zero and supervision timeout is
five seconds. Disconnect ends the change. Repeat the idle measurement
above. The second sample started mid-poll and ended after a complete
poll. The largest sampling gap was 2.63 ms. These are measured response
times. We did not capture negotiated event spacing or reinstall the
terminal. A new physical deployment is needed to measure throughput.

## Fewer Bluetooth round trips

The [next EFI build](x86-ble/fast-manifest.json) sends an LE connection
parameter request after authentication, once per connection. A central
can [decline it](https://github.com/torvalds/linux/blob/v6.12/net/bluetooth/l2cap_core.c#L4352-L4396).
The model checks the request bytes and always declines. Both
[TCG](x86-ble/fast-tcg.json) and [KVM](x86-ble/fast-kvm.json) produced
the same counts across two fresh boots each. The old and new operator
paths both ran against the new EFI image, with the same wide terminal
and assets as the 5,372-byte physical baseline.

| Work | Legacy ATT round trips | Fast ATT round trips | Fast writes without response |
|---|---:|---:|---:|
| Install, draw and verify reconnect | 573 | 132 | 317 |
| Idle status | 6 | 4 | 2 |
| First calculation including status | 24 | 12 | 7 |

One round trip counts one acknowledged write or one read, including
each read continuation. Discovery, connection setup and LE signalling
are excluded. Fast installation used 27 signed requests, each ending
in an acknowledged write, and 105 reads. The 317 other writes still
consume radio capacity. These counts cannot predict elapsed time.

The [test](../../bench/ble_fast.py) typed `6*7`, checked **T 42**,
typed `7*8` and found **P 56** in the framebuffer before the next
poll. The first result needed two action receipts instead of three.
The second used no action. An [independent Bumble client](x86-ble/fast-interop.json)
verified a single 512-byte write and four 128-byte reads at MTU 23.
Host tests dropped a queued fragment, lost an execution receipt and
checked that a capability query could not confirm a trial.

```sh
./positron build gate --platform x86-ble
python3 -m bench.ble_fast --accel tcg
python3 -m bench.ble_fast --accel kvm
uv run --no-project --with bumble==0.0.236 python -m bench.ble_interop
python3 -m unittest tests.test_x86_ble tests.test_x86_radio
```

On a future Predator boot, use the [live shell](../../gate/x86/ble/README.md#live-shell)
and record `fast`, `streaming`, `transport_retries`, `install_bytes_per_s`
and `last_poll_ms`. The 100 ms gap rule above applies only to the old
controller. The new fast controller pauses 20 ms and queues writes.

## Direct wireless datagrams

The [Predator report](x86-ble/surface.json) gives PCI 8086:A370,
revision 10 and subsystem 1A56:1552. Linux maps this pair to the
[Killer 1550i](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/drv.c#L538)
and the [9560 configuration](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/cfg/9000.c#L174-L177)
uses the [9000 firmware family](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/cfg/9000.c#L12-L29).
The [ThinkPad inventory](x86-link/radio.json) identifies a separate build.
Run `python3 -m bench.wifi_probe` with both local firmware files installed.
The [offline result](x86-ble/wifi-probe.json) checks pinned SHA-256,
record bounds, alignment and matching version fields. It counts 13 and
60 [runtime records](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/file.h#L63-L79)
including separators. Keep firmware bytes out of Git.

One direct frame carrying 535 bytes can hold the largest signed request.
The largest reply uses 176 bytes. In
`tests.test_x86_ble.MachineTests.test_datagram_receipt_recovers_over_att`
a private Unix datagram pair delivered a 512-byte write and run to the
host build of the C dispatcher. The test discarded the reply, then
resent the same request through ATT. It recovered the identical receipt
and found the VM still yielded at 42. Only a new run advanced it to 43.
LOCAL ONLY blocked the original datagram until released.

Repeat the host test with
`python3 -m unittest tests.test_x86_ble.MachineTests.test_datagram_receipt_recovers_over_att`.
The rerun on 18 December passed. Both transports were local substitutes.
The test did not use the Predator or establish physical failover.

On the [USB boot](WIFI-INIT.md#generation-13-from-usb) the Predator
received ALIVE, applied calibration and configured coexistence.
It [heard the ThinkPad](WIFI-INIT.md#direct-thinkpad-group), then tested
an [unassociated station](WIFI-INIT.md#unassociated-station) and an
[empty auxiliary queue](WIFI-INIT.md#empty-transmit-queue). The
[direct association](WIFI-INIT.md#direct-association) succeeded on both
laptops. The [next trial](WIFI-INIT.md#wpa2-authorization) exchanged
public keys over Bluetooth but lost the control link during calibration.
It never reached WPA2. On a [new boot](WIFI-INIT.md#calibration-after-restart)
the Predator confirmed the stop in the final calibration reply.
The Predator then [completed WPA2 twice](WIFI-INIT.md#both-laptops-confirm-authorization).
The ThinkPad authorized each station. On a later group the laptops
[exchanged a verified reply and a 16 KiB object](WIFI-INIT.md#application-delivery).
A subsequent [eight-object trial](WIFI-INIT.md#eight-objects-on-one-association)
reused one association between objects. Bluetooth still loads the
trials. Longer connections and recovery over Bluetooth after a lost
Wi-Fi reply remain open.

On 17 December the [initialization sequencer](../WIFI.md) prepared
138 transfers covering the nine INIT sections of the Predator file.
The [model run](x86-ble/wifi-alive.json) checked the 548,520 bytes
against an independent parse, accepted a synthetic ALIVE and stopped at
all 149 injected timeouts. Run `python3 -m bench.wifi_alive` with the
same firmware. The EFI binary contains none of this prototype.

## Observer replacement

On 17 December 2026 local time, a separate ThinkPad process monitored
the running Predator shell's aggregate status file. It reused the
[operator journal](../operator/local_agent.py) and the
[E0 monitoring, integrity and client checks](../operator/e0_score.py).
The [runner](../ble_watch.py) has no BLE client and never reads a boot
key. It recorded only publication times, NEXT, transport retry counts and
observer lifecycle data. The controller publishes ready status following
authenticated polling. The file itself is a host observation with no
independent proof of origin.

Each trial ignored the existing file until a newer ready report arrived.
After that first sample and its journal head were durable, the parent
killed the observer, verified its exit and recorded the cut. A newly
spawned observer opened the same chain in resume mode. It accepted only
newer reports. The original controller stayed connected and retained
the keyboard session. No client submitted a command during these tests.

| Saved trial | First sample | Successor start | Further samples | Journal | Seven-second coverage | One-second coverage |
|---|---:|---:|---:|---|---:|---:|
| [1](x86-ble/watch/1/score.json) | 0.104 s | 0.198 s | 3 | verified | 3/3 | 4/21 |
| [2](x86-ble/watch/2/score.json) | 2.825 s | 2.919 s | 3 | verified | 3/3 | 4/21 |
| [3](x86-ble/watch/3/score.json) | 2.824 s | 2.922 s | 3 | verified | 3/3 | 4/21 |

Times are relative to each baseline. These are three cuts on one idle
boot. NEXT remained 214 with zero retries. A fixed seven-second bucket
allows two seconds beyond the original five-second idle publication
period. All three runs failed the E0 one-second requirement for fresh
progress reports. Freshness here means a new controller publication,
even when the accepted action counter stays still. Client outcome was
**unknown** in every trial. There were no independent client receipts.

To reproduce with a running [shell](../../gate/x86/ble/README.md#live-shell)
and then check the archived trials without access to either laptop, run

```sh
python3 -m bench.ble_watch build/watch-1 --status-file "$XDG_RUNTIME_DIR/positron-terminal.json"
for n in 1 2 3; do
    d=bench/results/x86-ble/watch/$n
    python3 -m bench.ble_watch "$d" | diff -u "$d/score.json" -
done
python3 -m unittest tests.test_ble_watch
```

The updated controller publishes a completed idle poll when at least
250 ms have elapsed since the last report. It adds no radio requests.
A [timing replay](../../tests/test_ble_watch.py) applied this schedule to
both packet-counter captures. Each trace had a publication in every
one-second bucket from second 1 through second 22 (exclusive). This
replays timestamps only. The [later live tests](#writer-replacement)
measured actual publications after switching controllers.
The observer did not replace the writer, supervisor, relay or decision
worker. No RISC-V heartbeat, model, user-visible result or isolation
claim follows from this check.

## Writer replacement

On 17 December 2026 the ThinkPad replaced a writer while the Predator
stayed at the wide terminal's input prompt. The [runner](../ble_handoff.py)
reserved the last 16 bytes of the terminal's scratch area at 40944 after
reading all zeroes. The parent relay verified the child writer's durable
intent, sent the marker and killed the child after receiving the reply
but before delivering it. The parent closed that channel, reaped the
writer and reconnected. The successor used the private journal and a
fresh authenticated program digest, instruction position, NEXT and
receipt. It compared the receipt with the tag computed for the exact
request. It then checked RAM and recorded a separate intent to restore
zeroes. It never sent the marker a second time.

| [Recorded cuts](x86-ble/handoff-d1bf4fb/results.json) | NEXT at start | NEXT after verification | Marker writes | Restores |
|---|---:|---:|---:|---:|
| QEMU TCG and KVM, before dispatch, once each | 51 | 53 | 0 | 0 |
| QEMU TCG and KVM, after dispatch, once each | 51 | 56 | 1 | 1 |
| Predator, after dispatch, once | 214 | 219 | 1 | 1 |

The first physical discovery attempt found no radio after the previous
controller stopped. There was no journal or request. After the connection
cleared, NEXT was still 214. From preparation, the writer died at 0.993 s,
the successor verified NEXT 216 and the receipt for WRITE 215 at 5.985 s
and the zero check completed at 9.091 s. The private journal verified
locally. The published projection omits the marker, tags and session
material, so it cannot independently authenticate the physical events.

The [new controller](../../gate/x86/ble/README.md#recover-a-waiting-terminal)
read the 32 rule slots in 16 requests. It recovered four installed rules,
reached NEXT 235 and reported zero transport retries. It left the program
and display in place. Temporary state held only by the old ThinkPad
process was lost. This run used the previous loader without fast transfers.
The new SIGTERM cleanup handler was added after the switch.

Two more observer replacements on that boot covered all 21 one-second
intervals in each run. There were [31 fresh reports](x86-ble/handoff-d1bf4fb/watch/score.json)
before restoring the 15 ms interval request and
[64 afterward](x86-ble/handoff-d1bf4fb/tuned/score.json). The first ready
report showed a 525 ms poll. The median of the 64 later reported poll
times was 179 ms. These measurements exclude the gap between controllers.

The owner reported [deliberately dropping the link](x86-ble/handoff-d1bf4fb/followup.json)
after both tests. The controller stopped about 865 seconds after reporting
ready, measured between service log entries. Only the two windows above
were scored. The last status file showed two retries and no current NEXT.
Discovery found one POSITRON advertiser. Adoption stopped before rule
recovery, and the previous key yielded no verifiable status reply.

After [fresh F3 pairing](../../gate/x86/ble/README.md#audio-pairing),
two connections authenticated with a different session key. The same
terminal digest was present at NEXT 1 with no staged upload or trial.
The program was paused at keyboard instruction 321. The operator issued
no RUN and left input local. The observations establish program identity
and pause state. They cannot identify the exact shortcut or attest to
every byte of retained memory.

Rehearse the cuts on the modeled radio, then rescore the live observers.
Use `--accel kvm` on a host with KVM to repeat the second pair.

```sh
./positron build gate --platform x86-ble
python3 -m bench.ble_handoff --accel tcg --cut before
python3 -m bench.ble_handoff --accel tcg --cut after
for run in watch tuned; do
    d=bench/results/x86-ble/handoff-d1bf4fb/$run
    python3 -m bench.ble_watch "$d" | diff -u "$d/score.json" -
done
python3 -m unittest tests.test_x86_ble tests.test_ble_live tests.test_ble_watch
```

All four rehearsals checked the framebuffer for `T 42`, `P 56` and
`T RAM` across adoption. There was no independent client on the physical
machine, so client continuity remains **unknown**. The parent relay
survived each cut. Relay failure, another interruption during cleanup,
simultaneous writers on different hosts and a full supervisor on x86
remain untested.

## Freehand task rehearsal

Can the existing terminal stay useful during a long task on the ThinkPad?
The [rehearsal](../ble_freehand.py) substitutes a single synthetic task
for the agent. It drives the normal QEMU keyboard, terminal bytecode,
authenticated controller and modeled USB radio. The task and status lines
are private to this test. They are absent from the deployed shell.

| Action | Framebuffer check |
|---|---|
| Teach `sq(x)=x*x`, then submit `ask 1 sum squares 1 to 6 as an integer` | `T 1 WORKING` |
| Disconnect Bluetooth and type `sq 8` | `P 64` |
| Complete the fixture on the host, type `ask 1` offline and reconnect | `T 1 DONE 91` |
| Reopen the task journal and repeat the original submission | `T 1 DONE 91` |
| Submit different text under ID 1 | `T 1 CONFLICT` |

[TCG](x86-ble/freehand/tcg.json) and [KVM](x86-ble/freehand/kvm.json)
each recorded one synthetic start. The last three lines consumed nine
action receipts per run on the legacy transport. Both used the terminal
digest from the physical handoff. The controller process survived.

The fixture uses a subset of the
[schema 1 event stream](https://github.com/microsoft/FreeHand/blob/main/docs/usage.md#headless-runs).
Only a successful exit and a final `done` event matching the session path
can produce a short decimal reply. The input includes a retry and repeated
text. Keeping only the final answer prevents duplicated text. Unit tests
cover a conflicting ID, an interrupted start, damaged history, malformed
results and tool output that must stay private.

```sh
./positron build gate --platform x86-ble
python3 -m unittest tests.test_ble_freehand
for accel in tcg kvm; do
    python3 -m bench.ble_freehand --accel "$accel" | diff -u "bench/results/x86-ble/freehand/$accel.json" -
done
```

Use just TCG where KVM is unavailable. The result 91 was supplied by the
fixture. The guest used the emulated radio. The test ran without
Freehand, a model provider or a TCP link. It covers split execution and recovery
only. Real inference, process cancellation, isolation and a resident
agent remain [future work](../../PLAN.md#freehand-over-bluetooth).

## Physical evidence and open work

The Predator PH315-52 reported Intel USB host 8086:A36D and Bluetooth
8087:0AAA revision 0002 on PCI 00:14.0, USB root port 14, in a read-only
Windows inventory. Recheck locally in PowerShell. Do not publish instance
identifiers or device addresses.

```powershell
Get-PnpDevice -PresentOnly -Class Bluetooth |
  Where-Object { $_.InstanceId -like 'USB*' } |
  Get-PnpDeviceProperty -KeyName DEVPKEY_Device_HardwareIds,DEVPKEY_Device_LocationPaths |
  Select-Object KeyName,Data
Get-CimInstance Win32_PnPEntity |
  Where-Object { $_.PNPClass -eq 'USB' -and $_.PNPDeviceID -like 'PCI*' } |
  Select-Object Name,HardwareID
```

On the ThinkPad X1 Carbon Gen 12, Linux reported 8086:7E7D at 00:14.0
and 8087:0033 on USB port 10. Interface 0 used full speed, interrupt IN
81 and bulk endpoints 02 and 82, all with 64-byte packets. The kernel log
named `ibt-0180-0041.sfi` and its matching DDC. To check the local adapter
without publishing a device address, use

```sh
cat /sys/bus/pci/devices/0000:00:14.0/{vendor,device}
readlink -f /sys/class/bluetooth/hci0
cat /sys/class/bluetooth/hci0/device/../{idVendor,idProduct,speed}
cat /sys/class/bluetooth/hci0/device/ep_*/{bEndpointAddress,wMaxPacketSize}
journalctl -k -b --no-pager | grep 'Bluetooth: hci0: Found.*ibt-'
```

On the ThinkPad the Linux BlueZ adapter completed one four-second
discovery with Bleak 3.1.0 filtered to the POSITRON service. It found
zero matches with the Predator in Windows. This confirms the client could
start discovery. It provides no evidence of delivery or range. To repeat
without printing other devices, run from the source checkout

```sh
uv run --no-project --with bleak==3.1.0 python - <<'PY'
import asyncio
from bleak import BleakScanner
from harness.x86_ble import SERVICE
async def probe():
    devices = await BleakScanner.discover(timeout=4, service_uuids=[SERVICE])
    print(len(devices))
asyncio.run(probe())
PY
```

The USB revision does not select the Intel firmware build. For the
Predator's expected Jefferson Peak family, [Intel's Linux driver](https://github.com/torvalds/linux/blob/v6.12/drivers/bluetooth/btintel.c#L1765-L1787)
uses hardware variant, hardware revision and firmware revision. The
device revision from Read Boot Parameters selects files for other,
older families. The three version fields are checked by the guest before
a cold download. The audio build selected revision 16 on one failed
physical boot. The first successful runs could not distinguish a warm
controller from a cold firmware download. Version 2 reported an already
operational radio on its first physical trial. Radio range, physical key revocation, recovery
after a controller failure and the ThinkPad as a target remain open. This image inherits firmware
page tables and lacks independent recovery from a privileged driver
failure. It does not establish the isolation of the ring-3 test image.

The implementation follows the [xHCI register and ring specification](https://www.intel.com/content/dam/www/public/us/en/documents/technical-specifications/extensible-host-controler-interface-usb-xhci.pdf),
[Bluetooth USB transport](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core_v6.3/out/en/host-controller-interface/usb-transport-layer.html)
and [ATT packet formats](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/Core_v7.0/out/en/host/attributeprotocol-att--specification.html).
The [Linux Intel driver](https://github.com/torvalds/linux/blob/v6.12/drivers/bluetooth/btintel.c)
and [USB transport](https://github.com/torvalds/linux/blob/v6.12/drivers/bluetooth/btusb.c)
provide references for the vendor firmware message layout and endpoint
selection. No third-party driver source or firmware is linked into the image.

## Native touchpad and live releases

On 17 December 2026 the [experimental image](x86-touch/manifest.json)
booted with a simulated radio on QEMU. Follow the [reproduction guide](../../gate/x86/touch/README.md).
Each cell below is one run. The controller reads the generation from
both the resident receiver and the code actually running in the slot.

| Experiment | KVM | TCG | Observed result |
|---|---|---|---|
| i8042 and pointer | [run](x86-touch/x86_touch-kvm.json) | [run](x86-touch/x86_touch-tcg.json) | A missing PCI function failed cleanly. The PS/2 path acknowledged twice, survived a lost reply and moved the crosshair from (128,64) to (151,55). The framebuffer showed the pressed color and a typed A. Esc paused input and Ctrl+Alt+Del blocked remote writes. |
| Bluetooth release | [run](x86-touch/touch_handoff-kvm.json) | [run](x86-touch/touch_handoff-tcg.json) | The receiver rejected incomplete, wrong-key, malformed and damaged updates. A dropped connection and a missed deadline restored generation 1. Generation 2 survived confirmation and reconnect, rejected replay and started PS/2. |
| Hot USB release | [run](x86-touch/touch_usb-kvm.json) | [run](x86-touch/touch_usb-tcg.json) | A read-only synthetic volume with a fragmented file was attached through QMP. A changed payload left generation 1 running. A valid insertion switched to generation 2 and the operator could still start PS/2. |

The [native routines](../../gate/x86/touch/ports.S) contain 253 literal
x86 bytes. The [byte check](x86-touch/bytes.json) found them together in
the verified EFI, checked three signed motion cases and exercised a
DesignWare transfer against a small register fixture. It covered abort,
stuck disable, stalled transmit and stalled receive. It cannot establish
that the physical device, timing or HID report layout matches. The
scheduler, protocol and device checks use compiled C. The release
signature and new-generation tests exercised real verification code with
temporary keys. QEMU does not test the physical radio.

The [SanDisk readback](x86-touch/readback.json) matched the boot loader
and public key after a read-only remount. The previous image is backed
up as `EFI/POSITRON/BLE4.EFI`. The private signing key stayed on the
ThinkPad. No controller session, key files or raw motion reports are
part of the published measurements. The Predator booted and paired on one automatic
listening window. Its [inventory](x86-touch/live-initial.json) returned
15 AML tables, both SYNA7DB5 and ELAN0504 literals and Intel controllers
A368 and A369.

The ThinkPad [transferred](x86-touch/live-update.json) a 4,436-byte
[generation 2 release](x86-touch/generation2.json) over the physical
link in 14.195 seconds including status and confirmation. The candidate
body digest matched both QEMU runs. A new connection [confirmed generation
2](x86-touch/live-scan.json) without reboot or re-pairing. The first
[PS/2 attempt](x86-touch/live-ps2.json) timed out after one byte. Both
I²C probes stopped before MMIO because the PCI memory decoder was off.
The next trials used the same boot.

### Physical driver and dedicated dashboard

The [trial record](x86-touch/predator.json) covers one Predator on
17 December. Each release was signed on the ThinkPad, installed in
RAM over Bluetooth and checked after reconnect. The separate KVM
rehearsals used PS/2 and tested local takeover. QEMU had no Synaptics
device. The intermediate drivers are identified by digest. The final
[driver build](x86-touch/generation6.json) and [dashboard](x86-touch/panel.json)
are reproducible from the source.

| Generation | Transfer and confirmation | Physical observation |
|---|---:|---|
| 3 | 14.174 s | Both register addresses failed the range check (8). |
| 4 | 14.508 s | Both controllers lacked assigned register addresses (9). |
| 5 | 14.487 s | Both reported a low-power state (10). |
| 6 | 14.225 s | Both enabled. Address 0x15 failed on both. I²C 1 at 0x2C returned Synaptics 06CB:CD41. |

Generation 6 requested D0, waited 12 ms, assigned a register window
to each unassigned and disabled function, enabled memory decoding
and checked the reset and DesignWare registers. The register choices
follow Slim Bootloader's [Coffee Lake reservations](https://github.com/slimbootloader/slimbootloader/blob/master/Silicon/CoffeelakePkg/Include/PchReservedResources.h)
and [Serial IO function map](https://github.com/slimbootloader/slimbootloader/blob/master/Silicon/CoffeelakePkg/Library/PchSerialIoLib/PchSerialIoLib.c).
This run did not test conflicts with other firmware resource layouts.
HID power and reset completed. The 665-byte report descriptor led
to report 2 and buttons at offset 3 followed by signed X and Y.

The owner saw movement and green on press, but also drift after lift.
Generation 6 accepted 6,154 reports in 6,155 polls. Generation 7 ignores
successive identical button and relative motion bytes. That can discard
genuine equal deltas. The owner confirmed the dashboard and stop on
lift. Click feedback on this release is unconfirmed on hardware. The
host C test repeats each of two samples 100 times and checks both the
suppression and the change to green on press.

![Predator inventory replayed by the signed runtime in QEMU](x86-touch/replay.png)

This is a half-size QEMU replay of the first authenticated snapshot.
The top status line belongs to QEMU. The pointer area is empty in
emulation. [KVM](x86-touch/sim-kvm.json) and [TCG](x86-touch/sim-tcg.json)
checked the original EFI digest and linker offsets, drew the scene and
a patch and cleared the dashboard on local takeover.

The physical [first scene](x86-touch/panel.json) used 313 commands,
4,319 bytes and 37 acknowledged drawing requests. The [follow-up](x86-touch/panel-refresh.json)
used 58 commands, 1,082 bytes and 10 requests. Neither had a retry.
From sampling to the result file timestamp the two runs took roughly
16.3 and 4.0 seconds, including verification. Each block drew directly
to the visible framebuffer. These are approximate controller times,
not scanout measurements. The hardware map and activity text reflect
the last sample. Only the pointer and link badge ran locally.
See the [reproduction steps](../../gate/x86/touch/README.md#dedicated-screen).
USB insertion on the physical Predator and recovery from a native hang
remain untested.

### Resident text and performance

On the same Predator boot, [generation 8](x86-touch/physical8.json)
installed a dashboard with two command buffers. It kept the old
picture visible during transfer. The replacement took 12.719 seconds
to send, draw and verify, including 33 data blocks. The local draw
took 587,211 µs. A full repaint still touches the visible framebuffer.
The [generation 7 baseline](x86-touch/panel-refresh.json) is reproducible
at commit `7c03cb1`.

| Operation | Application bytes | Drawing or text requests | Time |
|---|---:|---:|---:|
| Generation 7, repaint panels with note and next step | 1,082 | 10 | about 4.0 s including sampling overhead and verification |
| Generation 8, same note and next step | 81 | 1 | 300.65 ms |
| Generation 8, next step alone | 22 | 1 | 179.04 ms |
| Generation 8, activity and note | 72 | 1 | 240.18 ms |

The [three timings](x86-touch/edits8.json) measure request through
authenticated receipt on an established connection. They exclude
connection setup. The earlier estimate uses a different timing boundary.
The payload comparison is direct. The combined update used 92.5% fewer
application bytes. The frame counter stayed at one, edits increased from
zero to three, and there were no retries. Each row is a single observation.

The Predator reported architectural performance monitoring version 4
with four programmable and three fixed counters, each 48 bits wide.
These are capabilities from CPUID leaf 0AH as defined in the
[Intel architecture manual](https://cdrdv2-public.intel.com/874240/325462-090-sdm-vol-1-2abcd-3abcd-4.pdf).
No event counters were enabled or read. Two one-second samples recorded
1,806 and 1,772 runtime dispatches, 82 and 81 pad polls, and 1,500 µs
mean pad service time in both. The graphs describe this runtime's work.
They do not measure overall CPU utilization.

![Tab opens the local performance view in QEMU](x86-touch/screen8.perf.png)

This is the [KVM replay](x86-touch/obs8-kvm.json), with simulated timing
and no physical touchpad or enumerated Intel PMU. [TCG](x86-touch/obs8-tcg.json)
also preserved the old image after an incomplete transfer and a malformed
multi-line edit. Both switched to the performance view, returned to a
pixel-identical edited map and cleared it on Ctrl+Alt+Del. The physical
counter replies establish sampling. Viewing the graphs on the Predator
has no separate owner confirmation.

### One-shot wired mouse

For this [physical run](x86-touch/mouse9.json) the controller placed
1,797 hand-encoded bytes including a four-byte marker into the existing
generation 8 dashboard, changed its version to 9 and signed the result.
The [byte writer](../../tools/mouse_bytes.py) fills relative branch
distances. No assembler or compiler produced the mouse module. Its first
execution was on the Predator, without a mouse rehearsal. The earlier
dashboard, resident USB helper routines and input extension interface
use compiled code. The dashboard tests exercised generation 8 only.

The receiver accepted the 16,189-byte signed release over Bluetooth.
A separate command started the module. It found 046D:C077 on root port
5. Its report count went from 0 to 215 and then 756 on later connections.
The owner saw amber movement and green on press. The controller sent
two more text updates, including the two device identities, and checked
that the same frame remained active. The recorded connections had zero
retries. No raw input data was retained in the published results.

This establishes one physical mouse on one boot. It does not establish
unplug handling, USB handoff after release, portability or recovery
from a fault. The trial succeeded, so no fault was observed. See the
[operating guide](../../gate/x86/touch/README.md#one-shot-wired-mouse)
for the hardware limits, reproduction commands and how to relinquish
the second slot.

### Cached views and precision input

The [generation 9 readback](x86-touch/before10.json) showed 588,228 µs
for the most recent full map draw. Returning from performance used that
same full redraw. The [generation 10 handoff](x86-touch/physical10.json)
sent a 14,815-byte signed release on the same boot. The controller
staged it with the mouse running, checked that the old driver released
the USB slot and reconnected 046D:C077 on port 5 after confirmation.
The mouse code has the same digest as the first experiment. The new
layout took 12.0 s to transfer, paint and verify. The local draw alone
took 295,656 µs.

The controller then requested [one pair of switches](x86-touch/flips10.json)
using the same local routine as Tab. Drawing the performance panel took
6,591 µs and restoring the map took 6,195 µs. Each direction changed
30,196 of 193,424 logical pixels in the panel. The map returned in about
1.1% of the previous full draw time. The measurements exclude
keyboard handling, Bluetooth latency and display scanout. The receiver
still draws a complete layout in place when the controller replaces it.

The Synaptics 06CB:CD41 accepted the
[precision mode request](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/touchpad-configuration-collection).
The decoder reads the [integrated button](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/touchpad-buttons-report-level-usages)
separately from finger contact. The [first check](x86-touch/verify10.json)
showed seven taps and zero button presses. A [later check](x86-touch/press10.json)
on the same runtime showed 15 taps and 22 button presses. The owner
confirmed clicks near the bottom and in the middle. Only the owner
reported the locations. No coordinates were logged. Both checks had
79 wired mouse reports and zero retries. The precision report count
includes repeated polls of unchanged data. These observations do not
measure missed clicks or establish why the first check showed only taps.

[KVM](x86-touch/obs10-kvm.json) and [TCG](x86-touch/obs10-tcg.json)
verified the same runtime digest, the original receiver layout, rejection
of an incomplete frame and malformed text, pixel-identical restoration
after two Tab keystrokes, and local takeover. Neither emulates this
Synaptics pad. Run `python3 -m unittest tests.test_precision tests.test_cockpit`
for synthetic contact, button, display memory and USB release checks.
The [operating guide](../../gate/x86/touch/README.md#cached-views-and-precision-input)
covers physical reproduction. Cold startup and physical USB detach
remain unverified.

### Native release signing scope

The [signing test](../../bench/touch_authority.py) ran the original
[Predator EFI](x86-touch/manifest.json) in four fresh guests under [KVM](x86-touch/authority-kvm.json)
and four under [TCG](x86-touch/authority-tcg.json). Each group used its own
two disposable keys, A and B. The runtime bodies match the earlier physical
[generation 6](x86-touch/predator.json) and [generation 10](x86-touch/physical10.json)
runs. A6 denotes generation 6 signed once with A. Every offer of A6 in a
group had the same digest over the entire signed file.

| Fresh boot | Trusted key | Offers in order | Final generation |
|---|---|---|---|
| 1 | A | Bluetooth accepted A6 then A10, rejected A10 again and A6. USB rejected A6. | 10 |
| 2 | A | Bluetooth accepted A6. | 6 |
| 3 | A | USB accepted A6. | 6 |
| 4 | B | Bluetooth and USB rejected A6. Bluetooth accepted B6 with only the signature changed. | 6 |

Both groups gave these results. The harness sent stale candidates to the
receiver directly because the normal controller skips them. It checked
the trial before confirming each Bluetooth upgrade, read the media status
for each simulated USB insertion and checked the active generation and
body hash after every offer. A wrong signer could not activate the same
newer code. A reboot reset the generation to 1, allowing an older signed
file again under the original authority. Each guest used fresh Bluetooth
credentials, so replay here refers to the signed file.

This measures the key and generation rules in emulation. It establishes
neither persistent downgrade protection nor a physical device identity.
The lab key, Predator and physical stick were untouched. See the
[reproduction guide](../../gate/x86/touch/README.md#test-the-signing-scope).

### Dashboard supervisor replacement

On 17 December the ThinkPad interrupted the writer and relay for the
running generation 10 dashboard. In **12 trials on one Predator boot**,
nine requests reached the receiver. Each advanced NEXT and the edit
counter by one and returned the exact expected receipt on readback.
The three cuts before transmission changed neither counter. All 12
proposals from retired workers were rejected. No recovery sent an edit.
The ThinkPad did not change the runtime, rekey or reboot either laptop.

| Case | Interruption | Edits per trial | Physical time in seconds, three runs |
|---|---|---:|---|
| healthy | None | 1 | 3.91, 3.84, 3.75 |
| before | Kill the writer after durable intent and before transmission | 0 | 6.48, 7.25, 6.81 |
| lost | Kill the relay after the transport got the reply and before forwarding it | 1 | 6.87, 7.09, 7.25 |
| twice | As above, then kill the successor after its durable readback | 1 | 11.99, 11.88, 11.78 |

Times include process starts, journal flushes, authenticated snapshots,
cuts and reconnects. They exclude the initial connection. Each trial
recorded 154–842 more precision reports between samples. A quiet pad
also sends reports. **Physical display and interaction are unknown**.
No one watched these runs. The four summary messages sent afterwards
are outside the measurements.

The [runner](../dashboard_handoff.py) owns the Bluetooth transport.
It uses a separate writer and relay process per generation and verifies
the intended SIGKILL exit. It reaps both and reconnects before recovery.
The original proposal is injected once per replacement. The E0 supervisor
and the [dashboard writer](../operator/dashboard.py) share durable intent,
disposition, fencing and generation records. The E0 scorer checks
reconstruction and stale refusal. The dashboard adds its own effect
test. This is a controlled interruption at a known boundary. It leaves
the test harness, Linux Bluetooth service, session key and journal disk
alive. It does not test a radio failure or a machine losing power.

In [KVM](x86-touch/dashboard-kvm.json) and [TCG](x86-touch/dashboard-tcg.json),
a [pixel reader](../cockpit_witness.py) independently counted complete
markers in four event rows. It found one for each delivered edit and
none for the unsent edit. The six interrupted trials also kept a local
Tab change across recovery. Both guests refused further writes after
Ctrl+Alt+Del. In a first KVM rehearsal the relay waited on an open pipe
after the writer died. The runner now closes the device end before
joining the children. That aborted rehearsal is excluded from the table.

[Round 1](x86-touch/dashboard-physical1.json) ·
[Round 2](x86-touch/dashboard-physical2.json) ·
[Round 3](x86-touch/dashboard-physical3.json) ·
[Reproduce and rescore](../../gate/x86/touch/README.md#replace-the-dashboard-writer).
The published chains retain SHA-256 hashes of the request tags and
receipt values. An offline reader can check consistency, not authenticate
the original radio traffic. The boot field is a fresh trial correlation
identifier. The runtime digest, receiver identity and authenticated
session bind the live checks.

### Interactive map and panel sleep

**17 December 2026 · one Predator boot · one generation 10 to 11 update.**
The owner wanted the display asleep while the machine stayed available.
The ThinkPad signed the interactive map and a backlight control for receiver
`972b8c7e5cd34114` under the [delegated lab authority](../operator/RESIDENT.md#1-record-who-may-change-the-machine).
The build started at `6d2a3f5` with the runtime changes published alongside
this report. The [installation record](x86-touch/physical11.json) pins all
source hashes, the signed header digest and the body
`0388a84361cd598aac0775fdbc6f748db6a541bc1f7f50d154a12cb327f50d2d`.
The body grew from 14,503 to 19,309 bytes in a 32 KiB bank. The complete
release took 19,621 bytes. Distinct files across both dashboards and the
receiver cost 3,940 lines. The separate driver handoff charge was 3,961.

The operator staged the update, released the USB mouse slot, checked the
new digest and confirmed the trial. It then requested sleep before sending
the new layout. The intended result was a dark panel that could wake locally
and retain Bluetooth. The full scene took 4,381 bytes in 35 blocks and
12.78 seconds including checks. Retries were zero. The pad produced 99
precision reports and the mouse returned to active on port 5. No selection
was observed. The hardware test followed the host and simulated register
checks and preceded the QEMU replay. The 20-second trial can restore a
responsive predecessor before confirmation. It cannot undo hardware writes.

The first temporary dark scene on generation 10 still left the loader
strip visible in principle. Generation 11 checked Intel GPU `8086:3E9B`
and chipset `8086:A30D`, existing memory decoding and registers.
The [Intel display definitions](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/i915/display/intel_backlight_regs.h#L81-L94)
and [Linux brightness setter](https://github.com/torvalds/linux/blob/master/drivers/gpu/drm/i915/display/intel_backlight.c#L251-L258)
identify the PWM duty register. POSITRON changed only duty at offset
`0xC8258`, from 120,000 to zero. The period stayed 120,000 and control
stayed `80000000`. Three [authenticated reconnects](x86-touch/sleep11.json)
still showed zero duty, 120,000 saved, idle sleep armed and zero wakes.
The last check was 34 minutes after installation. Timestamps are the
ThinkPad's output file modification times in UTC. This measures register
state. No one independently observed light output, panel power, physical
wake or the new selection behavior. The processor and radio stayed up.

The [native test](../../tests/native/cockpit.c) drives the same rendering
and input functions with simulated registers, touchpad packets and mouse
reports. A first rehearsal counted a successful selection as a cancellation.
The fixed version passed the fixture under AddressSanitizer and
UndefinedBehaviorSanitizer. It checks every hit region, a vanished mouse
with a button down, pointer changes, a touchpad error, wake on input and
idle sleep with a held-button veto. The five-minute check advances the
fixture's clock. It does not wait on a physical display.

**Disconnected replay.** Both guests rebuilt the same generation 11 body
as the Predator. Each first lost a link during the trial and recovered the
generation 10 digest and pixels. After a confirmed upgrade the guest
rejected a partial scene and received no operator requests for one minute.
An independent framebuffer reader checked keyboard selection, the ageing
of a held CPU reading, retention across two Tab presses, a missing pad
sample, clearing the pin and fresh data after resuming. Both kept the pin
through the next full layout and cleared the map on local takeover.
Inventory and event data in the guests came from a historical fixture.

| Guest | Detached seconds | Selections | Peak selection draw | Return to map |
|---|---:|---:|---:|---:|
| [KVM](x86-touch/focus11-kvm.json) | 60.019 | 4 | 480 µs | 698 µs |
| [TCG](x86-touch/focus11-tcg.json) | 60.063 | 4 | 5,101 µs | 5,391 µs |

Each guest reported 59 performance windows and 55 updates to the selection
history counter. The counter pauses during a hold. These times use the
guest clock and exclude input polling and panel scanout. The results
exercise a fixed local policy. They do not demonstrate learning or predict
physical input latency. The four dashboard supervisor cases on
[KVM](x86-touch/dashboard11-kvm.json) and [TCG](x86-touch/dashboard11-tcg.json)
also passed the effect, decision and pixel checks on generation 11.

See the [local map commands](../../gate/x86/touch/README.md#pin-a-device-on-the-map)
and [panel commands](../../gate/x86/touch/README.md#sleep-the-predator-display).
Wake the panel before replacing this runtime. The saved duty is local to
its RAM bank.

### Boot caption repair

**17 December 2026 · one more Predator boot.** The old START.PIX
painted CANVAS at row 164. The touch loader painted TOUCHPAD / ESC
PAUSES at row 168. The new theme reserves the entire left caption band
for the receiver and labels the right typing area LOCAL PAD. Updated
loaders skip any old art in the reserved band.

The ThinkPad used its delegated Predator lab key for a single
[caption trial](../boot_caption.c) against the installed `db35776`
receiver. The source starts at `8032ed7` with the changes published
here. The [physical record](x86-touch/caption-physical.json) includes
the signed header hash and body digest. The trial checked the original
artwork's size and SHA-256, replaced the 384 conflicting dots with 120
dots on the right and returned the resulting hash. It touched only
the artwork data and the two heading rectangles. The operator ended
the trial after verification. The original runtime resumed at generation
1 with no staged data. As intended, the graphics survived rollback.
The repair used 2,152 signed bytes and zero retries.

Two private framebuffer captures on the Predator showed exactly 1,808
changed pixels in the two headings. All other pixels matched outside
the command counter. No images or session data are published. The
[replay](../boot_caption.py) checks every logical pixel in the heading
band. On both [KVM](x86-touch/caption-kvm.json) and
[TCG](x86-touch/caption-tcg.json), the first receiver kept the correction
across F2 and rejected a repeat. Both current EFI variants passed with old
and new artwork on both accelerators. Two preliminary checks sampled the
margin of a glyph and a guest before advertising. The final runs sampled
a lit stroke after startup.

This is a RAM repair. The SanDisk was unavailable on the operator.
Physical re-pairing after the repair and a boot from a refreshed stick
remain unverified. See [reproduction steps](../../gate/x86/touch/README.md#boot-captions).

### Dashboard and local typing

**17 December 2026 · same Predator boot as the caption repair.** The
ThinkPad signed driver 6 and then generation 12 for the original
receiver. The [Predator](x86-touch/physical12.json) confirmed the
same generation 12 digest as both guests. From the start of the install
to the final input checks took 94.53 s, including 12.63 s for the
4,386-byte scene and verification. The initial draw took 316 ms on
the target. The release and first scene required no retries. The
dashboard and driver live in RAM. The boot media did not change.

After reconnect, the operator [switched views](x86-touch/switches12.json)
twice using action 14, which calls the same local routine as Tab.
Performance took 10,244 µs, the map 9,789 µs. The frame count stayed at
one. The times cover the local drawing routine, excluding key delivery,
radio time and panel scanout. This is one pair of observations. A later
status request needed one retry. Touchpad polls advanced from 6,077 to
6,243 during the check with no bus error. The precision mode request
succeeded but no precision reports had arrived. The USB driver was
waiting for one port.

On a [later reconnect](x86-touch/pointers12.json) the same runtime
reported 046D:C077 active on port 5. Precision reports advanced from
4,379 to 4,518 without a bus error. The operator sent a 56-byte belief
update naming both devices. Its acknowledgement took 241 ms. The edit
count advanced once and the frame count stayed at one. Reproduce with
`dashboard --details`, `wired_mouse status` and `dashboard --metrics`
before and after sending this field through `dashboard --stream`.

```json
{"beliefs":{"2":{"state":"confirmed","title":"Two pointing devices","detail":"Pad 06CB:CD41 / Mouse 046D:C077"}}}
```

Reports can repeat when the touchpad is idle. Physical motion, clicks,
Esc and resumption of pointing after local typing remain unverified on
this boot.

The [KVM](x86-touch/controls12-kvm.json) and [TCG](x86-touch/controls12-tcg.json)
guests upgraded from generation 11. Each received one full layout and
a text edit. The test selected the CPU, held its trace, switched to
performance and sent 128 bytes of a corrupt replacement.
Esc opened the local pad and discarded the partial upload. The guest
refused an operator text edit, a new layout and a page switch there.
With the radio disconnected, a screen reader saw typed digits on both
visits to the pad. Two returns preserved the selected card, held
trace and earlier text edit. Only the two dashboard Tab presses
switched views. After reconnect an edit succeeded. Ctrl+Alt+Del
from the pad restored the receiver's local screen.

The first supervisor rehearsal refused the new keyboard destination
report. The relay now permits that read only for generation 12. The
four supervisor cases then passed decision, effect and independent
screen checks under [KVM](x86-touch/dashboard12-kvm.json) and
[TCG](x86-touch/dashboard12-tcg.json). The guest work uses disposable
keys. The host input test simulates mouse release and restart.

Reproduce with the [interaction guide](../../gate/x86/touch/README.md#dashboard-and-local-typing).
Use fresh output directories for the supervisor. On hardware, install
the full dashboard, start the wired mouse driver on the measured setup,
then reconnect and read metrics before and after each view change.

```sh
python3 -m bench.dashboard_handoff build/check12-kvm --generation 12 --accel kvm
python3 -m bench.dashboard_handoff build/check12-tcg --generation 12 --accel tcg
python3 -m unittest tests.test_dashboard_handoff tests.test_cockpit_focus
```

### Predator driver inventory

**17 December 2026 · one running Predator.** A [signed read-only
probe](../predator_inventory.c) briefly occupied the spare bank as
an unconfirmed generation 13 trial. The [original generation 12
dashboard](x86-touch/physical12.json) resumed after an explicit abort.
The [physical record](x86-touch/inventory-physical.json) reports 2.189 s
from the request to activate through the abort reply, excluding staging.
The receiver digest and generation, frame and edit counts, view, pin,
hold and mouse phase matched after rollback. Zero transport retries.
The [KVM](x86-touch/inventory-kvm.json) and [TCG](x86-touch/inventory-tcg.json)
runs used the same body and independently checked the guest's retained
panel and selection on screen. Hardware verification used reports only.

The Predator exposed 23 PCI functions across buses 00, 01 and 06.
The probe found one DSDT and 14 SSDTs within 524,288 bytes of
[ACPI reclaim memory](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html).
No scan limit fired. The [driver roadmap](../../gate/x86/ROADMAP.md)
interprets the results. Key observations follow.

| Location | PCI ID | Interpretation |
|---|---|---|
| 00:14.3 | 8086:A370, subsystem 1A56:1552 | [Killer 1550i](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/drv.c#L538). Memory decoding and bus mastering were already enabled. No Wi-Fi firmware loaded by this probe. |
| 00:02.0 and 01:00.0 | 8086:3E9B and 10DE:2191 | [Intel UHD 630](https://pci-ids.ucw.cz/read/PC/8086/3e9b) and [GTX 1660 Ti Mobile](https://pci-ids.ucw.cz/read/PC/10de/2191). Connector routing unknown. |
| 01:00.1–3 | 10DE:1AEB, 1AEC, 1AED | HD audio, USB host and UCSI functions next to the discrete GPU. |
| 06:00.0 | 1969:E0B1 | [Killer E2500](https://pci-ids.ucw.cz/read/PC/1969/e0b1) wired alternative. |
| 00:17.0 | 8086:282A, class 010400 | RAID controller. The inventory did not enumerate media. |

The probe uses the installed PCI configuration reader. It writes the
address selector alone, never configuration data. It reads standard
identity and class words, the low three command bits, header type,
endpoint subsystem IDs and bridge bus numbers. It follows configured
bridges from bus zero through at most 32 buses and 96 functions. The
other scan accepts a fixed list of checksummed tables entirely within
individual type 9 EFI ranges, up to 8 MiB in total. It looks for literal
names in DSDT and SSDT payloads without following table pointers,
evaluating AML, querying the embedded controller or exporting raw
tables. Unused copies can match and active tables elsewhere can be
missed. The DMAR signature does not establish active remapping.

Reproduce with the [receiver toolchain](../../gate/x86/touch/README.md#dedicated-screen)
and the original receiver, starting with a confirmed generation 12
dashboard. The [operator](../predator_inventory.py) pins the trial's
header digest and never confirms it. Use a single writer. Run the
physical command only on an idle dashboard. Input polling and drawing
pause briefly. The receiver still handles its own keyboard and radio.
The trial leaves USB ownership, DMA buffers and driver state in place.
It does not replace the mouse driver. Avoid typing or changing devices
during the measurement.

```sh
python3 -m unittest tests.test_predator_inventory
python3 -m bench.predator_inventory --accel kvm
python3 -m bench.predator_inventory --accel tcg
uv run --offline --no-project --with bleak==3.1.0 python -m bench.predator_inventory \
  --session "$XDG_RUNTIME_DIR/positron-touch.key"
```

### ThinkPad peer constraints

**17 December 2026 · local readback only.** This ThinkPad's Intel
8086:7E40 driver advertised one managed station plus an ordinary AP
on one channel. A separate combination allowed a managed station plus
a P2P client or group owner on up to two channels. The managed link
used channel 36. The radio marked 5180 MHz as
[no initiating radiation](https://docs.kernel.org/driver-api/80211/cfg80211.html),
which includes beaconing. 2412 MHz had no such flag in this sample.
[Linux iwlwifi](https://wireless.docs.kernel.org/en/latest/en/users/drivers/iwlwifi.html)
documents AP limitations. These readings motivate testing a separate
2.4 GHz group. They establish no working combination. No hotspot was
started and no network settings were changed. Check again at test time.

```sh
iw phy phy0 info | grep -A5 'valid interface combinations:'
iw phy phy0 info | grep -E '2412|5180'
iw dev | grep -E '^[[:space:]]*(type|channel) '
```

### Predator Wi-Fi bring-up

**17 December 2026 · one physical boot.** The
[radio survey](x86-touch/wifi-board-physical.json) read four Intel
registers and found Wi-Fi and USB on one remapping unit with translation
off. A [partial transfer](x86-touch/wifi-cache-first.json) over Bluetooth
[resumed after reconnect](x86-touch/wifi-cache-physical.json).
A [later check](x86-touch/wifi-cache-verify.json) verified all 1,519,568
bytes without resending a block. The [Predator CPU](x86-touch/wifi-plan-physical.json)
prepared the same startup trace as the host and returned to generation 12.
The radio received no firmware or commands. The
[first ThinkPad group](x86-ble/wifi-group.json) failed to stay active.
The [later group](WIFI-INIT.md#direct-thinkpad-group) stayed up for
over five minutes. A separate protected group accepted a client.

In [two disposable guests](../WIFI.md#dma-isolation-in-qemu) a simulated
device could only reach its assigned page. A permitted write landed after
rollback. A [second program](../WIFI.md#retiring-a-page-in-qemu) then
retired the page and reused it once a probe write was refused.

The [read-only Predator survey](x86-touch/wifi-units-physical.json)
placed integrated graphics alone on unit 1 and the other 22 PCI
functions on unit 2. The two reservations covered integrated graphics
(72 MiB) and the USB controller carrying Bluetooth (128 KiB). Both units
reported translation off. A [fresh Bluetooth connection](x86-touch/wifi-units-reconnect.json)
verified generation 12 after rollback. See the [survey and limits](../WIFI.md#placing-every-function)
and [reproduction commands](../WIFI.md#repeat-the-trials).

A [signed program](../WIFI.md#translation-on-the-predator) then made
the first writes to unit 2. One run turned translation
[on and off again](x86-touch/wifi-guard-physical.json). A second
[left it on](x86-touch/wifi-guard-keep.json). Every requester passes
through except the radio, which gets one page. Fourteen reports
crossed the unit over Bluetooth with no fault recorded. A
[fresh connection](x86-touch/wifi-guard-reconnect.json) returned
generation 12.

The [radio then woke](../WIFI.md#the-radios-first-transfers) behind
translation. It [read its own page](x86-touch/wifi-wake-physical.json)
in under 40 µs and was refused the next one with a fault naming
requester 0xA3. A [replacement](x86-touch/wifi-yield-physical.json)
left the page reserved at an expired deadline. Given time, it
stopped the radio, cleared and flushed the mapping, had a probe read
refused and took the page. A read before the flush had still
succeeded. Both programs [ran](x86-touch/wifi-wake-repeat.json)
[twice](x86-touch/wifi-yield-repeat.json) with zero retries.
Translation was [turned off](x86-touch/wifi-wake-off-repeat.json)
and a [fresh connection](x86-touch/wifi-yield-reconnect.json) returned
generation 12. Every probe was a read and no firmware ran. See the
[limits](../WIFI.md#retiring-the-radios-page-on-the-predator).

Two more programs then [started the radio's firmware](../WIFI.md#the-firmwares-alive-message).
The radio was given seven pages and a receive ring. Its loader took
the INIT image in 138 pieces from the verified copy in RAM. On the
[first](x86-touch/wifi-load-physical.json) and [second](x86-touch/wifi-load-repeat.json)
runs the first poll found ALIVE in host memory: 76 bytes, status
0xCAFE, firmware 46.7e3e4b69. The unit recorded no fault. A
[third run](x86-touch/wifi-load-bare.json) left out the scheduler's
mode on purpose. It got no message and read error 0x1044 from the
radio's own error table. Each run reset the radio and turned
translation off, and a [fresh connection](x86-touch/wifi-load-reconnect.json)
returned generation 12. The host sent the radio no command. See the
[limits](../WIFI.md#the-firmwares-alive-message).

On generation 13 the firmware then [answered one command](../WIFI.md#the-first-command).
The final build completed [four cycles](x86-touch/wifi-command-physical.json).
Two left the send queue's write pointer at zero and got no reply in
200 ms. Two sent a four-byte read of the firmware's cached settings
and got the matching reply, 0x00001135, after 69 µs. An earlier
build mapped the command page read-only. The remapper refused the
radio's write to it and the off switch would not clear that fault.
The [original record](x86-touch/wifi-command-readonly.json) includes
the control, the interrupted send's progress and error, and the first
inspection. The final build's file includes the second inspection,
acknowledgement and shutdown. [Both guests](x86-touch/wifi-command-guests.json)
ran all four commands without a radio.

### Ganglion progress

The [progress protocol](../../protocols/progress.md) publishes an
observation, evidence, next action and timestamp together. On the
[generation 12 Predator](x86-touch/ganglion-physical.json) the edit
counter went from 1 to 7 with the same single layout and zero retries.
The six edits were one initial status, one protocol message about a
mock stop timeout, a stream of three more observations and one edit
of the two belief rows. A fresh Bluetooth connection confirmed the
dashboard and counters. The action acknowledgements took 329–390 ms,
excluding connection and readback. Only display text changed during
this test. These receipts do not verify physical pixels. In particular
the local Wi-Fi pin still said INVENTORY ONLY on generation 12.

[KVM](x86-touch/ganglion-kvm.json) and [TCG](x86-touch/ganglion-tcg.json)
each booted twice. The first boot checked screenshot text in both
views and after local typing, refusal during typing, and preservation
of the pin and hold. The second supplied the two Wi-Fi records on
standard error. The job reported a guest without a radio, then shutdown
with translation off. No disconnected resident produced these messages.

```sh
python3 -m unittest tests.test_ganglion_progress
for mode in kvm tcg; do
  python3 -m bench.ganglion_progress --accel "$mode"
  python3 -m bench.wifi_load --accel "$mode" --progress --dashboard 12
done
```

To repeat the physical text updates, follow the protocol's session
instructions with fresh observations. The last two belief rows use
`render.update(beliefs=...)` with the recorded `summary.beliefs`.

### Wi-Fi card and pin

The operator saw INVENTORY ONLY after the first progress updates.
Generation 12 drew that line locally whenever card 6 was pinned. The
map also had a static PCI description. Editing the main text could
never update either label.

The [physical upgrade](x86-touch/physical13.json) started with 6 pinned
on generation 12. Installing the signed generation 13 dashboard and
drawing its first layout took 82.271 s. The upgrade cleared the pin and
restarted both pointing devices. The pad reported mode 4 without an
error and the wired mouse returned to phase 2. The boot image stayed
in place. No radio trial ran as part of the upgrade.

One 127-byte [Wi-Fi report](../../protocols/progress.md#wi-fi-card-and-pin)
then set the card to OFFLINE / INIT OK with ALIVE 0XCAFE TWICE and
RADIO RESET as evidence. The paused state applied to the work. The
time records when the controller posted the observations. The edit took
329.95 ms to acknowledge. A separate edit restored the two belief rows
from the [earlier session](x86-touch/ganglion-physical.json). After
reconnecting, the controller read the exact same Wi-Fi title, evidence,
state and time, one frame, three edits including the automatic mouse
update and zero retries. Physical readback covers the retained record.
Only the guests independently checked the pixels.

After the [two clean command replies](x86-touch/wifi-command-physical.json),
the controller updated both belief rows in a single 115-byte edit.
It reported the four-byte version read and confirmed DMA stop, radio
reset and translation off. To repeat with fresh observations, pass
the two rows to `render.update(beliefs=...)` and send the result with
`bench.operator.progress.deliver`. Reconnecting confirmed one frame,
22 edits and the same FIRMWARE REPLIED card with `NVM 00001135. OFFLINE.`
The card retained the command's timestamp, 13:17:23 UTC. The edit and
reconnect had zero retries. The receipt covers the edit and the card
has a separate readback. The belief rows have no pixel readback.

[KVM](x86-touch/card13-kvm.json) and [TCG](x86-touch/card13-tcg.json)
first reproduced the old label, lost the link during a trial, verified
rollback and installed the same dashboard digest as the Predator. Each
checked the empty state and a running report, then posted the physical
observation as a display fixture while viewing the graphs. Both views
kept the report through unrelated progress, six rejected malformed
messages, a full layout and a disconnected return from the local pad.
The pad refused a valid edit while typing. Each file also includes
two records from a separate loader rehearsal with no radio.

The 32 KiB bank took a 21,854-byte body. The 83-byte public report
follows the saved layout in the checked panel storage. The handoff
counts 3,948 lines across receiver, previous dashboard and replacement,
counting both versions of each changed file. With the previous runtime
retired, 3,740 lines remain before adding a temporary trial. The shared
receiver headers and assembly are counted once by digest. Generation
12 remains reproducible from the pinned source revision. A temporary
PCI inventory now uses version 29 on 13 and version 13 on 12. Both
routes check the previous dashboard digest after cancellation.

```sh
python3 -m tools.touch_observer
python3 -m unittest tests.test_cockpit_focus tests.test_ganglion_progress
for mode in kvm tcg; do
  python3 -m bench.cockpit_wifi --accel "$mode"
  python3 -m bench.wifi_load --accel "$mode" --progress --dashboard 13
  python3 -m bench.predator_inventory --accel "$mode" --dashboard 13
done
```

Use the [dashboard instructions](../../gate/x86/touch/README.md#dedicated-screen)
on the paired machine. Post a fresh observation with the protocol writer
and compare `wifi_card` with `dashboard --metrics` after reconnecting.

### Missed wired mouse on the station

On 20 December 2026 the [original USB station](x86-touch/dashboard-station.json)
reported zero wired mouse packets. The mouse driver had stopped at phase 4
on port 7. The operator reported a wired mouse and a switched-off guitar
processor attached. A signed [read-only check](../touch_ports.c) of the
receiver's existing xHCI port registers found the following on this boot.

| Root port | Reported speed | Connected | Enabled |
| --- | --- | --- | --- |
| 5 | Low | Yes | No |
| 7 | Full | Yes | No |
| 14 | Full | Yes | Yes |

The earlier Logitech was on port 5. The original discovery skips connected
but disabled ports at startup and records them as seen. Later it accepts
only a new connection. A reset or speed failure ends discovery. These
observations explain how the mouse could remain invisible. The snapshot
cannot reconstruct the order of attachments or identify either peripheral.

Run these commands from the repository root. The physical check requires
the provisioned controller and the original station on its dashboard.

```sh
python3 -m bench.touch_ports --accel kvm
python3 -m bench.touch_ports --accel tcg
uv run --no-project --with bleak==3.1.0 python -m bench.touch_ports --predator
python3 -m unittest tests.test_touch_ports
```

[All three trials](x86-touch/mouse-ports.json) restored the previous
dashboard with unchanged frame, selection, view and mouse phase. Only the
guests checked the screen pixels. The temporary trial adds 26 lines to
the 3,995-line station, putting this diagnostic handoff 21 lines over the
boot budget. It does not ship on the stick. It reads connection, enable,
link, power, reset and speed flags. It sends no commands to USB devices.

### Logitech on the disabled port

A [temporary signed test](../touch_wired.c) on the original station
first repeated the port snapshot. It found a low-speed connection on
port 5 beside the full-speed connection on 7. The revised discovery in
[the mouse driver](../../tools/mouse_bytes.py) waits for a low-speed
connection on 5 even when disabled, checks speed again after the delay
and reset, and requires `046D:C077` before requesting the configuration.
The old discovery path still builds the exact earlier bytes.

The [Predator result](x86-touch/mouse-logitech.json) identified that
Logitech, entered phase 2 and released the slot to phase 0, with zero
transport retries. The program requests release before returning from
startup, so the host never has to send a separate stop. It neither waits
for movement nor fixes the old running dashboard. Both guests declined
the non-Intel controller at phase 3. The temporary handoff used 4,017
lines, 17 above the boot budget. It shares the same mouse emitter and
receiver headers with the old dashboard.

```sh
python3 -m unittest tests.test_wired
python3 -m bench.touch_wired --accel kvm
python3 -m bench.touch_wired --accel tcg
uv run --no-project --with bleak==3.1.0 python -m bench.touch_wired --predator
```

The last command is for the provisioned original station, its mouse
driver inactive and the Logitech alone on port 5. It can reset a
different low-speed device in that socket before learning its identity.
The [native test](../../tests/native/wired.c) runs the actual emitted
driver with fake registers and receiver helpers. It covers 600 packets,
ring wrap, detach, reconnect, changed speed, mismatched identity and
uncertain slot release. The hardware test proves configuration and
release only.

### Desktop pointer and input check

On 20 December 2026 the [V13.1 desktop](DISPLAYS.md#v131-desktop-on-usb)
booted on the Predator. The operator confirmed clicking with both
pointers and unplugging and reconnecting the Logitech in its original
socket. Moving it to a different socket failed. This build deliberately
searches only port 5. The earlier driver had [stopped on port 7](#missed-wired-mouse-on-the-station).

| [Two samples per check](x86-touch/desktop-inputs.json) | USB state | Wired reports | Wired presses | Pad polls/s |
|---|---|---:|---:|---:|
| Previous station on the same laptop | Port 7, reset or speed error | 0 | 0 | 83 |
| V13.1 just after boot | Port 5, 046D:C077 active | 286 → 321 | 0 | 124 |
| After motion | Port 5, active | 367 | 0 | 124 |
| After clicks and reconnection | Port 5, active | 133 | 15 | 125 |

The driver starts its report counter again on attachment. The dashboard
keeps the press count across that change. The last sample also showed
two taps, four view switches and ten selection changes. The touchpad
reported precision mode without a transfer error. All four Bluetooth
checks had zero retries. The counts cannot establish where the pointer
went or how it felt. The poll rate measures attempts, including repeat
reads. It is neither a frame rate nor a latency measurement.

Reproduce on the [provisioned controller](../../gate/x86/touch/README.md#wired-mouse-on-v132)
by running the first command before and after each step. The check
does not send a driver, change focus or retain a motion stream. The
second command exercises the production renderer and input paths with
synthetic hardware.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.touch_inputs
python3 -m unittest tests.test_touch_desktop tests.test_cockpit_focus tests.test_precision tests.test_wired
```

The [pixel test](../../tests/native/cockpit.c) drives the arrow along
all four edges on both views, moves it over incoming text, changes
views and compares the underlying framebuffer with the clean scene.
It checks both pixel orders, an incomplete upload and cancellation
when a message replaces a button. The [precision test](../../tests/test_precision.py)
feeds 34 successive moves of 20 counts at 8 ms intervals. They yield
1,020 logical pixels in either direction before clipping, enough for
the 960-pixel width. Small movements keep fractional progress. Repeated
reports produce no drift. The 180 ms and 16-count tap limits remain
in sensor space.

### Moving the Logitech between sockets

On 20 December 2026 the owner reported that the wired Logitech worked
on the Predator in **all four sockets**, including USB-C. The [two
Bluetooth checks](x86-touch/sockets-inputs.json) saw receiver
`cf3a065ffea101b1` and the V13.2 dashboard digest throughout, with
zero retries.

| Dashboard sample window | Driver state | USB port | Device | Reports on this attachment |
|---|---|---:|---|---:|
| 37 | Active | 1 | 046D:C077 | 132 |
| 39 | Waiting | — | — | 0 |
| 55 | Active | 5 | 046D:C077 | 64 |
| 58 | Active | 5 | 046D:C077 | 64 |

These samples confirm a change of port without a restart. They cover
only two port numbers. They do not identify which one is USB-C or
establish how long reattachment took. The touchpad stayed in precision
mode with zero errors and 123–124 polls/s. Neither check captured a
press. The [V13.1 check](#desktop-pointer-and-input-check) recorded
presses, taps and view changes.

The Predator operator found that a different socket failed on V13.1.
[V13.2](DISPLAYS.md#v132-usb-sockets) accepts one low-speed candidate
on any direct port except the live Bluetooth port. There is no
requirement that the controller has already enabled the port. A
present device can need a reset before identification. The driver
checks its speed again on both sides of reset and requires Logitech
`046D:C077` and the boot mouse interface before configuring input.

The [native test](../../tests/native/wired.c) ran the emitted code with
a synthetic controller. It tried all 32 port numbers, including a
low-speed indication on the reserved port 14, checked the port in
the slot context and moved the device after unplugging. Two candidates
caused no reset. Removing one allowed attachment. An apparent device
past the host's port count was ignored. The [dashboard test](../../tests/native/cockpit.c)
also checked that **MULTIPLE DEVICES** disables the Retry action.
The test varied the input counts on the overview and four different
cards. Pixels changed only in the counter area of the matching card.
Clearing the selection restored the original overview pixel for pixel.
These tests use simulated hardware. Neither hubs nor other mouse
models are supported.

```sh
python3 -m unittest tests.test_wired tests.test_cockpit_focus tests.test_touch_desktop
```

To reproduce on the provisioned Predator, follow the
[direct socket check](../../gate/x86/touch/README.md#wired-mouse-on-v132).
Run the following on the ThinkPad for each socket, allowing time
for a click before sampling.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.touch_inputs
```

## Separate observation and confirmation

On 20 December 2026 the interpreter switched to version 3. Each of
two successful replacements ran an independent observer on the same
modeled transport **between issuing a confirmation proof and using it**.
Both observers saw the pending candidate and the unchanged receipt. The
first confirmation reply was deliberately lost. After reconnecting, its
retry left NEXT at 9, four steps from 5 for BEGIN, TRY, ATTEST and
CONFIRM. The two intervening observations saw NEXT 8 and 13. Both
commits survived and RAM retained 91. The original deadline and
disconnect controls still rolled back the pending program.

| QEMU | Trial and retry | Diagnostics | Display and handoff |
|---|---|---|---|
| KVM | [rollback](x86-ble/attestation-v3/kvm-rollback.json) | [monitor](x86-ble/attestation-v3/kvm-monitor.json) | [trial](x86-ble/attestation-v3/kvm-trial.json) |
| TCG | [rollback](x86-ble/attestation-v3/tcg-rollback.json) | [monitor](x86-ble/attestation-v3/tcg-monitor.json) | [trial](x86-ble/attestation-v3/tcg-trial.json) |

Rebuild the interpreter and run the three guests per accelerator.

```sh
./positron build gate --platform x86-ble
python3 -m unittest tests.test_x86_ble
for accel in kvm tcg; do
    python3 -m bench.ble_rollback --accel "$accel"
    python3 -m bench.ble_monitor --accel "$accel"
    python3 -m bench.ble_trial --accel "$accel"
done
```

These are virtual boots. The guest has one link and two operator objects.
The host tests also check a superseded proof and the timeout. Existing
version 2 images still have a stateful extended read during a trial.
The Predator touch dashboard runs a separate receiver.

## Sequenced touch reports

On 20 December 2026 the [PAD2 image](x86-touch/sequenced-v2/manifest.json)
ran three tests on each accelerator. The two runs of each test agree
apart from the accelerator name.

| Trial | KVM | TCG | Observed |
|---|---|---|---|
| Reports and input | [run](x86-touch/sequenced-v2/x86_touch-kvm.json) | [run](x86-touch/sequenced-v2/x86_touch-tcg.json) | Three passive calls to program pages refused. A dropped full report and a dropped refusal advanced NEXT from 1 to 3. All five resident reads preserved the last receipt. The third dropped reply covered starting PS/2. |
| Live replacement | [run](x86-touch/sequenced-v2/touch_handoff-kvm.json) | [run](x86-touch/sequenced-v2/touch_handoff-tcg.json) | Disconnect and timeout each restored generation 1. A confirmed update reached generation 2 and could start input. |
| Removable medium | [run](x86-touch/sequenced-v2/touch_usb-kvm.json) | [run](x86-touch/sequenced-v2/touch_usb-tcg.json) | The damaged file left generation 1 running. A valid file started generation 2. |

Follow the [receiver checks](../../gate/x86/touch/README.md#run-the-checks)
under both accelerators. The [native test](../../tests/test_touch_reports.py)
counts actual calls in a test runtime, including an empty result,
two errors, an interrupted read and the last usable command number.
Only that test counts calls directly. QEMU used modeled input, temporary
signing keys and disposable media. This does not update the installed
dashboard or establish behavior on a physical radio.

A [full desktop trial](GANGLION.md#when-a-true-report-is-old) repeated
the lost report on both laptop profiles. Recovering the selection gave
a historical sample in eight of twelve cases. The new read-only check
observed the current selection in all twelve.
