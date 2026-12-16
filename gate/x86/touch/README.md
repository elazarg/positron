# Touchpad and live native updates on the Predator

Use this experiment to change the pointing-device driver without restarting
the laptop. The controller chooses the driver, reads the result and can
ship a newer runtime over Bluetooth. The basic driver moves a pointer
locally in a 256 by 128 panel. The [dedicated screen](#dedicated-screen)
uses the rest of the display for a hardware map, beliefs, actions and events.

The dedicated `x86-touch` image keeps the keyboard, pairing tones and
Ctrl+Alt+Del. It trades the [ordinary BLE image](../ble/README.md)'s
VM, shell and QR code for this experiment. The previous loader on the
prepared SanDisk is `EFI/POSITRON/BLE4.EFI`. Restoring that file as
`EFI/BOOT/BOOTX64.EFI` restores the ordinary image on the next boot.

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
Use the verified `build/x86/touch/EFI/BOOT/BOOTX64.EFI` as the new boot
file. Check its digest against the manifest, unmount and boot the target.

The loader reads `EFI/POSITRON/UPDATE.PUB` once. A missing key or failed
code-page reservation disables both update paths. The Bluetooth session
and the audio secret cannot sign releases. A copied public key does not
grant signing authority. The initial EFI image and its medium must be
trusted. An attacker able to replace the boot files can replace that trust
anchor on the next boot.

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

This experiment uses the prepared Predator's original receiver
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
python3 -m unittest tests.test_cockpit
```

For the physical experiment use the paired session from above. On a
fresh boot the command checks both controller IDs and the SYNA7DB5
hint before loading driver 6. It probes bus 1 profile 1, checks the
Synaptics product, wakes and resets it, then switches to the dashboard.
The physical run used these steps separately. Repeating them together
from a cold boot remains untested.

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
from those only identified, such as Wi-Fi. The event log has a UTC
sample time. Use `--watch` for repeated controller observations. The
crosshair and link badge continue locally while the pad is polling.
The cyan pointer is confined to its 160 by 92 logical box. Hold the
physical button to test green feedback. Identical successive movement
and button reports are ignored to prevent drift after lift. This can
undercount repeated equal movements. Esc stops polling and allows
typing. Ctrl+Alt+Del revokes the session and clears the display.

## Connect a newer release

Review the source and build on the trusted ThinkPad. Choose a generation
larger than the value reported by `version`. The default boot build
uses generation 1. Rehearse the successor with the same tests before
connecting. The example uses generation 2.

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
generation, digest and startup state before confirmation. An unconfirmed
trial returns to the previous runtime after 20 seconds or a disconnect.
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

**Boundaries.** The live runtime contains `control.c` or `observer.c`
and the shared machine code in `ports.S`.
The update verifier, Bluetooth and USB transports, boot display primitives,
keyboard decoder and boot-time ACPI reader stay resident. Updating them
still requires booting a new EFI image. Runtime generation checks are
volatile. Reboot returns to the boot image. The signer is trusted with
native privileges. A bad release can hang the CPU or change a device
before rollback. A power cycle may be needed. The signed format provides
authenticity, not isolation, and has had no independent security review.
