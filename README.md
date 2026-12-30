# POSITRON

*Plastic Operating System Instantiating Total Raw Operational Nondependence*

POSITRON is an experimental operating system. A small program called the
**gate** runs commands and reports events. An **operator** decides what
code to install, what it may touch and how to check the outcome. The
operator can run on another computer or move some decisions onto the machine.

**[Current goal](PLAN.md#immediate-work)** · Use the Predator with the
ThinkPad switched off. The [first physical copy](bench/results/KEEP-RADIO.md#predator-to-thinkpad)
survived a minute offline. The Predator showed `sunrise` and verified
the earlier revision. A second process on the ThinkPad found just
`sun`.

With **one virtual boot stick**, POSITRON can save a draft,
[restart from the keyboard](bench/results/KEEP-FILE.md#two-restarts-in-one-vm)
and reopen the note at the same cursor. When the [internal drive is first](bench/results/KEEP-FILE.md#when-usb-was-a-one-time-choice),
the guest offers power off and keeps the draft open if you press **R**.
A [separate power cut](bench/results/KEEP-FILE.md#cut-power-with-the-editor-open)
also preserved `sunrise`. These tests used no radio or second computer.
At the SanDisk's [recorded FAT cluster size](bench/results/KEEP-FILE.md#two-drafts-in-one-cluster),
the virtual notebook's two draft records share a cluster. After both
were erased, the editor [recovered the separate revision](bench/results/KEEP-FILE.md#when-only-the-revision-remains)
as unverified text in RAM. The physical SanDisk has no local notebook.

[<img src="bench/results/keep-file/00842219/window/kvm/ordinary/reopened.png" width="640" alt="The QEMU notebook on its next boot with the cursor between sun and rise and sun still confirmed">](bench/keep_file/README.md#try-the-window)

*After a restart in QEMU, the draft is `sunrise`, the cursor is after
`sun` and the earlier revision is still `sun`. The [two-laptop run](bench/keep_radio/README.md#on-the-paired-laptops)
used a separate editor over Bluetooth.*

## Status

| What runs | What we know |
| --- | --- |
| [Portable v0.13.9](worlds/portable/README.md) | Boot an x86-64 UEFI PC, inspect devices and type a note in RAM. The ThinkPad has working keyboard and pointer input. [USB transfer recovery](bench/results/PORTABLE-BOOT.md#usb-transfer-recovery) has been tested in guests. |
| [Copy experiment](bench/results/KEEP-RADIO.md) | One physical copy survived a missing receipt and a Bluetooth disconnect. KVM and TCG also recovered a lost page and a [failed read](bench/results/KEEP-RADIO.md#when-the-first-read-fails). The signed trial needs the same editor and service to stay alive. |
| [Local work and restart](bench/results/KEEP-MEDIA.md) | In QEMU, [type through a slow save](bench/results/KEEP-MEDIA.md#typing-through-a-slow-save), [check a returning USB stick](bench/results/KEEP-MEDIA.md#when-the-store-comes-back) and save the live draft before a [keyboard restart](bench/results/KEEP-MEDIA.md#ending-the-session-from-the-keyboard). Firmware readback alone lost all six writes on one setup. |
| [Power readings](bench/results/POWER.md) | Synthetic ACPI tables in QEMU distinguish a measured 0% from a missing or stale reading. Actual battery access on the Predator remains open. |
| [Input Lab](bench/results/INPUT-LAB.md#which-field-reverses) | The guest can ask for one return stroke to distinguish an axis from a distance counter. Two identical readings still stop calibration. The Predator's raw pad remains inaccessible. |
| [RV64 gate](gate/README.md) | Current gate **3600/4000** lines. QEMU runs workloads and tests live replacement. The [board test](gate/PLATFORM.md) remains open. The portable EFI app runs independently. |
| [Resident simulator](workloads/reflex-lab/README.md) | RV64 code learns a device model and rehearses proposed handlers. [Unseen device history](bench/results/CONTROLLER-MEMORY.md) can still defeat the chosen handler. |
| [Control language](bench/results/CONTROL-LANGUAGE.md) | A scripted reader recovered 456 decisions from the printed facts. A local model chose A on 455 of them. The model has no authority to act. |

## Running

### Start with a note

On Linux with [QEMU, OVMF and the build tools](worlds/portable/README.md#try-it),
`./positron world portable` opens the RAM-only workspace. To keep one
confirmed revision, give the [VM preview](bench/portable_keep/README.md#try-a-note)
a new, empty folder.

```sh
folder=$(mktemp -d)
./positron world portable --keep-in "$folder"
cat "$folder/positron-00000001.txt"
```

Press **Esc** to open the scratchpad. Type `sun`, press **F2** to select
the folder and **F3** to confirm. When verified, add `rise`. Close the VM.
The last command should print `sun`. For a local editor without a VM,
see [native](worlds/native/README.md) or [browser](worlds/tab/README.md).

To try the [one-stick experiment](bench/keep_file/README.md#try-the-window)
on a Linux development host, run `python3 -m bench.keep_file.active.demo`.
Press **N** at boot, type `sun` and press **F2**, **F3**. Add `rise` and
press **F4**. After the sync, press **F10**, **R**, then **N** at the
next boot. To see the power menu when the internal drive is first,
add `--usb-once`. Closing the QEMU window discards the simulated drive.

### Run the Rust gate

With Rust and a native linker on Windows or Linux, run `cargo xtask run`.
At the [hosted console](hosted/README.md), try `sum 42`. Expect `903`.
Type `quit` to exit.

### Prerequisites

For RV64 on Linux, run `./positron doctor`, follow the [build prerequisites](GUIDE.md#prerequisites),
then run `./positron build`. The [operating guide](GUIDE.md#running) lists
the demos, workloads and commands.

## Test coverage

Run `./positron test` after building. See the [test and cleanup checks](GUIDE.md#test-coverage),
[reliability limits](bench/RELIABILITY.md) and [experiment index](bench/results/EXPERIMENTS.md)
for reproduction steps and recorded results. The [hosted x86 test](bench/results/X86-WORLD.md#the-last-receipt)
keeps observing while the relay finishes recording the last command.

[Design](DESIGN.md) · [Machine decisions](bench/control_language/README.md) · [Operating guide](GUIDE.md) · [Plan](PLAN.md) · [Source layout](GUIDE.md#layout)

## License

[MIT](LICENSE) with [component-specific terms](GUIDE.md#license), including
the [Doom patches](workloads/doom/README.md).
