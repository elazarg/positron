# USB dashboard and live updates

For a general PC, start with [portable POSITRON](../../../worlds/portable/README.md).
This guide covers the optional laptop package. Only the managed package
can start the Bluetooth dashboard or receive a signed USB update.

The SanDisk currently uses the [development profile](../../../bench/dev_cycle/README.md).
It starts this dashboard automatically on the Predator. Press **P** at
the two-second prompt for portable mode. Use the development controller
for a disposable lab and a return to the same dashboard. The manual
selection below applies to the original paired kit.

The paired kit starts **PORTABLE V0.13.6**. Press **F12** and
select the **UEFI SanDisk** entry. Keep the stick inserted. The map
works offline. For the native services, press **D** and check that
Drivers names the expected laptop. **Enter** asks for confirmation.
**Y** closes the portable session, including its note, and starts the
native dashboard. **Esc** cancels. Look for **RUNTIME V0.13.4** on
the built-in display. Only then can the provisioned controller pair
over Bluetooth without a keypress or microphone.

The [USB update and restart guide](../../../bench/BOOT-CYCLE.md)
describes the signed trial, automatic fallback, early Esc recovery
and verification on both virtual laptop profiles. Leave the SanDisk
inserted to update the Predator over Bluetooth. Its base copy still
shows V13.3, and the previous release candidate shows V13.4.
The owner confirmed the Logitech in all four
[Predator sockets](../../../bench/results/X86-BLE.md#moving-the-logitech-between-sockets),
including USB-C. The [earlier station](../../../bench/results/WIFI-INIT.md#usb-station-on-the-predator)
confirmed all 47 firmware blocks and staged the station in 352 bytes
on the physical Predator. A physical ThinkPad boot remains due.
The dashboard does not drive NVIDIA HDMI. Keep the [display probe](../README.md#display-build)
and older loaders on separate test media.

## Dashboard boot

The [v0.13.6 portable entry](../../../bench/results/PORTABLE-BOOT.md#portable-startup-and-driver-files)
loads `MOUSE.DRV` for an unclaimed USB boot mouse. Opening Drivers
loads `NATIVE.DRV` to identify supported hardware. Incomplete firmware
inventory can prevent a match on a supported laptop. Try **R** to
refresh. If the driver cannot start, the portable workspace remains
available until native takeover. After takeover, the local pad can
accept typing when the native keyboard works. Reboot to return to
portable. The earlier v0.13.5 guest build alone had a three-second
laptop prompt. There is no automatic transition on the prepared stick.

The [matcher](boot/profiles.c) checks Intel host `8086:A36D` and port
14 for the Predator, or `8086:7E7D` and port 10 for the ThinkPad. It
also accepts the modeled xHCI host in the guest rehearsals. The
following table describes the native paths.

| Laptop | Boot profile | Local input |
|---|---|---|
| [Predator screen](../../../bench/results/x86-touch/sockets-predator.png) | Intel Bluetooth `8087:0AAA`, 1920 × 1080 | Keyboard, Synaptics pad and direct Logitech mouse. Each pointer starts independently. |
| [ThinkPad screen](../../../bench/results/x86-touch/sockets-thinkpad.png) | Intel Bluetooth `8087:0033`, 1920 × 1200 or 1920 × 1080 | Keyboard. The taller panel has a centered dashboard and 60 extra pixels above and below it. |

The screen links show the earlier v0.13.2 readback in QEMU before pairing. Those
guests have neither physical pointer. On the Predator the arrow travels
over the entire 1920 × 1040 dashboard, including the right and bottom
panels. The receiver owns the top 40 rows. The tip is the click point
and turns green on press. Press and release on the same control to
activate it. Moving off it or changing pointers cancels a press.

| To do this | Use the mouse, touchpad or keyboard |
|---|---|
| See a device's status and actions | Click or tap its card, or press **1–8**. **3** shows the wired mouse, **6** Wi-Fi and **8** the touchpad. |
| Return to the overview | Click **CLEAR** or press **0**. The report and poll counters disappear. |
| Switch views | Click **MAP** or **STATS**, or press **Tab**. Tab still works when a controller message occupies the buttons. |
| Hold or resume a chart | Select the processor, display or I²C host, then click **HOLD** or **LIVE**, or press **P**. |
| Type locally and return | Press **Esc** to enter or leave [private typing](#dashboard-and-local-typing). |

### Wired mouse on V13.2

Plug the wired Logitech `046D:C077` directly into a Predator USB
socket, at startup or later. You can move it between direct sockets.
Press **3** to see the current port number. It is the controller's
number and can differ from the order of sockets on the case. USB hubs
are outside this driver.

V13.1 could [only use port 5](../../../bench/results/X86-BLE.md#desktop-pointer-and-input-check).
V13.2 looks for one connected low-speed device, even on a disabled
port. It skips the Bluetooth port, devices at other speeds and ports
in reset. A lone low-speed device can be reset before its model is
known. Configuration requires the Logitech identity and matching
mouse interface. **MULTIPLE DEVICES** means discovery is waiting.
Leave just the mouse connected at low speed. Scanning resumes on its own.

The wired card shows **READY** when configured. If the mouse stops,
select **3** for the cause and recovery action. Unplugging resumes
discovery across the direct sockets. A reset or input transfer failure gets
one delayed retry. Press **M** or click **RETRY CONNECTION** to try
again after checking the cable. **RESTART REQUIRED** means the
controller did not confirm slot release. Reboot in that case.

For a host-only check, run `python3 -m unittest tests.test_wired` on
Linux x86-64 with a C compiler. The synthetic receiver exercises both
driver versions. Three-byte mouse reports on a four-byte endpoint
should work across event ring wrap. A shorter report, transfer error
or missing matching completion should stop input without another click.

For the [input check](../../../bench/results/X86-BLE.md#moving-the-logitech-between-sockets),
move the Logitech and click a card. With the pad, switch to **STATS**,
move to all four corners, then return to **MAP**. From the provisioned
ThinkPad run the following while the normal dashboard is visible.
It reads two aggregate samples without uploading a driver or recording
coordinates, button state, individual reports or typed text.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.touch_inputs
```

Look for mouse phase 2 with increasing reports and presses. Move the
mouse to a second direct socket, click and repeat the check. The port
should change. The report counter starts over on attachment.
Touchpad mode 4 with requested mode 3 and both errors zero indicates
the precision path. A poll rate alone cannot establish responsiveness.

The [startup scenes](../../../tools/touch_desktop.py) contain no previous
timestamps, typed text or test results. A controller can publish fresh
[progress](../../../protocols/progress.md) while the dashboard runs.
The Predator profile copies its 9560 firmware into RAM. Check the cache
with the [Wi-Fi procedure](../../../bench/WIFI.md#starting-from-the-dedicated-usb)
after pairing. The radio stays offline at boot. The ThinkPad runs the
keyboard dashboard and leaves the Predator cache empty.

### A service alongside the dashboard

The [resident Wi-Fi test](../../../bench/WIFI.md#resident-station)
uses the second live bank for one signed companion. It starts only on
request. The confirmed dashboard keeps its map, pin, local input and
progress channel. Press **6** for the latest report and its UTC time.
Ordinary trials still occupy the foreground during calibration and setup.

The version 72 station body is in the USB catalog. The controller sends
a 352-byte signed request for each connection. The
[1 MiB handbook trial](../../../bench/WIFI.md#one-handbook-one-receipt)
uses version 73 in the same bank with a full 29,496-byte upload. The
dashboard can show a shortcut from the verified archive. The archive
and its receipt are available only while that station runs.
The service shares the operator's
Bluetooth connection. Stop it from
the controller to check the radio's stop and turn off translation.
Disconnect or **Ctrl+Alt+Del** also requests a local stop. A dropped
connection can leave translation on until a separate check and shutdown.
The last Wi-Fi report on screen can outlive the connection.

During an [input check](../../../bench/WIFI.md#timing-and-local-input),
watch the Wi-Fi tile on the map. **TAB TWICE + TOUCHPAD** means switch
views with Tab, return with Tab and move a finger on the touchpad.
Repeat until **INPUT DONE**. Press **6** to read the counts of view
switches, taps and clicks. Moving a finger alone can move the pointer
without incrementing those counters. The operator starts the check
from the ThinkPad.

### Notebook experiment

The [keyboard trial](../../../bench/operator/GANGLION.md#try-the-notebook-on-the-predator)
uses a separate RAM dashboard with an explicit copy to a temporary
ThinkPad folder. A read-only check and both USB guest rehearsals passed.
That installer targets the previous station `9cdcf5a976972603` with
an inactive mouse. It refuses the current receiver. Use its guest reproduction to try
the notebook until a combined release has been tested.

## Pair on the dashboard

**Receiver `d6a85b17e624fa29` on the SanDisk.** The provisioned ThinkPad
can connect while the Predator shows the map. There is no timer, keypress
or microphone in this path. Both devices must have their matching
[provisioning file](../ble/README.md#audio-pairing). The existing
`AUDIO.KEY` on the stick and `audio.key` on the controller serve both
transports. Keep them private. Protect the USB stick like the operator.

On Linux, create one private session file per boot. This command discovers
one POSITRON receiver, derives the boot key from its public challenge
and verifies a fresh status before saving the session.

```sh
session_dir="$(mktemp -d "$XDG_RUNTIME_DIR/positron.XXXXXXXX")"
session="$session_dir/boot.key"
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --provisioned --save-key "$session" -c status
uv run --no-project --with bleak==3.1.0 python -m harness.x86_touch "$session" version
```

Check for generation 13 with digest beginning `1af7c4bc33c0`,
no trial and no staged bytes. This reports the RAM program. Run the
[USB inspection](../../../bench/BOOT-CYCLE.md#operate-the-provisioned-laptop)
to check which boot image is confirmed. The controller checks the receiver and runtime together. Keep
using that file after a normal disconnect. On reboot or after F2, use
a new file. The public challenge alone cannot authorize a command.
Anyone with the provisioning file can pair while in range. Use
**Ctrl+Alt+Del** to revoke control and remain local. **F2** deliberately
changes the boot key, exits local takeover and opens the private
recovery panel. The [audio procedure](#boot-once) and typed key remain
available there. No fallback opens the microphone on its own.

### Build and check the receiver

Follow the [managed build procedure](../../../bench/BOOT-CYCLE.md#one-time-installation-on-the-controller)
for the paired SanDisk. The commands below reproduce the v0.13.2
direct-boot build used as input to the one-time conversion.

Use a full checkout containing `db35776`, `7d0bbc6` and `d87a543`, the
[pinned toolchain](#dedicated-screen),
the existing controller signing key and the local Intel firmware under
`/lib/firmware`. The [builder](../../../tools/touch_desktop.py) checks
the 9560 file and the executable headers, links in a read-only catalog
and compares the USB and display service addresses. Run these commands
on the controller from the project root.

```sh
python3 -m unittest tests.test_touch_desktop tests.test_touch_startup tests.test_usb_programs tests.test_touch_media
python3 -m tools.kloc --root gate/x86 --stage stage2
python3 -m tools.touch_desktop
python3 -m bench.dashboard_preload --desktop --accel both
```

The last command rebuilds and compares the exact installation file
and its [reviewed record](../../../bench/results/x86-touch/dashboard-sockets.json).
It tests two laptop profiles with a synthetic Bluetooth pairing root,
checks station activation and verifies that an altered binding is refused.
The controller keeps its signing key. For older evidence only,
`python3 -m tools.touch_startup --preload` reproduces the previous
station and omitting `--preload` reproduces the pairing build. The
installer takes its single EFI from `build/x86/desktop`.

### Recount the historical USB builds

Run `python3 -m tools.kloc --root gate/x86 --stage stage2 --json` and
inspect `dashboard_sources`. This inventory covers the preloaded
station `9cdcf5a976972603`. The [startup builder](../../../tools/touch_startup.py)
recreates the receiver from verified Git sources, applies the initial
console change and reads each configured file. It verifies the startup
overlays against the [station manifest](../../../bench/results/x86-touch/dashboard-station.json).
If a working source such as `touch/session.c` changes, the measured
build reads the matching bytes from `d87a543`. This preserves the
USB release while development continues on the active receiver.

| Distinct input lines | Pairing release | Preloaded station |
|---|---:|---:|
| Configured receiver | 2,453 | 2,511 |
| Generation 6 driver | 157 | 157 |
| Generation 13 dashboard | 1,085 | 1,085 |
| Current mouse generator | 242 | 242 |
| Total | 3,937 | 3,995 |

Identical paths with identical bytes count once. The driver and the
receiver contain different versions of `touch/control.c`, so both
count. The mouse generator includes comments and blank lines. The
[pairing record](../../../bench/results/x86-touch/dashboard-pairing.json)
reports 4,000 using the original generator at `0e41949`. The tests
read both versions and check the recorded counts. The [managed boot
path](../../../bench/results/BOOT-CYCLE.md#source-count) has a separate
count that includes its selector.

### Refresh the dedicated stick

These are the earlier direct-boot instructions. Use
[`bench.boot_cycle`](../../../bench/BOOT-CYCLE.md) on the managed stick.
The direct installer rejects the new selector.

Set `USB` to the mounted POSITRON partition after checking the device
with `lsblk`. This Linux updater targets an already provisioned removable
FAT volume with a known dashboard build. It replaces the default boot file,
artwork, guide and checksums. **It deletes the earlier POSITRON operator
kit, obsolete Wi-Fi inputs and spare EFI copies.** It checks both existing
provisioning files in place. The pairing root is excluded from the public
checksums and copied guest inputs.

Both Linux installers request direct reads of the mounted files with
O_DIRECT, including the synchronized temporary copy before rename. A
failed request or a short read stops installation. The filesystem and
drive can still cache data. Keep the separate read-only remount check.

```sh
lsblk -o NAME,MODEL,SIZE,TRAN,RM,FSTYPE,LABEL,MOUNTPOINTS
python3 -m tools.touch_media --install "$USB"
```

Unmount and remount that same partition read-only, then run the following.
The tests boot copied files in QEMU. Eject the stick when they finish.

```sh
python3 -m tools.touch_media --verify "$USB"
(cd "$USB" && sha256sum --check SHA256SUMS)
python3 -m bench.dashboard_preload --desktop --readback "$USB" --accel both
```

If the map fails to appear, check the selected UEFI mode, the public key
and the receiver version. F2 opens recovery if the receiver is running.
A failed boot can be rebuilt from the matching Git revision on the
controller. The old experimental loaders are available in Git.

## Receiver reports

The original dashboard through v0.13.4 uses **PAD1**. Its program
reports run with sequence zero. Some Wi-Fi reports advance the device,
so delivering the same read again can run code again. The version
printed by the dashboard identifies the runtime. Only replacing the
receiver can change the report protocol.

The current `x86-touch` instrument uses **PAD2**. The operator reads
the signed version on page 0 or 1 and selects the protocol. Existing
callers can continue to request pages by number.

| Request | Execution and receipt |
|---|---|
| SYNC, sequence zero | Pages 0 and 512 identify the receiver, 1 returns diagnostics, 13 gives release state and 15 gives media status. These copy resident data. Other pages are refused. |
| REPORT, opcode 15 | Use the current NEXT, page number and a fresh 16-byte challenge. Page 14 and pages 24 and above go to the active program. Other program pages go to the foreground. Resident pages are excluded. |
| Lost reply | Send the exact same packet. The receiver retains the most recent command reply across passive reads. The next accepted command replaces it. Read status if the outcome remains unknown. |

Every report dispatch advances NEXT, even when a callback returns an
error. The receipt identifies the request. It cannot certify which
effects the program produced or whether later rollback preserved them.
The cache lasts only within this receiver session. A program can still
stall in its callback.

The operator marks a recovered PAD2 report with `retried_report`. A
retry might return an earlier sample. The dashboard's page 20 only
reads the local selection, so `render.focus` requests one new sample
after a retry. If that also needed a retry, it leaves the current
selection unknown. The transport never makes that choice for other
pages. Some reports start or finish work.

A [guest-only desktop preview](../../../bench/results/GANGLION.md#when-a-true-report-is-old)
uses this session with the current mouse-capable desktop. Its label
`v0.13.5-dev` distinguishes it from the installed recovery image. It
has no entry in the physical release list.

[Rehearsals](../../../bench/results/X86-BLE.md#sequenced-touch-reports)
used disposable guest releases. Run `python3 -m unittest tests.test_touch_reports`
to exercise the compiled receiver with a counting runtime.

## Run the checks

Use the [EFI toolchain](../README.md#build), OpenSSL 3, QEMU and OVMF.
The last command uses Unicorn in a temporary Python environment.

```sh
./positron build gate --platform x86-touch
./positron bench x86-touch --accel tcg
python3 -m bench.touch_handoff --accel tcg
python3 -m bench.touch_usb --accel tcg
uv run --no-project --with unicorn==2.1.4 python -m bench.touch_bytes
python3 -m tools.kloc --root gate/x86 --stage stage2
```

The [results](../../../bench/results/X86-BLE.md#native-touchpad-and-live-releases)
separate QEMU tests from physical observations. Use `--accel kvm` for
hardware-assisted emulation. The USB tests use temporary files and
generate disposable keys.

## Boot once

Use an already [provisioned BLE stick](../ble/README.md#audio-pairing).
Keep its firmware files, artwork and audio secret. On a **new** stick, set
`volume` to the mounted POSITRON partition. Back up the existing EFI loader.
Run `python3 -m tools.x86_release --provision "$volume"` on the controller
to install a public key. This creates a private RSA-2048 key at
`$XDG_CONFIG_HOME/positron/release.pem` (default `~/.config/positron`)
if needed. Never put that private key on the stick or in Git.
For a basic driver experiment use the verified
`build/x86/touch/EFI/BOOT/BOOTX64.EFI`. For the Predator dashboard use
the [dashboard build](#dashboard-boot). Check the digest against the
corresponding manifest, unmount and boot the target.

The loader reads `EFI/POSITRON/UPDATE.PUB` once. A missing key or failed
code-page reservation disables both update paths. The Bluetooth session
and the audio secret cannot sign releases. A copied public key does not
grant signing authority. The initial EFI image and its medium must be
trusted. An attacker able to replace the boot files can replace that trust
anchor on the next boot.

**Predator lab policy.** The owner allows the controller to sign arbitrary
native experiments on this dedicated laptop. The ThinkPad account that
runs the controller can use the private key directly. A signature proves
use of the key and carries no per-build human approval or machine identity.
Provision a separate key for any other target. The
[resident controller plan](../../../bench/operator/RESIDENT.md)
describes how to test this boundary using disposable keys.

Use the ThinkPad's microphone only during a requested pairing window.
Start this command while the target is advertising. Audio stays in memory.
Choose an unused session file for each boot.

```sh
session="$XDG_RUNTIME_DIR/positron-touch.key"
uv run --no-project --with bleak==3.1.0 --with numpy==2.3.5 python -m harness.x86_ble --audio --save-key "$session" -c status
touch_control() {
    uv run --no-project --with bleak==3.1.0 python -m harness.x86_touch "$session" "$@"
}
touch_control version
touch_control status
```

Esc pauses the pointer. Ctrl+Alt+Del revokes the session and brings back
the local pad. F2 creates a fresh pairing. The upper status strip can
return to ADVERTISING between commands.

### Boot captions

The two headings share a baseline. The touch loader supplies the left
one. Shared artwork labels the local typing area on the right. The first
Predator receiver can keep its original EFI binary and signing key. To
generate only the replacement artwork locally, run from the repository root.

```sh
mkdir -p build/ui
python3 -c 'from harness.ble_art import encode, theme; from pathlib import Path; Path("build/ui/START.PIX").write_bytes(encode(theme()))'
sha256sum build/ui/START.PIX
```

Expect `b439737152e9d87114e4702185fe711aedf9cb475a9305b2787c5595a2d8474c`.
The [dedicated stick refresh](#refresh-the-dedicated-stick) installs
this artwork and verifies the file on readback.

For an already running first receiver with the original artwork and
no active pointer, the signed repair changes the RAM copy until reboot.
It restores generation 1 immediately. F2 reuses the repaired art. A
repeat on the corrected art is rejected. Use a private paired session.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.boot_caption --session "$session"
```

To [rehearse](../../../bench/results/X86-BLE.md#boot-caption-repair)
with disposable keys, use the compiler and history in the dedicated
screen section. The current loader builds below are for emulation.

```sh
python3 -m tools.build_x86 --ble
python3 -m tools.build_x86 --touch
python3 -m bench.boot_caption --accel kvm
python3 -m bench.boot_caption --accel tcg
python3 -m unittest tests.test_boot_caption
```

## Inspect and operate hardware

The firmware inventory lists up to six matching ACPI name literals, the
number of checksummed AML tables, a TPD0 hint and the PCI IDs of four
controller functions. It neither evaluates AML nor sends tables or
physical addresses over the radio. A listed model can be inactive.

| Command | Action |
|---|---|
| `touch_control ps2` | Enable the i8042 auxiliary channel, request mouse defaults and streaming. Mode 3 means two acknowledgements. Check that packets increase with movement. |
| `touch_control probe 1 0` | Example only. Read an ELAN HID descriptor from Intel I²C function 1. Select a bus 0–3 from the inventory. Profile 0 uses address 0x15 and register 1. Profile 1 uses Synaptics 0x2c and register 0x20. |
| `touch_control descriptor` | Inspect a validated 30-byte descriptor. |
| `touch_control wake`, `touch_control reset` | Issue HID SET_POWER ON or RESET on the validated device. |
| `touch_control reports` | Read up to 1,024 bytes of HID report descriptors to select a report layout. |
| `touch_control stream 1 3` | Example for report ID 1, with buttons and signed 8-bit X and Y beginning at byte 3, counting the two length bytes. ID 0 accepts unnumbered reports. Mode 4 polls locally. |
| `touch_control input` | Inspect the last complete HID report. Bluetooth authenticates traffic without encrypting it. Do not publish user motion or raw reports. |
| `touch_control stop` | Stop processing input. This does not restore prior device registers. |

Only try an I²C profile when the device evidence supports it. A probe
writes the descriptor register selector to the chosen address. The
original receiver requires an enabled controller with an assigned low
BAR. Generation 6 can wake the matching Cannon Lake functions. It
assigns 0xFE020000 or 0xFE022000 only for disabled functions 0 and 1
with no existing address. It relies on this platform's reserved memory
map and firmware timing. It enables memory decoding and checks reset
state. It does not add bus mastering or move an existing mapping.
The basic decoder does not implement precision multitouch,
gestures or absolute contacts. A PS/2 acknowledgement alone cannot
establish that the physical pad is wired to that interface.

Errors 1, 2 and 6 indicate a busy port, missing acknowledgement and
resend request. Errors 3, 7 and 8 indicate an unmatched PCI function,
disabled memory decoding and unsupported BAR. Error 4 means the controller
is busy, in reset or unrecognized. Error 5 means the descriptor failed
validation. Errors 9 and 10 mean unassigned registers and failure to
reach full power. Bit 30 records a bus abort with the device reason in the low
bits. Bit 31 records an exhausted polling budget.

## Dedicated screen

The [driver roadmap](../ROADMAP.md) connects the hardware map to the
next device experiments. Run the [temporary inventory](../../../bench/results/X86-BLE.md#predator-driver-inventory)
to check PCI identities and ACPI hints without committing a new driver.

The original upload experiment uses the Predator's recovery receiver
`972b8c7e5cd34114` and 1920 by 1080 display. Keep its EFI file.
The signed observer uses that binary's layout. To reproduce that receiver
build `python3 -m tools.build_x86 --touch --generation 1` in a separate
checkout of `db35776` using Clang 21.1.8 and LLD 22.1.6. Check the
[original digest](../../../bench/results/x86-touch/manifest.json).
Building today's default touch image produces a different layout.
The QEMU replay rebuilds and verifies the original automatically from
Git, then uses a disposable key and a public snapshot.

```sh
mkdir -p build/touch
python3 -m bench.touch_observer --accel tcg
python3 -m bench.touch_observer --accel kvm --screenshot build/touch/panel.ppm
python3 -m unittest tests.test_cockpit tests.test_precision
```

For the physical experiment use the paired session from above. On a
fresh boot the command checks both controller IDs and the SYNA7DB5
hint before loading driver 6. It probes bus 1 profile 1, checks the
Synaptics product, wakes and resets it, then switches to the dashboard.
On one already running Predator boot the combined command took the
receiver from generation 1 through driver 6 to dashboard 12. The
[recovery after the HDMI test](../../../bench/results/DISPLAYS.md#receiver-restored)
repeated this sequence after a reboot, then reached generation 13.
Boot selection and pairing still require an operator on that receiver.

A full command from generation 12 installs [generation 13](../../../bench/results/X86-BLE.md#wi-fi-card-and-pin).
From a fresh **recovery** boot run the full command twice, checking for generation 12
before the second run. Wake the panel first if asleep and leave the
dashboard visible. An upgrade briefly releases the mouse and clears
the local pin, held trace, text edits and history. A full command from
13 redraws the layout. On desktop builds since v0.13.1, a redraw
preserves the local input drivers. Use the text channel for routine updates.

```sh
uv run --no-project --with bleak==3.1.0 python -m harness.cockpit "$session"
uv run --no-project --with bleak==3.1.0 python -m harness.cockpit "$session" --partial --note "Inventory verified" --next "Check click feedback"
```

To inspect the basic driver separately, build generation 6 and use
`touch_control connect` **before** loading the dashboard. On the verified
Predator use `touch_control probe 1 1`, then `touch_control descriptor`.
Check for 06CB:CD41. Use `touch_control wake`, `touch_control reset`,
`touch_control reports` and `touch_control stream 2 3` in sequence.
The dashboard replaces the general-purpose probing commands.

The laptop drawing is schematic. The map distinguishes active devices
from those only identified. Its timestamp is the last
controller sample in UTC. Use the graphics command without flags for
the initial generation 12 install. During later layout transfers the
previous picture stays up until the new command list validates.
Tab only updates changed pixels in the left panel. The full graphics
command still sends the entire layout.

### Dashboard and local typing

Read the large surface below the thin receiver strip to see where
your keys go. The desktop receiver says KEYBOARD in the strip.
Older receivers always say LOCAL PAD there.

| Action | DASHBOARD | LOCAL PAD |
|---|---|---|
| **Esc** | Open the local pad | Return to the same view, pin and hold |
| **Tab** | Switch between the map and the graphs | Advance to the next tab stop |
| **1–8** or **0** | Pin a device or clear the pin | Type the digit |
| **P** | Hold or resume the selected chart | Type the letter |
| **M** on V13.1 and later | Retry the wired mouse when available | Type the letter |
| Tap or primary click | Select a card or activate a displayed control | Pointing devices paused |
| **Ctrl+Alt+Del** | End the session and clear the screen | Same, including clearing the pad |
| **F2** | Start fresh pairing | Start fresh pairing |

Try **2**, **P**, **Tab**, **Esc**. Type a few digits, then press
**Esc** again. The performance view should still show the held processor
trace. Press **Tab** to see its card, then **P** to resume sampling.
These switches work with the ThinkPad disconnected. A dropped connection
leaves the view alone. Use Ctrl+Alt+Del for LOCAL ONLY and F2 to pair again.

The pad is a seven-line scratch area. Its text survives switching views in
RAM. Dashboard commands cannot fetch the text. Esc retains the connection
and the receiver still accepts signed native updates, so use local takeover
to revoke the operator. The first Esc when sleeping just wakes the panel.
Entering the pad while awake disables the idle timer and cancels an
incomplete layout transfer. Wait for the dashboard to return before
resending a layout or issuing a text edit.

Check `dashboard --metrics` for `keyboard`, `frames` and `performance`.
The [guest exercise](../../../bench/results/X86-BLE.md#dashboard-and-local-typing)
checks the actual screen with a damaged upload in progress. Use the
original receiver toolchain described above.

```sh
python3 -m bench.cockpit_controls --accel kvm
python3 -m bench.cockpit_controls --accel tcg
python3 -m unittest tests.test_cockpit_focus tests.test_cockpit_scene tests.test_cockpit_screen
```

### Send text and see performance

For ongoing activity, use [Ganglion progress](../../../protocols/progress.md).
One message updates NOW, the evidence line, NEXT and the UTC log entry
together on generations 12 and 13. It checks the receipt and edit counter and
leaves the selected view and local input alone.

After installation use `--now`, `--next` or `--note` for a single field
update. The target wraps text and redraws the affected fields. The
controller can keep the link open and accept one JSON object per line.
All lines in a text request must fit together in 128 bytes. These
commands work on generations 8 through 13.

```sh
dashboard() {
    uv run --no-project --with bleak==3.1.0 python -m harness.cockpit "$session" "$@"
}
dashboard --next "Choose a device"
dashboard --stream <<'EOF'
{"now":"Checking devices","next_step":"Click or press 1-8"}
{"note":"Controller reconnected"}
EOF
dashboard --metrics
```

Use `--metrics --watch` for readback every 15 seconds. The graphs
run locally with no controller required. **Tab** toggles the map and
60 recent intervals. On the desktop, **STATS** shows dispatches and
controller edits per second, the longest gap between loop turns in
microseconds and timing for the views. A large gap can delay input.
It does not measure time from a physical touch to a visible change.
Earlier dashboards instead plot touchpad polls and service time next
to the dispatch count.

### Pin a device on the map

Select a numbered card with **1–8**, a tap, or a primary button press
and release inside the same card. The desktop arrow turns green on
a press or tap. Before V13.1 the crosshair was confined to the diagram
and colored by source. Moving off a card, changing pointers
or switching views cancels a pending click. A repeated idle report does
not change the input owner.

- **Tab** switches panels locally. The pin and the small trace stay put.
- **P** holds a measured trace so you can watch the last reading age.
  It says STALE after two seconds. Press **P** again to start a fresh
  history. Other devices keep sampling. **0** clears the pin.
- On generation 11, **Esc** pauses the dashboard until a new scene
  arrives. On generations 12 and 13, press **Esc** again to return locally.

| Card | Desktop reading or action |
|---|---|
| 1 Bluetooth | Current controller connection and F2 pairing recovery |
| 2 Processor | Runtime dispatches per second |
| 3 Wired mouse | Connection status, port, reports and presses or a recovery action |
| 4 Keyboard | Shortcuts for private typing, switching views and taking local control |
| 5 Display | Panel switches per second |
| 6 Wi-Fi | Last Ganglion report with evidence and UTC publication time on generation 13. Inventory only on 11 and 12. |
| 7 I²C | Mean touchpad service time in microseconds |
| 8 Touchpad | Input mode, polls per second and taps |

Press **6** to read the last Wi-Fi report in either view. The map
shows its title, time and state. The pin adds the evidence. It waits
for a report on each new runtime. Check `dashboard --metrics` for
`wifi`, which is null until the first report. Card 6 has no sampled
trace or hold. The controller supplies this text. The dashboard makes
no device access to verify it.

The charts on cards **2**, **5** and **7** show five windows, newest
on the right. Green marks a fresh
last value, including zero. A dim baseline means missing. Windows longer
than 1.5 seconds leave a gap. The age is measured from the last valid
sample. The link indicator, input status and charts are local.
The processor and display descriptions come from the boot profile.

Run these commands from the repository root with the same compiler and
linker used for the original receiver. The guest starts on generation 10,
tests loss of the link during the upgrade, installs generation 11, then
exercises the map for at least a minute without an operator connection.

```sh
python3 -m unittest tests.test_cockpit_scene tests.test_cockpit_focus
python3 -m tools.touch_observer
python3 -m bench.cockpit_focus --accel kvm --screenshot build/touch/focus.ppm
python3 -m bench.cockpit_focus --accel tcg
```

On the paired machine run the full dashboard command above, then
`dashboard --focus`. This reads the pin, sample, age and aggregate counts.
It reports missing readings as null. The peak and last times cover local
selection drawing through a store fence. They exclude device polling,
display scanout and transport. The over-budget count covers selections
taking 50 ms or more. The interface exposes no key or motion stream.

### Sleep the Predator display

Use the confirmed generation 11, 12 or 13 dashboard on the paired Predator.
`status` reads the current report without changing the display. The
first report has stage zero until a probe. `sleep` checks the hardware,
saves the active brightness and sets the backlight duty to zero.
The screen still receives frames and the machine keeps running.

```sh
predator_screen() {
    uv run --no-project --with bleak==3.1.0 python -m harness.cockpit.screen "$session" "$@"
}
predator_screen status
predator_screen probe
predator_screen sleep
predator_screen status
```

Look for stage 5, a positive saved value, zero duty, and both `asleep`
and `idle` set to 1. A regular key, pointer motion, tap or button wakes
the display. The first event goes to wake. After five minutes without
local activity the panel sleeps again. A held button or active finger
prevents idle sleep. Remote status checks leave the timer alone.
Use `predator_screen wake` to restore illumination and disable the timer.
**Do this before replacing the runtime**, including by USB. A new bank
does not inherit the saved brightness. A hung runtime cannot restore it.

For a full installation, `dashboard --sleep` turns the light off after
confirming the release and before drawing the scene. For later changes
use the screen commands above. [Physical readback](../../../bench/results/X86-BLE.md#interactive-map-and-panel-sleep)
covers the duty change and reconnect. Wake and idle timing have only
been exercised against simulated registers. Run
`python3 -m unittest tests.test_cockpit_screen tests.test_cockpit_focus`.

### Cached views and precision input

The current USB desktop keeps these gestures, polls at an 8 ms interval
and increases the distance travelled for a brisk sweep. The older
measurements below describe the generation 10 runtime.

On generations 10 through 13 use Tab locally, or switch the same panel remotely.

```sh
dashboard --view performance
dashboard --view map
dashboard --details
```

The output includes local render times in microseconds, changed logical
pixels and aggregate input counts. It contains no contact coordinates.
Generation 10 confines the pointer to a 160 by 92 logical box. Cyan indicates
pad motion. Green marks a click. The three counters below it distinguish
a short tap, the pad's physical button and the USB mouse. A single
finger lifted within 180 ms and 16 sensor counts of touchdown qualifies
as a tap if it stayed within that radius and no button was pressed.
One pointer step uses four sensor counts. Multiple fingers cancel tap
recognition. The driver reads the integrated button even when no
contact is tracked. Pressing harder on the surface alone may leave the
button unchanged. To check both on hardware, read `dashboard --details`,
make a short light tap, then press until the mechanism clicks and
release. Read the counters again. The [physical run](../../../bench/results/X86-BLE.md#cached-views-and-precision-input)
registered taps and separate presses with clicks reported near the
bottom and in the middle.

Use `dashboard --input-mode mouse` for the original relative reports
or `dashboard --input-mode precision` to restore separate contact and
button reporting. Lift all fingers during a mode change. Compatibility
reports do not separate tap and switch activity. Esc stops polling and
allows typing. Ctrl+Alt+Del revokes the session and clears the display.

### One-shot wired mouse

This describes the earlier releases. For the current stick use the
[V13.2 wired mouse guide](#wired-mouse-on-v132).

The [first run](../../../bench/results/X86-BLE.md#one-shot-wired-mouse)
used generation 8 as a prebuilt binary. To reproduce that historical
run, use checkout `0c7fc23` for both the dashboard and the mouse. Save the
matching unsigned dashboard on the controller with
`python3 -m tools.touch_observer` and install generation 8 using the full
dashboard command above. Verify the body hash against
[the measured build](../../../bench/results/x86-touch/physical8.json).
The next command adds a hand-written x86-64 mouse extension to the
existing binary and signs generation 9. No compilation takes place
during the extension step. Once generation 9 is active, use text and
metrics commands or the mouse status command. The generation 8
installer will refuse a downgrade.

```sh
wired_mouse() {
    uv run --no-project --with bleak==3.1.0 python -m harness.cockpit.mouse "$session" "$@"
}
wired_mouse install
wired_mouse status
```

Generations 10 through 13 already include the mouse code. Use the same
`wired_mouse` function with `start` and `status` instead of `install`.
An upgrade from measured generation 9, 10 or 11 with an active mouse
automatically releases its slot just before activation and starts
the same mouse driver again. After a manual upload use `wired_mouse start`
once the dashboard appears. The [boot build](#dashboard-boot) starts it
when the pad is available.

The observed mouse was 046D:C077 directly on port 5. The experiment
requires the installed receiver's Intel controller and Bluetooth on
port 14. It picks one enabled low/full-speed device or waits for one
new connection. Other low/full-speed peripherals can be mistaken for
a candidate and reset during discovery. It requires a boot mouse on
interface zero with a nine-byte HID descriptor and endpoint 0x81.
Hubs, composite layouts and scrolling are outside this experiment.
Mouse motion is amber and press is green. The status reports the phase,
port, device ID and packet count.

**Release the USB slot before another live update.** Use
`wired_mouse stop` and check the result. Esc also requests release
and pauses the pad. Returning with Esc on generation 12 or 13 restarts
discovery only if the mouse driver was waiting or active and the slot
was released. The radio occupies slot 1. While the mouse has
slot 2, the receiver cannot accept a hot-inserted USB release. Stage
13 means uncertain slot cleanup and leaves USB updates disabled.
A hang can require a power cycle. Reboot returns to the version
installed on the boot medium and loses subsequent RAM releases.

## Connect a newer release

Review the source and build on the trusted ThinkPad. Choose a generation
larger than the value reported by `version`. The example upgrades
the basic generation 1 build to 2. The SanDisk dashboard starts at 13.
Rehearse the successor with the same tests before connecting.

```sh
python3 -m tools.build_x86 --touch --generation 2
./positron bench x86-touch --accel kvm
touch_control connect
touch_control version
```

A connection without an action also selects `connect`. It signs the
verified checkout's live build and sends it only when newer. Explicit
status and device requests leave the active release in place. The old
runtime runs during transfer. The controller reads back the candidate's
generation, digest and startup state before confirmation. An ordinary
unconfirmed trial returns to the previous runtime after 20 seconds or a
disconnect. A [companion](#a-service-alongside-the-dashboard) runs until
cancellation or loss of control and cannot become the foreground.
A completed handoff starts with a fresh driver state. Start the selected
device again. The pairing and resident keyboard pad survive.

For a USB handoff, mount the provisioned stick on the controller and run
`python3 -m tools.x86_release "$volume"`. This replaces only the signed
`POSITRON.LIV` in the root directory. Safely unmount it. With the Predator
running outside local-only mode and no Bluetooth transfer pending, insert
the stick directly. Leave at least a second between removal and insertion.
The receiver observes a new root-port connection and reads the first
root directory cluster on the FAT32 volume at LBA 2048. It supports
512-byte sectors, two FATs, the tested SanDisk 0781:55a9 endpoint layout
and the QEMU fixture. It issues TEST UNIT READY and READ(10). It never
writes a sector. A matching version self-report confirms a signed USB
release. Check `version` for media status 12 (installed), 11 (rejected),
1–8 (last device or file step), or 10 (failed slot cleanup).

**Boundaries.** The live runtime contains `control.c` or `observer.c`,
the shared machine code in `ports.S` and any signed input extension.
The update verifier, Bluetooth and USB transports, boot display primitives,
keyboard decoder and boot-time ACPI reader stay resident. Updating them
still requires booting a new EFI image. Runtime generation checks are
volatile. Reboot returns to the boot image. The signer is trusted with
native privileges. A bad release can hang the CPU or change a device
before rollback. A power cycle may be needed. The signed format provides
authenticity, not isolation, and has had no independent security review.

## Test the signing scope

Use the [original receiver build prerequisites](#dedicated-screen) with
OpenSSL, OVMF, QEMU and a checkout containing commit `db35776`. Run from
the repository root. The KVM command requires an available KVM device.

```sh
python3 -m bench.touch_authority --accel tcg
python3 -m bench.touch_authority --accel kvm
python3 -m unittest tests.test_touch_authority tests.test_x86_touch
```

Each run creates two disposable signing keys and four fresh guests.
It sends the same signed release over modeled Bluetooth and read-only
USB media, changes the trusted key on the last boot and checks the running
generation and digest. The [recorded runs](../../../bench/results/X86-BLE.md#native-release-signing-scope)
show an older release rejected within a boot and accepted again on a
fresh boot under the same key. The tests check the recorded decisions,
package reuse and agreement with the published physical runtime digests.
Key fingerprints and signed file hashes change on each run. No paired
laptop, lab key or removable drive is needed.

### Replace the dashboard writer

Use a new output directory for each run. The [test](../../../bench/dashboard_handoff.py)
defaults to the confirmed generation 10 digest. Use `--generation 11`,
`--generation 12` or `--generation 13` to match the installed map. Leave
the dashboard visible during this test. The
two guest commands also test local Tab during replacement and finish
with local takeover. The unit tests replay the published journals and
check negative controls including the wrong receipt with both counters
correct and a missing visible marker with a valid receipt.

```sh
python3 -m unittest tests.test_dashboard_handoff tests.test_cockpit_witness
python3 -m bench.dashboard_handoff build/dashboard-kvm --accel kvm
python3 -m bench.dashboard_handoff build/dashboard-tcg --accel tcg
```

For a dedicated Predator with a saved authenticated session, close other
writers and leave the local dashboard running. This appends three short
HANDOFF markers, replacing older event rows as they scroll. It leaves the
input mode and current view alone. No physical takeover is injected.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.dashboard_handoff \
  build/dashboard-predator --session "$XDG_RUNTIME_DIR/positron-touch.key"
```

Use `--case twice` for just the lost reply and second interruption.
The session remains private. Keep the output directory if a run is
interrupted. An outstanding intent needs fresh authenticated readback
before another writer can act. The test never reissues one. A conflicting
receipt stops the experiment. A local takeover ends the session. Any
physical display claim needs separate observation of the event log and
selected panel. See the [measured limits](../../../bench/results/X86-BLE.md#dashboard-supervisor-replacement).
