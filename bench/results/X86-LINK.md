# Live commands after x86 handoff

On 16 December 2026 the [operator image](x86-link/manifest.json) ran
with and without a virtual UART on both TCG and KVM. The same 64,512-byte
EFI file and both local radio inputs were read back from the removable
drive and booted in fresh VMs. The build counted 1,298 lines against the
2,000-line experiment limit. The [earlier self-test manifest](x86-boot/manifest.json)
records the EFI hash for that historical build.

![KVM after keyboard commands with the files read back from USB](x86-link/usb-kvm.png)

## Reproduce

See [requirements and operation](../../gate/x86/OPERATOR.md). Run from
the repository root. Screenshot destinations must be unused.

```sh
./positron build gate --platform x86-uefi
./positron build gate --platform x86-link
./positron bench x86-link --accel tcg --screenshot build/x86/link/tcg.ppm
./positron bench x86-link --accel kvm --screenshot build/x86/link/kvm.ppm
python3 -m unittest tests.test_x86_gate tests.test_x86_lan tests.test_x86_link tests.test_x86_radio
```

[TCG](x86-link/tcg.json) and [KVM](x86-link/kvm.json) each made three
connections to a fresh relay on loopback. The gate accepted a set, a
protected read, an addition, a timer-interrupted loop and an XOR. At 568
the operator sent `add 7` and disconnected without waiting. The second
connection read 575 from the gate. Replaying the old decision closed that
connection. The third saw the same state, computed the remaining increment
to reach 900 and parked. This controller used arithmetic. No model or
remote service took part. The measured interval excludes VM startup.

A separate boot hid the hypervisor flag and omitted the UART and debug
port. The bench read the session, NEXT and value from the framebuffer,
used Backspace, submitted an addition, repeated its old code, then
requested a spin and a further addition. The observed pairs were
`(1,43) (2,51) (2,51) (3,51) (4,52)`. These checks cover emulated
keyboard input and framebuffer output. QEMU provides no matching radio.

## User execution errors

On 20 December 2026 the operator continued after an integer divide error
and an invalid opcode in each of four disposable fixture guests.
[KVM](x86-link/user-errors-v1/kvm.json) and
[TCG](x86-link/user-errors-v1/tcg.json) each ran the ordinary image and a
test image, once over the UART and once using only the virtual keyboard
and display. All eight boots processed the same eleven commands.

| Observation | Ordinary build | Test build |
|---|---|---|
| First `run` after `set 18` and `load 1` | Returned 1 | Divide error, VALUE 18 |
| Next `add 5` | 6 | 23 |
| Second `run` after `load 2` | Returned 2 | Invalid opcode, VALUE 23 |
| Replacement `load x 2 mul` and `run` | 4 | 46 |
| Final `fault`, `spin`, `park` | Page fault recovered, timer preempted, parked | Same |

The ordinary image counted 1,592 lines of the 2,000 allowed. The only
input changed for the 1,607-line fixture was a temporary copy of
`program.c`. After normal validation, the [test compiler extension](../x86_recovery_fixture.c)
substitutes two fixed user routines for the two single-literal programs.
One divides by zero with a stack operand outstanding. The other executes
UD2. Both images use the same IDT, frame checks, operator and renderer.
The fixture never replaces the ordinary image under `build/x86`.

The gate accepts only vectors 0 and 6 during active ring 3 arithmetic.
It checks selectors, flags, instruction extent, stack alignment and range,
and the normalized error word. It never resumes the failed instruction or
reads operands from that stack. The receipt consumes NEXT once and keeps
the previous value. The checks compare the screen with every UART result
and use the screen alone in keyboard mode. Both observations come from
the same gate. They do not independently measure CPU exception delivery.
The native tests check rejection of invalid frame fields in ordinary host
memory. No supervisor exception, NMI, double fault or machine check was
induced. No physical machine was booted.

Use fresh output paths for the two recordings.

```sh
python3 -m bench.x86_recovery --accel tcg --record build/recovery-tcg.json
python3 -m bench.x86_recovery --accel kvm --record build/recovery-kvm.json
python3 -m unittest tests.test_x86_recovery
```

## Radio inputs

The [local identity and hashes](x86-link/radio.json) came from Linux PCI
configuration and the installed, decompressed Intel files. The running
driver reported firmware version `89.123cf747.0`. No firmware bytes,
wireless credentials, MAC addresses or network names are in the record.

```sh
python3 -m tools.x86_radio build/radio
./positron bench x86-link --accel kvm --radio build/radio --screenshot build/radio.ppm
python3 - <<'PY'
from pathlib import Path
out = Path("build/bad-radio")
out.mkdir()
uc = bytearray(Path("build/radio/WIFI.UC").read_bytes())
uc[92:96] = bytes([255])*4
(out/"WIFI.UC").write_bytes(uc)
(out/"WIFI.PNV").write_bytes(Path("build/radio/WIFI.PNV").read_bytes()[:55])
PY
./positron bench x86-link --accel kvm --radio build/bad-radio --screenshot build/bad-radio.ppm
```

With `--radio`, the keyboard run uses a new virtual FAT volume containing
the verified EFI and the two files. The JSON media hash describes the
canonical relay disk. The temporary FAT layout differs. Visual inspection
showed [MISSING](x86-link/missing.png) without files, [PARSED](x86-link/usb-kvm.png)
with both expected files and [INVALID](x86-link/bad.png) for an oversized
first record and truncated PNVM. Keyboard commands continued in all
three cases. File checks cannot establish a working device, valid radio
configuration or a network connection.

## USB readback

The operator replaced the previous POSITRON fallback executable on the
selected removable FAT32 partition. A separate copy preserved the
previous probe. After sync, unmount and read-only remount, the EFI,
original probe, two optional files, portable clients and local runtime
matched the build files. The [readback record](x86-link/readback.json)
includes the keyboard observations and client hashes. The [TCG](x86-link/usb-tcg.png)
and [KVM](x86-link/usb-kvm.png) frames show the last operation.

To repeat after file comparison, use the [prepared volume](../../gate/x86/OPERATOR.md#rebuild-the-kit)
and its read-only mount point. This copies selected files into a temporary
virtual disk. No host block device is passed to QEMU.

```sh
python3 - "${USB:?Set USB to the read-only mount point}" <<'PY'
from pathlib import Path
import sys
from bench.x86_link import keyboard
from tools import build_x86, x86_media
usb = Path(sys.argv[1])
image = x86_media.build((usb/x86_media.PATH).read_bytes())
if image != build_x86.verified_image(link=True):
    raise SystemExit("Unexpected USB loader")
for accel in ("tcg", "kvm"):
    print(keyboard(image, accel, Path(f"build/usb-{accel}.ppm"), usb/"EFI/POSITRON"))
PY
```

## Operator checks

The [packaged KVM test](x86-link/kit.json) bound the ThinkPad's Wi-Fi
IPv4 address temporarily. Both endpoints ran on the same host. The
[USB kit test](x86-link/portable.json) used TCG over loopback. Each
used a temporary private key, a JSON decision for `add 3`, then a fresh
client issuing `fault`, `spin`, `add 54` and `park`. The second client
observed 46 and finished at 100. Interactive pairing in two local
terminals also completed an addition, preemption and park. The offline
page matched 18 generated command codes and rejected three malformed
inputs in headless Chrome.

Those trials used one computer. The two-host results follow below.
The hosted tests did not exercise the physical boot path.

## ThinkPad USB run

On 2026-12-16 the operator photographed seven screens from one ThinkPad
boot. The same session label appeared throughout. Codex on Windows used
each photo to guide the next keyboard entry. To repeat the run, follow
the [USB instructions](../../gate/x86/OPERATOR.md#try-the-prepared-usb)
and use Add 8 for both fresh additions.

| Input | Display | NEXT | VALUE (hex) |
|---|---|---:|---:|
| Boot | READY | 1 | 2B |
| Add 8 | RETURNED ADD | 2 | 33 |
| Repeat previous code | CODE REJECTED | 2 | 33 |
| Fault | FAULT RECOVERED | 3 | 33 |
| Spin | TIMER PREEMPTED | 4 | 33 |
| Add 8 | RETURNED ADD | 5 | 3B |
| Park | PARKED, POWER OFF TO EXIT | 6 | 3B |

The repeated entry left both fields unchanged. The fresh addition after
both recoveries increased the value from 51 to 59. The display reported
PCI 8086:7E40, UEFI WIFI NONE, FW 89 PARSED and PNVM PARSED throughout.
Parsing alone does not establish radio startup or network connectivity.
The photos do not establish the system firmware revision, exact boot
image hash or physical disk write activity.

> **What "passed" supports here (label added 2026-12-16).** The seven rows
> were transcribed by hand from photographs of the screen, in one boot
> session of one laptop. The photographs are not in the repository, so no
> row can be rechecked against its source. Nothing identifies the binary
> that ran (no hash was displayed or recorded) or the laptop's firmware.
> The only check available from the repository is arithmetic: 2B + 8 = 33
> and 33 + 8 = 3B in hexadecimal, and NEXT advances by one except after the
> rejected repeat, which the table satisfies. Treat this as a manual
> observation of one session. A repeat on the same or another machine has not
> been recorded.

## Writable disk check

The [standalone bench](../x86_writes.py) supplies writable copies of
the boot USB and an internal NVMe disk containing a second EFI filesystem.
All disks and OVMF variables are disposable local files. QEMU has no
host drives or network. The test requires read activity on both virtual
disks and checks QEMU's write and discard counters, including failed and
invalid requests. It compares both disk images before boot and after QEMU
exits. A separate comparison covers the virtual firmware variable file
from READY to PARKED. Firmware startup precedes that comparison.

```sh
./positron build gate --platform x86-uefi
./positron build gate --platform x86-link
python3 -m bench.x86_writes --accel tcg
```

To include the two verified Intel inputs, stage them as above and put
`mmd` and `mcopy` from mtools on PATH. FAT timestamps can change the
starting USB hash across runs. Each run compares its own before and
after values.

```sh
python3 -m bench.x86_writes --accel tcg --radio build/radio
python3 -m bench.x86_writes --accel kvm --radio build/radio
```

On 16 December 2026 both [TCG](x86-link/writes-tcg.json) and
[KVM](x86-link/writes-kvm.json) read 2,040,832 bytes from the virtual
USB and 55,808 from the NVMe disk by READY. The operator ran all six
actions, including the protected read and timer preemption. Both runs
reported zero writes and discards. Both disk hashes stayed unchanged.
The variable file had the same hash at READY and PARKED. A separate
TCG run without the radio files also passed. As a negative control,
injecting a write count of one into the internal disk statistics caused
the bench to fail.

**Correction, 16 December 2026.** For these two records the bench compared
only session, NEXT and VALUE after each action. It did not read the
operation or status text. Fault, Spin and Park leave VALUE unchanged, so
the records show the predicted numbers. They do not show which operation
the gate reported. A test double that ran `add 0` in place of all three
passed every step of the bench as it was then. The disk counters are
unaffected. See [Keyboard qualification](#keyboard-qualification).

These observations cover the recorded execution paths in QEMU. They
provide no guarantee about firmware behavior on a physical laptop,
device firmware on a removable drive or unrelated boot paths.

## Read-only inspection of the prepared stick

A separate audit on the same date mounted the volume with `ro,noexec,nodev,nosuid`.
The fallback EFI, saved self-test, both radio inputs and all 72 operator
kit files matched a fresh local build from `765301f` and the host's
installed packages. For a repeat check on the same host, build both
images as above, use the [kit instructions](../../gate/x86/OPERATOR.md#rebuild-the-kit)
in fresh directories and compare against the mounted volume.

```sh
(
  set -eu
  : "${USB:?Set USB to the read-only mount point}"
  findmnt --mountpoint "$USB"
  cmp build/x86/link/EFI/BOOT/BOOTX64.EFI "$USB/EFI/BOOT/BOOTX64.EFI"
  cmp build/x86/EFI/BOOT/BOOTX64.EFI "$USB/EFI/POSITRON/SELFTEST.EFI"
  for f in WIFI.UC WIFI.PNV; do
    cmp "build/thinkpad-radio/$f" "$USB/EFI/POSITRON/$f"
  done
  diff -rq build/thinkpad "$USB/POSITRON"
)
```

Host package updates can change the runtime files. The audit compared
against an independently built kit because a manifest on the drive can
change along with its contents. The [native loader](../../gate/x86/efi.c)
opens only the two optional inputs on its own volume in read mode.
The gate has no disk write or firmware variable update routine. It does
change volatile machine state and disables the boot watchdog. A stall
can require power off.

The previous installation media were still present. The Ubuntu CD image
signing key verified the 41 SquashFS signatures and the package repository
release. The indexes authenticated all 180 package hashes. As an additional
check, reconstructing the ISO with the saved original fallback executable,
the other 966 regular files, the embedded EFI partition and the original
ISO layout reproduced the [signed Ubuntu 25.10 desktop amd64 digest](https://releases.ubuntu.com/25.10/SHA256SUMS)
`32e30d72ae4798c633323a2684d94a11582bb03a6ab38d2b0d5ae5eabc5e577b`.
The [Ubuntu verification guide](https://ubuntu.com/tutorials/how-to-verify-ubuntu)
explains the signing key check. This digest describes the original ISO.
The current removable volume contains the POSITRON changes.

A read-only inspection of the boot sectors matched the first 440 bytes
of the GRUB boot image and the complete 42,742-byte core from
[Rufus 4.13](https://raw.githubusercontent.com/pbatard/rufus/v4.13/res/grub2/readme.txt).
Both FAT boot records matched the [Rufus boot code](https://github.com/pbatard/rufus/blob/v4.13/src/ms-sys/inc/br_fat32_0x52.h).
The remaining pre-partition gap and the last 64 sectors were zero.
At the time of this inspection the legacy path and Ubuntu menu were
still available. The Windows autorun file specified an icon and label
only. A [later cleanup](X86-BLE.md#ubuntu-removal) removed all three.

ClamAV 1.5.5 reported zero detections across 1,044 nonempty files, the
sampled boot areas and a separate scan of overlapping raw ranges of
the largest SquashFS, which exceeded the individual file size limit.
Six files were empty. The database versions were main 63, daily 28212
and bytecode 339. Signature scans have [size and recursion limits](https://docs.clamav.net/manual/Usage/Scanning.html).
This check did not individually extract every nested file, audit all
unused sectors or examine the USB controller's firmware. The stick was
unmounted afterward. No physical boot was performed.

## Two-computer rehearsal

On 16 December 2026 a Windows computer running Python 3.13 controlled
the same x86 EFI under [KVM](x86-link/peer-kvm.json) and
[TCG](x86-link/peer-tcg.json) on the Linux laptop. Each relay accepted
three connections from the expected peer. The Windows controller's
state history matched the relay's observations, including 568 before
the interrupted addition, 575 on reconnect and 900 at park. The
controller used a fixed rule. Neither computer ran a model for the trial.

A connection to the plain Wi-Fi address timed out. The Linux firewall
logged a matching UFW block for TCP 42861. No firewall settings changed.
A Tailscale ping reported a [direct connection](https://tailscale.com/docs/reference/connection-types)
to the other computer's LAN address. The current endpoint matched that
address before and after each recorded trial. These samples cannot
establish the route taken by every individual packet. The operator
protocol works over either transport. An explicit [firewall rule](https://ubuntu.com/server/docs/how-to/security/firewalls/)
could restrict plain TCP access to the second host on the Wi-Fi interface.

To repeat, use the [Windows companion](../../gate/x86/OPERATOR.md#windows-companion).
Choice 2 was tested with the default address and a fresh pairing code.
An interactive `add 8` returned 51, then park ended the VM. Choice 3
also succeeded on a dynamically assigned port. To print JSON from a
fresh relay, run the following on Windows, substituting its address
and port. Enter the pairing code privately when prompted.

```powershell
py -3 -I companion.py --rehearse ADDRESS --port 42861
```

The measured runs used SSH to launch the same command with
`--pair-stdin` and pass a fresh code through a private pipe. The
controller connected separately to the hosted relay. Timings include
SSH startup and exclude VM boot. Session identifiers, credentials,
addresses and deployment files are excluded from the records.

### Windows continuation

On 16 December 2026 the [Windows kit](../../gate/x86/OPERATOR.md#continue-on-windows)
was tested in a folder with spaces in its name. Without the project,
`Continue.cmd --check` exited with status 1 and identified the missing
checkout. With the handoff note in place, the same check found Codex
CLI 0.178.0-alpha.5 and confirmed ChatGPT sign-in. On that machine
`Start.cmd` choice 1 with synthetic SESSION `12345678` displayed
`2008 8383` twice and ended with `2001 7143`. These checks launched
no model task. These launcher checks did not test chat transfer or physical boot.

### Offline keyboard and PCI address

The portable HTML and Python files on Windows matched the ones on the
USB. For both accelerators the test booted copies of the verified EFI
and two radio inputs from a read-only USB remount, using the standalone
profile from [the keyboard bench](../../bench/x86_link.py). The original
stick was unmounted. The launcher on Windows received SESSION from the
captured screen. Its choice 1 codes were entered as virtual key presses.
The test compared session, NEXT and VALUE after each Enter and checked
for the red rejection indicator on the repeated code. The observed
pairs were `(1,43) (2,51) (2,51) (3,51) (4,51) (5,52)`. To reproduce
the codes for a new boot, use choice 1 or `py -3 -I companion.py --card SESSION`.

For this check the Q35 guest also had the following emulated PCI devices
and a configuration-read trace added to its standalone QEMU arguments.

```text
-device pci-testdev,bus=pcie.0,addr=14.0,multifunction=on
-device pci-testdev,bus=pcie.0,addr=14.3
-trace enable=pci_cfg_read -D pci.log
```

QEMU reported function 00:14.3. The final configuration read at offset
zero returned the test device's identity, distinct from the targeted
Intel device. This tests PCI addressing and the no-match path.

On this laptop Linux showed the Intel Wi-Fi function alone in IOMMU
group 12, with `flr` in `reset_method`. QEMU advertises `vfio-pci`.
Check the current machine without changing device ownership using

```sh
dev=/sys/bus/pci/devices/0000:00:14.3
readlink "$dev/driver"
ls "$dev/iommu_group/devices"
cat "$dev/reset_method"
ip -4 route show default
qemu-system-x86_64 -device vfio-pci,help
```

These are favorable prerequisites for [VFIO device assignment](https://docs.kernel.org/driver-api/vfio.html).
The radio remained attached to Linux throughout. It carries the only
active physical network path on this host. Exclusive assignment would
interrupt the hosted relay and remote control. Test real reset, assignment
and reattachment locally with independent recovery available. Even with
the device assigned, the current gate only checks identity and parses
files. It cannot start the radio or associate with a network yet.

## Review follow-up

These notes were added on 16 December 2026 after the combined review.
The records and numbers above are unchanged.

### Connections that never authenticate

The relay used to run one handshake at a time with a three-second limit.
A peer without the key could open a socket, say nothing and repeat every
three seconds. The controller then waited behind it for as long as that
continued. The [operator guide](../../gate/x86/OPERATOR.md#connect-through-the-lan)
already said the protocol gave no protection from denial of service.
This case needed no flood, only one idle socket at a time.

The relay now hands its listener to `Acceptor` in [the channel module](../../harness/x86_lan.py).
One background thread advances every handshake without blocking on any.
Each connection has its own three-second deadline. At most eight
unauthenticated connections are held. A ninth closes the oldest. A peer
that proves the key waits in a queue of two for the relay loop.

```sh
python3 -m unittest -v tests.test_x86_lan.LanAcceptor tests.test_x86_relay.Admission
```

Against the earlier relay, a controller behind three silent connections
and one half-finished handshake timed out after five seconds. It now
connects and completes a command in under 1.5 seconds with those four
still open, and with twelve open. The tests also cover expiry at each
connection's own deadline, eviction order, a wrong proof and shutdown.
They use loopback and a [model of the gate's UART](../../tests/test_x86_relay.py).

This bounds the cost of silent and slow peers. A peer that opens eight
connections faster than an honest handshake completes can still evict
it, so a flood remains possible. An authenticated controller can still
hold the relay for 120 seconds between frames. No two-computer or
physical run has exercised the new path.

### Receipts for committed commands

The relay ran its local observer and sent the result inside one error
handler that treated every failure as a lost controller. If the observer
raised after the gate had executed a command, the relay dropped the
connection and kept nothing. A probe at the earlier revision, with the
same [model of the gate's UART](../../tests/test_x86_relay.py), showed
both cases. After `add 8` the controller saw only a disconnect while the
gate had moved on. After `park` the relay returned normally, the result
was never sent and a reconnect timed out.

The relay now writes a receipt before it sends a command to the gate.

| Field | Meaning |
|---|---|
| `session`, `sequence`, `command` | The boot label, the NEXT the command was sent with and its text. |
| `outcome` | `committed` when the gate's reply matched the prediction. `diverged` when the gate answered something else. `unknown` when no reply arrived. |
| `reply` | The gate's record after the command. Absent for `unknown`. |
| `acknowledgement` | `not sent`, `sent` when the relay wrote the result to the connection, or `confirmed` when a controller said it holds it. |
| `missing` | Each piece of evidence the relay failed to get or record, such as the observer, the journal, the acknowledgement or the gate reply. |

A controller can ask about any sequence on any connection. The answer is
the receipt, or `"record":"none"` with the reason. Asking never changes
the gate.

```sh
python3 operator.pyz connect ADDRESS --receipt 6
```

| After a commit | What the relay does |
|---|---|
| The observer fails | Records the gap, still sends the result and keeps serving. |
| The result cannot be sent | Keeps the receipt for the next connection. The command is not sent again. |
| The gate gives no reply or an unexpected one | Publishes the receipt, offers it to the controller and stops. A later command is refused. |
| The gate parks | Answers receipt queries until a controller confirms the final result, for at most 30 seconds. |

`sent` is a local fact. It does not show that the controller read the
result. That is why the query exists and why only `confirmed` ends the
wait after Park. The current controller confirms a parked result itself.
An earlier controller does not, so a relay from this revision waits out
the 30 seconds and then reports the final result as unconfirmed. At exit
the relay prints every incomplete receipt and returns status 1 if any
evidence is missing.

```sh
python3 -m unittest -v tests.test_x86_relay
python3 -m bench.x86_link --accel tcg
python3 -m bench.x86_link --accel kvm
```

The 21 tests use loopback and a model of the gate's UART. They fail the
observer with three exception types on an update and once on the final
Park, fail the write of a result, drop a connection before reading a result,
withhold a gate reply and return an unexpected one. In each case the
model gate counted exactly one submitted code. On 16 December 2026 the
loopback bench passed on TCG and KVM with the real image. Its controller
now asks for the receipt of the interrupted `add 7` and got `committed`
and `sent` for sequence 6 on both, and `none` for the unused sequence 7.

Receipts live in the relay process and end with it and its VM. There is
still no journal across boots. The relay still stops when the gate reply
is missing instead of observing the gate again. No two-computer run has
used receipts. The Windows kit and USB prepared earlier hold the earlier
controller and relay.

### Keyboard qualification

[The standalone bench](../x86_writes.py) types codes on the emulated
keyboard and reads the result from the screen. It used to compare
session, NEXT and VALUE. A double that substituted value-preserving
arithmetic for Fault, Spin and Park gave the same three numbers and
passed all 13 steps, ending without ever parking.

The bench now decodes the whole operator screen with `read_screen` in
[the link bench](../x86_link.py). That adds the operation name, the
status line, the entry prompt and the POWER OFF TO EXIT line. Each step
must match the controller's model in every field. The Python glyph table
is tested against the font in [the display source](../../gate/x86/display.c).

| Check | What must be on screen |
|---|---|
| Boot | READY, BOOT, NEXT 1, VALUE 2B |
| Two pending programs | Before submitting each Load, decode the displayed digits, check the entire code against session and NEXT, and compare the decoded program with the intended text. |
| 20 commands | The predicted NEXT and VALUE, the requested operation and its outcome. Fault needs FAULT RECOVERED and FAULT. Spin needs TIMER PREEMPTED and SPIN. Park needs PARKED, PARK and POWER OFF TO EXIT. |
| Two invalid codes | Run with no program loaded, then a repeat of an accepted code. Each needs CODE REJECTED in red, RETRY CODE and no change to NEXT, VALUE or the operation shown. |
| After Park | A correct code for the next sequence is typed. The frame must be identical afterwards. |

The report holds two results. `behaviour` lists every step with what was
expected and observed. `storage` holds the disk counters, the variable
file hash and the image hashes. Each has its own `passed` and `failure`.
A behaviour failure no longer prevents the disk measurement, and a clean
disk no longer implies the commands ran. A screen that cannot be read
and a counter that cannot be read fail their own result. The command
exits with status 1 unless both pass.

The current qualification makes 26 screen checks. It runs the first
program at 100 and 8. It runs the second at 5, 7, 8 and 13, including
both sides of the strict comparison. It applies XOR 1 to 100 and then
101. In the 16 December sequence, changing the threshold from 8 to 13
or adding one while reporting XOR gave the same observed results. The
keyboard double now tests both mistakes, including a program changed
after correct entry. The pending entry is only visible before Enter.
The recorded program and finite input samples cannot establish the
identity of the resident machine code or its behaviour on all inputs.

Build the two disposable images with `./positron build gate --platform x86-uefi`
and `./positron build gate --platform x86-link`. On Linux QEMU also exits if
the bench process dies.

```sh
python3 -m unittest -v tests.test_x86_writes
python3 -m bench.x86_writes --accel tcg
python3 -m bench.x86_writes --accel kvm
```

On 16 December 2026 [TCG](x86-link/qualify-tcg.json) and
[KVM](x86-link/qualify-kvm.json) each passed 17 screen checks on the
image from the [earlier build](x86-live/manifest.json): boot, 13
commands, two rejections and the check after Park. Both read 271,360
bytes from the virtual USB and 55,808 from the NVMe disk by READY and
reported zero writes and discards. Against a keyboard and screen double,
the arithmetic substitution now fails at Fault with the numbers still
matching. Substituting any one of the three fails at that step. A gate
that accepts a repeated code, changes VALUE on rejection, keeps running
after Park or omits the exit line also fails. A nonzero write counter
fails storage while behaviour passes. The [port-free keyboard run](../x86_link.py)
in the link bench checks operation and outcome in the same way.

The screen is the gate's own statement of what it did. This check shows
the gate reported a recovered fault and a timer preemption. The
[self-test trace](X86-BOOT.md) and the live UART tests remain the
evidence that those paths execute. The run with radio files was not
repeated because mtools is not installed on the test host. The image was
not rebuilt for this check. No physical keyboard run used the new bench.

On 20 December 2026 the expanded check at `e1018d1` passed in
[KVM](x86-link/keyboard-e1018d1/kvm.json) and
[TCG](x86-link/keyboard-e1018d1/tcg.json) using the commands above
and fresh builds without radio files. All 26 screen observations matched
the keyboard double, including both entries before Enter. At READY each
firmware had read 205,824 bytes from the virtual stick and 55,808 bytes
from the virtual second disk. The counters at READY and Park showed no
write or discard. Both disk image hashes stayed equal across the run
and the variable file hash stayed equal between the two observations.
Both disks were disposable files. This says nothing about physical media.
