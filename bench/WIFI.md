# Predator Wi-Fi initialization

## Current status and immediate goal

The physical measurements here use earlier station programs. The
[current programs](#a-changed-offer-before-authorization) use a full
upload on the installed USB and can start one new association after
a changed offer and verified cleanup. That path has only offline and
no-radio guest coverage.

**The Predator now receives different 1 MiB guides without restarting
Wi-Fi between requests.** The [library station](#several-guides-on-one-association)
delivered 64 consecutive guides twice, once with live dashboard edits
and once without. Each run used one association and one slot in RAM.
Two other tests resumed after more than a minute idle.
The [hardware measurements](results/WIFI-INIT.md#several-guides-on-one-association)
separate transfer, receipt readback and dashboard costs.
The [shorter dashboard checks](#timing-the-dashboard-checks) reduced
the median wait after a receipt from 5.27 to 3.77 s over 24 deliveries
on one association. A [full repeat](results/WIFI-INIT.md#full-run-with-the-shorter-checks)
confirmed all 64 deliveries and updates. The installed receiver and
station are unchanged.

**The Predator received a [1 MiB handbook](#one-handbook-one-receipt)
from the ThinkPad over Wi-Fi.** It verified the whole archive before
making any part readable. When the ThinkPad deliberately discarded the
first receipt, the operator recovered it over Bluetooth. Repeating the
same action sent one extra frame and left the commit count at one.
The [hardware record](results/WIFI-INIT.md#one-handbook-one-receipt)
includes direct delivery and a real read timeout. The lifetime of the
archive and its receipt is one live station. Recovery across a real
disconnect or reboot remains open.

**The Predator now handles repeated Wi-Fi requests while its generation
13 dashboard keeps running.** The [resident station](#resident-station)
connected five times on the [updated USB boot](results/WIFI-INIT.md#usb-station-on-the-predator).
Both laptops verified 2,376 generated 16 KiB objects at 4.72 Mbit/s
of combined payload during batches. The longest run included 24
full batches of 64 objects each way on one association. The dashboard
processed view switches and touchpad reports during transfers.
Three automatic runs resumed after 21 seconds idle. The [earlier
hardware record](results/WIFI-INIT.md#resident-station) includes two
failures to hear the group. Bluetooth carries commands and results. After the
operator stopped the station, the Predator confirmed radio reset and
the ThinkPad removed its temporary group.

The earlier [linked test](#eight-objects-on-one-association) returned
eight 16 KiB objects in a single call. Both tests use a private group
with no router.

After a [restart](results/WIFI-INIT.md#calibration-after-restart) the
Predator confirmed a local stop during calibration. It then completed
the [four-way handshake](#wpa2-authorization) with the ThinkPad on
channel 1. Linux opened the matching station's port each time. The
Predator confirmed both firmware key commands, stopped the radio
and returned to generation 13. The [measurements](results/WIFI-INIT.md#both-laptops-confirm-authorization)
include the earlier failures.

Earlier, [direct association](#direct-association) had left the data
port closed. A separate client had joined the protected group.
The Predator tested an [unassociated station](#unassociated-station)
and opened and closed an [empty transmit queue](#empty-transmit-queue).
The [direct test](#direct-thinkpad-group) matched the ThinkPad twice
with a negative control in between. The earlier
[router test](#one-router-beacon) used channel 36. All ended with
the Predator radio in reset. On 18 December the [USB trials](results/WIFI-INIT.md#generation-13-from-usb)
read the antenna and channel settings, collected all 11 calibration
records and started the separate runtime image. The firmware acknowledged
paging, antenna selection, each record and PHY configuration. Two
[profile trials](#current-radio-profile) then configured Bluetooth
coexistence, read the world profile and reset the device. Press **6**
for the latest report. Bluetooth remains the control path.

The [standalone portable workspace](../worlds/portable/README.md) reports
network hardware and stays offline. The [input lab](input_lab/README.md)
on the SanDisk has no native networking. The restored paired setup starts
portable v0.13.6. Open Drivers with **D**, then press **Enter** and
**Y** to start the native v0.13.4 dashboard. The
[guest checks](results/PORTABLE-BOOT.md) exercised Bluetooth startup
and USB maintenance. A physical Wi-Fi connection remains unverified on
this boot path.

**20 December 2026. The [dedicated USB build](#starting-from-the-dedicated-usb)
uses [v0.13.4](BOOT-CYCLE.md) receiver `d6a85b17e624fa29`.** The
Wi-Fi runner checks the receiver and its matching dashboard digest.
The [managed image](results/x86-touch/managed-v0.13.4.json), v0.13.2
(`cf3a065ffea101b1`), v0.13.1 (`48ea6955d938761f`) and the earlier
station `9cdcf5a976972603` carry the same 27 templates.
[USB readback](results/DISPLAYS.md#v132-usb-sockets) verified a
352-byte [resident station](#resident-station) staging request on
v0.13.2 in QEMU. Physical Wi-Fi transfer measurements used the earlier
station. A physical repeat on v0.13.4 remains open. The previous
[service receiver](results/DISPLAYS.md#dashboard-with-a-companion)
`7e2b1c8d6f59557d` accepts the same station by full upload.
Ordinary trials still work on the
[first preloaded receiver](results/DISPLAYS.md#one-stick-for-both-laptops)
`8907c3e8ad5fe200`, the
[earlier Predator boot](results/DISPLAYS.md#dashboard-on-the-predator)
`5a7f0298b0a05c99`, the [Bluetooth pairing build](results/DISPLAYS.md#bluetooth-pairing-on-the-dashboard)
`4d7a70558da4c8e2` and the original receiver `972b8c7e5cd34114`.
These builds share the generation 13 interface and signed trials.
Group enrollment requires a USB dashboard receiver. During bring-up the runner
[reports the source count](results/WIFI-INIT.md#receiver-compatibility)
even when it exceeds 4,000. Each program must fit its 32 KiB bank.

**17 December 2026. The radio's firmware answered its first command.
That run ended offline.** The first command ran on the [generation 13 dashboard](results/X86-BLE.md#wi-fi-card-and-pin).
Press **6** for the most recent controller report. The UTC time dates
the report. The earlier radio trials ran on generation 12.
Bluetooth is the working control link. The Predator verified the full
firmware file in RAM, loaded its INIT image into the radio and
[read the ALIVE message](#the-firmwares-alive-message) the firmware
wrote back. It then [sent a read-only command](#the-first-command)
and read the reply. That trial ended with the radio in reset and translation off.
That receiver lost its RAM copy on reboot. Use the
[verification command](#repeat-the-trials) with `--limit 0` to check
an existing boot.

**Done in QEMU — a replacement can take over a retired driver's page.**
An ordinary trial gets no exit call at rollback. The
[next program](#retiring-a-page-in-qemu) therefore does the work from
a record the driver left in RAM. All three criteria held under both
KVM and TCG.

1. The new owner's data survived a late write attempt by the old device.
2. A deadline that expired during a transfer left the page reserved.
3. Bluetooth reconnected with translation still enabled.

This ran only in guests. QEMU has no writes in transit when a flush
completes and its test device always finishes within 100 ms. Hardware
can differ on both.

**Done on the Predator — all four [read-only survey](#placing-every-function)
checks passed on one boot.**

1. All 23 functions in the [live inventory](results/X86-BLE.md#predator-driver-inventory)
   resolved to exactly one unit each. Integrated graphics has its own
   unit. Wi-Fi shares the other with 21 functions, including USB.
2. The two firmware reservations cover the USB controller carrying
   Bluetooth (128 KiB) and integrated graphics (72 MiB). Neither names Wi-Fi.
3. Both units support queued invalidation and can drain reads and
   writes. Translation and queued invalidation were off on both.
4. The trial wrote no remapper or radio registers. The dashboard state
   matched after rollback. Bluetooth reconnected to generation 12.

**Done on the Predator — the radio's page was retired and reused.**
The owner approved physical trials that change only volatile state.
Three signed programs then ran as a four-step cycle, twice, with
zero retries.

1. [Translation went on](#translation-on-the-predator) for the unit
   Wi-Fi shares with 21 other functions. Every requester passes through
   except the radio, which gets one 4 KiB page. Bluetooth kept working
   through the unit.
2. [The radio woke](#the-radios-first-transfers) and read its page
   through its firmware loader in under 40 µs. A read of the next page
   was refused with a fault naming requester 0xA3.
3. [A replacement](#retiring-the-radios-page-on-the-predator) with a
   deadline of zero found a read still running and left the page
   reserved. Given time, it stopped the radio, removed the mapping,
   flushed and probed. The unit refused the radio and the replacement
   took the page. A later read was refused too.
4. A read issued before the flush still succeeded. The Predator's unit
   had kept the old translation, as QEMU did.
5. Translation was turned off again. A fresh Bluetooth connection
   returned generation 12.

The loader in those steps only reads host memory, so every probe was
a read. The evidence is the programs' own reports. Nothing outside
the Predator witnessed them.

**Done on the Predator — the firmware started and said ALIVE.** Two
more signed programs ran between the translation program and the off
switch. One command runs the whole cycle. It ran three times as
recorded, with zero retries.

1. [The radio was given six more pages](#the-firmwares-alive-message),
   seven in all, and a receive ring of eight buffers. Everything else
   on the unit still passes through.
2. The loader took the nine INIT sections in 138 pieces from the copy
   in RAM, after the program had checked that copy's SHA-256.
3. On the first poll, twice, the firmware had written two messages
   into host memory. The first is ALIVE: 76 bytes, status 0xCAFE,
   firmware 46.7e3e4b69. It names the same error tables as the
   firmware file.
4. The unit recorded no fault with seven pages mapped. No refused
   write by running firmware was observed.
5. Without one register write the firmware stops instead. A
   [third run](#the-firmwares-alive-message) left that write out and
   read error 0x1044 from the radio's own error table.
6. Each run reset the radio and turned translation off. A fresh
   Bluetooth connection returned generation 12.

This is the firmware's first message and nothing more. The host sent
no command, ran no calibration and loaded no runtime image. All of it
ran on one boot.

**Done on the Predator — the radio acknowledged the DMA stop.** The original
firmware trials requested a stop and then reset the radio. They did
not report whether it acknowledged the stop. The [revised shutdown](#checking-the-dma-stop)
confirmed the stop twice on the same warm boot.

**Done on the Predator — the firmware answered one command.** The
[command trial](#the-first-command) gives the radio 14 more pages for
a send queue and separate receive buffers. The final build ran four
recorded cycles with zero retries.

1. With the queue set up and its write pointer left at zero, twice,
   no reply came in 200 ms.
2. With the write pointer advanced, twice, the reply closed a third
   receive buffer after 69 µs. It matched the request and carried
   0x00001135, the first word of the cached software section.
3. An earlier build mapped the command page read-only. The reply
   still arrived, and the unit refused one write by the radio to that
   page. The page was unchanged. This is the first refused write by
   running firmware.
4. The off switch would not clear that fault, so translation stayed
   on with every page reserved. A read-only inspection named the
   fault. A deliberate acknowledgement cleared it and the off switch
   then ran.
5. With the page writable the unit recorded no fault. The radio left
   one changed word in the page, at offset 12.

**Next radio task.** The [timed calls](results/WIFI-INIT.md#fewer-bluetooth-reads-per-guide)
put the cost of five diagnostic sample reads at 1.58 s per guide.
Measure how much an ordinary delivery needs to read back after a
matching whole-file receipt. Check local input and recovery during
an actual link interruption.
The current Bluetooth delivery of signed programs is visible over
the air. Keep private Wi-Fi keys out of those programs and reports.
Keep Bluetooth as the control link. Check the radio disable state,
the local rules, current firmware profile and intended peer before
any transmission. Retiring the pages of running
firmware remains untested. The earlier USB boot repeated ALIVE and the
first command with an empty cache. The dedicated USB boot started with
all 47 blocks. A verified power-off repeat of the full sequence
remains open.

See the [driver roadmap](../gate/x86/ROADMAP.md#the-first-fast-link)
for the direct peer test, firmware delivery, recovery and bandwidth
targets. The [live inventory](results/X86-BLE.md#predator-driver-inventory)
rechecked the PCI identity and found the DMAR table on the Predator.

## Initial host model

For the physical results, see [Predator bring-up](#predator-bring-up).

The [earlier probe](wifi_probe.py) matched recorded laptop identities
to local Wi-Fi firmware. This experiment takes the Predator file one step
further. A [freestanding C sequencer](wifi_9560.c) prepares the Intel
initialization transfers and recognizes the firmware startup notification.
A [host model](wifi_alive.py) consumes the register values in RAM. Both
radios stay with their current owners. The EFI loader and its trusted
code budget are unchanged.

## Reproduce

From the repository root, use an x86-64 Linux host with a C compiler and
Python. The unit tests construct their own synthetic firmware.

```sh
python3 -m unittest tests.test_wifi_alive tests.test_x86_radio
python3 -m bench.wifi_alive | diff -u bench/results/x86-ble/wifi-alive.json -
```

The second command needs `iwlwifi-9000-pu-b0-jf-b0-46.ucode` in
`/lib/firmware` or a directory specified with `--firmware`. Compressed
`.zst` inputs require `zstd`. The host verifies the [pinned SHA-256](wifi_probe.py)
before passing immutable bytes to C. No firmware bytes are published.

## What ran

The [Predator's recorded PCI words](results/x86-ble/surface.json) identify
8086:A370, revision 10, subsystem 1A56:1552. Linux associates this
[device and board](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/drv.c#L538)
with the [9560 configuration](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/cfg/9000.c#L174-L177).
For this [pre-22000 family](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mvm.h#L1536-L1540)
Linux [starts a separate INIT image](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/fw.c#L673-L703).
That is the first milestone. Runtime firmware, association and network
protocols can wait.

The [measured file and simulated run](results/x86-ble/wifi-alive.json)
cover a single firmware build. The C parser checks all nine initialization
destinations and lengths before filling the first page. The file declares
two processors but both CPU separators belong to the regular image.
Following Linux's [per-image parsing](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-drv.c#L855-L865)
and [section walk](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/trans.c#L716-L781),
all nine INIT sections precede the two final status writes. This ordering
still needs device validation.

| Check | Result |
|---|---|
| Installed input | 1,519,568 bytes, build 46.7e3e4b69 |
| INIT records | 548,520 payload bytes in nine sections |
| Modeled service channel | 138 transfers over one 4 KiB page |
| Readback from the model | Every byte and destination matched an independent walk of the file |
| Injected timeouts | All 138 transfers and 11 status operations stopped. A later completion could not resume them |
| Synthetic ALIVE | Accepted version 3. A notification exactly at the two-second deadline timed out |

## Driver boundary

The caller provides a stable, verified image and a separate coherent page
at a 4 KiB aligned, nonzero 36-bit bus address. The simulation supplies a
fictional bus address. The C code never treats that number as a pointer.
It returns one operation at a time.

* `TRANSFER` describes [service channel 9](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/trans.c#L612-L714)
  using the [flow handler registers](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-fh.h#L410-L511).
  The consumer must issue the six writes in order and acknowledge only
  after the corresponding transfer completes. No later operation reuses
  the page before that acknowledgement.
* `STATUS_OR` supplies an accumulating section mask. `STATUS_SET` supplies
  the final values at [the load status register](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-prph.h#L223).
  Each completion must match the current ticket. A ticket is a host-side
  guard within one run. It cannot identify late device interrupts after
  a reset.
* `WAIT_ALIVE` consumes a complete [RX envelope](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-trans.h#L56-L93)
  without transport padding. The file's [command version table](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/file.h#L920-L931)
  selects [ALIVE v3](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/alive.h#L33-L77).
  The sequencer requires an unsolicited, group-zero command 1, 68 payload
  bytes and success status. RF kill has its own terminal outcome.
  The parser ignores firmware debug pointers.
* Call `wifi_step` periodically with `WIFI_TICK` and monotonic milliseconds,
  even without interrupts. Five seconds per operation and two seconds
  for ALIVE are the deadlines. Unrelated RX packets cannot postpone them.
  An error stops the sequencer. A timeout alone cannot stop hardware DMA.

## Reading a device report

A report can advance initialization or finish a pending shutdown.
Treat it as a driver operation even when the public command says
`status`. The [PAD2 touch instrument](../gate/x86/touch/README.md#receiver-reports)
sequences driver reports and caches the last receipt. A receipt alone
cannot establish the final translation or radio state. Check both.
The physical trials here used earlier PAD1 receivers, which can call
the program again on a repeated status request.

[Disconnected guest trials](results/GANGLION.md#when-the-reply-outlives-the-driver)
returned correct receipts after the dashboard had replaced the loader.
After a retried PAD2 report the trial channel checks the resident program,
receipt and sequence on passive page 13. A mismatch ends the trial
without a further driver command or cancellation. An unavailable check
also leaves the channel closed. If recording, look for
`recovered_report` and the separate `report_owner` observation. An
absent owner result leaves the current program unknown. Neither entry
settles a pending publication or establishes radio shutdown.
Use `python3 -m bench.operator.report_owner --replay` to check the
recordings without a radio.

## Recovering observations from an interrupted job

On the POSIX controller, `bench.wifi_load --session` opens a private,
new journal in `tmp/wifi-receipts/` before connecting. The first
`wifi_journal` message on stderr gives the path. Use `--journal NEW_FILE`
to choose another private path or enable recording in a guest. Keep the
file on the controller and out of Git. The journal contains numbered
stages, flags and counters. It omits keys, addresses, session paths,
payloads, program images, hashes and exception text. Ordinary output
and tracebacks have no such filtering.

Run `python3 -m bench.wifi_receipts PATH` to inspect that file offline.
The reader never contacts a machine, resumes a job or retries a request.
Each major trial, station operation and guide attempt records an intent
before dispatch. An unmatched intent means dispatch or completion is
unknown. For a guide, a commit count, a checked receipt, successful
readback and delivery to the application are separate observations.
The existing retries within a live transfer keep their original identity.

* `active` means a writer holds the file lock. `missing` means the writer
  is gone without a final record. `damaged` retains the valid prefix.
  `interrupted` and `failed` describe exceptions that reached the recorder.
* Exit zero means the driver `returned` with every intent accounted for.
  A negative control or a failed device check can also return normally.
  Every other outcome exits 2.
* `last_cycle` separates radio stop, translation off and dashboard return.
  A calibration shutdown cannot confirm the next runtime shutdown. Current
  radio state is always unknown to the reader. Keep pages reserved when
  shutdown is unconfirmed.

Each complete line is synced locally. If a write fails, the driver blocks
new journaled work and still attempts its normal cleanup. The journal can
then omit later observations. `python3 -m unittest tests.test_wifi_receipts`
uses temporary files, simulated operations, cancellation, storage errors
and children that receive SIGINT or exit mid-request. The native fixture
in `tests.test_wifi_library.Exchange` checks that three deliveries with one
lost receipt still produce four attempts under three serial numbers.
Physical timing, storage power loss and independent verification of the
reported state remain untested.

## Before firmware startup on hardware

The next driver must independently establish device ownership, isolate
DMA, prepare receive buffers, release the firmware CPU, order register
access and acknowledge real completion events. It must quiesce the device
and drain stale events before reusing memory on any exit. Demonstrate
recovery while Bluetooth and local takeover remain available. The first
physical result to collect is a bounded INIT attempt with the actual
ALIVE status or a recorded failure. The model supplies no evidence of
radio operation, Wi-Fi bandwidth or connectivity.

## Predator bring-up

**17 December 2026, one boot.** The Predator answered Wi-Fi register
reads and verified the complete Intel image in RAM over Bluetooth.
Later on the same boot the chip ran its INIT image and
[answered ALIVE](#the-firmwares-alive-message). There is no measured
Wi-Fi throughput. See the [later direct test](#direct-thinkpad-group)
for reception on the USB boot.

| Observation | Result |
|---|---|
| [Physical survey](results/x86-touch/wifi-board-physical.json) | D0, memory decode and bus mastering already enabled. HW_REV `0x0312`, HW_RF_ID `0x105110`, RESET `0x11`, GP_CNTRL `0x08040000`. |
| [First two blocks](results/x86-touch/wifi-cache-first.json) | 0 matched initially. 24,825 signed bytes in 13.515 s. Disconnected after returning to the dashboard. |
| [New connection](results/x86-touch/wifi-cache-physical.json) | 2 matched initially. Sent the other 45 in 320.188 s including checks. 819,573 signed bytes. The whole image matched. |
| [Later verification](results/x86-touch/wifi-cache-verify.json) | 47 of 47 still matched. No firmware resent. Two signed manifest checks took 5.384 s. |
| [On-board rehearsal](results/x86-touch/wifi-plan-physical.json) | The Predator used the live PCI identity and cached bytes. All 138 proposed transfers and 11 status operations matched an independent trace. Completions were simulated. |

The two transfer intervals total 333.703 s, excluding signing, initial
connection and the gap between them. The 844,398 signed bytes include
code, manifests, signatures and compressed data. The timers also cover
round trips for receipts, checks and rollback. Each run recorded zero
retries. The physical check compared the dashboard counters, selection
and mouse state via Bluetooth. Only the guests had a pixel check.

### Device and memory boundaries

The [probe](wifi_board.c) requires the measured PCI identities, a power
capability reporting D0 and a decoded, aligned memory BAR. An earlier
probe restricted the window to the high end of PCI memory and skipped
the registers. The recorded version checks the aperture against the EFI
map and rejects overlap with described RAM and reserved allocations.
It samples four [Intel control registers](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-csr.h#L10-L63).
It never writes NIC configuration or resets the device.
[KVM](results/x86-touch/wifi-board-kvm.json) and
[TCG](results/x86-touch/wifi-board-tcg.json) exercise the guest path with
no Intel radio.

The probe found one checksummed [DMAR](https://github.com/torvalds/linux/blob/v6.12/include/acpi/actbl1.h)
in EFI reclaim memory. It handles direct endpoints on bus zero and
segment-zero fallback units. Both Wi-Fi and xHCI resolved to the second
of two units. One reserved-region entry explicitly covered USB and none
explicitly covered Wi-Fi. The [VT-d registers](https://github.com/torvalds/linux/blob/v6.12/drivers/iommu/intel/iommu.h)
indicated pass-through support and translation off. In the record,
power 1 means D0. Translation 0 means unknown, 1 off and 2 on.
This narrow scan cannot certify the complete requester topology or
establish ownership. The physical unit was left unchanged.

### Placing every function

The first survey resolved only Wi-Fi and USB. A [second trial](wifi_units.c)
enumerates every PCI function through bridges, as the
[inventory](results/X86-BLE.md#predator-driver-inventory) did, and
resolves each table scope along its path of slots. An endpoint scope
places one function. A bridge scope places the bridge and its buses.
The unit that takes all remaining functions applies last. A function
named by two units is reported as conflicting. A function no unit
covers is reported as unplaced. Each reserved region lists its size in
pages and the functions that need it. Table addresses stay on the
machine. The trial has no configuration or MMIO writes.

For each unit at one of the two fixed chipset addresses, the trial
reads the version, capability and status registers. [The host](wifi_units.py)
decodes the invalidation and drain capabilities, caching mode and
pass-through support.

**Predator, 17 December 2026.** The [physical report](results/x86-touch/wifi-units-physical.json)
matched every PCI address, device ID and class in the [earlier inventory](results/x86-touch/inventory-physical.json)
across buses 00, 01 and 06. No PCI scope was unresolved. Unit numbers
follow the order in the firmware table.

| Physical unit | PCI functions | Firmware reservation | Page-selective invalidation |
|---|---|---|---|
| 1 | Integrated graphics `00:02.0` alone | 18,432 pages (72 MiB) for `00:02.0` | No |
| 2 | The remaining 22, including Wi-Fi `00:14.3`, both USB controllers, the discrete GPU, RAID and Ethernet | 32 pages (128 KiB) for `00:14.0` only | Yes |

Both units advertised pass-through, queued invalidation and both
drains. Both reported an invalidation register offset of `0x500`.
Translation, queued invalidation and interrupt remapping were off.
The trial issued no flush or DMA commands. These readings establish
neither ownership nor the behavior of a drain under load.

Staging 2,812 signed bytes took 0.960 s. Activation through the abort
reply took 1.994 s. The receiver restored generation 12 with the same
frame and edit counts, view, pin, hold and mouse phase. A separate
[Bluetooth reconnect](results/x86-touch/wifi-units-reconnect.json)
returned the [original dashboard digest](results/x86-touch/physical12.json)
with no staged or active trial. Both commands recorded zero retries.
Only the guests had a screen check.

| Guest check | [KVM](results/x86-touch/wifi-units-kvm.json) and [TCG](results/x86-touch/wifi-units-tcg.json) |
|---|---|
| Functions | 8 on 2 buses, the same list as QEMU's own `query-pci`. One sits behind a root port. |
| Placement | All 8 under the single unit. None unplaced or conflicting. |
| Scopes | 7 PCI scopes and 1 other. QEMU 10.2.1 names each function or its bridge and declares no unit for the remainder. |
| Registers | Translation off. Queued invalidation and both drains advertised. Register invalidation at offset 0xF0. |
| Reserved regions | None in these guests. |

A [native test](../tests/native/wifi_units.c) uses invented tables
over part of the Predator's recorded layout. It covers a unit for the
remainder, reserved regions, a path through a bridge, a conflict, an
absent function, every truncated length and several malformed entries.
The [host tests](../tests/test_wifi_board.py) reject inconsistent
reports and compare the physical survey and reconnect with the earlier
inventory and generation 12 records.

Only the physical run and the invented tables exercised reserved
regions and a unit for the remainder. The survey covers segment zero
and fails above four units or eight regions. It counts non-PCI scopes
without placing them. There were two on unit 2. The results describe
one boot. The earlier inventory and this trial both follow configured
bridges, so agreement cannot rule out devices invisible to both.

### Starting from the dedicated USB

Boot the SanDisk in the Predator. From the portable map choose
**D**, **Enter**, **Y**. Wait for **RUNTIME V0.13.4** before
[pairing on the dashboard](../gate/x86/touch/README.md#pair-on-the-dashboard). Keep the ThinkPad in Linux to act as
controller. Use the new session file created there. Before starting a
radio trial, check what the Predator already has.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0 --progress
```

Check `build.receiver`, `initial_matches` and `whole_verified`. The
[USB guest results](results/DISPLAYS.md#resident-station-on-usb) and
[Predator boot](results/WIFI-INIT.md#usb-station-on-the-predator) show
47 initial matches, no sent blocks and the expected whole-file digest.
The one signed manifest used 312 upload bytes. This operation hashes
RAM and leaves the NIC alone. A partial result on the Predator can be
resumed by removing `--limit 0`. Verify the final digest before using
the radio. The native ThinkPad profile leaves this Predator cache empty.

The [catalog](../tools/usb_programs.py) supplies 27 fixed program bodies.
`staging` is `usb` for a matching body and `full` for ordinary transfer.
`bytes` counts the complete signed release. `upload_bytes` counts what
the controller sent to stage it, before BLE framing. Each load cycle
also records the initial translation guard. The [nine-program rehearsal](results/WIFI-INIT.md#usb-program-staging)
checks both cycles of a transfer. The ordinary radio commands are
unchanged. The [Predator measurements](results/WIFI-INIT.md#usb-station-on-the-predator)
separate the cache check from radio startup.

### Resuming a firmware transfer

The first live receiver exposes only the first 34 scratch pages to
xHCI on this boot. The [dashboard](../gate/x86/touch/panels.h) uses
pages 440 through 1022. The [cache trial](wifi_cache.c) requires at
most 64 published pages and a matching receiver layout. Pages 64
through 439 provide 1,540,096 CPU-accessible bytes. They remain private
to this experiment by convention. There is no hardware protection on
the physical machine yet.

The [sender](wifi_cache.py) pins the firmware digest, trial template,
receiver and confirmed dashboard. Each temporary signed bank holds
the fixed executable followed by either a digest manifest or one
independent [LZ4 block](https://github.com/lz4/lz4/blob/dev/doc/lz4_Block_format.md).
The host uses the receiver's existing 512-byte update capacity and
checks every authenticated receipt. The code expands at most 32 KiB
into one fixed destination. The operator verifies a digest read back
from RAM before continuing. A manifest reads both the block bitmap and
the SHA-256 of the full file. A complete cache or a check with
`--limit 0` now needs only that manifest. The sender compresses and signs
only missing blocks up to the limit, then requests a second manifest if
it wrote any blocks. Partial data remains untrusted. The original USB
receiver lost the cache on reboot.

The [load controller](wifi_load.py) owns the sequence of trials, cleanup
and partial results. The [program list](wifi_programs.py) selects a
pinned header and its source files. The [report decoders](wifi_reports.py)
check radio responses. The [mode table](wifi_modes.py) supplies both the
CLI and the dashboard. Run `python3 -m bench.wifi_load --help` and
`python3 -m unittest tests.test_wifi_programs` to check the mode selection
and simulated cache transfers. These checks use no physical radio.

[Generation 17](wifi_plan.c) rechecks the whole SHA-256, runs the
[existing sequencer](wifi_9560.c) on the Predator CPU and hashes the
proposed register words and every padded page. The last four scratch
pages below the dashboard hold its 4 KiB workspace and trace. No bus
address is used for DMA. An [independent file walk](wifi_plan.py)
calculates the expected digest. [KVM](results/x86-touch/wifi-plan-kvm.json)
used synthetic PCI values and produced the same digest. The code stops
at the point where a real consumer would await ALIVE.

### DMA isolation in QEMU

In disposable [KVM](results/x86-touch/wifi-dma-kvm.json) and
[TCG](results/x86-touch/wifi-dma-tcg.json) guests the
[trial](wifi_dma.c) puts [QEMU EDU](https://www.qemu.org/docs/master/specs/edu.html)
at 00:14.3, the address of the Predator's radio. The guest enables
[Intel remapping](https://github.com/qemu/qemu/blob/v10.2.0/hw/i386/intel_iommu_internal.h)
with a single 4 KiB mapping for EDU. Every other requester on every
bus passes through one shared context table, so no function has to be
listed. The device copied eight bytes within the page. A second EDU
behind a root port then wrote to the adjacent page through the shared
table. The first EDU's write to that page raised fault reason 5 for
requester 0xA3. The sentinel survived. The permission error on QEMU
stderr is expected.

The trial follows what the [Predator's unit](#placing-every-function)
requires. It takes the fault and flush register offsets from the
capability registers, because the Predator's differ from QEMU's. It
flushes the context and translation caches after setting the root
table and before enabling translation. Each flush asks the unit to
drain reads and writes where it advertises that. The trial refuses a
unit with caching mode, a write buffer, several fault records or an
unmasked fault interrupt. Only QEMU's values have been exercised.

Finally the driver started a permitted write and returned immediately.
After the receiver reported the original dashboard again, the [monitor](wifi_dma.py)
saw the destination go from zero to the test value. Even a successful
rollback can leave DMA in flight. Both guests reconnected over virtual
USB Bluetooth with translation still enabled. This first program
never reuses the page. It needs the test device and runs only in
guests.

### Retiring a page in QEMU

The pinned receiver swaps a rolled-back program out without calling
it. The [driver trial](wifi_dma.c) therefore writes an ownership
record beside its tables before it enables translation. The record
names the root table, the page, the device and its requester. Later
in the same boot a [second signed program](wifi_retire.c) adopts that
record. It follows the tables to the single entry that lets EDU reach
the page. It refuses a record or a table outside the area the driver
cleared. A [native test](../tests/native/wifi_retire.c) changes each
field and each entry on that path.

EDU moves data 100 ms after a command and never starts on its own.
The old driver is gone by then. The second program therefore issues
every later device command, including the ones that stand in for a
device that is still working. Only the late write in the previous
section came from the old driver itself.

| Step | Result in both guests |
|---|---|
| Deadline of 10 ms with a transfer in flight | Timed out with EDU still busy. The page was marked quarantined and the claim was refused. The mapping stayed. |
| The same transfer, about 100 ms later | The write landed in the reserved page. The other sampled words kept their old contents. |
| Deadline of 1,200 ms with another transfer in flight | The transfer finished first. The program then cleared the entry. |
| Write before the flush | Landed. QEMU still held the old translation. |
| Global flush, then a probe write | Fault reason 5 for requester 0xA3 at that page. The word was unchanged. |
| Claim | Succeeded. The new owner filled all 512 words. |
| Late write attempt | Faulted the same way. All 512 words were intact. |
| Rollback and reconnect | The dashboard returned and Bluetooth reconnected. Translation was still on. |

The page is released only after the program has seen the device go
idle, cleared the entry, completed the flush and had a probe write
refused. Any other outcome leaves it quarantined. The write before
the flush is a control. It shows that the probe can fail and that
clearing the entry alone was insufficient here. [The host](wifi_dma.py)
compares each step's whole report and reads the page and the fault
record through the QEMU monitor. Five KVM and four TCG runs of this
code passed with zero retries. An earlier version that passed only
xHCI through had passed seven per accelerator. One [KVM](results/x86-touch/wifi-dma-kvm.json)
and one [TCG](results/x86-touch/wifi-dma-tcg.json) run are recorded.
Two one-off builds, one without the flush and one that kept the entry,
each failed the run with the page still quarantined. They are not
archived.

These results have limits. Every device command after the first
rollback came from the test. QEMU completes the flush at once and has
no writes in transit. EDU always finishes, so a short deadline stood
in for a device that never goes idle. The timeout path keeps the
mapping. It neither resets the device nor clears its bus-master bit.
Queued invalidation, device reset and a driver that hangs are untested.
QEMU advertises draining but has nothing to drain. Only xHCI and the
second EDU were seen to use pass-through. These two programs have
never run on the Predator.

Before physical INIT, repeat retirement on the Predator's shared
remapper. [That has since run](#retiring-the-radios-page-on-the-predator). The [survey](#placing-every-function) identifies the other
functions and firmware reservations to preserve. Keep Bluetooth and
local takeover available through timeout and reset. Driver rollback
alone cannot guarantee this.

### Translation on the Predator

A [third program](wifi_guard.c) made the first writes to the
Predator's shared unit. It builds the guest trial's tables from a
[shared header](wifi_live.h). Every requester on every bus passes
through one shared context table. Bus zero has its own table, and
there only the radio at 00:14.3 is translated, to a single 4 KiB
page. The program writes the ownership record and flushes the tables
from the CPU cache, because this unit reports that it does not snoop
them. It then sets the root table, flushes the context and translation
caches and enables translation. It never touches the radio.

On the Predator the program accepts only the version and capability
values the [survey](#placing-every-function) recorded. It refuses a
unit with translation, queued invalidation or interrupt remapping
already on, a recorded fault or an enabled protected region. It masks
the fault interrupt. While the trial is active [the host](wifi_guard.py)
reads its report seven times, half a second apart. Each reply travels
through the USB controller on the same unit.

| Predator run, 17 December 2026 | Result |
|---|---|
| [On, then off](results/x86-touch/wifi-guard-physical.json) | Everything was off at entry. Translation stayed on across seven identical reports with no fault recorded. The program then turned it off. The trial lasted 4.933 s. |
| [Left on](results/x86-touch/wifi-guard-keep.json) | The only status bit at entry was the first run's root pointer. Seven identical reports, no fault. Translation stayed on through rollback. The trial lasted 4.725 s. |
| [Fresh connection](results/x86-touch/wifi-guard-reconnect.json) | Generation 12 with its original digest, no staged or active trial. |

Both runs restored the dashboard with the same view, selection and
mouse state. All three commands recorded zero retries. Staging the
2,064 signed bytes took under one second.

[KVM](results/x86-touch/wifi-guard-kvm.json) and [TCG](results/x86-touch/wifi-guard-tcg.json)
guests ran the same binary through the on and off cycle first. A
[KVM run](results/x86-touch/wifi-guard-kvm-keep.json) left translation
on. A TCG run did the same and is unrecorded. After each, virtual USB
Bluetooth reconnected and the QEMU monitor read the unit's status
register. The [host tests](../tests/test_wifi_board.py) check the
recorded reports against the survey's capability values and reject a
report that changes or shows a fault.

These results have limits. This program leaves the radio alone. The
[next one](#the-radios-first-transfers) tests its confinement. The USB
controller is the only other requester known to have used the unit
while it translated. The other 20 functions were not exercised. Only
the guests had a screen check. The program refuses to run while
translation is on. The [shutdown program](#checking-the-dma-stop) now carries the off
switch. The root pointer and the tables stay in RAM until the Predator
restarts. A restart also clears the cached firmware.

### The radio's first transfers

A [fourth program](wifi_wake.c) adopts the record. It accepts only the
fixed path the translation program built, from the root table to the
one entry that maps the radio's page, and only while the unit still
uses that root. It then wakes the radio with the [register sequence](wifi_radio.h)
of Linux 6.12 `iwlwifi`: the ownership handshake, a software reset,
the clock request and access to the internal bus. Interrupts stay
masked. The radio's processor stays in reset and no firmware is offered.

The radio's firmware loader copies host memory into device RAM. The
program asks it for one page three times and resets the radio after
each. It reads the first word of device RAM back through the register
window.

| Read | Result in the [first](results/x86-touch/wifi-wake-physical.json) and [second](results/x86-touch/wifi-wake-repeat.json) recorded runs |
|---|---|
| The radio's own page | Ended in 38 and 30 µs. Device RAM held the page's first word. No fault. The radio then confirmed a stop request. |
| The next page | Did not end within 100 ms. The unit recorded fault reason 6, a read by requester 0xA3 at that page, and an overflow. Device RAM held neither page's word. The radio did not confirm a stop request within 1 ms. |
| Its own page with new contents, after a reset | Ended in 38 µs. Device RAM held the new word. No fault. Stop confirmed. |

Both runs restored the dashboard with zero retries. Each trial lasted
under 1.2 s. The loader worked without releasing the radio's
processor. Completion showed in the DMA status register while every
interrupt cause was masked.

Two earlier builds of this program ran three times in all and are
unarchived. Each showed the same allowed and refused reads. The first
build did not reset the radio between reads. Its read after the
refusal never started and recorded no fault. A refused read leaves
the loader stuck until a reset.

In [KVM](results/x86-touch/wifi-wake-kvm.json) and [TCG](results/x86-touch/wifi-wake-tcg.json)
guests the translation program ran first. This program then adopted
the record and stopped, because a guest has no radio. Nothing models
the radio's registers, so the wake and transfer code ran only on the
Predator.

These results have limits. The loader only reads host memory. The
device RAM word is the radio's own account. The radio had one page and
ran no firmware. Device RAM does not survive the reset between reads,
so the refused read is judged by the fault record and by RAM that
differs from the other page.

### Retiring the radio's page on the Predator

A [fifth program](wifi_yield.c) is the Predator's counterpart of the
[guest replacement](#retiring-a-page-in-qemu). It adopts the same
record. The host triggers each step by reading a report page. In the recorded
version, it allowed either stop result, either outcome of the read
before the flush and one variable status bit. The [current host](wifi_yield.py)
requires a confirmed stop.

| Step | Result in the [first](results/x86-touch/wifi-yield-physical.json) and [second](results/x86-touch/wifi-yield-repeat.json) runs |
|---|---|
| Deadline of zero, sampled as a read starts | The read was still running. The page was marked quarantined and the claim was refused. Nothing else changed. |
| A new read with a deadline of 1,200 ms | The read ended. The radio confirmed the stop request. The program cleared the entry and flushed it from the CPU cache. |
| Read before the flush | Succeeded. The unit still held the old translation. |
| Global flush with drain, then a probe read | Refused. Fault reason 6 for requester 0xA3 at that page. Device RAM did not hold the page's word. |
| Claim | Succeeded. The new owner filled all 512 words. |
| Late read | Refused the same way. Device RAM did not hold the new owner's word. |
| Rollback | The dashboard returned with translation still on. |

The page is released only after the program has seen the read end,
stopped the radio, cleared the entry, completed the flush and had a
probe read refused. Any other outcome leaves it quarantined. The read
before the flush is a control. On this hardware, as in QEMU, clearing
the entry alone was insufficient. Each trial lasted about 1.4 s with
zero retries.

In these recorded runs the fourth program carried the switch that ended
a cycle. With `--off` it voided the retired record, turned translation off and
cleared the recorded fault. [Both](results/x86-touch/wifi-wake-off.json)
[runs](results/x86-touch/wifi-wake-off-repeat.json) reported
translation off. The [second cycle](results/x86-touch/wifi-guard-repeat.json)
began from a unit with only its root pointer set and no fault. A
[fresh Bluetooth connection](results/x86-touch/wifi-yield-reconnect.json)
after the second cycle returned generation 12.

A [native test](../tests/native/wifi_yield.c) changes each record
field and each of the six entries on the path, and checks that only a
released page can be claimed. The [host tests](../tests/test_wifi_board.py)
reject each wrong step and compare the recorded runs. In
[KVM](results/x86-touch/wifi-yield-kvm.json) and [TCG](results/x86-touch/wifi-yield-tcg.json)
guests the program did nothing, because a guest has no radio. The
[switch](results/x86-touch/wifi-wake-off-kvm.json) turned
[both guests'](results/x86-touch/wifi-wake-off-tcg.json) units off.
The wake, read, flush and probe sequence ran only on the Predator.

These results have limits. Every probe was a read. The danger
retirement guards against is a late write by running firmware, and
only [QEMU's test device](#retiring-a-page-in-qemu) has shown that.
The zero deadline is contrived. It samples about a microsecond into a
read that takes under 40 µs, so it shows only that an expired
deadline leaves the page reserved. A radio whose read was refused did
not confirm a stop request. The program resets it instead, and a
reset is the only recovery seen. The flush asked the unit to drain,
but nothing shows a transfer was in transit. The flush was global.
Queued and page-selective invalidation are untested. Nothing outside
the Predator witnessed these steps. Both cycles ran on one boot.

### The firmware's ALIVE message

A [sixth program](wifi_ring.c) adopts the record as the fourth does
and marks it so that the earlier programs refuse it. It adds six
entries to the radio's last-level table: a read-only page listing the
receive buffers, a page for the list of used buffers and the ring's
status, and four buffers. This unit does not cache absent entries, so
adding one needs no flush. The radio can now reach seven 4 KiB pages.
The program wakes the radio as before and writes the radio type from
the firmware file. It then describes one receive queue with the
register sequence of Linux 6.12 `iwlwifi`, offers eight buffers and
sets the scheduler's mode. Interrupts stay masked. The radio stays
awake while that program is rolled back and the next is uploaded,
about one second.

A [seventh program](wifi_load.c) checks that the radio is awake and
the record is the ring's. It hashes the 1,519,568 bytes cached in RAM
with the receiver's SHA-256 and compares the pinned digest. Only then
does it release the radio's processor and feed the loader. Each piece
of at most 4,096 bytes is copied to the one page the loader may read.
A piece that does not end within 100 ms stops the load and is
reported by section and offset. The nine sections, their order and
the status words written after each follow Linux for this file. The
file puts no separator between the two processors' INIT sections, so
Linux loads all nine as one list and so does this program. Its table
of offsets is [checked against the installed file](../tests/test_wifi_board.py)
when the tests run.

[The host](wifi_load.py) then polls a report every 100 ms for up to
four seconds. One command runs translation on, the ring, the load,
the poll, a radio reset and the off switch.

| Predator run, 17 December 2026 | Result |
|---|---|
| [First](results/x86-touch/wifi-load-physical.json) and [second](results/x86-touch/wifi-load-repeat.json) | All 138 pieces ended. On the first poll the ring's status showed two buffers closed. The first holds ALIVE: 76 bytes, command 1, status 0xCAFE, no radio-kill flag, firmware 46.7e3e4b69. The second holds a 28-byte message with command 0xB1. The unit's fault status was zero. The load trial lasted 2.1 s. |
| [Without the scheduler's mode](results/x86-touch/wifi-load-bare.json) | All 138 pieces ended. No buffer closed in four seconds. The interrupt cause showed a software error. The radio's two error tables held 0x1044 for the lower processor and 0x20000070 for the upper. The radio had fetched all eight buffers and used none. The fault status was zero. |
| [Fresh connection](results/x86-touch/wifi-load-reconnect.json) | Generation 12 with its original digest, no staged or active trial. |

The ALIVE message carries the addresses of the firmware's two error
tables. They equal the addresses in the firmware file's own records,
and the host requires that. The version in the message is the file's.
Linux names command 0xB1 `MFUART_LOAD_NOTIFICATION`. The messages
are the first data this radio wrote into host memory, and it wrote
them through the translation tables.

The first attempt produced no message and no fault. The program then
learned to read the two error tables, whose addresses the file gives,
through the register window. They showed both processors running
firmware 46 and the lower one stopped with 0x1044. Intel publishes no
meaning for that number. Adding the rest of the Linux preparation
produced ALIVE. Removing those additions again, in three more runs,
left one that mattered: the write that sets the scheduler to 31
queues activated by the firmware. The transmit queue setup, the
keep-warm buffer, shadow registers, a full list of 504 buffers and a
debug word made no difference to ALIVE. `--bare` repeats the failing
case on purpose. Every run with the write produced ALIVE and every
run without it ended with the same software error and no message.

Eight runs of earlier builds are unarchived: the first two failures,
the full preparation, the three removals and two of a build without
the `--bare` switch. Each ended with the radio reset, translation off
and the dashboard restored.

The [host tests](../tests/test_wifi_board.py) decode synthetic
reports, classify changed messages, and drive the load and poll logic
with a scripted link, including that every outcome ends with a reset
request. They compare the recorded runs. In [KVM](results/x86-touch/wifi-load-kvm.json)
and [TCG](results/x86-touch/wifi-load-tcg.json) guests, with and
without [the switch](results/x86-touch/wifi-load-bare-kvm.json)
([TCG](results/x86-touch/wifi-load-bare-tcg.json)), both programs did
nothing, because a guest has no radio. The translation program and
the off switch ran around them.

These results have limits. ALIVE is only the firmware's first
message. The host sent no command. The send side is not set up, and
the calibration, the radio's stored settings and the runtime image
are untouched. The firmware ran for under two seconds, or eighteen in
the failing case, before the reset. There was no recorded
access fault. A refused write by running
firmware is still unseen. The cycle ends by resetting the radio and
turning translation off. It does not retire the seven pages. Each
buffer is listed twice, which only suits a first message. The meaning
of 0x1044 is inferred from four runs without the write and seven with
it. The first of the four predates the error-table read. The two bits
of that write were not separated. The messages and
error tables are the program's reading of host RAM and of the radio.
Nothing outside the Predator witnessed them. Every run was on one
boot, with firmware sent hours earlier and verified again each time.

### Checking the DMA stop

The physical wake, retirement and ALIVE measurements above used the
programs at `b21f36b`. They remain evidence for those builds. The
two recorded retirements did report a stop before clearing the
mapping. The code allowed retirement even if that check failed.
The later firmware trial discarded the result of the stop request.
Its cleanup could turn off translation even if the loader had never
run. The ring had already changed the ownership record, so the old
switch could skip the radio entirely.

The [stop request and acknowledgement](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-csr.h#L207-L213)
are separate bits. The revised programs distinguish them.

- Generation 25 probes the loader. Only a separate program can switch
  off translation after the probe.
- Generation 26 requires the initial transfer to finish and the radio
  to acknowledge its stop before removing the entry. A timeout leaves
  the page quarantined and a claim fails. A missing control read also
  prevents the claim.
- Generation 27 requests the stop and issues the reset even on a
  timeout. Only an acknowledged stop marks the record `STOPPED`.
  Stage 6 means the stop was unconfirmed. The pages remain quarantined.
- [Generation 28](wifi_off.c) checks the root and ownership record.
  It requires `STOPPED` for a firmware ring and requests a fresh stop
  for a single loader page, even after retirement. It drains the unit
  before asking to disable translation and retains the record on failure.
  Its guest path requires the original mapping and has no radio.

[Ten guest runs](results/x86-touch/wifi-stop-guests.json) used the
wake, wake-off, yield, load and bare load commands below on both
accelerators. The record extracts the changed program's build and
timing, the state and dashboard checks. Both guests refused radio work
and exercised the switch. The native tests for [loading](../tests/native/wifi_load.c),
[shutdown](../tests/native/wifi_off.c) and [retirement](../tests/native/wifi_yield.c)
cover a missing acknowledgement, an all-ones read, an interrupted
ring, a failed drain and refusal to reuse a page. Run
`python3 -m unittest tests.test_wifi_board` to repeat them.

The [physical repeat](results/x86-touch/wifi-stop-physical.json) used
generation 13. The cache verification found 47 of 47 matching blocks.
Two normal cycles with `bench.wifi_load --progress` each got ALIVE on
the first poll and zero remapping faults. Generation 27 confirmed the
stop and reset the radio. Generation 28 drained the unit and reported
translation off. Both cycles preserved the view, pin and mouse state
and recorded zero retries. A fresh Bluetooth connection returned the
generation 13 digest with no staged or active trial.

These are the programs' own reports from one warm boot. The single-page
path in generations 25, 26 and 28 remains untested on hardware. A
fresh stop after an already reset radio may time out. A stop acknowledgement and drain
still leave the late-write and seven-page retirement tests open.
If shutdown is unverified, leave the pages reserved. Do not force
translation off or start another cycle. Inspect the failure before
recovery. A restart loses the firmware cache.

### The first command

The command trial runs only on the generation 13 dashboard. Its
[ring program](wifi_ring.c) is built as generation 30 and takes the
14 scratch pages after the dashboard's last retained byte. A
[shared header](wifi_queues.h) checks that boundary at build time.
The pages appear to the radio in the unused half of its last-level
table. Four become receive buffers, so each of the eight buffers is
now its own page. One is the keep-warm page. One holds the command
and the scheduler's byte counts. Eight hold the 256 descriptors of
send queue zero and are read-only for the radio. The radio can reach
21 pages.

The [load program](wifi_load.c), built as generation 31, first gets
ALIVE as before. [Its send step](wifi_send.h) runs only when exactly
the two startup messages have arrived, the unit shows no fault and
all 14 entries are as built. It sets up queue zero on the command
FIFO using the scheduler address from ALIVE. See Linux 6.12
[`iwlwifi` queue setup](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/tx.c#L478-L533)
and the [cache access format](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/nvm-reg.h#L105-L136).
The fixed 16-byte request asks `NVM_ACCESS_CMD` to read four bytes
at offset zero of the cached software section. One descriptor points
at it. Advancing the queue's write pointer to 1 sends it. The program
then watches the ring's status for up to 200 ms. The host accepts a
reply only in the third buffer. The command, sequence, section, offset
and length must match the request and the status must be zero.
`--no-kick` does everything except advance the write pointer.

| Predator run, 17 December 2026, [recorded together](results/x86-touch/wifi-command-physical.json) | Result |
|---|---|
| Control, twice | No third buffer closed in 200 ms. The scheduler's read and write pointers stayed at 0. No fault. |
| Command, twice | The third buffer closed after 69 µs. The 20-byte reply matched the request with status 0 and data 0x00001135. Linux reads the stored settings' version from that word. Both pointers read 1. No fault. |
| Every cycle | ALIVE on the first poll. The radio acknowledged the stop. The off switch drained the unit and turned translation off. Zero retries. |
| Fresh connection | Generation 13 with its original digest, no staged or active trial. |

The 69 µs interval starts just before advancing the local queue and
ends when the polling loop observes the new buffer. No Wi-Fi traffic
was involved. The first control with the writable command page reported
a mismatch in the [combined dashboard check](#reading-dashboard-comparisons).
The record cannot distinguish a counter increment from a view, selection
or mouse change. The other three cycles matched.

#### A refused write to the command page

The [original control and interruption](results/x86-touch/wifi-command-readonly.json)
used a read-only command page. The control saw the two startup messages
and no new buffer in 200 ms. After the first send the radio acknowledged
its stop. The [off switch](#checking-the-dma-stop) refused to clear an
unexpected fault. Translation stayed on with 21 pages reserved.
The dashboard reported UNKNOWN at 13:01:38 UTC. The host raised an
error and returned zero bytes on standard output.

The initial inspection read a reply and the pending fault from retained
state. A [second inspection](wifi_inspect.c) with a different build
agreed on every shared field, including the five reply words. It also
checked the permissions and compared the entire command page with the
original request followed by zeros. Neither inspection woke the radio
or changed the tables.

| [Inspection](results/x86-touch/wifi-command-physical.json) | Reading |
|---|---|
| Unit | Translating with the trial's root. One fault pending, no overflow. |
| Fault record | A write by requester 0xA3, reason 5, at the command page's bus address. |
| Ownership record | The firmware ring, marked stopped after the radio's acknowledgement. |
| Mappings | All 14 as built. Five writable: four buffers and the keep-warm page. |
| Command page | Unchanged. The request's 16 bytes and zeros. |
| Third receive buffer | The reply, with 0x00001135. |

The fault code matches [missing write permission](https://github.com/torvalds/linux/blob/v6.12/drivers/iommu/intel/dmar.c#L1629-L1637).
Linux notes that this hardware [writes back to the first buffer](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-trans.h#L721-L730)
of a send. The change seen at offset 12 in both later runs is consistent
with this explanation. The fault record identifies the page only.

With `--acknowledge`, the second program requires one pending record,
no overflow, the stopped ring's record and all 14 entries. The fault
must show a write by 0xA3 with reason 5 to one of the 14 pages that
the radio could only read. [The host](wifi_inspect.py)
checks the same before it asks. It cleared the record and the unit's
fault status read zero. The unchanged off switch then turned
translation off, and a fresh connection returned generation 13.

With write access to the command page, the two later sends completed
without a fault. Both left one changed word in the page. At byte 12
the request's offset and length read 0x00040001 where the program
wrote 0x00040000. The reply still reported offset 0.

The load command now keeps the fault record beside a reply that came
with a fault. On a handled failure during the trial, shutdown or final
dashboard checks it prints the available results with an `unfinished`
field and exits unsuccessfully. Read each field separately. For example,
`translation_off` can be confirmed even when the dashboard revision
could not be read. A missing `restored` or `view_selection_and_mouse_preserved`
means that check did not complete. The report lives in host memory
until printed. Process loss can still lose the report.

The [native tests](../tests/native/wifi_inspect.c)
rebuild the incident and show that every other record, state or page
is left alone. [Another](../tests/native/wifi_command.c) refuses to
send unless the command page is writable and the descriptor pages are
not. The [host tests](../tests/test_wifi_board.py) change each field
of the reply and compare the recorded runs. In
[both guests](results/x86-touch/wifi-command-guests.json) the
control, the command, the inspection and the acknowledgement did
nothing, because a guest has no radio.

The trial tested one command type, a four-byte cache read. The interrupted
send has no surviving command report or latency measurement. Its reply
is known from the inspections. One changed word was seen in each clean
run. Writes of identical values elsewhere would be invisible. The width
of the write is unknown. The radio can also write the byte counts on
that page. No write to a descriptor page was observed. The refused
write happened during the firmware trial. A write after a stop is
still unseen. Reset and release leave retirement of the 21 pages
untested. Acknowledgement depends on the program's own reading of
the record. Generation 31 uses all 4,000 lines of the budget.
Everything ran on one warm boot.

#### Check the earlier build offline

Run `python3 -m unittest tests.test_wifi_board` to compare the two
inspections, control, interruption receipts and final dashboard record.
The host tests also simulate a lost revision reply, a different dashboard
generation and a lost view reply after a successful shutdown.
To reproduce the control's two program hashes with the original toolchain,
run this from the repository root. It copies the sources from `19be618`
into a temporary directory and restores the earlier permission on the
command page. It neither signs nor uploads the programs.

```sh
python3 - <<'PY'
import json, subprocess, tempfile
from pathlib import Path
from bench.wifi_board import template

base = Path("bench/results/x86-touch")
control = json.loads((base / "wifi-command-readonly.json").read_text())["control"]
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    for name, version, headers in (("ring", 30, "live radio queues"),
                                   ("load", 31, "live queues send")):
        source = root / f"wifi_{name}.c"
        includes = [root / f"wifi_{h}.h" for h in headers.split()]
        for path in [source, *includes]:
            data = subprocess.check_output(["git", "show", f"19be618:bench/{path.name}"])
            path.write_bytes(data.replace(b"slot<=CMD", b"slot<CMD"))
        old = control[name]["build"]
        prior = {"generation": 13, "digest": old["dashboard_sha256"]}
        _, rebuilt = template(root, source, version, old["header_sha256"],
                              prior=prior, includes=includes)
        assert rebuilt == old
        print(name, rebuilt["header_sha256"])
PY
```

### Continuing INIT

After generation 31, [queue zero](wifi_init.c) continues in version 39
for settings and version 63 for all calibration runs, including the
first cycle of every runtime trial. Both use Bluetooth for control.
Neither mode joins a network or sends an application packet.

Run the [existing setup and controls](#repeat-the-trials) on the Linux
ThinkPad. Use `touch_control version` from the [pairing guide](../gate/x86/touch/README.md#boot-once)
to check for confirmed generation 13 on a supported receiver.
The [original upload sequence](../gate/x86/touch/README.md#dedicated-screen)
reaches that combination from the recovery receiver.
Restore the firmware cache after a cold boot. Check the no-kick control,
then the command trial for version `00001135`, a confirmed stop and
translation off. Using the same session, run the first command below.
Check its result before proceeding to the second.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --settings --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --calibrate --progress
```

Each run starts over at the ring. Require `init.passed`, `stop_confirmed`,
`translation_off` and `restored`. On interruption keep pages reserved
until shutdown is confirmed. The existing fault acknowledgement applies
only to the specific earlier refused write. Do not use it for new faults.

| Report page | Action | Expected stage |
|---|---|---|
| 24 | Check board, owner, DMA mappings, ALIVE, version and ring | 2 |
| 25 | Read PHY SKU section 12, intersect TX and RX masks with firmware | 3 |
| 26 | Read up to 512 bytes from regulatory section 3 | 4 |
| 27 | Set TX antennas using command 0x98 | 5 |
| 28 | Send PHY configuration 0x6a, collect calibration and stop locally | 6 and `stopped=1` |
| 29 | Stop DMA and reset the radio after settings or a missing stop report | `stopped=1` |

Version 63 also requests a stop if a command fails. An explicit
`stopped=2` leaves the pages reserved. A missing page 28 reply still
fails the trial even if page 29 later confirms shutdown.
Settings skips pages 27 and 28. In the last `init.steps` entry, bit zero
of `valid24` and `active24` describes channel 1 (2412 MHz), the frequency
of the earlier ThinkPad trial. These are stored flags. Current regulatory
policy and a stable peer still need verification before transmitting.

The controller builds and signs the continuation before enabling
translation. Only a matching first reply defers the loader's stop.
The radio remains active behind the same remapper during the Bluetooth
upload. The new program checks the handoff again. A repeated report
cannot resubmit a completed or timed-out command. After a failed handoff
the controller attempts a stop-only trial if the stop report is missing.
A lost link may prevent even that. The off switch still checks ownership.

The Linux 6.12 [INIT sequence](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/fw.c#L673-L767)
and [PHY record layout](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-phy-db.c#L143-L214)
guide this trial. The pinned image supplies the PHY mask and INIT triggers.
Eight distinct buffers are reposted together after consumption, for at most
128 buffers. A buffer can contain multiple notifications. The receiver
checks each length against the remaining bytes, rounds up to the next
64-byte boundary and stops at the end marker. See the [Linux receive loop](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/rx.c#L1314-L1412).
`consumed` counts buffers and `packed` counts additional frames. Reports distinguish the command acknowledgement, calibration
records (0x6b) and completion (0x04). Success requires record types 1, 2,
4 and 5. The CPU stores typed records in the 56 KiB gap at scratch
pages 34–47. If xHCI publishes more than 34 pages the continuation
refuses to use the gap. The remapping tables start at page 48. No
calibration bytes leave the laptop. The report includes the largest
payload size and group masks for PAPD and TX power.

Inspect the first nonzero `error` alongside `last` (packet header),
`consumed`, `gp` and `faults`. Values 1–5 indicate a radio or DMA
precondition, ring mismatch, invalid packet or firmware error, unexpected
reply, or invalid settings respectively. Values 6–9 indicate a bad or
oversize calibration record, unexpected completion, timeout or missing
antenna mask.

[Offline evidence and reproduction](results/WIFI-INIT.md) cover the
build, synthetic replies and failure handling. The [USB results](results/WIFI-INIT.md#generation-13-from-usb) include the physical replies.

### Runtime startup

After a successful calibration, run the full two-cycle test.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --runtime --progress
```

This repeats calibration, verifies the stop, disables translation and
checks the dashboard before a fresh ring and a second load. If the
physical calibration fails, `runtime_skipped` is true or the command
reports an error. Check `calibration.init.passed`, then require
`mode=runtime`, `alive`, `stop_confirmed`, `translation_off` and
`restored`. A guest rehearses both shutdown paths without a radio.

The [runtime table](wifi_runtime.h) selects four sections per processor
from the pinned file. The loader finishes the first processor before
using the upper half of the status register for the second. It stops
at the paging separator. See the Linux 6.12 [PCI transfer sequence](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/trans.c#L769-L835)
and [transition from INIT to runtime](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/fw.c#L1366-L1397).
Both images use version 46.7e3e4b69. The LMAC error table in ALIVE
distinguishes them. Runtime reports 0x00813a30 and INIT reports
0x0046f3e0. This check sends no runtime command.

### Runtime paging

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --paging --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0
```

This repeats the two cycles and sends the [paging layout](wifi_paging.h)
after runtime ALIVE. Check `load.paging.passed` and `load.paging.restored`
in addition to the runtime checks, then `whole_verified` over a new
connection. The reply acknowledges command 0x4f. The test cannot establish
which pages the firmware used.

The [Linux layout](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/paging.c#L234-L264)
groups 59 pages into eight blocks. The last holds three pages.
Scratch page 63 holds a copy of the CSS record. The data starts 1,888
bytes into a page in the pinned file. The loader saves the preceding
bytes on page 435, then moves the data down to a page boundary. The
device gets read-only access to the CSS copy, the 59 aligned pages
and a zero page at 436 for five unused tail slots. After a confirmed
DMA stop the driver reverses the move and hashes the whole file.
An interrupted move can leave an invalid cache. Check shutdown before
using the [resumable transfer](#resuming-a-firmware-transfer).

Version 72 needs a writable working copy once it marks the MAC as
associated. It compares the cached file against the original in the
receiver's read-only bundle before setup. It then copies the 59 data
pages to aligned scratch space within the cache and allows writeback
only there among the paging inputs. After an acknowledged stop, it
counts changes and restores the original cache range from the bundle.
Require `load.paging.restored` and a fresh cache check after the test.
See the [observed write](results/WIFI-INIT.md#firmware-paging-writeback).

### Applying calibration

On the Predator use the existing session and keep the dashboard in focus.
The cache must be complete. These commands use the same signed trials
as the [earlier steps](#repeat-the-trials).

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --phy --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0
```

The [controller](wifi_load.py) requests fresh calibration on every
`--phy` run. Check `calibration.init.passed` and the actual returned
`mode`. Missing records can stop the run before runtime. The
[PHY program](wifi_phy.h) requires the measured set of 11 records, sorts
them by type and group and rejects duplicates. It sends the antenna mask,
the 11 typed records and the runtime PHY configuration in that order.
It waits for each matching reply before reusing the loader's transfer
page. See the Linux 6.12 [record order](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-phy-db.c#L375-L438).
Require `load.paging.passed`, `load.phy.passed`, 13 replies, a confirmed
stop, translation off and `restored` in the runtime result. Verify
`whole_verified` from the fresh connection. No command selects a channel
or transmits application data. A reply confirms command completion only.
The radio ends in reset.

### Current radio profile

Run with the [same cache and dashboard](#applying-calibration).
The controller needs no network name, password or country setting.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --profile --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0
```

Version 41 repeats the full calibration and PHY sequence. After its
13 replies, report 32 issues two fixed commands once, reusing the same
transfer page. Slot 14 sends the [Bluetooth coexistence configuration](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/coex.c#L136-L176)
with network mode 1 and module mask 0x15. Slot 15 follows the Intel
driver's [current profile query](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mac80211.c#L199-L206)
with source 0x10 and code ZZ. The existing readiness check requires the
hardware radio switch bit throughout the exchange.

The [parser](wifi_profile.h) checks the matching reply's [version 3 layout](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/nvm-reg.h#L308-L333)
before the ring reposts the buffer. It accepts only status 0 or 1,
an exact size and a known pre-6 GHz channel list length. It reports
a validity mask for channels 1–14 and the flags for channel 36, entry
14 counting from zero in both [channel lists](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-nvm-parse.c#L77-L94).
The [valid and active scan bits](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/iwl-nvm-parse.c#L143-L174)
are independent. In the [two measurements](results/WIFI-INIT.md#current-radio-profile)
bit 0 was set and bit 3 clear for channel 36. No command in the
trial selects a channel, requests a scan or joins a network.

Require `mode=profile`, `calibration.init.passed`, `load.paging.passed`,
`load.phy.passed`, `load.profile.passed` and both replies. Check
`stop_confirmed`, `translation_off` and `restored` in **both** cycles,
then `whole_verified` on the fresh connection. Card 6 reports whether
the firmware marked channel 36 valid and keeps the link status offline.

### One router beacon

This is a receive-only trial for the lab router already serving the
ThinkPad. Use the [generation 13 setup](#applying-calibration) with
the complete cache, the Linux `iw` tool and that router on 5180 MHz
(channel 36). Leave Bluetooth connected. No hotspot or password is needed.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --beacon-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --beacon --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0
```

The [controller](wifi_beacon.py) reads the current link on
`wlp0s20f3` before building the signed runtime release and after
shutdown. Both checks must report the same access point on 5180 MHz.
The controller verifies the pinned
template header and body. It replaces one 48-byte marker with a random
16-byte salt and SHA-256 of that salt followed by the six-byte router
address. It then hashes the body and signs the new header. The control
uses six zero bytes, which the receiver rejects as a sender. Neither
the personalized image nor the link output belongs in the evidence.
The saved digest identifies the shared template.

Both modes repeat [the profile query](#current-radio-profile).
Report 33 requires the observed world defaults, a valid 20 MHz channel
36 with radar and active scan flags clear, and the hardware switch on.
The [receiver](wifi_beacon.h) sets up one channel and requests one
passive interval of 220 time units. The request has no probe frame,
network names, channel additions or passive-to-active conversion.
The configuration follows the [9000 family](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/cfg/9000.c#L120-L150)
and [Linux's layout selection](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mvm.h#L1652-L1660).
The command uses [request version 8](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/scan.h#L859-L943)
and the [passive flag](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/scan.c#L2182-L2209).

The 400 ms deadline covers both the matching command reply and the
successful completion notification for request zero. A beacon must
have a bounded [receive descriptor](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/rx.h#L647-L728),
good CRC and no overrun, channel 36, broadcast destination, equal
transmitter and BSSID, the expected digest and a nonzero interval.
The parser skips information elements. It disables the raw buffer
reports for this step and clears all eight receive pages after the
device confirms its stop.

Require all [profile and cleanup checks](#current-radio-profile), both
`load.beacon.ack` and `complete` equal to 1, `same_router`, and
`load.beacon.passed`. Check `matched` for zero in the control and at
least one in the router run. The `delivery` bits mark receipt of a
frame, a usable length and layout, integrity and channel checks, then a
well-formed beacon before comparison. The last three bits depend on the
preceding ones. Both modes require 15 so silence cannot pass the control.
Only the digest comparison checks which router sent the beacon.
Card 6 shows `ROUTER BEACON` and `CH 36 RX. OFFLINE` for a match.
See [the measurements and earlier failures](results/WIFI-INIT.md#passive-reception).

### Reading dashboard comparisons

The inventory, USB port and Wi-Fi trials record two public samples in
`dashboard_samples`. The samples come from several consecutive reads.
Changes between the endpoints can go unseen. A difference alone does
not identify its cause.

- `restored` checks the receiver revision after rollback.
- `view_selection_and_mouse_preserved` compares the performance view,
  pinned card, held state and mouse driver phase. It does not describe
  pointer motion.
- `dashboard_counters_match` compares frame and edit counts, allowing
  only the reported `applied_edits` verified by the controller.
- `dashboard_changes` names every unexpected difference across these six
  fields. An empty list means the samples matched. An absent comparison
  on a new trial means the readback was incomplete.

Older archives used a single flag for all six fields. Of the 484 such
flags at `de1bd9c`, five were false. The
[boot run](results/x86-touch/wifi-boot-physical.json) and
[command control](results/x86-touch/wifi-command-physical.json)
did not identify a field. The [station runs](results/x86-touch/wifi-station-usb-physical.json)
named the performance view twice and pin once. An earlier
[service calibration](results/x86-touch/wifi-service-attempts.json)
named the pin. The archives retain their original meanings.

Run `python3 -m unittest tests.test_dashboard_comparison` for independent
changes to each field. A new frame alone leaves the selection check true
and no longer fails the boot firmware cache check. The edit timing trial
still requires the exact number of confirmed edits.

### Repeat the trials

Add `--progress` to `bench.wifi_load` to publish the start and outcome
to the [dashboard and monitor](../protocols/progress.md). The messages
use the existing connection before and after the experiment. There
are no display writes during radio work or shutdown. The ordinary
result remains on standard output. On generation 13 each report also
updates card 6. Other jobs leave that report intact. A new dashboard
starts with no Wi-Fi report. The card cannot detect changes made by
a tool that omits progress.

Use the original receiver toolchain, repository history, QEMU with
EDU and Intel IOMMU, and the pinned firmware above. The cache sender
uses system `liblz4.so.1`. The offline unit tests need no firmware.

```sh
python3 -m unittest tests.test_wifi_board tests.test_wifi_alive
for mode in kvm tcg; do
  python3 -m bench.wifi_board --accel "$mode"
  python3 -m bench.wifi_units --accel "$mode"
  python3 -m bench.wifi_dma --accel "$mode"
  python3 -m bench.wifi_guard --accel "$mode"
  python3 -m bench.wifi_wake --accel "$mode"
  python3 -m bench.wifi_wake --accel "$mode" --off
  python3 -m bench.wifi_yield --accel "$mode"
  python3 -m bench.wifi_load --accel "$mode" --no-kick
  python3 -m bench.wifi_load --accel "$mode" --command
  python3 -m bench.wifi_load --accel "$mode" --settings
  python3 -m bench.wifi_load --accel "$mode" --calibrate
  python3 -m bench.wifi_inspect --accel "$mode"
  python3 -m bench.wifi_inspect --accel "$mode" --acknowledge
  python3 -m bench.wifi_load --accel "$mode"
  python3 -m bench.wifi_load --accel "$mode" --bare
done
python3 -m bench.wifi_cache --accel tcg --limit 2
python3 -m bench.wifi_cache --accel kvm
python3 -m bench.wifi_plan --accel kvm
```

The loop's DMA command also retires and reuses the page. It uses
generation 12. The other guest commands now default to generation 13.
Add `--dashboard 12` to those commands for the earlier baseline.
Use `--dashboard preload` for the dedicated USB profile with a disposable
signing key and local 9560 firmware. Use `--dashboard boot` for the earlier
pairing build without that dependency.

[TCG](results/x86-touch/wifi-cache-tcg.json) stopped after two blocks.
[KVM](results/x86-touch/wifi-cache-kvm.json) checked all 47. The plan
command fills a new guest before rehearsing the trace. The DMA experiment
only accepts disposable guest keys and provides no physical mode. The
wake and retirement commands only adopt and refuse in a guest. The
load command's two radio programs do nothing there.

For the dedicated lab Predator use the existing private session,
[signing scope](results/X86-BLE.md#native-release-signing-scope) and
confirmed generation 12 or 13 with the dashboard in focus. Release any other
session lock first. These trials execute native code. Avoid typing or
changing devices while they run. During each short activation the
resident receiver handles keys. The host always requests cancellation
and never confirms a Wi-Fi trial. A hung native trial could still need
a power cycle.

To repeat just the function survey and check the restored dashboard
over a fresh connection, run these two commands. Check that
`matches_inventory`, `all_placed`, `restored` and
`view_selection_and_mouse_preserved` are true. Compare the unit and
reservation lists with the [physical report](results/x86-touch/wifi-units-physical.json).
The version command should return the original dashboard digest with
`trial` and `staged` both zero.

```sh
session="$XDG_RUNTIME_DIR/positron-touch.key"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_units --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m harness.x86_touch "$session" version
```

The translation trial changes the Predator's remapping unit until the
next restart. The later ones also wake and reset the radio. They need
the owner's approval. Without `--keep` the translation trial turns
translation off again. Check that `unit.stage` is 6 and `unit.off` is
1, or with `--keep` that `unit.stage` is 5 and `unit.enabled` is 1.
`unit.faults` must be zero. A unit that is already translating stops
the program at stage 2 unchanged.

```sh
session="$XDG_RUNTIME_DIR/positron-touch.key"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_guard --session "$session"
```

One retirement cycle is four commands and a reconnect. The wake
command must report `confined` true. The retirement command fails
unless every step matches. In `steps.kept`, `revoked` and `late` are
both 2. The last command must report `turned_off` true.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_guard --session "$session" --keep
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_wake --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_yield --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_wake --session "$session" --off
uv run --offline --no-project --with bleak==3.1.0 python -m harness.x86_touch "$session" version
```

The ALIVE command is a whole cycle by itself. It needs translation
off and the firmware cached, which the `--limit 0` command below
checks. Require `stop_confirmed` and `translation_off` true and
`load.seen.fault_status` zero. Expect `alive` true on a normal run.
With `--bare` expect `stopped` true for the firmware error. That field
is independent of the DMA stop acknowledgement. An interrupted ring
can leave translation on. Follow the [shutdown guidance](#checking-the-dma-stop).

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --bare
uv run --offline --no-project --with bleak==3.1.0 python -m harness.x86_touch "$session" version
```

The command trial needs generation 13. Run the control first. Require
`load.command.passed`, `stop_confirmed` and `translation_off` in
both, and `load.command.nvm_version` in the second. A cycle that
stops early prints what it has with an `unfinished` field. Then run
the inspection, which changes nothing. Add `--acknowledge` only for
the refused write it describes, and follow with `wifi_wake --off`.
For anything else keep the pages reserved.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --no-kick --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --command --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_inspect --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m harness.x86_touch "$session" version
```

To repeat the earlier board, cache and startup trials separately, use
the following commands.

```sh
session="$XDG_RUNTIME_DIR/positron-touch.key"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_board --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 2
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session"
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_plan --session "$session"
```

### ThinkPad peer

The [first trial](results/x86-ble/wifi-group.json) asked
[wpa_supplicant](https://android.googlesource.com/platform/external/wpa_supplicant_8/+/refs/heads/main/wpa_supplicant/README-P2P)
for a temporary autonomous group at 2412 MHz. Its log recorded
`P2P-GROUP-STARTED` followed 1,005 microseconds later by
`AP-DISABLED`. These are log timestamps, not an over-the-air duration.
NetworkManager reported an unsolicited group. The cause of shutdown
is unresolved. No client joined. Uplink interface state remained up
at the samples. No end-to-end continuity test ran.

The original helper's group removal left one down interface without
a channel. A separate privileged cleanup removed only that test
interface after checking its type, index and state. Its absence and
the uplink were verified. The [updated helper](wifi_group.py) narrows
cleanup to a single new group matching this station and index. Its
fallback for a down, channel-less orphan has offline tests only.
The raw journal can include network identifiers and credentials.
Keep it private.

On this ThinkPad only, with exclusive control of P2P group creation,
review the helper before running the following privileged test.
It may interrupt the uplink. Avoid running it during a remote session
that depends on that network.

```sh
pkexec --disable-internal-agent /usr/bin/python3 -I -S "$PWD/bench/wifi_group.py"
```

The [new group](#direct-thinkpad-group) uses a separate supplicant
on a temporary interface. This works around the shutdown. The first
group's exact cause remains uncertain.

### Direct ThinkPad group

The ThinkPad hosted an isolated 2.4 GHz group for 310.646 seconds
while its existing station stayed on channel 36. The Predator matched
[one and then three beacons](results/WIFI-INIT.md#direct-thinkpad-group)
with zero matches in between for a deliberately wrong target. Bluetooth
carried the signed programs and reports. The group needs no routing or
Internet service. This experiment still requires the measured ThinkPad
uplink so the controller can check coexistence.

The [first helper](#thinkpad-peer) shared the system supplicant.
NetworkManager 1.54.3 [handles the new group](https://github.com/NetworkManager/NetworkManager/blob/1.54.3/src/core/supplicant/nm-supplicant-interface.c#L3264-L3319)
but [ignores an unsolicited start](https://github.com/NetworkManager/NetworkManager/blob/1.54.3/src/core/devices/wifi/nm-device-wifi-p2p.c#L843-L859).
Disposing of the last reference [can bring the interface down](https://github.com/NetworkManager/NetworkManager/blob/1.54.3/src/core/supplicant/nm-supplicant-interface.c#L3677-L3684)
and [request its removal](https://github.com/NetworkManager/NetworkManager/blob/1.54.3/src/core/supplicant/nm-supplicant-interface.c#L1109-L1116).
That could explain the short lifetime. We have no trace of that call.

The [new helper](wifi_direct.py) creates `pos-direct` with a random
local address, releases just that interface from NetworkManager and
sets its role again. A separate supplicant uses mode 3 on channel 1
with RSN, PSK and CCMP. No discovery, WPS invitation, DHCP, forwarding
or connection profile is needed. The network name and key are fresh.
The helper keeps configuration and logs in a private directory in
`/run` and removes it on exit. It checks for the same interface index
and radio before deletion. Keep system logs private.

On the measured ThinkPad only, with exclusive use of group creation,
review the script before authorizing it. Use a local terminal in case
the uplink drops. For a ten-second owner test omit `--hold`. Otherwise
wait for `ready_mhz` of 2412 and leave this terminal open.

```sh
pkexec --disable-internal-agent /usr/bin/python3 -I -S "$PWD/bench/wifi_direct.py" --hold
```

In a second terminal, use the [verified session and cache](#repeat-the-trials)
with exclusive Bluetooth control. Check each report before continuing.
Each run takes about a minute. Type `stop` in the first terminal when
done. The group also stops on EOF or after ten minutes.
For a series of experiments that could take longer, replace `--hold`
with `--session`. This keeps the same interface, group and key for the
operator's lifetime. Type `stop` or close standard input to release them.
The uplink, channel and ownership checks remain active in both modes.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --direct --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --direct-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --direct --progress
```

Version 46 uses the [same comparison and completion checks](#one-router-beacon)
with a channel 1 template. The controller checks the local group owner
on `pos-direct` before signing and after rollback. The firmware must
report a valid 20 MHz channel 1 without radar restrictions in the world
profile. The request stays passive even when active scanning is allowed.
Require `load.beacon.same_group`, `delivery=15`, completion and a match
except in the control. Check both cycles for confirmed stop, translation
off and dashboard restoration. Card 6 reads `THINKPAD BEACON` and
`CH 1 RX. OFFLINE`. The helper must report `clean`, `uplink_continuous`
and `uplink_after`. Verify that `pos-direct` is gone. The helper checks
link state and a carrier counter, without measuring Internet reachability.

To test a known-working client separately, close the first group. Run
the [invitation](wifi_invite.py) as the desktop user with Tk available.

```sh
uv run --no-project --with qrcode python -m bench.wifi_invite
```

Authorize group creation locally. Scan the one-time QR from the screen
and join within two minutes. The invitation passes a random passphrase
to the helper through a pipe. Do not save or publish the QR. Check
`authorized` on the owner's temporary interface. The group closes on
success after at least ten seconds, at timeout or on closing the window.
The phone may report no IP address or Internet and remember the expired
network. Forget it on the phone if needed. The owner checks port
authorization only. It does not identify the phone or prove that a
Predator station can join.

### Unassociated station

Use the same [Bluetooth session, USB dashboard and verified cache](#repeat-the-trials).
The ThinkPad group can be off. Run twice and check shutdown after each.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --station --progress
```

Version 47 [creates three resources](wifi_station.h) in the running
firmware and removes them in reverse order. First it sets up a 20 MHz
channel 1 PHY. Then it adds a managed station with a temporary local
address and no association. Finally it binds the station to the PHY.
There is no remote peer, data queue or request to transmit.
The trial requires the measured world profile and channel 1 flags
`0x34b`. The [command loop](wifi_phy.h) checks radio enable and DMA
state while waiting up to 200 ms for each reply. Both binding replies
must carry a four-byte zero status. The listener and station trials
suppress raw buffer reports and clear the receive pages after a
confirmed stop.

For the layouts see Linux v6.12 iwlwifi's [PHY command](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/phy-ctxt.h#L106-L136),
[station context](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/mac.h#L321-L351)
and [binding status check](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/binding.c#L21-L68).
The [firmware test](../tests/test_wifi_board.py) checks the pinned
image for command versions 2, 4 and 1 respectively. Capability 48
selects eight-byte channel information. Capability 39 is absent,
so the binding uses the 24-byte layout.

Require `load.station.passed`, six commands and six replies,
`bound=1`, `unbound=1` and no firmware or remapping errors.
Both calibration and runtime must report confirmed stop, translation
off and dashboard restoration. The report on card 6 reads
`STATION TESTED` and `6 REPLIES. OFFLINE`. See the
[two hardware results](results/WIFI-INIT.md#unassociated-station).

### Empty transmit queue

Use the [Bluetooth session and verified firmware](#repeat-the-trials).
The ThinkPad group can be off. Check the complete report after each run.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --aux --progress
```

This trial tests the [auxiliary queue](wifi_aux.h) separately from the
[unassociated station](#unassociated-station). It selects dynamic queue
allocation with command queue zero, enables queue one on FIFO 5, adds
the firmware's auxiliary station, disables the queue and removes the
station. There is no peer and no frame. The command queue uses entries
0 through 20 on its first page. The empty queue uses the other seven
zeroed descriptor pages and a read-only alias of the zero paging pad.
The alias completes the 256 entries without exposing more physical
memory. This layout is specific to the empty test. A working data path
will need separate space for live descriptors and frames.

The pinned image supports dynamic queue allocation, station types,
version 10 of the add command and version 1 of queue configuration.
Compare Linux v6.12 [initialization](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/fw.c#L1492-L1512),
[queue enable](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/sta.c#L973-L1006),
[queue disable](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/sta.c#L387-L438)
and the [command and reply layouts](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/tx.h#L921-L972).
Both queue commands must name queue 1, station 1 and traffic ID 8.
The [controller](wifi_load.py) requires matching echoes, station
status 1, five replies and no firmware or remapping errors. Check
`load.aux.passed`, inactive then active then inactive status, zero
read and write pointers at the active sample, confirmed reset,
translation off and dashboard restoration. See the [hardware record](results/WIFI-INIT.md#empty-transmit-queue).

### Direct association

Use one [ThinkPad group](#direct-thinkpad-group) for the entire test.
The Predator resets the radio after every attempt. The group stays up
across those resets so Linux can independently report changes in station
state. Stop the helper at the end to release the extra interface and
discard the unused group key.

On the measured pair in Israel, start the owner as follows.

```sh
pkexec --disable-internal-agent /usr/bin/python3 -I -S "$PWD/bench/wifi_direct.py" --session
```

Allow no other clients during the test. Wait for 2412 MHz and zero
stations. Use the [verified cache and Bluetooth session](#repeat-the-trials).
Check the first result before running the second command.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate --progress
```

The [controller](wifi_join.py) checks the local owner role, address,
name, interface index, channel width and regulatory settings before
signing and again after rollback. The signed trial carries public group
information and a random local address. Its Bluetooth delivery does
not provide confidentiality. Guest runs get an invalid invitation.
The [station](wifi_join.h) checks the firmware profile, radio enable
state and the owner's beacon on channel 1. It requires matching
addresses, name, interval, channel and RSN settings for CCMP and PSK.
These checks select the intended network. A beacon cannot prove identity.

The [trial](wifi_join_run.h) configures one peer and management queue 5.
It requests a 5 dBm limit and waits for the firmware to start an
association interval. The control leaves both pointers at zero and
continues receiving for 250 ms after confirming the beacon.
Run the active test only after the control passes. It submits one
Open System authentication request and, only on success, one
association request. Each needs its own firmware
completion and a reply addressed to this station. No application data,
keys or arbitrary frame input are involved. The trial clears receive
buffers and command scratch space after the device confirms its stop.

Check `load.join.passed`, both shutdowns and the restored dashboard.
The `auth` and `assoc` fields encode a received status plus one, with
zero for no reply. Successful association also requires a valid station
ID. Check the owner's separate counts for association and authorization.
The helper samples about four times a second and may miss short changes.
Type `stop` when finished and check cleanup and uplink continuity.
See the [hardware record](results/WIFI-INIT.md#direct-association).

The command layouts and sequence follow Linux v6.12 iwlwifi's
[power limit](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mac80211.c#L1477-L1529),
[management queue](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/sta.c#L1330-L1465),
[association interval](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/time-event.c#L649-L701),
[transmit command](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/tx.h#L224-L252)
and [PCIe descriptors](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/tx.c#L2170-L2231).

### A changed offer before authorization

The client has one transmit sequence for authorization. An identical
opening message counts as a duplicate. A different offer during the
unfinished exchange stops that attempt with station error 18 and
`wpa.error` 16. This says nothing about who sent it. It does not
replace an installed key. The dashboard can report **OFFER CHANGED**.

The host can make one fresh attempt. Require the same enrolled group,
a matching current program, a clean radio report, no authorization on
the owner, no confirmed third message, no key installation or application
work, cleared state, acknowledged stop, translation off and a restored
dashboard. Recheck the group before fresh calibration and at binding.
A completed attempt, an application timeout, a failed verification or
an unobserved shutdown cannot trigger this path. A second change ends
the job. `previous_association` contains the first cycle including its
calibration. The private job log marks `reassociate` before restarting.
The rate summaries still grade the older published program IDs.
A one-association measurement cannot include this pair of attempts.

| Command family | Earlier measured program | Current program |
|---|---:|---:|
| authorize, message | 66, 67 | 77, 78 |
| transfer, transfer-24, transfer-window | 68–70 | 79–81 |
| linked, resident | 71, 72 | 82, 83 |
| handbook, library | 73, 76 | 84, 85 |

All fit the existing banks. The old USB catalog reproduces its recorded
bodies. Only the current digest can enter a new paired job. The control
and unpaired association are unchanged. See the [tests and four guest
boots](results/WIFI-INIT.md#a-changed-offer-before-authorization).

### WPA2 authorization

**[Passed twice on hardware](results/WIFI-INIT.md#both-laptops-confirm-authorization).**
The [first attempt](results/WIFI-INIT.md#wpa2-authorization) lost
Bluetooth during calibration. On the next boot a control and four
attempts ran on the same group. The first two attempts rejected the
third message. Version 66 checked its RSN extension against the beacon
and completed the exchange twice. Card 6 showed `WPA2 AUTHORIZED`
and `TRIAL ENDED. OFFLINE`. A stale `RUNNING` card is only the last
known report.

Use the generation 13 USB boot on the measured pair in Israel. Start
from power-off if the [radio stop](#checking-the-dma-stop) is unknown
and the control link cannot be recovered. Reconnect Bluetooth and
[restore the firmware cache](#repeat-the-trials). Use the private
session file in both terminals. Pause the dashboard monitor and let
one command at a time use Bluetooth. Run the [association control](#direct-association)
on this setup before testing keys. No router, phone or network password
is needed.

In the first terminal start one group for the whole test session.
The command below can populate the dependency cache on first use.

```sh
uv run --no-project --with bleak==3.1.0 --with cryptography==46.0.5 python -m bench.wifi_pair --session "$session"
```

The [enrollment program](wifi_pair.c) runs before the Linux approval
prompt for the extra interface. Enter any administrator credentials
only in the local system dialog. Wait for enrollment status 1, the
owner's `ready_mhz` of 2412 and zero stations. Leave this terminal open.
In the second terminal run the control, verify that the queue stayed
idle and both cycles stopped, then run the authorization trial.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --authorize --progress
```

Check all of the following before repeating.

1. The calibration report must have `init.passed` true, 11 records,
   `init.stop.stopped` equal to 1 and no faults. The [continuation](wifi_init.c)
   uses version 63 for every calibration. Check for the acknowledged
   stop in the page 28 result itself.
2. The [station](wifi_join.py) must match the same local owner before
   and after the trial. Require `load.join.passed`, four transmit
   completions, both queue pointers at 4 and no radio or remapping
   error. In `load.join.wpa` require all four messages, the integrity
   checks, both key acknowledgements and cleanup. Version 66 requests
   a stop before returning page 36 even on failure.
3. Require `load.join.authorized` true. The controller checks the
   Linux port for the current random station only. The owner's
   sampled counts are supporting evidence and can miss short changes.
4. Both cycles must report `stop_confirmed`, `translation_off` and
   `restored`. Check the saved view, pin and mouse state. A successful
   trial still ends offline. No application data is exchanged.

With Bluetooth free again, type `stop` in the first terminal. Check
`clean`, `uplink_continuous`, `uplink_after` and a separate Predator
status 2 for slot erasure. Check the cache with `--limit 0` and
resume the monitor after verified shutdown. If the owner exited
without an erase confirmation, use the following command when the
same boot is reachable and no other trial is running.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_pair --session "$session" --forget
```

Erasing the slot does not stop DMA. A lost reply can leave the stop
or translation state unknown. Leave pages reserved, avoid another
cycle and follow the [shutdown guidance](#checking-the-dma-stop).

#### Session and radio checks

Bluetooth authenticates requests and replies but carries their content
in clear text. The [host](wifi_pair.py) and [Predator](wifi_x25519.h)
exchange ephemeral [X25519 public keys](https://www.rfc-editor.org/rfc/rfc7748#section-6.1).
[HKDF-SHA256](https://www.rfc-editor.org/rfc/rfc5869#section-2) uses the
shared secret, default salt and the label `POSITRON Wi-Fi group v1`
followed by the 24-byte group name and the host and Predator public keys
in that order. The ThinkPad passes the result to the [owner](wifi_direct.py)
through a private pipe. The temporary configuration and suppressed log
live in a private directory under `/run` until cleanup. The Predator
uses scratch page 437 outside the radio mappings. The trial checks
the name and a one-hour use limit. Expiration blocks use but does not
erase memory. The experiment cannot guarantee erasure of all copies.

The [station](wifi_wpa.h) supports only this group's WPA2 personal
profile with CCMP. It derives a fresh pairwise key for the
[four-way exchange](https://w1.fi/wpa_supplicant/devel/wpa_8c.html).
It checks the nonce, increasing replay counter, message integrity,
[AES key wrap](https://www.rfc-editor.org/rfc/rfc3394#section-2.2.2),
beacon security element and any RSN extension, group key and zero
starting receive counter. The [beacon check](wifi_join.h) rejects
duplicate or malformed extensions. The extension in message three
must match byte for byte, including whether it was present.
The [key commands](wifi_wpa_run.h) use the firmware's
[version 1 layout](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/sta.h#L355-L401).
The last reply requires successful pairwise and group acknowledgements.
No packet contents or keys go in the result. The prototype requires
RDRAND and AES-NI on the Predator. It has no rekey or roaming support.

### Application message and file transfer

These trials use the direct group on the measured laptops. Keep the
[WPA2 prerequisites and shutdown checks](#wpa2-authorization). Free the
Bluetooth connection for the controller. Start one group for the
whole test series in a separate terminal.

```sh
uv run --no-project --with bleak==3.1.0 --with cryptography==46.0.5 python -m bench.wifi_pair --session "$session" --echo
```

Wait for status 1, `ready_mhz` 2412, `echo` true and zero stations.
Keep this process running. Each command below runs calibration and
starts a fresh station. From `--authorize` onward the station program
requests a local stop before reporting. Check shutdown after every
command. A successful transfer ends offline too.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --authorize --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --message --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --transfer --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --transfer-24 --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --transfer-window --progress
```

1. The control must see the owner without transmitting. Both ends must
   then confirm WPA2 with the application counts still zero.
2. Require `load.join.passed` and five completed sends for the message.
   The owner's `messages.verified` and `messages.sent` must both increase
   by one. Require `message.verified` 72 on the Predator. The elapsed
   microseconds cover the fifth submission through the verified reply
   and completion. The host checks the current station's open port.
3. The transfer starts with a new challenge. Require `transfer.down` and
   `transfer.up` both 65535, `checked` and `confirmed` both 16384 and
   `clear` 1. The owner must have received all 16 parts and verified
   that the bytes and hash match. For each direction divide 16,000,000
   by the corresponding `down_us` or `up_us` for KiB/s. These are brief
   payload measurements. Measure setup and Bluetooth separately.
4. The fifth command repeats the same transfer with the
   [24 Mbps OFDM rate](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/rs.h)
   requested for returning the data blocks. Management, key setup and
   short requests still use 6 Mbps. The ThinkPad chooses its own rate.
   Neither command reports a measured physical layer rate.
5. The last command keeps that rate and queues up to three return blocks
   together. Require `transfer.largest` 3, a completion for every block
   and both final digests. Three separate 1,280-byte buffers share the
   idle loader page. Reuse them after the entire batch completes.
6. Require acknowledged stop, translation off, preserved dashboard
   state and zero faults in both cycles of each trial. Type `stop` in
   the owner terminal while Bluetooth is free. Confirm interface removal,
   uplink continuity and separate slot erasure. Reconnect over Bluetooth,
   check all 47 cache blocks with `--limit 0` and resume the monitor.

For a guest without a radio, use `--dashboard preload --accel kvm` or
`--dashboard preload --accel tcg` in place of `--session "$session"` in the
station commands. Leave the group off. The guest has no peer invitation.
All message and transfer fields must stay zero. Run the CPU tests with
`python3 -m unittest tests.test_wifi_direct tests.test_wifi_board`.
Recompute the medians from the [published run](results/WIFI-INIT.md#application-delivery)
with `python3 -m bench.wifi_rates`. It checks both laptops' reports and
the shutdown confirmations before counting a transfer. The combined
rate uses 32 KiB divided by the sum of the two times in each trial.

#### What crosses the link

The [owner](wifi_direct.py) opens a Linux [datagram socket](https://man7.org/linux/man-pages/man7/packet.7.html)
only for the [local experimental EtherType](https://www.iana.org/assignments/ieee-802-numbers)
`0x88B5` on its own group. Linux supplies the link headers. The endpoint
has no IP address, DHCP service, router, user file path or command input.
It answers one valid challenge per authorized station in the original
trial and up to eight in the [linked test](#eight-objects-on-one-association).
The controller still uses Bluetooth for releases and results.

The [station](wifi_message.h) uses a 32-byte random challenge. Its
72-byte request and reply each carry an eight-byte label, the challenge
and a full HMAC-SHA256 tag. The message key is HMAC-SHA256 of
`POSITRON Wi-Fi check v1`, group name, owner address and station
address, in order, under the temporary group key. The ordinary request
uses `POS1PING` and the test object request uses `POS1TEST`. Both
expect `POS1PONG`. The linked test uses `POS1FLOW` for each new object
and expects the same reply label. The owner requires a fresh challenge
on the same authorized station after the previous return was verified.
The receiver requires a verified CCMP reply and an exact match to the
expected authenticated response. It returns only
lengths, counters, status and timing.

The firmware handles CCMP. The [Linux transmit path](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/tx.c)
includes the IV in the header length. The [scheduler](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/tx.c)
accounts for the eight-byte authentication tag. See the [receive descriptor](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/rx.h)
and [receive path](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/rxmq.c)
for status, trailer and integrity handling.

The [transfer trial](wifi_transfer.h) derives a second HMAC key using
`POS1FILE` and this challenge. The ThinkPad generates 16 KiB. It sends
up to four missing 1 KiB chunks for each request. Each chunk tag covers
its direction, index, the whole digest and the chunk digest. The Predator
stages verified parts on scratch pages 44–47 outside DMA. The measured
calibration fits below them. Only a complete SHA-256 match permits the
[return trip](wifi_transfer_run.h). The owner compares the returned
bytes, recomputes the digest and signs a receipt with its received bitmap.
The station can poll again or repeat a missing part with a fresh packet
number. The single-object trial ends at 32 total sends or the
association deadline.
A missing reply never authorizes reuse of a busy transmit buffer.

These tests exercise a disposable group with one intended peer. They
cannot install a release or modify a user file. The keys come from the
same enrollment as the Wi-Fi group. Establish independent confidential
application sessions before carrying private objects. The experiment
does not keep the radio running between commands.

### Eight objects on one association

Use the [dedicated USB procedure](#starting-from-the-dedicated-usb)
to verify the cache first. Open one [paired group with the echo service](#application-message-and-file-transfer)
on the ThinkPad. On the Predator leave the dashboard in focus.
Keep the operator terminal open for the whole series. In the second
terminal run the following commands one at a time, checking the saved
result before continuing.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --authorize --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --linked --progress
```

1. Check the same channel, control, authorization, calibration and
   shutdown results as for the single-object test. Require the control
   to leave both queue pointers at zero. The second command should open
   the station port with no application traffic.
2. The third command uses [version 82](wifi_linked.h). Require stage 10,
   eight completions and all transmit completions on the same station.
   The ThinkPad should report one new flow with eight verified objects.
   Each object needs its own challenge, a full download, a checked
   return and a matching receipt. The series pauses for 100 ms after
   the fourth receipt. Time triples on page 41 are challenge, download
   and return in microseconds. Page 40 describes the final object.
3. Require the radio stop, translation off and restored dashboard for
   both cycles. Repeat the third command for another association.
   Type `stop` in the owner terminal when Bluetooth is free. Confirm
   interface removal, uplink continuity and Predator erasure status 2.
   Recheck the cache and dashboard after disconnect.

Version 71 used the ordinary signed upload on the first preloaded receiver.
The current program requires a full upload on that stick. The station submits
at most 224 commands across seven descriptor pages and posts at most
504 receive entries. It waits up to 250 ms for each data exchange.
After 2.6 seconds from station setup it stops submitting data and
allows the outstanding exchange to finish or time out. The log omits
object contents and network identifiers. The dashboard cannot process
local typing during the synchronous station call. The trial
ends offline even after eight successes.

Recompute the [physical measurements](results/WIFI-INIT.md#eight-objects-on-one-association)
with `python3 -m bench.wifi_rates bench/results/x86-touch/wifi-linked-physical.json`.
The series rate includes all eight challenges and the pause. The peak
rates cover one directional 16 KiB transfer at a time.

Rehearse without a radio with `python3 -m bench.wifi_load --linked --dashboard preload --accel kvm --progress`
and repeat with `--accel tcg`. Run `python3 -m unittest tests.test_wifi_linked tests.test_wifi_board tests.test_wifi_direct`
to check the peer, report validation and native queue boundaries.

### Resident station

This test keeps a single Predator association with the ThinkPad across
independent Bluetooth commands. Version 83 runs in the second bank
alongside the generation 13 dashboard. It still exchanges generated
16 KiB objects with the paired echo service. Each object has a fresh
challenge, digest check on the Predator, byte comparison on the
ThinkPad and authenticated receipt. There is no router, Internet
service, file installation or general IP interface here.

1. Follow [USB startup](#starting-from-the-dedicated-usb) and require
   receiver `cf3a065ffea101b1`, `48ea6955d938761f` or the original
   `9cdcf5a976972603`, generation 13 and 47 matching blocks
   to check the new USB staging path.
   Open [one echo group](#application-message-and-file-transfer) on the
   ThinkPad. Wait for the group and keep that terminal open.
2. From a second terminal run the [control and authorization](#eight-objects-on-one-association).
   Require zero transmissions in the control, authorization on both
   laptops and clean shutdown on both runs. Keep the dashboard in focus
   during setup and shutdown. Then run the station.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --resident --progress
```

3. The controller requests one object, posts a Wi-Fi edit and requests
   64 more. It leaves the station idle for 21 seconds before requesting
   one last object on the same association. Require stage 11, three
   commands and 66 matching receipts on both laptops. Require completed
   transmit and receive ring wraps, advancing dashboard windows, no
   device faults and an acknowledged stop with translation off. Check
   `load.join.passed` even if the controller exits normally. On the
   [installed stick](results/DISPLAYS.md#resident-station-on-usb),
   expect `load.staging` to be `full` and both `load.bytes` and
   `load.upload_bytes` to be 29,496. The earlier version 72 needed
   only 352 bytes when the receiver held that exact program.
4. For operator-selected batches, add `--interactive`. At the prompt
   use `send 1` through `send 64`, `status` and `stop`. With `--progress`
   the [input command](#timing-and-local-input) is also available. Status reads
   never start a transfer. A batch completes or fails before the next
   command. The group enrollment expires after one hour. The station
   will accept at most 4,096 objects. Stop the station before closing
   its terminal. Then type `stop` at the owner terminal. Confirm group
   cleanup, uplink continuity and erasure status 2. Finally reconnect
   and verify the firmware cache and dashboard.
5. Ctrl+Alt+Del takes local control. Bluetooth disconnect also cancels
   the companion. Both request a local stop. If the operator misses
   the result, verify the stop before releasing any memory. The
   [off switch](#checking-the-dma-stop) refuses an unconfirmed stop.
   The last card is a time-stamped report, which can be stale.

To repeat the longer measurement, start this command while the owner
is still running. Enter `status`, then `send 64` ten times, waiting
for a new prompt after each batch. Finish with `send 1`, `status`
and `stop`. Check that the final status shows 641 completed objects
before stopping the owner. The command writes progress to stderr and
the full result to stdout after shutdown.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --resident --interactive --progress
```

The [station](wifi_service.h) reuses a 256-slot transmit ring and a
512-entry receive ring. [Two groups of eight](wifi_receive.h) alternate
so the radio can still receive while the driver replenishes a group.
One turn checks at most eight receive buffers
and submits at most one group of three blocks. An incomplete receipt
can request missing blocks. A missing transmit completion ends the
test without reusing the buffer. The [operator](wifi_service.py)
writes action 32768 with a two-byte little-endian object count.
Page 41 contains 24 counters and status words. Pages 42–49 contain up
to eight timing triples each for the latest batch. Page 50 reports
the MAC update and expiry of the initial association interval. Page 51
reports the checked firmware copy and counts pages and bytes that
changed in the paging area. Page 52 gives the beacon count, transmit
completions, successes, retry count, last index, status, next sequence,
unconfirmed transmissions and repeated challenges. A zero status
requires an exact completion before buffer reuse and independent
verification of delivery. Page 27 stops the radio and records the state.
The second bank cannot be confirmed or replaced while it serves the dashboard.

The ring layout follows Linux v6.12 iwlwifi's
[receive credits](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/rx.c#L1419-L1423)
and [transmit handling](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/tx.c#L1915-L1959).
The [time event](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/time-event.h#L189)
uses 1,024 microsecond units. A station that differs from the catalog
uses a full signed upload.

To check the station without a physical radio, run the following.

```sh
python3 -m unittest tests.test_wifi_service tests.test_wifi_startup tests.test_wifi_board tests.test_wifi_direct tests.test_wifi_linked
python3 -m bench.wifi_load --resident --dashboard preload --accel kvm --progress
python3 -m bench.wifi_load --resident --dashboard preload --accel tcg --progress
python3 -m bench.wifi_rates bench/results/x86-touch/wifi-service-physical.json
python3 -m bench.wifi_rates bench/results/x86-touch/wifi-station-usb-physical.json
```

The [USB guest runs](results/x86-touch/wifi-station-usb-guests.json)
and [earlier full upload](results/x86-touch/wifi-service-guests.json)
check that the station remains idle without its radio. The [companion test](results/DISPLAYS.md#dashboard-with-a-companion)
checks local input and cancellation on both accelerators. The
[in-memory test](../tests/test_wifi_service.py) runs the real station,
controller and echo endpoint with a simulated association, clock,
queues, dashboard windows and device replies. Only the
[physical runs](results/WIFI-INIT.md#usb-station-on-the-predator) measure the radio.

For the experimental notebook, run `python3 -m bench.notebook_service`.
The [generation 17 guests](results/WORKSPACE.md#sharing-the-notebook-with-a-background-service)
run the resident and library programs alongside the editor with
transmission disabled. The editor uses reports 11 and 12. The station
keeps 24 and above. The older board and firmware cache releases cannot
start on that generation. The physical commands still require the
generation 13 receiver.

### Timing and local input

For the [USB measurements](results/WIFI-INIT.md#usb-station-on-the-predator)
start the group, control and authorization as above. Time three
automatic runs separately. Start the clock just before launching the
command. Read each flushed progress line as it arrives. For example,
save this script outside the checkout and pass the usual `uv run`
command and its arguments after the script name. Keep stdout and
stderr separate. The script prints elapsed milliseconds and progress
labels to stderr and leaves the controller's JSON on stdout.

```python
import json
import subprocess
import sys
import time

start = time.monotonic_ns()
with subprocess.Popen(sys.argv[1:], stderr=subprocess.PIPE) as process:
    for line in process.stderr:
        ms = (time.monotonic_ns() - start) / 1e6
        if line.startswith(b"{"):
            print(round(ms, 3), next(iter(json.loads(line))), file=sys.stderr, flush=True)
        else:
            sys.stderr.buffer.write(line)
    code = process.wait()
    print(round((time.monotonic_ns() - start) / 1e6, 3), "exit", code, file=sys.stderr)
    sys.exit(code)
```

Compare the first `station` and `batch` lines only for automatic runs.
The first batch contains one object. Include the five calibration
uploads and four runtime uploads in the staging total. Keep the
startup clock separate from the station's internal batch timer and
the time to boot, provision and open the group.

**To check local input**, start the interactive command above with
`--progress`. Have the person at the Predator leave the hardware map
open and watch the Wi-Fi tile. At the ThinkPad prompt enter `input`
once. The controller checks that the map is active and there is room
for ten more batches of 64 objects. The test then works as follows.

1. On **TAB TWICE + TOUCHPAD**, press Tab twice to visit the performance
   screen and return to the map. Move a finger on the touchpad. Repeat
   while the cue is on screen.
2. On **INPUT DONE**, stop. Press **6** to see view switches, taps
   and physical touchpad clicks during the sampled intervals. Raw
   touchpad reports continue on an unattended machine. They remain in
   the log and give no count of finger movements. If the
   display says **NO PAIRED READINGS**, the controller could not measure
   activity between two samples. Zero observed changes is a separate result.
3. The station is still open. Enter `status` on the ThinkPad to confirm
   640 more receipts, then enter `stop`. A command queued during the
   check ends the sequence after the current batch. In that case expect
   fewer receipts. Stop the group and verify cleanup as above.

The controller never selects a view. If the person switches to local
typing, the controller cannot overwrite that screen. A missed end
edit or a disconnected operator can leave an old time-stamped cue on
the map. Check the ThinkPad's `input_result` and station status if unsure.
When comparing the dashboard before and after a run, the controller
allows one edit for each confirmed cue and each confirmed first reply.
An unsent closing cue earns no allowance. Extra edits, view switches
and pin changes still appear in `dashboard_changes` if the final state
differs. Use `python3 -m unittest tests.test_wifi_startup.LocalCheck`
to check the comparison with a missing cue and unrelated edits.

The [cue checks](results/DISPLAYS.md#wi-fi-input-cues) ran in QEMU.
To reproduce the exact earlier hardware sequence without the cues,
use `status`, `send 1`, 24 separate `send 64` commands, `status` and
`stop`. Signal the person at the first `input_sample` line. Expect 1,537
receipts on that run.

With these two options the controller reads dashboard pages 19 and 18
between reads of station page 41. Only readings bracketed by the
same busy command appear in `input_samples`. No text, coordinates or
contact data enter the log. The [counter check](wifi_input.py) compares
consecutive samples inside the same batch only when another object
finished between them. It never counts input during the pauses between
commands. Each page remembers its latest native draw time. A single
switch with one changed time identifies a redraw. These measurements
cannot establish end-to-end input latency.

### One handbook, one receipt

The [operator](wifi_handbook.py) builds a standard tar archive of
20 committed guides and a short keyboard reference. It fixes the
timestamps and file order, then pads the archive to 1,048,576 bytes.
Both commands use the same Git HEAD. Keep that commit unchanged until
the owner stops. Only the unprivileged process reads the fixed list of
Git blobs. The [group helper](wifi_direct.py) gets the bytes through
a pipe. It takes no file name from the station.

After staging documentation, run `python3 -m bench.wifi_handbook --staged`
before committing. This offline check packs both volumes from one Git
index snapshot. It includes tar headers, end markers and 10,240-byte
record padding. The largest tar that fits is 1,044,480 bytes. Omit
`--staged` to check HEAD. New snapshots carry the [chapter lists](handbook.json).
The main volume includes the [operating guide](../GUIDE.md) and the
autonomy guide. The reference carries the full design. Snapshots before
the lists were introduced retain their original order and contents.

Use the [USB dashboard](#starting-from-the-dedicated-usb), the usual
private Bluetooth session and the [group prerequisites](#resident-station).
Check the cache first. In the first terminal start the owner and
wait for enrollment status 1 and `ready_mhz` 2412.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0 --progress
uv run --offline --no-project --with bleak==3.1.0 --with cryptography==46.0.5 python -m bench.wifi_pair --session "$session" --handbook --drop-first
```

In a second terminal run these in order. Confirm the stop, cleared
translation and restored firmware after each cycle. If the stop is
unconfirmed, follow [the stop check](#checking-the-dma-stop) before
using the radio again.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --authorize --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --handbook --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --handbook --progress
```

1. Require zero station transmissions in the control and an open
   authorized port in the second run.
2. In the first handbook run require 64 complete windows, 1,024 blocks
   and one publication. The owner drops the first authenticated receipt
   before delivering it to the application or acknowledging it. Allow
   750 ms for the acknowledgement. Compare the fingerprint read over
   Bluetooth before the retry with the one accepted by the ThinkPad.
   The retry should add just one transmit completion.
3. The next run normally needs one receipt send. Both runs must return
   the five expected 128-byte samples, including the first shortcut.
   The dashboard can display that shortcut while the station is open.
4. Finish any further checks in this group, then enter `stop` in the
   owner terminal. Require a clean exit, continuous uplink, removal of
   the temporary interface and directory, and erasure status 2. Check
   the cache again with the first command above. Reconnect and check
   generation 13 with no trial or staged bytes.

The [station](wifi_handbook_run.h) accepts one operation on action
32768. Its 64 bytes are a random 32-byte ID followed by the expected
SHA-256. A [read](wifi_handbook.h) carries a 16-bit presence mask for
one 16 KiB window. The owner sends up to four missing 1 KiB blocks.
The station bounds the download to 384 requests and 20 seconds. The
receipt contains the operation ID, digest, byte count, commit number
and an authentication tag. Its bytes stay the same on a retry. A new
Wi-Fi packet number protects each transmission. A matching action
after success returns without sending again. A conflicting action
fails. Page 53 is the cached receipt. Page 54 gives counters. Pages
64 through 8255 expose the committed archive while idle. Closing the
station ends read access and a confirmed stop restores the borrowed
firmware pages. The data is public, volatile and never executed.

Rehearse and replay with these commands.

```sh
python3 -m unittest tests.test_wifi_handbook tests.test_wifi_startup
python3 -m bench.wifi_load --handbook --dashboard preload --accel kvm --progress
python3 -m bench.wifi_load --handbook --dashboard preload --accel tcg --progress
python3 -m bench.wifi_rates bench/results/x86-touch/wifi-handbook-physical.json
```

The [guest runs](results/x86-touch/wifi-handbook-guests.json) exercise
the full signed upload and idle path without a radio. The
[in-memory tests](../tests/test_wifi_handbook.py) use simulated queues
and the actual C station and Python peer. They check byte-for-byte
readback, a missing block, a wrong digest, partial cancellation and
duplicate requests. Neither test measures radio speed.

### Several guides on one association

Use version 85 to fetch up to 64 guides on one connection. The
[handbook](#one-handbook-one-receipt) and the operator reference are
different public 1 MiB tar archives. The reference covers the dashboard,
control protocol, operator and experiments. Their opening lines give
different keyboard shortcuts. The Predator has one volatile slot. A
second request replaces the first guide, even when the names match.
Nothing is installed. The ThinkPad group can remain open across runs.

Use the [USB dashboard and group prerequisites](#resident-station).
The installed catalog can remain in place. Both ThinkPad
processes must use the same Git commit. Leave HEAD in place until
the group closes. A new run packs the guides at the current commit.
To rebuild the archived payloads offline, use `wifi_library.catalog`
with the recorded 40-character revision. The controller prepares both
archives before starting the radio. The isolated group helper reads
the two fixed-size buffers from its pipe. There is no path argument.
The `uv` examples assume Bleak is cached. If the offline lookup fails,
check the dependencies once before enrollment with
`uv run --no-project --with bleak==3.1.0 --with dbus-fast==5.2.0 --with cryptography==46.0.5 python -c 'import bleak, dbus_fast, cryptography'`
on the Linux host.

In the owner terminal, check the cache and start the group once.
Require 47 matches, a verified whole image, enrollment status 1 and
`ready_mhz` 2412 with `echo` true. Leave this terminal open throughout
the measurements. The optional `--drop-first` discards one authenticated
receipt in the entire group, before application delivery.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_cache --session "$session" --limit 0 --progress
uv run --offline --no-project --with bleak==3.1.0 --with cryptography==46.0.5 python -m bench.wifi_pair --session "$session" --library --drop-first
```

Use a second terminal for the station. Run these commands separately.
Check that each cycle reports a confirmed stop, translation off and
restoration before proceeding. On an unconfirmed stop follow
[the stop check](#checking-the-dma-stop). Require zero transmissions
in the control and authorization on both laptops in the next run.

```sh
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --associate-control --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --authorize --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --library --progress
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --library --interactive --progress
```

1. The automatic run asks for the handbook, the reference, then the
   handbook again after 21 seconds idle. Require one station opening,
   three completed operations, three independent receipt fingerprints
   and no new station transmission during the pause. The deliberate
   drop should add one receipt send and no new download.
2. In the interactive run enter `handbook`, `reference` or `status` at
   the `ready` prompt. Repeat in any order. Status reads issue no guide
   request. Enter `stop` to finish. EOF, an empty line and the 64th
   completed request also end the session. The radio stays under the
   station's control between prompts, subject to the one-hour enrollment.
3. Verify `load.join.passed`, the three service counters `requested`,
   `completed` and `commands`, and the owner's `libraries` counts.
   Each delivery requires 1,024 distinct blocks and one publication.
   Match its volume, serial, SHA-256 and receipt fingerprint to the
   owner's `handbooks` entry. Among the three service counters only
   `commands` increases on a receipt retry. A local publication can
   increase `completed` even if the owner never receives its receipt.
   Count confirmed deliveries using the paired reports.
   With `--progress` the dashboard reports the active link and the
   shortcut read from each verified guide when the dashboard has focus.
4. When all runs are complete, enter `stop` in the owner terminal.
   Check uplink continuity, group cleanup and erasure status 2.
   Repeat the cache check and reconnect to the same generation and
   digest with no pending trial or staged upload.

To repeat the two idle measurements, alternate `handbook` and
`reference` for eleven requests, starting with `handbook`. Enter `status`
after requests 2 and 6. Wait a minute with no pending request, enter
`status` again and continue. After 11 enter `status` and `stop`.
Repeat without `--progress` on the station command. The full digest,
receipt, five samples and shutdown checks still run. Keep the group
open. A finite input file can also supply a new request at each prompt.
A controller can keep the input pipe open and send several lines at
once. Only one request runs at a time. While waiting for a complete
line the operator continues polling station status.

```sh
printf 'handbook\nreference\n%.0s' {1..32} |
  uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --library --interactive --progress

# After checking both stops, run the same requests without live edits.
printf 'handbook\nreference\n%.0s' {1..32} |
  uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --library --interactive
```

For each `delivered` line, `commit_us` is station time through the
whole-file check. `receipt_ms` is controller time from the request to
the confirmed Bluetooth receipt read, including any retry. `ready_ms`
also includes the five 128-byte readbacks, report reads and any live
dashboard edit. These intervals exclude human think time and console
polling. For startup use the [controller clock](#timing-and-local-input)
from launch to the first `handbook` event. Separate the first delivery
on each association from subsequent requests. For the sustained rate,
time the first `request` through the last `delivered` line. Include all
pauses in that interval. An exit code of zero can also mean that the
program successfully reported a failed trial. Check `load.join.passed`,
the requested and completed counts, and the two shutdown reports.

Recompute the [hardware observations](results/x86-touch/wifi-library-physical.json)
offline. The first long run ended with a reply timeout on request 61.
The checker accounts for each failed request separately. The archived
version 74 used a single receipt retry. Versions 75 and 76 allow two retries
with the same ID. A new owner can also repeat an opening reply twice
until the first read. Each guide keeps the original 20-second download
limit. Version 76 waits up to 2.2 s for the group beacon. A stage 3
error 5 with zero transmissions means discovery timed out. Confirm
the stops and check the group before a fresh station start. The
[two full runs](results/WIFI-INIT.md#a-full-run-with-live-dashboard-updates)
reached 64 confirmed guides each. The report shows minimum, median
and nearest-rank 95th percentile times for confirmed follow-ups.
`opening_ms` covers the small Wi-Fi challenge and reply before the
blocks. `dashboard_ack_ms` covers just the edit acknowledgement and
uses only the follow-ups with an edit. Omit `--summary` to see each
delivery.

```sh
python3 -m bench.wifi_rates --summary bench/results/x86-touch/wifi-library-physical.json
```

Action 32768 still carries 64 bytes. The first 32 now contain a
little-endian serial beginning at one, a volume byte (0 for the handbook
and 1 for the reference) and 27 random bytes. The last 32 contain the
expected SHA-256. Both peers require the next serial. The current ID
and digest can be repeated to recover the same receipt. A missing
acknowledgement prevents the next guide from replacing it. The
[station](wifi_handbook_run.h) hides the previous data and receipt
during replacement. The controller snapshots the counters before
reusing the slot. The radio queues and packet numbers continue across
requests. A failed replacement exposes neither archive.

Run the [native simulation](../tests/test_wifi_library.py) and
[guest checks](results/WIFI-INIT.md#several-guides-on-one-association)
without a physical session.

```sh
python3 -m unittest tests.test_wifi_library tests.test_wifi_handbook tests.test_wifi_service
python3 -m unittest tests.test_wifi_library_records
python3 -m bench.wifi_load --library --dashboard preload --accel kvm --progress
python3 -m bench.wifi_load --library --dashboard preload --accel tcg --progress
```

### Timing the dashboard checks

The [comparison](wifi_edit.py) uses the existing signed station and
generation 13 dashboard. The controller changes only the reads around
the display update. For the isolated test, the station has no peer
binding. The test checks that the loader stays at stage 0, alternates
the two paths for twelve edits and restores the dashboard. On the
Predator it also checks translation off before and after the test.
No Wi-Fi group is needed.

```sh
python3 -m bench.wifi_edit --dashboard preload --accel kvm
python3 -m bench.wifi_edit --dashboard preload --accel tcg
uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_edit --session "$session"
```

Each isolated edit reads the receiver identity on both sides. In the
live test, the [companion writer](../protocols/progress.md#repeated-edits-with-a-companion)
can reuse the identity it checked on the opening card for the duration
of that connection. The active station and foreground checks still run
twice on every edit.

For the live test follow [the library procedure](#several-guides-on-one-association).
Use the owner command without `--drop-first`. Leave the group open after
the silent and authorization controls. Send the following in Bash with
the dashboard in focus. Avoid switching to local typing during timing
comparisons. The first command uses full, compact, compact and full
checks in that order for each four guides. The second uses the default
writer for an entire session. Check both radio stops before continuing.

```sh
printf 'handbook\nreference\n%.0s' {1..12} |
  uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --library --interactive --progress --compare-edits

printf 'handbook\nreference\n%.0s' {1..32} |
  uv run --offline --no-project --with bleak==3.1.0 python -m bench.wifi_load --session "$session" --library --interactive --progress
```

Stop the owner once all tests are done. Verify erasure, firmware cache
and reconnection as in the library procedure. The optional
`after_receipt.calls` array records operation number, page and elapsed
microseconds for each call after the final receipt. It excludes the
request and response bodies. The five archive reads and two reports
come first. A full dashboard edit then takes 19 calls and a subsequent
compact edit takes 11. The [measurements](results/WIFI-INIT.md#fewer-bluetooth-reads-per-guide)
separate those intervals from the time spent receiving the payload.

```sh
python3 -m bench.wifi_rates --summary bench/results/x86-touch/wifi-edit-live.json
python3 -m unittest tests.test_wifi_edit tests.test_wifi_library tests.test_wifi_library_records
```
