# Installing a function after x86 boot

On 16 December 2026 a separate Windows operator changed the function on
a running x86 gate under QEMU. The ThinkPad ran Linux and hosted the VM.
The Windows client connected to the operator relay over Tailscale. The
[physical boot](X86-LINK.md#thinkpad-usb-run) used the earlier loader.
The updated loader passed virtual boots, USB readback and a second
physical run with keyboard input.

## ThinkPad function replacement

On 16 December 2026 the operator photographed the boot screen and each
of ten command results in one ThinkPad USB session. Codex on Windows
computed each code from the latest screen. To repeat the run, follow
[Load and Run](../../gate/x86/OPERATOR.md#load-and-run) and enter the
operations below in order. Use the current session and NEXT each time.

| Operation | Display | NEXT | VALUE (hex) |
|---|---|---:|---:|
| Boot | READY | 1 | 2B |
| Load `x dup mul 3 add` | LOADED | 2 | 2B |
| Run | RETURNED RUN | 3 | 73C |
| Fault | FAULT RECOVERED | 4 | 73C |
| Spin | TIMER PREEMPTED | 5 | 73C |
| Set 5 | RETURNED SET | 6 | 05 |
| Run | RETURNED RUN | 7 | 1C |
| Load `x 2 mul 1 add` | LOADED | 8 | 1C |
| Run | RETURNED RUN | 9 | 39 |
| Run | RETURNED RUN | 10 | 73 |
| Park | PARKED, POWER OFF TO EXIT | 11 | 73 |

The first function squared 43 and added 3 to give 1852. After Fault and
Spin it returned 28 for input 5 without a reload. Both loads preserved
VALUE. At input 28 the original function would have returned 787.
The replacement doubled 28 and added 1 to give 57, then returned 115
on input 57. The screen evidence covers this boot only. It does not
identify the running binary by hash or demonstrate a network or cable link.

> **What "passed" supports here (label added 2026-12-16).** The eleven rows
> were transcribed by hand from photographs of the screen, in one USB session
> on one laptop, with an assistant computing each keyboard code from the
> previous photo. The photographs are not in the repository. No hash of the
> running binary and no firmware identification was recorded. The values are
> self-consistent, which is all the repository lets a reader recheck:
> 43² + 3 = 1852 = 0x73C, 5² + 3 = 28 = 0x1C, 2·28 + 1 = 57 = 0x39 and
> 2·57 + 1 = 115 = 0x73. Each function was run on two inputs. Treat this as a
> manual observation of one session.

## An external correction

A test driver selected a slope, offset and ceiling after starting a KVM
guest. I supplied programs from the observed examples while the guest
remained up. I knew the family of functions and wrote the generator.
The coefficients were unknown until examples were supplied. This trial
cannot establish blind discovery or unattended operation.

| Observation | Decision | NEXT after exercise |
|---|---|---:|
| Inputs 0, 1, 5 and 9 mapped to 10, 14, 30 and 46 | Install `x 4 mul 10 add` and exercise all four inputs | 10 |
| A new set included 24 → 87 and 999 → 87 | The Windows preview found the mismatch. No command was sent. | 10 |
| The combined set suggested saturation at 87 | Replace with `x 20 lt x 4 mul 10 add 79 8 add if` and run all 13 inputs | 37 |
| Repeat the last nine inputs | Keep the installed program and run them again | 55 |

The [observations](x86-live/feedback.json) cover 54 accepted commands,
including 26 native evaluations, with no guest restart. The experiment
checked agreement between the operator and the relay for every action.
The final reference was `min(4*x + 10, 87)`. A separate check compared
the Python evaluator against that expression for all 1,000 possible
Set inputs. Only the listed examples were exercised on the VM. The
Windows preview detected the failed prediction before submitting the
second batch. The protocol checks the result of a command. Independent
examples supply the meaning of correct behavior.

## Reproduce

Build the [new image](x86-live/manifest.json) and run the
[paired relay](../../gate/x86/OPERATOR.md#windows-companion). Keep one
VM running throughout. From the matching checkout on the second machine,
substitute the relay address and enter the same temporary code privately
at each prompt. For a nondefault listener add `--port PORT`. The Windows
kit can also run these commands with `py -3 -I companion.py` in place
of `python3 -m bench.x86_peer`.

```sh
python3 -m bench.x86_peer --qualify ADDRESS --case 0=10 --case 1=14 --case 5=30 --case 9=46 --offer "x 4 mul 10 add"
python3 -m bench.x86_peer --qualify ADDRESS --case 11=54 --case 17=78 --case 24=87 --case 35=87 --case 45=87 --case 59=87 --case 80=87 --case 221=87 --case 999=87
python3 -m bench.x86_peer --qualify ADDRESS --case 0=10 --case 1=14 --case 5=30 --case 9=46 --case 11=54 --case 17=78 --case 24=87 --case 35=87 --case 45=87 --case 59=87 --case 80=87 --case 221=87 --case 999=87 --offer "x 20 lt x 4 mul 10 add 79 8 add if"
```

Repeat the second command. Expect unchanged. Stop the relay with Ctrl-C.
For a different experiment, change the cases and offer programs as needed.
The generator above served only to choose this fixture. The recorded cases
reproduce the actual exercise without any randomness or a model call.

The [KVM](x86-live/live-kvm.json) and [TCG](x86-live/live-tcg.json)
controls each used a fresh VM and the five sets of cases and previews
in their records. They went through install, reuse, decline, replacement
and reuse. Each had 24 actions over 11 connections. Each replacement
included an intentional disconnect before reading the receipt, a readback
of the full program and a rejected stale retry. These controls used fixed
offers. The Windows processes ran over SSH with the temporary pairing
secret passed through a private pipe. Network addresses, private pairing
data and boot session labels are excluded.

## Native path and recovery

The native image takes digit strings from the built-in keyboard. Only the
controller can supply a new expression. The gate emits straight-line x86
code from checked tokens, then runs it at ring 3 when instructed. See
[the language and test](../../gate/x86/OPERATOR.md#load-and-run).
The compiler is part of the trusted gate. No general binary loader,
storage driver, networking stack or model runs on that CPU.

```sh
./positron build gate --platform x86-uefi
./positron build gate --platform x86-link
python3 -m unittest discover -s tests -p 'test_x86*.py'
python3 -m tools.x86_radio build/live-radio
python3 -m bench.x86_writes --accel kvm --radio build/live-radio
python3 -m bench.x86_writes --accel tcg --radio build/live-radio
```

The last three commands use the matching host firmware files and mtools.
Omit the radio step and both `--radio` arguments on other machines. The
suite passed 40 tests. The new tests include 40 generated functions,
arithmetic overflow, both conditional branches and malformed uploads.
A headless Chrome check compared the offline page with 36 CLI codes
and rejected seven malformed programs.

The [USB readback](x86-live/readback.json) used a read-only remount after
syncing and unmounting. The new loader, 73 kit files, two radio inputs,
previous interactive loader and original self-test matched their expected
copies. Rebuilding a virtual disk from the loader bytes read back gave
the build image byte for byte. With those bytes and the read-back radio
files, the [KVM](x86-live/readback-kvm.json) and
[TCG](x86-live/readback-tcg.json) keyboard trials each completed 13
actions. Both exercised replacement and a successful Run after Fault
and Spin. Neither virtual drive reported writes or discards. This
instrumentation covers simulated disks only. The checks do not establish
physical disk activity or resistance to malicious devices.

**Correction, 16 December 2026.** For those two keyboard trials the bench
compared only session, NEXT and VALUE after each of the 13 actions. Fault,
Spin and Park leave VALUE unchanged. The records therefore show the
predicted numbers through both function installs and every Run. They do
not show that the screen reported a fault recovery, a preemption or a
parked gate. A double that ran `add 0` in place of all three passed the
bench as it was then. The current check and its first results are under
[Keyboard qualification](X86-LINK.md#keyboard-qualification).

## Direct cable

A USB-C cable connected the two computers while they ran Linux and
Windows. Linux reported a Type-C partner and switched to the device
and power sink roles. Windows exposed USB 3 host controllers. No
[USB4 peer network](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/usb4-interdomain-connections)
appeared. The Linux machine exposed two xHCI Debug Capability (DbC)
controls and no USB gadget controller in sysfs.

With the removable volume unmounted, a temporary 48-second test enabled
DbC on the xHCI controller serving the Type-C ports. The cable was
reconnected at the other port during the test. Linux stayed at enabled.
No connected or configured state, ttyDBC device or matching Windows
device was observed. Both DbC controls were verified disabled afterward.
No Windows driver, firmware or boot setting was changed.

To check for the same conditions without changing controller state,
inspect the Type-C roles and the DbC status while connecting a cable.
On Windows inspect Device Manager for a new USB device or network adapter.

```sh
cat /sys/class/typec/port*/data_role
cat /sys/bus/pci/drivers/xhci_hcd/*/dbc
ls /sys/bus/thunderbolt/devices
ip -brief link
```

The [Linux DbC procedure](https://docs.kernel.org/driver-api/usb/usb3-debug-port.html)
uses a dedicated SuperSpeed debug cable. The
[Windows hardware guide](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/setting-up-a-kdnet-usb-connection)
specifies a crossover cable without VBUS. Avoid ordinary USB-A to USB-A
cables. The trial did not isolate cable speed, connector routing or
controller support. A successful host-side enumeration would still leave
the native transport and host driver to implement. Keep the keyboard
available through any future device failure.

## Review follow-up

These notes were added on 16 December 2026 after the [combined review](../../REVIEW.md).
The records and numbers above are unchanged.

### Template compiler without the EFI toolchain

Every earlier test of [the template compiler](../../gate/x86/program.c)
booted the EFI image. That needs clang and a PE linker, so a host without
them skipped all of it. The compiler is plain C. A host build now checks
it wherever any C compiler is installed.

```sh
python3 -m unittest -v tests.test_x86_program.HostCompiled
```

The test builds `program.c` as a shared library with `cc`, `gcc` or
`clang` and calls `compile_program` directly. A second table of the same
instruction sequences lives in [the Python model](../../harness/x86_program.py)
as `native`. For each word, each literal from 0 to 79, 600 seeded random
valid programs and 4,000 seeded random bodies the test compares the bytes
from C with the predicted bytes. Both sides must accept or refuse the
same bodies, and a refusal must leave the resident program unchanged. On
an x86-64 host the emitted bytes are then run from an executable page,
with a return in place of the final `int 0x80`, and the result is compared
with `evaluate` for boundary and random inputs. The cases include 24
words, a stack 16 deep, the longest code any 24 words can produce (173
bytes of the 387-byte buffer) and 25 words. A deliberately wrong Python
table fails the comparison.

On 16 December 2026 the seven tests passed with GCC 15.2.0 on x86-64. The
host run differs from the gate in three ways. The compiler and flags are
not the ones that build the image. The code runs in a Linux process, not
at ring 3 under the gate's page tables. The return path through the trap
handler is not exercised. The [live differential test](../../tests/test_x86_program.py)
still covers those on a booted image. With no C compiler the seven tests
skip and say that the templates are unchecked. On another CPU, or where
an executable page is refused, the byte comparisons still run and
`test_emitted_code_was_executed` skips with the reason.
