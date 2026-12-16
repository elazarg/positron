# Direct Bluetooth operator for the Predator

The goal is to boot a laptop once and change its running program from
another laptop. The target needs no network, router, cable, installed OS
or host relay. The ThinkPad uses Linux and Bluetooth Low Energy (BLE).
The Predator advertises a service named POSITRON. A local key authorizes
the operator. All target state is volatile.

**Physical status.** Windows reports the expected Intel xHCI controller
at 00:14.0 and Bluetooth device 8087:0AAA on root port 14. Only the
[simulated USB path](../../../bench/results/X86-BLE.md) has run this EFI.
Firmware startup, discoverability, connection and command delivery on the
Predator remain unverified. Keep the working keyboard image on its own stick.

## Rehearse on Linux

Use the [x86 build tools](../README.md#build), QEMU with the
`usb-redir` device and OVMF. From the repository root run

```sh
./positron build gate --platform x86-ble
./positron bench x86-ble --accel tcg
python3 -m unittest tests.test_x86_ble tests.test_x86_gate
```

The bench creates a disposable QEMU machine. Check for four connections,
one retry, a sum of 91 and the two loop values 32768 and 65536. The
USB model uses only a private Unix socket. No hardware is passed through.

## Prepare a spare stick

On this Linux host the local Intel files are under `/lib/firmware/intel`.
The kit builder accepts uncompressed files or uses `zstd` to decompress.
It checks [four pinned hashes](../../../tools/x86_ble_kit.py) and refuses
an existing output directory. Keep these private firmware copies out of Git.

```sh
python3 -m tools.x86_ble_kit build/predator-ble
./positron bench x86-ble --revision 0
./positron bench x86-ble --revision 16
```

Keep `ble_control.py` and the three example programs on the ThinkPad. From
inside the kit directory, `uv run --no-project --with bleak==3.1.0 python ble_control.py`
runs the standalone client. Use `load sum.seed` there. The longer examples below
run from a source checkout.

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
kit also needs `EFI/POSITRON/BT0.SFI`, `BT0.DDC`, `BT16.SFI` and `BT16.DDC`.
The radio reports which pair to use. A controller already running firmware
skips the download.

## First physical round trip

1. On the ThinkPad enable Bluetooth and prepare the operator with
   `uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble --help`.
   This optional client uses the operating system's Bluetooth stack.
2. Save work and shut down Windows normally. Unplug unrelated USB devices.
   On the [Predator](../OPERATOR.md#prepare-a-second-machine) choose the
   spare UEFI USB entry from F12. The machine must already permit that
   unsigned image. The image resets the Intel USB controller, including
   other ports on that controller. It uses the built-in keyboard only.
3. Wait for **ADVERTISING**. Keep the 32 hex digits private. Do not share
   a screenshot with the key visible. Start the following on the ThinkPad
   and enter the key at the hidden prompt. No OS pairing is required.

```sh
uv run --no-project --with bleak==3.1.0 python -m harness.x86_ble
```

If multiple targets advertise, pass `--address` with the local Bluetooth
device address. Expect `next=1 empty` and the key to disappear from the target.
At the `ble>` prompt enter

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
Expect `0xa36d8086` in r0 on this Predator, printed in decimal. On QEMU
the expected ID is `0x000d1b36`. For scripted work, pass one `-c 'COMMAND'`
per command. The default prompt keeps the key out of command arguments and files.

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

Press **1** on the target's number row to revoke the old key and show
a fresh one. The old connection closes. Reconnect with the new key.
Sequence numbering starts at 1. Registers, program, pixels and RAM survive.
The previous receipt and uncommitted upload are discarded. If a command's
outcome is uncertain, reconnect and inspect status and RAM before continuing.

Power off with the power button, remove the stick and boot Windows to exit.
The program does not issue storage commands. Physical disk writes have
not been instrumented. The target busy-polls a CPU. Stay with it during
testing.

## What to record

Record the EFI hash, hardware revision, last status and eight-digit detail,
operator output and observations after reconnect. Exclude keys, device
addresses, firmware, screen photos showing secrets and private sessions.

| Display | Meaning |
|---|---|
| XHCI or USB PORT | Controller identity or root port status before reset |
| HCI or INTEL VERSION | Bluetooth command path or version bytes |
| LOADING RADIO | Byte count of the selected local firmware |
| ADVERTISING, CONNECTED or OPERATOR | Waiting for a central, connected, or next authenticated sequence number |
| STOPPED 000002xx or 0020xxxx | USB identity, ownership, enumeration or transfer error. See [usb.c](usb.c). |
| STOPPED 000003xx, 0030xxxx or 40xxxxxx | Bluetooth event, timeout or controller status. See [hci.c](hci.c). |
| STOPPED 000004xx | Unsupported Intel revision, boot conditions or firmware inputs. See [intel.c](intel.c). |
| STOPPED 000005xx | CPU random number generation failed or unavailable |

## Programming model

Each source line has an optional label ending in `:`, then a mnemonic and
space-separated operands. A hash starts a comment. See [sum.seed](sum.seed),
[bars.seed](bars.seed) and [probe.seed](probe.seed). Code is limited to
1,024 four-byte instructions. The machine has sixteen unsigned 32-bit
registers r0 through r15 and 65,536 bytes of data RAM. Arithmetic wraps.
The host can read and write RAM in 128-byte blocks. Install and `restart`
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
| `pci A B N` | Read identity word N at bus 0 slot 20 function B. Only functions 0 and 3 and offsets 0, 8 and 44 are allowed. Other arguments return all ones. |
| `yield`, `halt` | Pause until another run or finish until restart or replacement |

Each `run` grants at most 65,536 instructions. The counter and registers
survive a yield. Falling off the program reports a fault. Earlier writes
remain visible. The machine can loop indefinitely with more grants. Its
memory is finite. Uploaded programs have no native execution, general
device writes or DMA authority. Adding an arbitrary new device driver
still needs a new grant mechanism.

## Protocol and limits

One GATT characteristic under the [service UUID](../../../harness/x86_ble.py)
carries write requests and long reads. Each write has one byte of fragment
index with bit 7 set on the final fragment, followed by at most 19 bytes.
Index zero starts over. Disconnect discards partial messages. A request
is a little-endian 32-bit sequence, one opcode, a 16-bit offset, up to
128 bytes and the first 16 bytes of HMAC-SHA256 over ASCII Q and the body.
A reply carries the next number, rejection bit, machine state, instruction
index, installed and staged byte counts, r0, the last accepted tag and
optional data. Its own tag covers ASCII R, the request tag and reply body.

The target generates a fresh 128-bit secret with RDRAND. The status query
uses sequence zero and a random 16-byte challenge. Each accepted action
advances the number once. An exact retry of the latest action gets the
saved reply. The operator retries the same bytes after a transport failure,
up to three attempts total. A stale or conflicting action is rejected.
Multi-block data writes can leave a prefix. Program publication checks the
whole SHA-256 digest, opcodes and branch targets before committing.

**Traffic is visible over the air.** Keep command contents non-sensitive.
Authentication is experimental and has had no external audit. A nearby
peer can interfere with the link or occupy the connection. Rekey locally
to remove authority. The keyboard and interpreter share a privileged loop
with the USB driver. A controller failure can still require a power cycle.
There is no DMA isolation, calibrated timeout, fault containment for the
driver or durable recovery across power loss.
