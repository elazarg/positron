# Local keyboard and direct Bluetooth control

The [input lab](../../../bench/input_lab/README.md) on the SanDisk is offline.
Restore the paired files to use the [generation 13 dashboard](../touch/README.md#dashboard-boot).
For the following program and QR experiments, [prepare a separate stick](#prepare-a-spare-stick)
with the ordinary Bluetooth image.

One USB image supports the Predator and a modeled ThinkPad target. A
user types on the target's built-in keyboard. A second computer can load,
inspect and replace the running program over Bluetooth Low Energy (BLE).
The target advertises POSITRON and needs no router, cable, installed OS or
relay. The operator needs a Bluetooth adapter and the Python client. All
program state is volatile. Optional audio pairing uses a persistent secret
on the USB drive and the operator.

![A program echoing local typing while connected to the modeled Bluetooth operator](../../../bench/results/x86-ble/console.png)

**Physical status.** The [readback and QEMU tests](../../../bench/results/X86-BLE.md)
passed. The [Predator](../../../bench/results/X86-BLE.md#predator-over-bluetooth)
reported 34 USB buffers and ran programs over a direct Bluetooth connection
from the ThinkPad. The [ThinkPad camera](../../../bench/results/X86-BLE.md#physical-qr-scan)
read the Predator’s QR once and the operator authenticated twice.
Both [audible](../../../bench/results/X86-BLE.md#audio-pairing) and
[ultrasonic](../../../bench/results/X86-BLE.md#ultrasonic-pairing)
pairing worked on the Predator. The first ultrasonic test produced clicks.
On the [next test](../../../bench/results/X86-BLE.md#physical-reception)
the user reported no clicks. Two timeouts preceded a successful receiver
update on the ThinkPad. The [updated SanDisk](../../../bench/results/X86-BLE.md#version-2-sandisk)
then carried the improved client, diagnostics and version 2 trial loader.
The [screen update](../../../bench/results/X86-BLE.md#controller-display-and-local-recovery)
retained both previous loaders as `EFI/POSITRON/BLE2.EFI` and `BLE1.EFI`.
The pairing secret was retained. The [physical RAM trial](../../../bench/results/X86-BLE.md#predator-ram-trial)
used the new operator and an already operational radio on the Predator.
The ThinkPad has yet to run this image as the target.

On this boot a [15 ms interval request](../../../bench/results/X86-BLE.md#shorter-connection-interval)
reduced median signed status time to 178 ms. The next build requests
that timing itself and [batches uploads](../../../bench/results/X86-BLE.md#fewer-bluetooth-round-trips).
The manual timing change ran on the Predator. The current operator supports both.

| Target | PCI 00:14.0 | Internal USB device | Intel firmware family |
|---|---|---|---|
| Acer Predator PH315-52 | 8086:A36D | 8087:0AAA on port 14 | ibt-17-0-1 or ibt-17-16-1, revision 16 file selected on one cold start |
| ThinkPad X1 Carbon Gen 12 | 8086:7E7D | 8087:0033 on port 10 | ibt-0180-0041, seen in the Linux boot log |

USB and Intel version checks choose the startup path. Both use the same
GATT service, operator, VM and keyboard driver. Unknown devices and
detected radio errors leave a **LINK DOWN** detail and local typing.
The root port limits probing to the expected internal device. Either approved
Intel product can occupy that port. The driver reads the requested scratch
buffer count, configuration value, event packet size and polling interval.
It still requires a directly attached full-speed radio, a Bluetooth interface
at zero, 64-byte control and bulk endpoints, and the listed Intel families. A privileged fault,
bad DMA or a hardware hang can still take down the entire image.

## Type on the target

* **LOCAL PAD** echoes keystrokes in a scrolling 19 by 7 text area.
  Those characters stay outside VM RAM. The pad is volatile.
* **PROGRAM INPUT** means the program requested the next character.
  Each key resumes the program automatically. Programs can store what
  you type and the operator can inspect program memory. Avoid secrets.
* **Esc** pauses a waiting program and returns input to the pad. The
  operator can use `run` to resume at the same keyboard instruction.
  **F2** changes the private key and drops the connection. Use Fn with
  F2 on keyboards configured for media keys.
* **Ctrl+Alt+Del** on the built-in keyboard opens **LOCAL ONLY** on
  the build with that shortcut in the top strip. Use the dedicated
  Delete key. This clears the controller's drawing, pauses a pending
  keyboard read, cancels any trial or staged upload, revokes the old
  session and refuses command fragments. The radio can still advertise
  and accept a connection. The local pad is separate from program RAM.
  **F2** leaves local mode and offers fresh pairing. Installed code and
  committed VM data remain. The shell controller needs a new connection
  and loses its process-local notes on exit. A stalled driver can also
  stall this shortcut.
* The driver handles the US main keyboard block, Shift, Caps Lock, space,
  Tab, Backspace and Enter. It ignores held-key repeats, arrows, USB and
  external Bluetooth keyboards. A program controls its own echo.

## Rehearse on Linux

Use the [x86 build tools](../README.md#build), QEMU with the
`usb-redir` device and OVMF. From the repository root run

```sh
./positron build gate --platform x86-ble
./positron bench x86-ble --accel tcg
./positron bench x86-ble --accel tcg --revision unsupported
python3 -m bench.ble_monitor --accel tcg
python3 -m bench.ble_rollback --accel tcg
python3 -m bench.ble_live --accel tcg
python3 -m bench.ble_live --accel tcg --wide
python3 -m bench.ble_fast --accel tcg
python3 -m bench.ble_typing --accel tcg
python3 -m bench.ble_surface --accel tcg
python3 -m bench.ble_audio --accel tcg --automatic
python3 -m bench.ble_timing --accel tcg --idle
python3 -m unittest tests.test_x86_ble tests.test_ble_monitor_screen tests.test_x86_gate tests.test_ble_live
```

The bench creates a disposable QEMU machine. Check for four connections,
one retry, a sum of 91 and the two loop values 32768 and 65536. The
USB model uses only a private Unix socket. It verifies program echo and
Backspace while the operator is connected. The second boot rejects a
mismatched USB product and still echoes A1. No hardware is passed through. The optional [timing check](../../../bench/results/X86-BLE.md#reset-and-connection-timing)
needs timestamped QEMU xHCI register tracing. It checks the first access
after reset on three boots and attempts to keep the link open by reading
the public device name.

## Prepare a spare stick

On this Linux host the local Intel files are under `/lib/firmware/intel`.
The kit builder accepts uncompressed files or uses `zstd` to decompress.
It checks [six pinned hashes](../../../tools/x86_ble_kit.py) and refuses
an existing output directory. Keep these private firmware copies out of Git.

```sh
python3 -m tools.x86_ble_kit build/predator-ble
./positron bench x86-ble --revision 0
./positron bench x86-ble --revision 16
./positron bench x86-ble --revision ax211
```

Copy `ble_control.py`, the seven example programs and [README.txt](README.txt)
to the operator computer. On the prepared stick these are in `POSITRON/BLE`.
In that folder on the operator with Python 3.11 or newer, run
`uv run --no-project --with bleak==3.1.0 python ble_control.py`. Use
`load type.seed` there. The longer examples below run from a source checkout.

Use a spare mounted FAT32 EFI system partition. Follow the [physical
precautions](../README.md#first-physical-boot). Confirm the removable
volume by model and capacity, set USB to its mount point and leave the
internal disk and existing operator stick alone. Copy the new EFI directory
only to a volume without one.

```sh
(
  set -eu
  : "${USB:?Set USB to the spare mounted FAT volume}"
  test "$(findmnt -n -o FSTYPE --mountpoint "$USB")" = vfat
  mkdir "$USB/EFI"
  cp -R build/predator-ble/EFI/. "$USB/EFI/"
  sync -f "$USB"
  diff -qr build/predator-ble/EFI "$USB/EFI"
)
```

Eject and remount read-only to repeat the comparison before booting.
The builder's 40 MiB virtual disk contains only the EFI file. The physical
kit also needs the `.SFI` and `.DDC` pairs named `BT0`, `BT16` and `BTAX`
in `EFI/POSITRON`. A controller already running firmware skips the download.
To repeat the [readback boots](../../../bench/results/X86-BLE.md#removable-media)
use `--readback "$USB"` with the two cold profiles after remounting.

## Restore the numeric operator

[Rebuild the numeric kit](../OPERATOR.md#rebuild-the-kit) on a spare drive
to reproduce the earlier codes and Load and Run. The dashboard SanDisk
now has a single EFI loader. Historical [Bluetooth builds](../../../bench/results/X86-BLE.md#removable-media)
can be reproduced from their recorded revisions and manifests.

## Audio pairing

The prepared ThinkPad and SanDisk already share a pairing secret.
On a **new** pair, first build and copy the kit as above. Run this once
from the trusted checkout on the Linux operator while the selected USB
volume is still writable.

```sh
python3 -m tools.x86_audio_pair "${USB:?Set USB to the removable FAT mount}"
sync -f "$USB"
```

The tool checks the mounted removable volume and its EFI against the
local build. It creates a random 16-byte secret, refuses to overwrite
either path and reads both copies back. The operator stores its copy
in `~/.config/positron/audio.key` (or under `$XDG_CONFIG_HOME`) with
mode 0600. The USB copy is `EFI/POSITRON/AUDIO.KEY`. A kit made by
`tools.x86_ble_kit` excludes both. After provisioning, a comparison with
the kit should show only the added key on a fresh USB. Eject it cleanly.

At **ADVERTISING**, run this on the operator with the default PipeWire
microphone available. When the target shows **AUTO 12S**, just wait.
The first ultrasonic challenge starts about two seconds after key setup
and repeats every 12 seconds while pairing is visible. Authentication
stops the signal. A routine disconnect leaves it silent. Ctrl+Alt+Del
enters silent local mode. F2 creates a new session and restarts pairing.

**F3** requests the signal immediately on this and older paired builds
(Fn+F3 on some keyboards). Look for **ULTRASONIC** for about four
seconds. The signal uses 20.2–21.3 kHz. There may be audible clicks.
**F5** repeats the same challenge with the original ultrasonic timing.
It restarts the timer for each note and can click rapidly. **F4** explicitly
plays the audible version. The same client receives all three at
48 kHz, retains up to six seconds in memory and closes the microphone
before Bluetooth, on Ctrl-C or after 30 seconds.

```sh
uv run --no-project --with bleak==3.1.0 --with numpy==2.3.5 python -m harness.x86_ble --audio
```

Use `--local PATH` when provisioning a separate pair and `--audio PATH`
when listening for it. F3 through F5 work while the secret is visible. Retry
after the tones finish, or press F2 to start a new session. An absent,
wrong-sized or all-identical key file disables playback. Some laptops have no
audible PC speaker route. The QR and hidden prompt still work.

**Keep the USB private.** Anyone who copies the pairing secret and captures
the challenge can derive that session key. FAT provides no private file
permissions. Use a trusted operator copy of the client. If a copy is
lost, stop using that pair, power off the target and provision fresh
media with a new private operator path. F2 changes only the session.

For repeated experiments on one boot, use a fresh path on the Linux
operator. The first command saves the session only after a verified BLE
reply. Later commands need neither the microphone nor local keypresses.

```sh
key="${XDG_RUNTIME_DIR:?}/positron-ble.key"
uv run --no-project --with bleak==3.1.0 --with numpy==2.3.5 python -m harness.x86_ble \
  --audio --save-key "$key" -c status
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --key-file "$key" -c status
```

Use additional `-c` arguments for program work. Remove the saved session
file when done. F2 or shutdown invalidates that session on the target
without deleting the operator's file.

## First physical round trip

1. On the ThinkPad enable Bluetooth and prepare the operator with
   `uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --help`.
   This optional client uses the operating system's Bluetooth stack.
2. Save work and shut down Windows normally. Unplug unrelated USB devices.
   On the [Predator](../OPERATOR.md#prepare-a-second-machine) press F12
   and choose the **UEFI SanDisk** entry. The volume label is `POSITRON`.
   If an Ubuntu menu appears, stop and check which device was selected.
   The machine must already permit this unsigned image.
   The image resets the Intel USB controller, including
   other ports on that controller. It uses the built-in keyboard only.
3. Wait for **ADVERTISING**. The QR contains the same secret as the 32
   digits. Keep both off chat, recordings and shared screens. Bluetooth
   discovery locates the target. Possession of this secret authorizes
   commands. On a [provisioned pair](#audio-pairing), the operator can
   also listen for a challenge with `--audio`.

For local camera input, aim the operator laptop at the QR. Bring it close
enough to see the square and its white border. The preview closes after a
scan, Esc or a one-minute timeout. The client processes frames locally and
does not save them. Use `--camera 1` to select the second camera.

```sh
uv run --no-project --with bleak==3.1.0 --with opencv-python==5.1.0.95 \
  --with zxing-cpp==3.2.2 python -m harness.x86_ble --camera
```

For manual entry use the hidden prompt. No OS pairing is required.

```sh
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble
```

If **LINK DOWN** appears, try typing locally. Record the eight-digit error,
the last stage and its detail, and the HCS1, HCS2 and PAGE fields if present.
The footer shows the decimal **USB BUFFERS** count. The driver has stopped
and a retry requires a new boot. A frozen startup stage can indicate a hang.

If multiple targets advertise, pass `--address` with the local Bluetooth
device address. Expect `next=1 empty` and both the key and QR to disappear.
After the operator exits without saving the key, press F2 for a new QR.
This also revokes the previous key. Use F2 if a secret was shared.
At the `ble>` prompt enter

```text
load gate/x86/ble/type.seed
run
```

Expect `waiting`. On the target, type a few letters, correct one with
Backspace and press Enter. On the operator, `status` should report
`halted` and the key count in r0 including Backspace and Enter.
Replace it with the sum program.

```text
write 32 070d1d2a
load gate/x86/ble/sum.seed
run
read 36 1
quit
```

Expect `halted`, `r0=91` and a read of `5b`. Reconnect with the same key.
Check `read 36 1` again. Then replace the program on the live machine.

```text
load gate/x86/ble/bars.seed
run
run
run
load gate/x86/ble/probe.seed
run
```

The first two slices yield. The third finishes a blue rectangle using
the previous program's result. The probe reads the USB controller ID.
Expect `0xa36d8086` in r0 on the Predator or `0x7e7d8086` on the ThinkPad,
printed in decimal. On QEMU the expected ID is `0x000d1b36`. For scripted
work, pass one `-c 'COMMAND'` per command. The default prompt keeps the key out of command arguments and files.

To authorize repeated commands from an agent on the **Linux operator**,
optionally keep the verified key in your private runtime directory for this
boot. Run the first command in your own terminal, enter the key once and
let the command disconnect. Use a new path each time. No key needs to pass
through chat. For a later command with the same key use the second form.

```sh
key="${XDG_RUNTIME_DIR:?}/positron-ble.key"
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --save-key "$key" -c status
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --key-file "$key" -c status
```

The client requires a regular file you own with permissions 0600 and
refuses to overwrite one. Any process able to read it can act as operator.
Remove that specific file after use. Never put it on the stick or in Git.

Press **F2** on the target to revoke the old key and show
a fresh one. The old connection closes. Reconnect with the new key.
Sequence numbering starts at 1. Registers, program, pixels and RAM survive.
The previous receipt and uncommitted upload are discarded. If a command's
outcome is uncertain, reconnect and inspect status and RAM before continuing.

Power off with the power button, remove the stick and boot normally to exit.
The program does not issue storage commands. Physical disk writes have
not been instrumented. The target busy-polls a CPU. Stay with it during
testing.

## Run a visible remote experiment

On a fresh target the status must say `empty` with no upload pending.
This test installs programs and temporarily changes RAM bytes 32 through 36.
Use a disposable session. First try a virtual boot from the source checkout
with the x86-ble image built.

```sh
python3 -m bench.ble_remote --accel tcg
```

For the Predator, use the private **session** file from the
[audio pairing procedure](#audio-pairing) or a verified session saved
after manual or QR entry. No camera or microphone is opened here.

```sh
key="${XDG_RUNTIME_DIR:?}/positron-ble.key"
uv run --no-project --with bleak==3.1.0 python -m bench.ble_remote --key-file "$key"
```

Expect the [PCI probe](probe.seed) to return `A36D8086` twice, including
after the target rejects an incorrect digest. The [sum program](sum.seed)
must return 91 and the operator must read it back before and after reconnect.
The test saves the original five bytes in memory, restores them and checks
them before sending the display program. A broken link or interrupted
operator can prevent cleanup.

Look under **LOCAL PAD** for `REMOTE RUN / BLE`, the controller ID, the
calculation, `SUM = 91` and `RECONNECT OK`. **ADVERTISING** means the radio
is available again. The report stays until typing or program output scrolls
it away. The final halted program prints the operator's checked results, so
its r0 is zero. The sum is in the report and the operator's JSON output.

To repeat on that same boot, append `--repeat-after N`, replacing N with
the prior report's `final_next`. Only do this if the previous display is
still disposable. The bench checks NEXT, halted state, code size, final
instruction position and empty staging. These checks cannot establish
code identity. A new boot or F2 invalidates the session file.

## Monitor the target

![Control map showing USB radio access, programmable interfaces, local input and limits](../../../bench/results/x86-ble/map.png)

This preview uses the [Predator's measured identities](../../../bench/results/X86-BLE.md#control-map-and-diagnostics).
The left canvas holds a snapshot. Green rows show remote commands, cyan
rows show the radio path and local input, amber means identity only, and
gray marks unavailable or unknown access. The labels also state each
permission. The right pad still accepts typing. **ADVERTISING** at the
top means the radio is ready for the next connection.

From the Linux operator checkout, use this boot's private session file.
The following commands query status once or every two seconds. They work
while an application is waiting for input and during a staged upload.
Stop the watch with Ctrl-C to release the one Bluetooth connection.

```sh
key="${XDG_RUNTIME_DIR:?}/positron-ble.key"
uv run --no-project --with bleak==3.1.0 python -m harness.ble_monitor --key-file "$key"
uv run --no-project --with bleak==3.1.0 python -m harness.ble_monitor --key-file "$key" --watch
```

The monitor prints JSON with the VM state, instruction index, NEXT and
installed and staged sizes. It omits r0, receipts and private input. The
earlier SanDisk image reports extended diagnostics as unavailable. New builds
also report a source ID, current phase, PCI words, radio product, firmware
selection, USB buffer and retry counts, connections and program faults.
Version 2 adds the selected program's SHA-256, whether it is on trial and
the outcome of the last completed trial.
The phase is normally OPERATOR during a query. Failures before advertising
still require the local LINK DOWN display.

**Drawing replaces the program.** Use an empty program slot or explicitly
select a disposable halted program by adding `--replace-halted-at N` to
the command below. Use the decimal `next` from a fresh status query for N.
This check detects intervening commands. It cannot identify the code.
A pending upload blocks drawing.

```sh
uv run --no-project --with bleak==3.1.0 python -m harness.ble_monitor --key-file "$key" --draw
```

The operator gets three words each for PCI 00:14.0 and 00:14.3 from the
diagnostic record or the [six-run probe](map.seed) on the older loader.
Other rows describe the interfaces of this image. No disk probing or
Wi-Fi traffic occurs. An unrecognized device keeps its PCI function name.
The [drawing program](../../../harness/ble_monitor_screen.py) uses the
256 × 128 canvas. It leaves the pad and keyboard alone.

The operator first installs a program that checks the space needed for
the glyphs at RAM offset 0x8000. Occupied space stops drawing without
returning or overwriting those bytes. This check already replaces the old
program. After drawing, the operator clears and verifies the temporary
bytes, leaves the read-only check halted and verifies the last receipt on
reconnect. Interruption can leave partial data or a cleanup program in
place. Inspect status before resuming. The map stays visible until reboot
or another program draws on that canvas.

## What to record

Record the EFI hash, hardware revision, last status and eight-digit detail,
operator output and observations after reconnect. Exclude keys, device
addresses, firmware, screen photos showing secrets and private sessions.

| Display | Meaning |
|---|---|
| XHCI or USB PORT | Controller identity or root port status before reset |
| HCI, INTEL VERSION or INTEL AX211 | Bluetooth command path or version bytes |
| LOADING RADIO | Byte count of the selected local firmware |
| ADVERTISING, CONNECTED or OPERATOR | Waiting for a central, connected, or next authenticated sequence number |
| LINK DOWN 00000233 | Older image only. The 32-buffer limit, page size or port check failed. |
| LINK DOWN 0000023C or 0000023D | Invalid capability length or unreadable USB controller registers |
| LINK DOWN 0000023E | The controller reports too few ports for the expected radio |
| LINK DOWN 0000023F | The controller does not advertise 4 KiB pages |
| LINK DOWN 00200504 | USB transaction error on Bluetooth bulk IN. The latest build [retries a halted read three times](../../../bench/results/X86-BLE.md#bulk-receive-recovery). If this happens at LOADING RADIO, try booting Windows, enabling Bluetooth, then Restart and F12 to boot the USB. |
| Other LINK DOWN 000002xx or 0020xxxx | USB identity, ownership, enumeration or transfer error. See [usb.c](usb.c). |
| LINK DOWN 000003xx, 0030xxxx or 40xxxxxx | Bluetooth event, timeout or controller status. See [hci.c](hci.c). |
| LINK DOWN 000004xx | Unsupported Intel revision, boot conditions or firmware inputs. See [intel.c](intel.c). |
| LINK DOWN 00000500–00000502 | CPU random number generation failed or unavailable |
| LINK DOWN 00000503 | Unexpected return from the radio loop |
| LINK DOWN 00000504 | No usable UEFI stall measurement. USB takeover was skipped. |

## What can be replaced live

Use `replace FILE EXPECTED_R0` for [guarded replacement](#try-a-program-in-ram)
on versions 2 and 3. Both Bluetooth loaders support `load` and `run` for immediate
replacement. The target stages up
to 4 KiB and checks the full digest, instructions and branch targets
before replacing the current program. Rejection leaves the old program
installed. A successful load resets the registers and program counter.
The 64 KiB of program RAM survives, so agree on its layout across versions.
If a new program faults, its earlier writes remain. Keep the previous
source and save any valuable state before trying a change.

The EFI loader, interpreter, USB driver, Bluetooth transport and boot
display are part of this image. Updating them requires a new USB boot.
The radio link depends on those components, and this version has no
independent supervisor to restore them if a replacement fails.

## Try a program in RAM

Tested on [six virtual boots](../../../bench/results/X86-BLE.md#recoverable-ram-replacement)
and [one Predator boot](../../../bench/results/X86-BLE.md#predator-ram-trial).
The original Predator loader cannot perform a trial. The new operator
checks support before uploading. Use the operator prompt in a disposable
session with the examples in the current directory. Finish PROGRAM INPUT
or press Esc before starting. A new upload replaces any staged bytes.

```text
version
replace ready.seed 42
replace sum.seed 1021
version
run
```

[ready.seed](ready.seed) returns 42 at its first yield. The operator
confirms that version. The second replacement deliberately asks for a
sum of 1,021 from four bytes whose maximum sum is 1,020. Expect a failed
startup check. The second `version` shows the ready program's hash and the outcome
`aborted`. After `run`, type one local character. The program echoes it
and halts. The failed trial's write to byte 36 was discarded.

A startup slice has its own registers and a copy of all 64 KiB of current
data. Return an agreed value in r0 and explicitly `yield` or `halt` within
65,536 instructions. Place `key`, `putc`, `plot` and `pci` after that first
yield. Early I/O, a fault or an exhausted slice automatically restores
the old program. During **RAM TRIAL**, local typing stays on the pad.
The operator checks the candidate digest, receipt, execution state and
startup value and confirms automatically. A mismatch, disconnect, F2
or five seconds without confirmation cancels the trial. F2 also changes
the key. The time limit starts after validation and the RAM copy.

If the reply is lost, reconnect and use `version`. Compare the SHA-256
of the assembled bytes and the last trial outcome. A disconnect before
confirmation leaves the old program selected. Once confirmation takes
effect the new program survives disconnect. Rollback ends at that point.
Startup checks only exercise the first slice. Later program faults can
leave writes behind. All versions are lost on power-off.

## Run a visible rollback trial

The [trial](../../../bench/ble_trial.py) requires a fresh boot with no
program or staged upload, NEXT 1, a matching source ID and unused test
bytes. It draws the control map, confirms a program that calculates 91,
tries a loop and disconnects during another candidate's startup. Each
rollback must preserve the sum, the program hash and both the register
and memory results. A second confirmed program clears the five test
bytes. After another reconnect the operator tells it to print the result.

Rehearse with `python3 -m bench.ble_trial --accel tcg` after building
the BLE image. To run on a disposable Predator boot, use the [private
session](#audio-pairing) saved after authentication. Exit any other
operator session first. Use the matching local checkout and the path
where you saved the current boot key.

```sh
key="${XDG_RUNTIME_DIR:?}/positron-ble-v2.key"
uv run --no-project --with bleak==3.1.0 python -m bench.ble_trial --key-file "$key"
```

Expect **CONTROL MAP** beside **RAM TRIAL / BLE**, **SUM = 91**,
**LOOP ROLLED BACK**, **LINK ROLLED BACK** and **2 COMMITS OK**.
The final screen reports checks performed by the operator. A second run
on the same boot will stop before changing the installed program.

To test two consecutive replacements after this report, use the
decimal `end.next` from the trial in place of N. This checks the
installed report's digest and halted state before replacing its code.
It leaves both panels visible. One program writes 21 into an unused byte.
The next doubles it, clears the byte and halts with 42 in r0. A fresh
operator verifies that version and the last confirmation receipt.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.ble_trial --key-file "$key" --handoff-after N
```

## Controller display

The [operator](../../../harness/ble_art.py) generates optional startup
artwork in `EFI/POSITRON/START.PIX`. It consists of up to 8,192 pairs of
little-endian 32-bit words. Each pair is a position `(y << 16) | x` in
the centered 496 by 352 boot panel and a color `0x00RRGGBB`. Missing,
oversize or partial-record files leave the default background. The
loader ignores out-of-range points. Pairing and keyboard recovery work
without the artwork. The standard kit readback checks the default theme
if present. Keep custom art apart from the verification kit.

Reserve the left heading (`0 ≤ x < 256`, `160 ≤ y < 186`) for the
loader. The ordinary loader labels the canvas and the touch loader
labels the touchpad. The same artwork supplies **LOCAL PAD** above
the right typing area. Older touch receivers need only the new
[`START.PIX`](../touch/README.md#boot-captions) to avoid overlapping text.

After authentication, a program can use **every logical row below the
top 16**. The strip shows the link, detail word, keyboard owner and
shortcuts. Text sent with `putc` still uses the scrolling pad. Programs
can draw their own glyphs anywhere in the available area with `span`.
Use [screen.seed](screen.seed) on a disposable program slot to test both
edges. At the BLE prompt, enter `load screen.seed`, then `run`. Repeat
`run` only while yielded. Once it says **PROGRAM INPUT**, each key
paints a new horizontal stripe. Ctrl+Alt+Del returns to local mode.

## Live shell

On a fresh version 2 boot, [pair once](#audio-pairing) and use the
private session file on the ThinkPad. Run this from the repository root.
Keep that terminal open and leave the Bluetooth link to this one operator.

```sh
key="${XDG_RUNTIME_DIR:?}/positron-ble-v2.key"
uv run --no-project --with bleak==3.1.0 python -m harness.live --key-file "$key" --wide
```

Use the path where you saved this boot's session. Omit `--wide` for the
original version 2 build. Only the current loader accepts the new display
instructions. The [controller](../../../harness/live/bridge.py) expects an empty program
at NEXT 1. To replace a **disposable, halted** program instead, add
`--replace-halted-at N --previous-sha256 HEX` using its verified decimal
NEXT and full program digest. Both paths require empty staging, no
pending trial and 8 KiB of zeroed RAM at 0x8000 through 0x9fff. The
terminal checks RAM during its private startup slice. Confirmation
replaces the previous code. The controller then writes the artwork, runs
to the keyboard prompt and reconnects to verify the installed program.

Wait for **ready** on the ThinkPad and **PROGRAM INPUT** with `>` on the
Predator. Use the built-in keyboard. Press Enter after each line and
wait for a fresh prompt. During a remote answer the pad can briefly say
**LOCAL PAD**. Keys typed there do not enter the next command.
Backspace edits an 80-character draft. Tab on an empty line recalls the
last submission.

With `--wide`, the [program](../../../harness/live/wide.seed) draws
the prompt, draft and results across the screen. The Predator's reported
960 by 524 logical area fits 77 columns and 21 rows. The cursor wraps
back to the top at the bottom edge. One blank row separates new output
from old text. Use `clear` to erase the transcript and keep your rules.
For a quick width check, type `upper how far does this line reach` and
then `upper a second example runs on the predator`. The first answer
should be cyan and the second green on a fresh shell.

The number beside **OPERATOR** is the next authenticated command number
in hexadecimal. Idle polls leave it unchanged. On the original version 2
stick the label can flicker each time the controller polls. The
[updated display code](../../../bench/results/X86-BLE.md#operator-line)
leaves the label alone until the phase changes.

| Type in order | Expected response |
|---|---|
| `6*7` | `T 42` from the ThinkPad, plus a rule installed on the Predator |
| `7*8` | `P 56` computed locally with new operands |
| `f(x)=x*x+1` | `T Defined f` and a suggested call |
| `f 7` or `f(7)` | `P 50` |
| `f(x)=3*x-1` then `f 7` | The same slot now gives `P 20` |
| `upper hello` then `upper again` | `T HELLO` then `P AGAIN` |
| `echo hello > note` then `cat note` | The ThinkPad saves and returns a session note |
| `where`, `local`, `hw` | Counts, installed rules and hardware IDs |
| `help`, `help math`, `help files`, `help text` | Examples for the small display |

![Full-width keyboard input and local and remote results in QEMU](../../../bench/results/x86-ble/terminal.png)

The meters above the text count remote answers, local answers and installations.
Each stops growing at 32. Replacing a rule counts as another installation.
The [terminal](../../../harness/live/terminal.seed) has 32 slots. It
can compute two nonnegative decimal operands joined by `+`, `-` or `*`
without spaces, `sum 7 13 29 42`, and functions of one nonnegative
decimal argument. Functions are polynomials in `x` through degree 10.
Arithmetic wraps to signed 32 bits. Text operations include `echo`,
`len`, `upper`, `lower` and `rev`. A short first example can teach
each operation. The [ThinkPad](../../../harness/live/shell.py) handles
more complex expressions, negative arguments, help, notes and new rules.
Remote output is limited to five explicit lines and 126 text bytes
(62 with a new rule). The wide program wraps at the right margin. Commands
outside installed rules wait for the link, even if the next command
would have worked offline.

**Avoid secrets.** The link authenticates messages without encryption.
The controller reads submitted lines that need help. The operator key
also permits inspection of program RAM. There is no underlying host
shell, model call or access to host files from this prompt. The ThinkPad
holds up to 64 notes and 64 function definitions in process memory.
An optional `--status-file PATH` writes aggregate counters and phase
to a new private path. It omits text, keys and Bluetooth addresses.
Look for `fast` (512-byte transfers and combined replies) and
`streaming` (unacknowledged prefixes). If only `fast` is true, every
fragment waits for a response. `install_bytes_per_s` counts code plus
assets from installing through the verified reconnect. `last_poll_ms`
times one signed status check. The controller pauses for 20 ms between
checks in fast mode and 150 ms otherwise.

The controller publishes after completed polls at least 250 ms apart
and after each remote answer. The original version waited five seconds
between idle reports. Use a private runtime directory for this file.
To [test a separate observer](../../../bench/results/X86-BLE.md#observer-replacement)
while leaving the shell running, choose a fresh output directory and run

```sh
python3 -m bench.ble_watch build/watch-1 --status-file "$XDG_RUNTIME_DIR/positron-terminal.json"
python3 -m bench.ble_watch build/watch-1
```

Supply the status path you chose at launch. The first command takes
about 21 seconds and kills only its first observer process. The second
scores the saved journal offline. Neither command opens Bluetooth.

Type `exit` while connected to wipe the terminal's 8 KiB and stop the
controller. The wide program also clears the display below the strip.
The original pad can retain text. **Esc** during input immediately
returns to the pad, pauses the program and ends the controller without
wiping RAM. **F2** revokes the boot key. Stopping a transient user service
with `systemctl --user stop positron-live.service` ends the ThinkPad
process if launched under that name. Process exit loses the notes.
There is no automatic workspace recovery after process exit or reboot.

### Scripted terminal check

To rehearse without a typist, run `python3 -m bench.ble_typing --accel tcg`.
The [test program](../../../bench/ble_typing.py) substitutes a fixed
byte sequence for its own keyboard read. It checks a newly taught rule,
an 80-byte command, correction, recall and orderly exit. It cannot
check physical keys or verify pixels on a laptop.

To run on a **disposable halted program**, stop the previous controller
and check `state`, `next` and `program_sha256` with the [monitor](#monitor-the-target).
Substitute the decimal NEXT and full SHA-256 below. This replaces the
halted program, uses the same empty 8 KiB workspace as the live shell
and leaves a halted test program. Use the resulting `next` and `digest`
with `harness.live --wide` to start the interactive version.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.ble_typing \
  --key-file "$key" --replace-halted-at N --previous-sha256 HEX
```

## Programming model

Each source line has an optional label ending in `:`, then a mnemonic and
space-separated operands. A hash starts a comment. See [sum.seed](sum.seed),
[bars.seed](bars.seed) and [probe.seed](probe.seed). Code is limited to
1,024 four-byte instructions. The machine has sixteen unsigned 32-bit
registers r0 through r15 and 65,536 bytes of data RAM. Arithmetic wraps.
The host reads up to 128 bytes and writes up to 512 bytes per request
(128 with the original protocol). Install and `restart`
clear the registers and program counter and preserve memory. A new upload
is checked in staging. An invalid replacement leaves the old program live.

| Instruction | Effect |
|---|---|
| `set A N`, `addi A B N` | A receives N or B + N. N is unsigned 16-bit. |
| `add A B`, `sub A B`, `mul A B`, `xor A B`, `lt A B` | Replace A by the result of the binary operation. Less-than produces 0 or 1. |
| `shl A N`, `shr A N` | Shift A by 0 to 31 bits |
| `load A B N`, `store A B N` | Read a byte into A or write A's low byte at (B + N) modulo 65536 |
| `jnz A LABEL`, `jz A LABEL` | Branch on A being nonzero or zero |
| `plot A B` | Draw RGB from A at linear offset B in the 256 by 128 canvas. Ignore offsets outside it. |
| `screen A` | Return usable logical dimensions as `(height << 16) \| width`. Origin (0, 0) is immediately below the protected strip. |
| `span A B N` | Paint N logical pixels horizontally with RGB from A at `(y << 16) \| x` in B. Length 1 through 64. Clip at the right edge. Invalid lengths and out-of-bounds starts have no effect. |
| `pci A B N` | Read identity word N at bus 0 slot 20 function B. Only functions 0 and 3 and offsets 0, 8 and 44 are allowed. Other arguments return all ones. |
| `key A` | Wait for one local ASCII byte, put it in A and resume. Enter is 10, Backspace 8 and Tab 9. |
| `putc A` | Show the low byte of A on the console. Supports printable ASCII, newline, Backspace and Tab. |
| `yield`, `halt` | Pause until another run or finish until restart or replacement |

Each `run` or key delivered to a waiting program grants at most 65,536
instructions. [type.seed](type.seed) echoes a line. A lost connection
leaves the program running locally. Its operator can query `status`
after reconnecting. A duplicate command returns its original receipt.
The counter and registers survive a yield. Falling off the program reports a fault. Earlier writes
remain visible. The machine can loop indefinitely with more grants. Its
memory is finite. Uploaded programs have no native execution, general
device writes or DMA authority. Adding an arbitrary new device driver
still needs a new grant mechanism.

## Recover a waiting terminal

The Linux controller can adopt a known terminal at its input prompt
without reinstalling or redrawing it. Use the same boot key and match
the original choice of `--wide`. Stop the old controller first. Its
temporary notes and functions without installed slots will be lost.
Keep the target on and leave the prompt idle. Use a fresh status path.

```sh
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --key-file "$key" -c status
# Set next to the authenticated NEXT just read.
uv run --no-project --with bleak==3.1.0 python -m harness.live --key-file "$key" --wide \
    --resume-waiting-at "$next" --status-file "$XDG_RUNTIME_DIR/positron-adopted.json"
```

The replacement checks the digest and keyboard instruction, rejects a
trial or staged upload and reads only the 32 installed rule slots. These
16 authenticated reads advance NEXT. Invalid tables stop adoption.
An interrupted adoption needs a fresh status check. A resumed shell has
fresh host counters. Program counters, display, draft and learned rules
remain on the target. A killed process can leave a Bluetooth connection
open until the 45-second idle timeout. Normal SIGTERM now requests cleanup.

For the separate [lost-reply experiment](../../../bench/results/X86-BLE.md#writer-replacement),
run `python3 -m bench.ble_handoff --cut after` or `--cut before` in QEMU.
Physical mode writes a scratch marker and restores it. It requires a
waiting wide terminal, no competing operator and an unused private journal
directory. To reproduce the after-dispatch cut before adopting the terminal,
run the following command with its current NEXT.

```sh
uv run --no-project --with bleak==3.1.0 python -m bench.ble_handoff --cut after \
    --key-file "$key" --at "$next" --directory "$XDG_RUNTIME_DIR/positron-cut-1"
```

Use the returned NEXT for adoption. On failure retain the private journal
and inspect the actual machine. Never assume cleanup succeeded after a
second interruption. Other clients with the same key can interfere.

## Protocol and limits

One GATT characteristic under the [service UUID](../../../harness/x86_ble.py)
carries writes and long reads. Each write has one byte of fragment
index with bit 7 set on the final fragment, followed by at most 19 bytes.
Index zero starts over. Disconnect discards partial messages. A request
is a little-endian 32-bit sequence, one opcode, a 16-bit offset, up to
512 data bytes and the first 16 bytes of HMAC-SHA256 over ASCII Q and the body.
A reply carries the next number, rejection bit, machine state, instruction
index, installed and staged byte counts, r0, the last accepted tag and
optional data. Its own tag covers ASCII R, the request tag and reply body.

After the first accepted message on each connection the target sends
one LE connection parameter update request. It asks for a 15 ms interval,
zero peripheral latency and a five-second supervision timeout. The
central chooses the timing. The loader keeps serving ATT if it declines.

When the characteristic advertises write without response, the operator
first sends a fully acknowledged status query at offset 512. A signed
version 2 or 3 response bound to that challenge enables larger BEGIN, APPEND
and WRITE requests and WRITE_RUN (11). An empty reply triggers an ordinary
status query for legacy firmware. A bad signature fails the request.
This probe never authorizes trial confirmation. WRITE_RUN checks the RAM
range and ready or yielded state, copies a nonempty block and grants one
slice under one receipt. A program fault leaves the write in place.

After negotiation, ATT Write Commands (0x52) may carry nonfinal fragments.
Only an ATT Write Request (0x12) can finish assembly. The operator checks
the signed reply after that write succeeds. On a transport error it falls
back to acknowledged writes and retries the identical signed packet after
reconnecting. A disconnect during a trial still rolls the trial back.

The target draws 128 fresh bits with RDRAND at boot and on F2. Without
audio these are the session key. With audio they are a public nonce.
The session key is the first 16 bytes of HMAC-SHA256 under the provisioned
secret over ASCII `POS1`, byte 1 and the nonce. Replacing byte 1 by byte
2 gives a separate four-byte check (first four digest bytes). Both modes
play hex `0F4B1E69`, the nonce, the check and hex `9520`, high bits first.
For F3 and F5, each two-bit value n selects PIT divisor 59 − n for 40 ms.
F3 sets up square-wave mode once and F5 sets it up for each symbol.
For F4, each nibble n selects 1000 + 100n Hz for 80 ms. The
receiver uses the preamble for timing and ignores the closing notes.
If a direct read fails, it combines adjacent frequency bins and overlapping
windows, estimates gain by carrier and tries a bounded set of alternatives
at weak positions. The additional checks can increase false matches on
the short audio tag. A valid authenticated BLE status is still required.
The short check filters bad audio. The client still verifies a fresh
Bluetooth reply before accepting a session. A recording can interfere
with pairing and cannot establish physical proximity.

The status query uses sequence zero and a random 16-byte challenge.
An offset of zero returns the standard header with no data on the
original loader, or four little-endian bytes giving version 1, 2 or 3.
Only after recognizing the version does the monitor request offset 1
with a new challenge. The first 88 bytes have layout
`<I16s16s13I` in [Python struct notation](../../../harness/ble_monitor.py).
It starts with the version, 16 ASCII hex digits of the source fingerprint
and the zero-padded phase. The next six words are identity, class/revision
and subsystem for each PCI function in order. Seven words follow for
Intel USB product, scratchpad count, firmware (0 already running, 1 BT0,
2 BT16, 3 BTAX), USB receive retries, connections, VM faults and last
fault PC. The last PC is meaningful when faults are nonzero. The source
ID is the first 16 hex digits of SHA-256 over the build manifest's
`sources` object encoded as compact, sorted JSON. Toolchain and EFI
hashes remain separate. Status uses the same authentication as commands
and preserves the last action receipt.

Versions 2 and 3 append `<II32s` for a total of 128 data bytes. The fields
are a pending bit, the last completed trial outcome and the SHA-256 of
the selected program (the candidate while pending, empty input for an
empty slot). Outcomes 0 through 8 are none, confirmed, aborted, link
down, timeout, fuel, fault, early I/O and rekey. The outcome describes
the last trial even across ordinary loads. TRY (8) uses the same staged
digest and offset zero as INSTALL. During a trial both versions accept
status, CONFIRM (9) and ABORT (10). ABORT has no data. CONFIRM carries
a 16-byte proof. Both use offset zero.

In [version 3](../../../bench/results/X86-BLE.md#separate-observation-and-confirmation)
only ATTEST (14) can issue or replace a proof. It takes the next sequence
number, offset zero and a fresh 16-byte operator challenge. It returns
the extended candidate report. The proof is this reply's authentication
tag. The operator checks the candidate and the startup result again.
Repeated observations preserve the proof and the receipt. An exact retry
of ATTEST gets the same reply. The trial still expires on its deadline,
a disconnection or a rekey.

The operator can still use a version 2 loader. Its latest extended status
reply supplies the proof, so another read can invalidate a pending
confirmation. Updating the operator alone cannot fix an old image.
A duplicate TRY
can return its original reply after automatic rollback. Always query
the current state before acting on a retry.

Each accepted action
advances the number once. An exact retry of the latest action gets the
saved reply. The operator retries the same bytes after a transport failure,
up to three attempts total. A stale or conflicting action is rejected.
Multi-block data writes can leave a prefix. Program publication checks the
whole SHA-256 digest, opcodes and branch targets before committing.

The operator has 15 seconds after connecting to send its first accepted
message. Each accepted message refreshes a 45-second idle timeout.
A valid `status` counts. Reading public characteristics or sending a bad
tag does not. After an idle disconnect use the same boot key to reconnect.
A waiting program can still accept local input.

**Traffic is visible over the air.** Keep command contents non-sensitive.
Authentication is experimental and has had no external audit. A nearby
peer can still disrupt the link, reconnect repeatedly or replay a recorded
valid message to occupy the connection. Version 2 has the additional
trial limitation above. This wire description covers the interpreter.
The [touch receivers](../touch/README.md#receiver-reports) use a
separate protocol. PAD1 can repeat a device operation on a repeated
status read. PAD2 sequences calls into the running program.
Rekey locally to remove authority.
USB, Bluetooth and keyboard timing depend on a stable time stamp counter
measured before firmware handoff. The keyboard and interpreter share a
privileged loop with the USB driver. A controller failure can still require
a power cycle. There is no DMA isolation, independent driver recovery or
durable state across power loss.
