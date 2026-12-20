# Updating the SanDisk through a running Predator

**20 December 2026.** One physical Predator PH315-52 booted
v0.13.4 from a SanDisk it had just updated. The ThinkPad controller
used Bluetooth throughout. For setup, recovery and repeat commands,
see the [boot guide](../BOOT-CYCLE.md).

## Physical sequence

The first installation of the selector required one move of the
stick to the ThinkPad. The [initial readback](x86-touch/boot-cycle-usb.json)
matched the candidate under KVM and TCG on the Predator and ThinkPad
profiles. The owner booted the Predator from the same socket. The
following [measurements](x86-touch/boot-cycle-physical.json) include
the earlier read-only probe and the two updates that followed setup.

| Physical step | Observed result |
|---|---|
| Initial read on the earlier v0.13.2 receiver | SanDisk on port 17, 512-byte blocks, 64 blocks per cluster and two FATs. The mouse resumed. |
| First update from recovery to [v0.13.4-rc.1](x86-touch/managed-v0.13.4-rc.1.json) | 28 changed bytes sent. The combined EFI selection and reset attempt stalled on the restart screen. Manual power-off and F12 reached the trial, displayed as V13.4. The controller confirmed A. |
| Separate selection and ACPI reset | The matching USB entry was not first. The firmware consumed BootNext. The same image returned as confirmed A, sequence 1. |
| Watched update to [v0.13.4](x86-touch/managed-v0.13.4.json) | 11,705 changed bytes sent plus framing, the signed record and the maintenance program. The Predator wrote and verified 1,905,664 bytes in B, with 467 writes and three synchronizations including publication. |
| Return and confirmation | The owner saw the reboot. The controller checked the fresh challenge and trial B, sequence 2, then read back all bytes again. One record write and one synchronization confirmed B. A separate inspection saw both confirmed records, mouse phase 2 and zero faults. |

The first combined call gave no evidence of which firmware operation
stalled. The [record](x86-touch/boot-cycle-physical.json)
includes its partial result and the intermediate program hashes. Only
the final maintenance program is retained as source. Both successful
remote restarts used the split selection and ACPI path. These runs
exercised a release label change and the existing dashboard ABI.
They establish neither arbitrary receiver replacement nor unattended
recovery from a hung machine.

**Internal storage.** No POSITRON maintenance operation targets SATA
or NVMe. In the [guest runs](x86-touch/boot-cycle-guests.json)
a second writable NVMe disk stayed byte-identical. QEMU counted no
write or discard attempts and no reads during maintenance. It counted
558,080 bytes of reads across ten boots on each accelerator. Firmware
can inspect installed disks. The physical laptop has no independent
disk trace, so zero physical firmware I/O cannot be claimed.

## Disposable disks

The [restart rehearsal](../boot_cycle/rehearse.py) checks nine guest-initiated resets per accelerator,
recovery after withholding confirmation, both slots and reuse of a
confirmed inactive slot. It loses the control link during writes,
during readback and between reset acknowledgement and dispatch.
Damaged signatures and mismatched RAM digests get zero writes.
The [cold-boot checks](x86-touch/boot-cycle-recovery.json)
read the release text from both laptop profiles. They also exercise a
bad signature, bad payload, read-only trial and wrong trailing marker.
The tests cover neither a real power cut during a write nor physical
ThinkPad startup. The early Esc prompt still needs a physical check.

### A trial that cannot confirm itself

The [KVM and TCG records](x86-touch/boot-cycle-stall.json) cover the
[forced recovery test](../boot_cycle/stall.py). The host read the
temporary OVMF store directly. BootNext was absent at startup, named
the USB device at entry 2 after selection, and was absent again at
both subsequent checks. BootOrder stayed unchanged. USB was already
first, so this run cannot establish precedence over another default.

In each guest, the 1,024-byte trial in B emitted its entry marker once.
QEMU showed the same halted instruction pointer in two samples 501 ms
apart. Within the 8 MiB update file, only B's 512-byte record changed.
It was already zero when the host requested a QMP reset. The same
virtual stick then returned to confirmed A, sequence 1, v0.13.4.
The virtual NVMe remained byte-identical with no write or discard
attempts. Recovery here required an external reset. It does not
establish automatic recovery from a hang on the Predator.

## Source count

The build reports 3,955 dashboard lines and 566 selector lines.
They share 233 lines. The combined path uses 4,288 distinct lines,
288 above the 4,000-line target. The dashboard plus the temporary
maintenance service measures 4,677 lines.
