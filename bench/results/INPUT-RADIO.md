# Does Bluetooth change what the input learner sees?

**21 December 2026.** In QEMU the two configurations saw the same 30
mouse reports and made the same seven decisions. The first physical
Predator run stopped at **BT STARTING**. The controller never observed an
advertisement. There is no physical pointer result from that boot.

## v0.13.9-lab

[Reproduce the comparison](../input_radio/README.md#reproduce-in-guests).
The [build runs](input-radio/rehearsal.json) and [SanDisk readback](input-radio/readback.json)
use QEMU 10.2.1 and pending changes on `6572cb90`. Each accelerator
ran nine builds and one readback boot. The emulated radio exchanges
USB and ATT messages with the actual guest application. It models a
successful Intel firmware load. It does not transmit over the air.

The 27,648-byte control application appears byte for byte in the
2,169,856-byte assisted loader. Each uses the same 28,160-byte input
module. The observer contains the Intel code and six local firmware
files, the control contains none. The learner, field decoder, source
and inventory code still match the [prior trial](INPUT-LAB.md).
The workspace uses 1,842 counted source lines, the input module 1,979
and the observer 1,437, with common headers counted in each image.
These are separate modules in one address space.

| Per accelerator | Observation |
| --- | --- |
| Control | The keyboard advanced the mouse trial. A second trial used rapid movements. |
| Cold radio at startup | The model checked 2,729 blocks of revision 16 firmware and the configuration bytes. The controller advanced the same cues over Bluetooth. |
| Ready radio attached after startup | Local **B** opened it without a firmware download. The same scripted trial passed. |
| Missing key, missing firmware, unsupported device, no hardware randomness | Each returned to local input. Five rightward reports arrived in each case. |
| Radio removed | The monitor reported a failure and a fresh local trial still saw five reports. |
| AX211 model | The version event crossed multiple interrupt packets. The model accepted 3,333 firmware blocks and the configuration. |
| Readback | Both installed public files matched the build. Each guest used a disposable key in place of the private one and repeated the cold trial. |

The controller observed two connections in each full Bluetooth run.
Five requests yielded no trace page. Three commands with a stale
trial, a stale cue or an out-of-vocabulary key left the trial on its
expected cue. An authenticated reset started a different trial. Local
stop ended advertising and the interrupt transfer and stayed off
through a round trip to the map.

The [KVM](input-radio/kvm/) and [TCG](input-radio/tcg/) recordings include
the control, burst, cold radio, simultaneous display and readback
trials. For each cold run the optical and radio streams matched all
670 transcript bytes. The [test](../../tests/test_input_radio.py)
replays the assignments. Across separate runs it compares report bytes
in order, cues, choices, reasons and verdicts. Origins, timing and
idle polls may differ. Both axes and the primary button matched the
guest mouse at bits 8, 16 and 0.

## How fast can the rule learn?

| Trial | KVM mean per report | TCG mean per report |
| --- | ---: | ---: |
| Ordinary control | 1.054 µs | 30.659 µs |
| Cold radio | 1.219 µs | 29.068 µs |
| Ready radio | 1.257 µs | 32.903 µs |
| Faster control | 0.662 µs | 5.540 µs |

The four-byte mouse report gives the rule four candidate bytes and
32 candidate bits. It processes all of them in one call. The timing
includes clock reads around that call. The 120 ms pause after each
ordinary movement is deliberate. In the [faster control](../input_radio/burst.py)
the host submitted 128 unit steps right and 128 down with 2 ms pauses.
KVM delivered 34 and 33 reports, TCG 35 and 35. Both preserved exactly
128 units on each axis and passed the subsequent opposite directions
and new click. Nearby deliveries can be a queue draining in one poll.

The speed of a local computation, the speed at which the environment
changes and the number of informative observations are distinct.
These are single scripted timings. They establish neither an overhead
estimate for Bluetooth nor a ranking of native and simulated hardware.
The models do not establish real sensor rates. No report was produced
by the Predator in this experiment.

One preliminary TCG run lost an ATT request. The guest model had
offered new radio data to a waiting bulk read which could already
be expiring. Delivering queued data on the USB worker's next transaction
allowed the full comparison to finish. This leaves the original cause
uncertain. The recorded runs used that revised model.

## Physical limits

Both writable guest disks showed zero writes and discards. Firmware
had already read 4,096 bytes from the synthetic internal disk at the
first checkpoint. Its counters stayed unchanged thereafter. These
are guest observations. The EFI parent reads its key from the boot
volume and the lab reads its input module from that volume. They
make no request to the Windows volume. There is no independent bus
observation on the laptop.

The [first Predator attempt](input-radio/physical-0139.json) displayed
the menu before attempting Bluetooth initialization. **T** had no
visible effect. The last text precedes several firmware calls, so the
wait cannot be attributed to a specific operation. A timeout checked
between calls cannot bound a firmware call that never returns.
