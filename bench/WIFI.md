# Predator Wi-Fi initialization

See the [driver roadmap](../gate/x86/ROADMAP.md#the-first-fast-link)
for the direct peer test, firmware delivery, recovery and bandwidth
targets. The [live inventory](results/X86-BLE.md#predator-driver-inventory)
rechecked the PCI identity and found the DMAR table on the Predator.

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
* Call `wifi_step` periodically with `TICK` and monotonic milliseconds,
  even without interrupts. Five seconds per operation and two seconds
  for ALIVE are the deadlines. Unrelated RX packets cannot postpone them.
  An error stops the sequencer. A timeout alone cannot stop hardware DMA.

## Before a physical test

The next driver must independently establish device ownership, isolate
DMA, prepare receive buffers, release the firmware CPU, order register
access and acknowledge real completion events. It must quiesce the device
and drain stale events before reusing memory on any exit. Demonstrate
recovery while Bluetooth and local takeover remain available. The first
physical result to collect is a bounded INIT attempt with the actual
ALIVE status or a recorded failure. The model supplies no evidence of
radio operation, Wi-Fi bandwidth or connectivity.
