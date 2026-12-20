# Display experiment on the Predator

## Windows

Windows reported the Philips PHL 273V5 on HDMI at 1920 × 1080. The PnP
parent of PHLC0D2 was the GTX 1660 Ti. The internal AUO82ED panel had
the Intel UHD 630 as its parent. The Philips EDID started with the
standard header followed by `41 0c d2 c0`. The [loader](../../gate/x86/outputs.h)
checks these four bytes and the base block checksum.

`cargo xtask display-test` selected PHLC0D2, presented the sum through
100 (5050) and through 101 (5151) with GDI and closed automatically.
The operator verified both results in guest RAM and registers. The test
checks the presentation API's return value. It cannot measure physical
light output. Use `cargo xtask display` to keep the window open.

## UEFI

Build with [the display instructions](../../gate/x86/README.md#display-build).
Run `python -m unittest tests.test_x86_gate` with x86-64 Clang available
to exercise discovery with synthetic handles, overlapping framebuffers,
undersized storage and valid, truncated or corrupt EDID.

The Windows run used Rust 1.97.1, Clang and LLD 21.1.8 and QEMU 11.1.94
with a matching pair of 4 MiB OVMF firmware files from the QEMU 9 package.
To reproduce, substitute local firmware paths for CODE and VARS. Use the
QEMU monitor for screenshots after boot.

```sh
qemu-system-x86_64 -machine q35 -cpu max,hypervisor=off -m 256 \
  -nodefaults -display none -monitor stdio -serial none -nic none \
  -device VGA -device secondary-vga,id=other \
  -drive if=pflash,format=raw,readonly=on,file=CODE \
  -drive if=pflash,format=raw,snapshot=on,file=VARS \
  -drive if=none,id=usb,readonly=on,format=raw,file=build/x86/display/positron.img \
  -device qemu-xhci -device usb-storage,drive=usb
```

The recorded run used `-qmp stdio` in place of `-monitor stdio`. After
`qmp_capabilities`, issue `screendump` with a PNG filename and format
`png` for the default output. Repeat with device `other` and head 0.
Both captures showed PASS, result 43, 1280 × 800 and two framebuffers.
Both PNGs had SHA-256
`8309b44e4456338936555f366759e2ef4972e373898d283fe55caf9daa2d4f7a`.
A single VGA device also passed with one framebuffer.

This establishes CPU drawing after the firmware handoff on two emulated
adapters. The [physical test](#predator-boot) checks what the Predator
shows at boot. Hot-plug and native NVIDIA mode setting remain untested.

## SanDisk readback

On 17 December 2026 the ThinkPad built the display variant at `2e57dc6`
with `cargo xtask display-efi`. The 17,408-byte EFI executable booted
as a virtual USB device under KVM. Both virtual outputs matched the PNG
digest above. The four host checks in `python3 -m unittest tests.test_x86_gate.GateTests`
passed, including the synthetic Philips identification cases.

The mounted 57.3 GiB POSITRON SanDisk held the [recorded touch receiver](x86-touch/readback.json).
Its bytes were saved locally and as `EFI/POSITRON/TOUCH1.EFI` on the
stick. Only the removable fallback `EFI/BOOT/BOOTX64.EFI` was replaced.
After unmounting and remounting read-only, both files matched their
respective originals. The stick was unmounted and powered off.

The [readback record](x86-boot/display-usb.json) covers one KVM boot of
the build and one TCG boot of the bytes read from the stick. QEMU used
copies of the firmware variables and a read-only virtual USB disk. Both
outputs on each boot produced [this same screen](x86-boot/display-usb.png).
The two virtual outputs show **FIRMWARE**, **1280 × 800**, **FRAMEBUFFERS 2**
and **PASS 43**. The [Predator boot](#predator-boot) produced a different
framebuffer count.

To repeat the readback on the verified read-only USB mount, set `USB`
to its mount point and run the following after building the display variant.

```sh
python3 - "${USB:?Set USB to the SanDisk mount point}" <<'PY'
import hashlib, json, sys
from pathlib import Path
from tools import build_x86, x86_media

root = Path(sys.argv[1])
record = json.loads(Path("bench/results/x86-boot/display-usb.json").read_text())
efi = (root / x86_media.PATH).read_bytes()
assert hashlib.sha256(efi).hexdigest() == record["efi_sha256"]
assert hashlib.sha256((root / record["backup"]).read_bytes()).hexdigest() == record["backup_sha256"]
image = x86_media.build(efi)
assert image == build_x86.verified_image(display=True)
Path("build/x86/display/readback.img").write_bytes(image)
PY
```

Run the QEMU command above with `readback.img` in place of `positron.img`
and `-accel tcg`. For the build rehearsal use `positron.img` with
`-accel kvm -cpu host,hypervisor=off` in place of the existing CPU option.
See the [physical procedure](../../gate/x86/README.md#display-build) for
the monitor labels and how to restore the receiver.

## Predator boot

On 17 December 2026 the operator booted the display test directly on
the Predator with the HDMI screen connected. The operator reported
**PASS 43**, **DISPLAY FIRMWARE** and **FRAMEBUFFERS 1** on the laptop.
The external screen did not show POSITRON. This was one human observation.
There was no remote session, disk log or photograph. Resolution, boot
menu visibility on HDMI and firmware version were not recorded.

The self-test finished. The loader selected one usable surface and
did not associate it with the Philips identifier. This cannot tell us
whether firmware exposed a separate monitor identification record, an
inactive graphics output, an alias of the first framebuffer or an
unsupported mode. The tested loader only looked for monitor data on
graphics handles with usable active modes. It did not attempt a mode
change. The Windows result used the installed graphics driver.

The display test stops after drawing the result. It includes no Bluetooth
receiver. A future HDMI trial should keep the control link available,
report the firmware's monitor records independently of the usable
surfaces and preserve the internal panel if external output fails.

## Receiver restored

On 17 December 2026 the ThinkPad restored the original 67,584-byte
touchpad and Bluetooth receiver to the SanDisk. The [restoration record](x86-touch/receiver-restored.json)
shows the previous display test digest and the two matching receiver
digests. The boot file, the backup on the stick and the local copy
matched the [original measurement](x86-touch/readback.json). No display
test runs before the receiver. An external monitor is optional.

For the same recovery, first check that the removable volume has the
expected [display test and backup](x86-boot/display-usb.json). Follow
the [fallback replacement procedure](../../gate/x86/README.md#reusing-an-installer-drive)
using `EFI/POSITRON/TOUCH1.EFI` as the source. Only the fallback path
changes. After remounting read-only, compare both files to the original
digest, unmount and eject. Use the [pairing instructions](../../gate/x86/touch/README.md#boot-once)
and [dashboard commands](../../gate/x86/touch/README.md#dedicated-screen)
after the next boot. The original receiver starts at generation 1.
Dashboard releases and local drafts live in RAM.

The Predator booted that receiver. A fresh Bluetooth pairing returned
source `972b8c7e5cd34114`, generation 1 and no pending release. The
ThinkPad ran the full dashboard command twice, first to bring up the
Synaptics pad through driver 6 and load generation 12, then to load
generation 13. It disconnected and checked the running version after
each command. Both digests matched the published builds. Both transfers
reported zero retries, an active pointer and a complete frame.

The [progress writer](../../protocols/progress.md) posted the prior
boot's Wi-Fi result, the HDMI test outcome and the ready dashboard.
After reconnecting, card 6 read **OFFLINE** and dated the command reply
to the prior boot. No Wi-Fi initialization was repeated. The touchpad
reported mode 4 and no error. Its packet count rose from 44 to 62.
The wired mouse driver
reported **Waiting for one port** on startup and after one rescan.
These observations come from the running
receiver. They cannot establish the physical appearance of the panel.

For the separate virtual check, all four writer handoff cases and local
takeover passed on the generation 13 dashboard in KVM and TCG. Repeat
using new output directories and the original toolchain in the dashboard
guide. The guest checks cannot establish the physical display result.

```sh
out=$(mktemp -d)
python3 -m bench.dashboard_handoff "$out/kvm" --generation 13 --accel kvm
python3 -m bench.dashboard_handoff "$out/tcg" --generation 13 --accel tcg
python3 -m unittest tests.test_cockpit tests.test_cockpit_focus tests.test_precision tests.test_cockpit_screen
python3 -m unittest tests.test_dashboard_handoff tests.test_cockpit_witness
```

## Dashboard boot

On 18 December 2026 the ThinkPad installed the [dashboard boot image](../../gate/x86/touch/README.md#dashboard-boot)
on the POSITRON SanDisk. The [readback record](x86-touch/dashboard-boot.json)
binds the two guest runs to the installed 105,472-byte EFI. After a
read-only remount its SHA-256 matched the build. The 67,584-byte
`EFI/POSITRON/TOUCH1.EFI` still matched the old receiver. Only
`EFI/BOOT/BOOTX64.EFI` changed. The volume retained its public key,
pairing material, artwork and firmware.

The new receiver identifies itself as `5a7f0298b0a05c99`. Its build
reproduces the original receiver from Git, checks the dashboard and
USB symbol offsets against that layout, and packages the measured
driver 6 and generation 13 bodies. Only the controller signs them.
The initial frame uses the same layout protocol as a live upload.
The receiver, distinct sources of both releases, mouse and startup
code total 3,994 lines under the Stage II count.

![Generation 13 before pairing in QEMU TCG](x86-touch/dashboard-boot.png)

Both KVM and TCG booted the readback on a 1920 × 1080 virtual panel.
Before a peer connected, Tab changed the map to the performance view
and back. The restored map pixels matched the original panel in each
guest and agreed between accelerators. After F2 and authentication, the
receiver reported the measured generation 13 digest, one complete frame,
zero staged bytes and no trial. Key 6 selected Wi-Fi. Esc switched to
local typing and back. The [progress writer](../../protocols/progress.md)
posted a synthetic Wi-Fi observation and read it back after a reconnect.
A second boot with a different public key retained generation 1 with no
trial or staged bytes. The recovery file was never loaded in those tests.

In an additional KVM boot of the readback, F2 opened the private
pairing screen. With no peer, the map matched its initial pixels 31 seconds
later. Ctrl+Alt+Del then left the map and showed no readable pairing key.

Repeat the [guest and readback checks](../../gate/x86/touch/README.md#dashboard-boot)
at commit `6201ada` with the same toolchain. Disposable keys change the EFI digest. Neither
guest had the Predator's I2C pad or wired mouse. A native test modeled a
matching pad, a different product, a wake error and a refused frame.

## Dashboard on the Predator

On 18 December 2026 the owner booted the SanDisk on the Predator and
pressed F2 to open pairing. The ThinkPad paired by audio, reconnected
over Bluetooth and read the [physical reports](x86-touch/dashboard-physical.json).
The new receiver and generation 13 digest matched the [USB build](x86-touch/dashboard-boot.json).
No operator uploaded a runtime or scene during this check. The dashboard
reported one complete frame after pairing. The touchpad reported mode 4
and no error. Polls advanced from 1,486 to 3,041. USB mouse discovery was
waiting for a port. These readings cannot establish pointer motion or
what was displayed before F2.

The [panel probe](../../gate/x86/touch/backlight.h) reached stage 5.
The framebuffer was in the Intel GPU's graphics aperture and the panel
backlight was active. The confirmed [dashboard](../../gate/x86/touch/observer.c)
requires 1920 × 1080. Its loader uses the first usable UEFI console
framebuffer or a single fallback. It retains no second surface. Windows
[associated the Philips with the NVIDIA GPU](#windows). This dashboard
cannot enable that output or mirror the Intel surface to it.

The [earlier firmware test](#predator-boot) found one usable framebuffer.
The current receiver reports neither an output count nor the HDMI
monitor identification data. This leaves open whether the firmware can
see the monitor or offer a second mode. Check those records separately
before UEFI handoff, preserving the working internal display and Bluetooth.

To repeat after [pairing](../../gate/x86/touch/README.md#boot-once), use
`touch_control version`, `dashboard --metrics` and the
[panel probe](../../gate/x86/touch/README.md#sleep-the-predator-display)
with `predator_screen probe`. Compare two `touch_control status` readings
and `wired_mouse status`. The probe reads display registers and leaves
brightness unchanged.

## Bluetooth pairing on the dashboard

On 18 December 2026 [KVM and TCG](x86-touch/dashboard-pairing.json)
booted the same 105,984-byte EFI built with a disposable signing key.
The [builder](../../tools/touch_startup.py) first reproduced the pinned
receiver, redirected the initial key setup in its temporary copy, then
checked the service and USB symbol offsets after linking. The signed
driver and dashboard bodies match the installed generation 13 build.
The new receiver is `4d7a70558da4c8e2`. The recorded build used 4,000
source lines. Naming the branch conditions in the [mouse generator](../../tools/mouse_bytes.py)
reduced it from 305 to 242 lines. The same receiver now totals 3,937
lines. Run `python3 -m unittest tests.test_touch_startup` to check the
driver digest. The installation file below rebuilt byte for byte.

Run `python3 -m bench.touch_startup --accel both` with the [receiver
toolchain](../../gate/x86/touch/README.md#build-and-check-the-receiver).
A new disposable signing key changes the EFI digest. The test uses a
modeled Bluetooth controller and reads the virtual speaker trace.

* After the old 30-second deadline there were no speaker gate writes.
  The authenticated controller connected over Bluetooth. The map pixels
  matched the offline panel in both guests. The dashboard still reported
  one frame and zero staged bytes.
* A malformed request returned no challenge. The controller rejected
  a different provisioning key. Pairing again on the same boot kept
  the current Wi-Fi report. Local takeover refused the public request.
* Explicit F2 recovery changed the boot key and enabled the speaker.
  The typed and Bluetooth paths agreed on the new key. The map returned.
* A second boot per accelerator with no provisioning file and a different
  release public key refused the public challenge. F2 allowed a manual
  connection to generation 1.

The tests used no physical radio, microphone, USB readback, pad or mouse.
At that point the SanDisk and the running Predator used `5a7f0298b0a05c99`.

## Signed installation file

On 18 December the ThinkPad built the [installation file](x86-touch/dashboard-candidate.json)
using its existing release key. A separate build matched all 105,984
bytes and the manifest. The EFI SHA-256 is
`447d4fa278e556cd040485e8a0c5837d1069805854dffc41d9bfc4bfa1f39223`.
Only the file digest differed from the disposable signing key run.
The new dashboard receiver, driver, generation 13 body and offline
panel pixels all matched. Both accelerators repeated the silent
pairing and recovery checks above.

To reproduce this earlier receiver, run `python3 -m tools.touch_startup`
and `python3 -m bench.touch_startup --candidate --accel both`. Check `candidate_rebuilt`. The guest sees a public release key and
test pairing data. It never receives the controller's private key.
The recorded `readback` is false. The stick was still in the Predator.
The next installation used the combined build below.

## One stick for both laptops

On 18 December 2026 the [combined build](x86-touch/dashboard-preload.json)
replaced the SanDisk default. Its receiver is `8907c3e8ad5fe200`. The
1,849,856-byte EFI has SHA-256
`6af84c2c89f5f14701de7382b6b94c2552445766108d9b303b19861ec5659748`.
The generation 13 and driver 6 bodies match their previous digests.
The [builder](../../tools/touch_startup.py) checked service addresses
after linking and charged 3,983 lines to the boot path.

The [updater](../../tools/touch_media.py) checked the existing receiver,
public update key and pairing root, then replaced the default, startup
art, guide and checksums. It removed the obsolete EFI copies, numeric
operator kit and its Wi-Fi inputs. A read-only remount matched all 11
public files and the pairing file in place. There was one EFI. The
controller unmounted and powered off the stick after testing.

Follow the [build and refresh instructions](../../gate/x86/touch/README.md#build-and-check-the-receiver).
The [guest runner](../dashboard_preload.py) booted the local candidate
and public files copied from the read-only mount. Each used a synthetic
pairing root. The signing key stayed on the controller. The
[record](x86-touch/dashboard-preload-usb.json) joins the verification
report and both sets of guest results. Each successful boot had a second
control boot with a different update public key and no pairing root.
That control stayed on generation 1 and refused provisioning.

| Profile | Firmware display | Bluetooth firmware fragments | 9560 blocks at entry | Successful boots |
|---|---|---:|---:|---:|
| Predator | 1920 × 1080 | 2,729 | 47 of 47 | 4 of 4 |
| ThinkPad | 1920 × 1200 | 3,333 | 0 of 47 | 4 of 4 |

These [Predator](x86-touch/dashboard-predator.png) and
[ThinkPad](x86-touch/dashboard-thinkpad.png) screens are lossless KVM
captures from a repeat with the local candidate. Their map pixels match
both USB readback hashes. To capture the same offline screens, add
`--screens build/x86/screens` to `python3 -m bench.dashboard_preload --accel kvm`.
The runner saves full-size PPM files before any controller connects.

Both profiles passed under KVM and TCG with both sets of files. The
runner read the machine and offline Wi-Fi labels from pixels before
pairing, switched views and waited past the old 30-second window. The
map remained visible and the speaker stayed quiet. Bluetooth pairing
confirmed generation 13, a Wi-Fi edit survived reconnect and local
takeover blocked pairing. F2 produced recovery tones and pairing
restored the map. No retry was needed.

Both guests refused malformed and overlapping stages, a damaged signature
and an altered binding. An intact 4,520-byte test program staged from a
368-byte request and returned the same result as a full upload. See
[USB program staging](WIFI-INIT.md#usb-program-staging).

The physical observation was the removable volume readback on the ThinkPad.
QEMU supplied display modes, controller models and keyboard input. Neither
laptop booted this revision in these tests. Physical firmware mode selection,
radio operation, pointing devices and cold-start time remain unverified.
These tests did not exercise HDMI or a boot with missing Bluetooth hardware.

A [subsequent physical Predator boot](WIFI-INIT.md#eight-objects-on-one-association)
confirmed receiver `8907c3e8ad5fe200`, the generation 13 digest and all
47 firmware blocks. The operator paired over Bluetooth and verified
dashboard updates. The physical ThinkPad boot is still untested.

## Dashboard with a companion

On 19 December 2026 the [new boot image](x86-touch/dashboard-service.json)
put receiver `7e2b1c8d6f59557d` on the same SanDisk. The generation 13
dashboard digest stayed the same. The 1,876,480-byte EFI contains the
Predator firmware and a 243,804-byte catalog of 26 inactive programs.
The boot path measures 3,995 lines. The [read-only USB check](x86-touch/dashboard-service-usb.json)
found one EFI file with the same digest as the build. Both laptop
profiles passed under KVM and TCG with the candidate and again with
the files read from USB. See the [build and readback procedure](../../gate/x86/touch/README.md#build-and-check-the-receiver).

A [signed test program](../companion.c) counted calls from the receiver
while the dashboard retained its own bank. Repeat the
[guest tests](x86-touch/companion-guests.json) with these commands.

```sh
python3 -m bench.companion --accel kvm
python3 -m bench.companion --accel tcg
```

In 21 seconds the test program received 42,579 turns on KVM and 41,974
on TCG. Each dashboard advanced 21 measurement windows. The operator
pinned Wi-Fi, switched views, entered and left local typing and read back
a Wi-Fi card edit. The fixture received two explicit requests. Neither
confirmation nor replacement succeeded. On the next activation the
fixture checked the retained stop count after explicit rollback,
disconnect and local takeover. Each added one. The guest fixture and
boot path together measured 4,019 lines.

The [Predator](WIFI-INIT.md#resident-station) then confirmed the new
receiver over Bluetooth with no pending trial or staged bytes. The
initial check matched all 47 firmware blocks in 2.596 s. This boot
did not test the ThinkPad profile on hardware or change HDMI support.

### Resident station on USB

On 20 December 2026 the dedicated SanDisk received [build
`9cdcf5a976972603`](x86-touch/dashboard-station.json). Only the catalog
changed among the recorded build inputs. It now contains 27 inactive
programs in 272,998 bytes, including the same version 72 that ran on
the Predator. The previous 26 entries retain their sizes, binding
positions and fixed digests. The boot path still measures 3,995 lines.
The [controller](../../tools/usb_programs.py) recognizes each receiver's
own catalog, so the previous service receiver can still run the same
signed station by full upload.

The installer replaced the default EFI and `SHA256SUMS`. Both
provisioning files matched before and after installation. A read-only
remount found one EFI of 1,905,664 bytes. The ten public file checksums
matched. The [candidate and readback](x86-touch/dashboard-station-usb.json)
use the [dedicated stick procedure](../../gate/x86/touch/README.md#refresh-the-dedicated-stick).
The Predator and ThinkPad profiles each passed on KVM and TCG with
both sources, eight successful boots. The offline map for each profile
matched the previous build pixel for pixel. The Predator profile
verified all 47 firmware blocks. The ThinkPad profile kept that cache
empty. Each boot had zero retries and a separate control boot with
an unrelated update public key stayed at generation 1.

Each case checks an offline map, Bluetooth pairing on the dashboard,
F2 recovery, local input and a live Wi-Fi card edit. The [station
check](../dashboard_preload.py) signs a release with transmission
disabled, changes one binding byte and requires activation to fail.
It then sends the intact 352-byte request, checks the full digest,
reads version 72 from the companion and verifies rollback to the
same generation 13 dashboard. The [two-cycle rehearsal](WIFI-INIT.md#staging-the-station-from-usb)
measures all nine uploads.

The [companion rehearsal](x86-touch/companion-station-guests.json)
repeated on this revision. In 21 seconds KVM counted 42,806 service
turns and TCG counted 42,223. The dashboard advanced 21 measurement
windows on each. Explicit rollback, disconnect and local takeover
each stopped the companion once. Use the [companion commands](#dashboard-with-a-companion)
to repeat these checks.

QEMU booted copies of the SanDisk's public files with a synthetic
pairing root. A [subsequent physical boot](WIFI-INIT.md#usb-station-on-the-predator)
confirmed this receiver and the 352-byte activation on the Predator.
The ThinkPad served as the operator. Its native USB boot and HDMI
output remain unverified.

### Wi-Fi input cues

The [physical input check](WIFI-INIT.md#delivery-and-foreground-input)
used a chat signal. The first attempt missed the person's
input. The operator can now use the [input command](../WIFI.md#timing-and-local-input)
to put the instruction on the Predator map and post the result when
the interval ends. This uses the existing generation 13 progress edit.
The installed receiver and station are unchanged.

In [two guest boots](x86-touch/wifi-input-guests.json), the
[companion rehearsal](../companion.py) read **TAB TWICE + TOUCHPAD**
from the Wi-Fi tile in a QMP screen capture, switched to performance
and back with Tab and read the same instruction again. It then read
**INPUT DONE** from a fresh capture. The dashboard counted both
switches. KVM and TCG each confirmed the edits, local typing and
three separate stop paths. Repeat with the following commands.

```sh
python3 -m bench.companion --accel kvm
python3 -m bench.companion --accel tcg
python3 -m unittest tests.test_wifi_service tests.test_wifi_startup
```

These guests have a test companion and no radio. The separate
in-memory test ran the new command through ten batches against the
native station and Python peer. Both sides verified 640 objects. The
simulated device completes each batch before the first read, so the
detail reported no paired readings. The new cues have yet to run on
the physical Predator.

## V13.1 desktop on USB

On 20 December 2026 the [desktop build](x86-touch/dashboard-desktop.json)
replaced the previous station on the dedicated SanDisk. Its single
1,904,640-byte EFI reports receiver `48ea6955d938761f`. The runtime
reports generation 13 and the map shows V13.1. The controller checks
the new runtime digest and receiver together. It retains the 27 station
templates and the same 9560 firmware. The linked boot source count is
3,932 lines including the entire mouse generator.

The [four candidate and four readback cases](x86-touch/dashboard-desktop-usb.json)
each include a positive boot and a negative boot with a different
verification key. The two profiles were tested on KVM and TCG.
The read-only mount matched all ten public checksums and the provisioned
files. For each laptop the four pre-pairing screenshots matched pixel
for pixel. The guests have no physical touchpad or Logitech mouse.

| Boot screen | Display | Matching 9560 blocks | Station request | Retries |
|---|---|---:|---:|---:|
| [Predator](x86-touch/desktop-predator.png) | 1920 × 1080 | 47 | 352 bytes | 0 |
| [ThinkPad](x86-touch/desktop-thinkpad.png) | 1920 × 1200 | 0 | 352 bytes | 0 |

The guests switched views offline, paired on the map, entered and left
private typing, retained a Wi-Fi update across a reconnect and returned
to the confirmed dashboard. With the other verification key they stayed
on generation 1. This checks boot and staging. No Wi-Fi traffic was sent.
The [Predator pointer check](X86-BLE.md#desktop-pointer-and-input-check)
uses the actual laptop. A physical ThinkPad boot remains open.

Follow the [controller build and readback procedure](../../gate/x86/touch/README.md#build-and-check-the-receiver)
at this revision. Add `--screens build/x86/screens` to each invocation
of `python3 -m bench.dashboard_preload --desktop` with a separate directory
per pass. The archived PNGs are lossless conversions of the readback
KVM PPMs before pairing.

## V13.2 USB sockets

The [updated desktop](x86-touch/dashboard-sockets.json) keeps the
V13.1 layout and Wi-Fi catalog. It discovers the Logitech across the
direct USB ports. Its receiver is `cf3a065ffea101b1`, the map shows
V13.2 and the boot count is 3,941 lines. The [Predator](x86-touch/sockets-predator.png)
and [ThinkPad](x86-touch/sockets-thinkpad.png) screenshots come from the
SanDisk readback. The guest images have no mouse or touchpad.

The [candidate and readback results](x86-touch/dashboard-sockets-usb.json)
repeat the previous matrix with the same checks and zero retries.
Both profiles booted and staged the station with 352 bytes on KVM and
TCG. Each rejected a dashboard signed under a different key. The four
screenshots for each profile were byte-identical before conversion.
The updated USB contains one EFI. A read-only remount matched the
provisioning files and public checksums.

Repeat the [build and USB checks](../../gate/x86/touch/README.md#build-and-check-the-receiver)
with a full checkout. The [wired driver test](X86-BLE.md#moving-the-logitech-between-sockets)
covers the port selection and the per-device behavior separately.
