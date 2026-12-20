# Predator INIT and runtime, 17–20 December 2026

Offline on Windows 11 x64 with Clang and LLD 21.1.8 (LLVM MinGW
20251216) and CPython 3.13.6. The installed Windows adapter stayed up.
No radio, Bluetooth link, QEMU guest or signing key participated in the
replay. See the [physical procedure](../WIFI.md#continuing-init).

## Build

The generation 13 predecessor has 3,740 resident lines. All five
programs compiled through `bench.wifi_board.template` with their pinned
headers. Bytes below include the header and exclude the signature.

| Program | Version | Bytes | Lines during handoff |
|---|---:|---:|---:|
| Guard | 20 | 1,808 | 3,854 |
| Ring | 30 | 2,648 | 3,953 |
| Loader and version read | 31 | 3,908 | 4,000 |
| Settings and calibration | 34 | 3,544 | 3,968 |
| Shutdown | 28 | 1,896 | 3,904 |

To check the current header from the repository root with the receiver
toolchain, set `CLANG` and `LLD_LINK` to the compiler and COFF linker
executables if needed. Run this in Python. The example uses the new
storage layout in version 39. Use commit `4e2ee71` and version 34 for
the original replay.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from bench import wifi_programs
from tools import touch_observer

prior = dict(generation=13, digest=touch_observer.BACKLIGHT_BUILDS[13])
with TemporaryDirectory() as tmp:
    raw, meta = wifi_programs.continuation("settings").build(Path(tmp), prior)
    print(len(raw), meta)
```

## Queue replay

```sh
clang -O2 -Wall -Wextra -Werror -Igate/x86 tests/native/wifi_init.c -o build/check-init.exe
./build/check-init.exe
python -m unittest tests.test_wifi_board tests.test_wifi_alive
```

The [native replay](../../tests/native/wifi_init.c) exited zero.
It sets up synthetic pages after the initial handoff, checks command
and descriptor bytes in slots 1–4 and drains replies through position
14. The synthetic calibration contains four records totaling 24 bytes
with headers. Cases include a notification before acknowledgement,
eight-buffer reuse, an invalid buffer ID, a wrong sequence, malformed
sizes, exhausted storage, RF disable, a remapping fault, timeout and
an unconfirmed DMA stop. The failure cases check that the program
neither repeats a timed-out command nor releases unconfirmed pages.

For the Python tests, `POSITRON_WIFI_FIRMWARE` pointed to a local directory
containing the [pinned image](../wifi_probe.py). The checks covered the
image digest, section offsets and both calibration inputs. 51 tests passed.
Seven skipped because the older tests require an x86_64 host with
`cc` under that name. The new C replay ran separately as shown above.

The simulated results leave the real adapter's reply lengths, RF state,
refill timing, calibration group count, radio behavior across a dashboard
handoff and subsequent shutdown unverified. No runtime image, beacon,
association or application traffic was tested.

## Receiver compatibility

On 18 December the ThinkPad ran [four guest checks](x86-touch/wifi-init-guests.json)
using the original receiver and generation 13. Both modes in KVM and
TCG restored the dashboard and turned translation off. Each published
two Wi-Fi card edits with zero retries. The guests had no Intel radio.
Each recorded zero INIT steps and `passed=false`. Only the shutdown and
display paths ran to completion. Those four runs used only QEMU.

The [current Predator boot](DISPLAYS.md#dashboard-on-the-predator)
and these guests share a dashboard digest. Their receivers differ.
The [original](x86-touch/physical13.json) costs 3,740 resident lines.
The [USB build](x86-touch/dashboard-boot.json) costs 3,994 with the
additional driver and startup code. Adding the same 260 lines for the
loader and version read raised the latter to 4,254 before adding the runtime branch. The 4,000-line
limit counts source code across the handoff. These figures say nothing
about free memory. The [trial runner](../wifi_board.py) checks the
receiver identity before accepting a dashboard for native Wi-Fi work.

Repeat with the pinned receiver toolchain, KVM, TCG and OVMF.

```sh
python3 -m tools.kloc --root gate/x86 --stage stage2
python3 -m unittest tests.test_wifi_board tests.test_wifi_alive tests.test_touch_startup
for accel in kvm tcg; do
  python3 -m bench.wifi_load --accel "$accel" --settings --progress
  python3 -m bench.wifi_load --accel "$accel" --calibrate --progress
done
```


## Generation 13 from USB

The same receiver and dashboard as the [physical display check](DISPLAYS.md#dashboard-on-the-predator)
ran the signed candidates. The locally rebuilt boot image matched the
recorded SHA-256. The boot builder compares the receiver layout, including
the scratch base, PCI accessor and firmware hash routine. The Wi-Fi runner
checks the receiver ID and confirmed dashboard digest on entry and on
return. The boot receiver accepts only the measured generation 13 in this
runner. Generation 12 remains available with the original receiver.

That USB build used 3,994 resident lines. For Wi-Fi experiments the
controller records each source total even when it exceeds 4,000. The
count includes conditional code in the shared loader source. The INIT
loader still produces the same signed header. The 32 KiB bank, firmware
digest, signed release check and automatic rollback remain in force.

| USB trial | Version | Handoff lines |
|---|---:|---:|
| Board | 14 | 4,143 |
| Cache | 15 | 4,065 |
| Guard | 20 | 4,108 |
| Ring | 30 | 4,207 |
| INIT and version read | 31 | 4,441 |
| Runtime startup | 35 | 4,364 |
| Runtime with paging | 38 | 4,473 |
| Settings and earlier calibration | 39 | 4,255 |
| Runtime with paging and PHY | 40 | 4,815 |
| Runtime with coexistence and profile read | 41 | 4,844 |
| Passive router beacon | 45 | 4,926 |
| Passive ThinkPad beacon | 46 | 4,926 |
| Unassociated station | 47 | 4,894 |
| Empty auxiliary queue | 50 | 4,900 |
| Direct association | 60 | 5,346 |
| Group enrollment and erase | 61 | 4,284 |
| Calibration with local stop | 63 | 4,255 |
| WPA2 authorization | 66 | 5,639 |
| Authenticated message | 67 | 5,741 |
| 16 KiB transfer | 68, 69, 70 | 5,932 |
| Shutdown | 28 | 4,158 |

Counts above use the final source tree. The [hardware reports](x86-touch/wifi-boot-physical.json)
give each count at the time of that run. Edits to conditional code
can change the count without changing a given binary. The two PHY
runs used version 39 for INIT records and 40 for runtime configuration.

Use commit `6201ada` for the [earlier receiver in guests](x86-touch/wifi-boot-guests.json).
The same commands exercise the [Bluetooth pairing build](x86-touch/wifi-pairing-guests.json)
with the current checkout. Use the ThinkPad toolchain and the pinned Intel
file installed. In a guest `screen_checked` includes changing the view
and checking the selected device after the trial.

```sh
for accel in kvm tcg; do
  python3 -m bench.wifi_cache --dashboard boot --accel "$accel" --limit 2 --progress
  python3 -m bench.wifi_pair --dashboard boot --accel "$accel"
  python3 -m bench.wifi_pair --dashboard boot --accel "$accel" --forget
  for mode in no-kick command settings calibrate runtime paging phy profile beacon-control beacon direct-control direct station aux associate-control associate authorize message transfer transfer-24 transfer-window; do
    python3 -m bench.wifi_load --dashboard boot --accel "$accel" --"$mode" --progress
  done
done
```

The Predator started with zero matching blocks. All 47 blocks arrived in
333.331 seconds with no retries. The Predator checked each digest and
then the SHA-256 of all 1,519,568 bytes. The board reported 34 USB pages,
two remapping units, two reserved regions and translation off. The radio
and USB controller both use unit 2. The control left the command write
pointer at zero and received no reply in 200 ms. Advancing the pointer
returned version 0x1135 in 69 µs.

## Physical results on 18 December

The [13 physical runs](x86-touch/wifi-boot-physical.json) include six
two-cycle tests, for 19 starts and stops. Reproduce the current sequence
with the [control and command](../WIFI.md#repeat-the-trials), then
[settings and calibration](../WIFI.md#continuing-init), [runtime](../WIFI.md#runtime-startup),
[paging](../WIFI.md#runtime-paging) and [PHY setup](../WIFI.md#applying-calibration)
on the same boot. Each radio run reports two dashboard edits. These
are signed reports from the Predator and controller. No external
receiver observed radio activity.

| What changed | What the Predator reported |
|---|---|
| Settings | Both antenna masks were 3. The 512-byte regulatory read had bits 0–12 set in both stored 2.4 GHz masks. |
| Original 16 KiB log, version 34 | The eighth calibration message was 3,092 bytes with only 904 bytes left. Seven records were saved before error 6. |
| 56 KiB log, version 36 | INIT completed twice with ten records and 24,732 bytes. Type 4 was absent. |
| Sixteen receive buffers, version 37 | Two runs returned ten records and one returned eleven. More buffers did not ensure a complete result. |
| Eight buffers and the full frame parser, version 39 | Four out of four returned eleven records and 24,748 bytes, covering types 1, 2, 4 and 5. Three runs had a second frame in one buffer. |
| Runtime firmware | All six starts reported ALIVE, with LMAC table 0x00813a30. The INIT table had been 0x0046f3e0. |
| Paging | Five matched replies. The last two took 21,853 µs each. |
| Applying calibration | Two runs sent and received 13 commands and replies each. Both replayed 24,748 bytes. No channel was selected. |

The ten-record reports carried TX power groups 0–7 but no PAPD group.
Two exploratory runs proceeded from that specific INIT completion to
runtime ALIVE or paging. They retained `init.passed=false` and never
applied incomplete calibration. Versions 36 and 37 are intermediate
builds. Their reports and header digests are retained. The current
runner requires a passing INIT before any physical runtime test.

The corrected parser follows [the Intel driver's receive loop](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/rx.c#L1314-L1412).
Each of the four complete sets held PAPD group 0 and TX power groups
0 through 7. Both final runs acknowledged the antenna command, eleven
records sent in type and group order and the runtime PHY configuration.
In the first, the records occupied separate frames in separate buffers.
In the second, two frames shared a buffer. The firmware cache passed its
full hash check over a fresh Bluetooth connection.

All 19 cycles reported a confirmed stop, translation off, the original
dashboard digest and zero retries. One version 37 calibration cycle
reported a changed dashboard state. That comparison did not record
which field changed. The monitor saw the mouse go from phase 1 before
the series to phase 4 on port 3 afterward. The cause and timing are
unknown. The touchpad still reported ready. New runs record the names
of changed fields.

These are results from one USB boot. They do not establish which paged
bytes the radio read, current channel permission, successful reception
of a beacon, association, throughput or recovery from a hung device.
No raw calibration records, private session data or firmware are included.

## Current radio profile

Two [further runs](x86-touch/wifi-profile-physical.json) on the same
USB boot used [`--profile`](../WIFI.md#current-radio-profile). Each
completed a fresh calibration, started the runtime and received the
paging reply, 13 PHY replies, a Bluetooth coexistence acknowledgement
and a 220-byte profile response. Both returned the same values.

| Field | Result |
|---|---|
| Profile | 0x3030 (world code 00), source 7 (default), status 1 (unchanged) |
| Channel entries | 51 |
| Valid 2.4 GHz mask | 0x1fff, channels 1 through 13 |
| Channel 36 flags | 0x0f61, valid with active scanning disabled |
| PHY and profile faults | Zero |

All four cycles confirmed stop, translation off, the dashboard digest
and the same view, selection and mouse state, with zero retries.
Card 6 showed `CH 36 VALID. OFFLINE`. The fresh Bluetooth connection
verified all 47 cached blocks and the file digest without sending data
blocks. KVM and TCG each checked both shutdowns and both dashboard
updates with no radio. The [native replay](../../tests/native/wifi_profile.c)
checks the fixed command bytes, a ring refill, a shared buffer and
malformed replies. The profile describes firmware defaults. These tests
did not observe a beacon or exercise Bluetooth alongside Wi-Fi traffic.

## Passive reception

On 18 December 2026 the Predator matched two beacons from the ThinkPad's
current lab router in each of two listens. The intervening control
received at least one valid beacon and matched none. Both positive
results reported a beacon interval of 100 time units (102.4 ms).
The controller checked its existing link on channel 36 before and after
each runtime test. [Repeat the two modes](../WIFI.md#one-router-beacon)
or check the [seven hardware runs](x86-touch/wifi-beacon-physical.json)
with `python3 -m unittest tests.test_wifi_board.Wifi.test_passive_beacon_evidence`.

| Build | Comparison | Request to return | Result |
|---|---|---:|---|
| 42 | Control | 200,005 µs | Configuration reply, firmware error, no completion |
| 43 | Control | 200,004 µs | Request acknowledged. LMAC 0x278a, UMAC 0x20000070, no completion |
| 44 | Control | 113,005 µs | Completed, no match |
| 44 | Router | 113,047 µs | Completed, no match |
| 45 | Router | 225,630 µs | Two matches |
| 45 | Control | 225,635 µs | Beacon reached the comparator, no match |
| 45 | Router | 225,634 µs | Two matches |

The timer runs on the Predator from submitting the passive request
through draining the replies or timing out. Bluetooth carries the
commands and results outside that interval. The earlier builds retain
their original reports. Only version 45 is in the current runner.

* Version 42 used the configuration layout advertised in the firmware.
  Version 43 followed the driver's single-MAC choice for the 9000
  family, shortening the fixed part from 44 to 36 bytes. The firmware
  still reported a software error. The meaning of 0x278a is unknown.
* Version 44 set both antenna masks and filled in the driver's timing
  and priority fields. Completion returned twice. Those changes were
  tested together. The control had no indication of frame delivery.
* Version 45 doubled the passive interval from 110 to 220 time units
  and the timeout from 200 to 400 ms. It also accepted receive headers
  in either legacy group and recorded how far validation progressed.
  The shorter listen's miss cannot be attributed to a single cause.
  The controller now requires a usable beacon in both modes. The
  stricter check passes on all three version 45 reports, including the
  control, which reached the address comparison. The [native replay](../../tests/native/wifi_beacon.c)
  checks command bytes, frame rejection, completion, blocked raw reports
  and receive buffer clearing. KVM and TCG each rehearsed the control
  and router modes with no radio.

All 14 cycles completed fresh shutdowns, confirmed translation off
and restored the dashboard with the same view, selection and mouse
state. No retries or remapping faults were reported. A separate
Bluetooth connection verified all 47 cached blocks and the full
firmware digest. The evidence contains the template hashes, counts,
timings and command results. No personalized release, address, network
name or frame is included.

This is one USB boot. A matching beacon identifies an advertised
address without authenticating the sender. No independent receiver
checked the air during the experiment. No trial requested a probe,
association or data transfer. Wi-Fi throughput remains unmeasured.

## Direct ThinkPad group

On 18 December 2026 the [standalone group](../WIFI.md#direct-thinkpad-group)
on the ThinkPad stayed active at 2412 MHz across three passive trials.
[Recorded results](x86-touch/wifi-direct-physical.json) include only
selected events, timings and checks. Recheck with
`python3 -m unittest tests.test_wifi_direct tests.test_wifi_board`.

The first standalone attempt failed during driver setup with a busy
device. The revised helper found the new interface in station mode
after NetworkManager released it. It restored the AP role before
starting a private supplicant. The kernel then reported P2P-GO at
2412 MHz for 1,214 samples over 310.646 seconds. The debug output also
included busy and unsupported-operation messages. Their cause is
unknown. They did not prevent group operation. The helper now uses
normal log verbosity. The uplink stayed up at 5180 MHz with the same
interface index and carrier change count. Both attempts removed the
temporary interface.

| Version 46 | Request to completion | Matching beacons | Interval in time units |
|---|---:|---:|---:|
| ThinkPad | 235,868 µs | 1 | 100 |
| Impossible address | 235,939 µs | 0 | 0 |
| ThinkPad again | 236,195 µs | 3 | 100 |

The Predator reported channel 1 flags `0x34b` and a valid 2.4 GHz mask
of `0x1fff` in all three runs. Each delivered at least one well-formed
beacon to the comparison. The same group address was present before
and after each trial. All six calibration and runtime cycles stopped
the radio, turned translation off and restored the same dashboard,
view, selection and mouse state. No remapping fault or Bluetooth retry
was reported. A new connection verified all 47 firmware blocks and
the whole file with no resend. The four extra [guest runs](x86-touch/wifi-boot-guests.json)
exercised both modes in KVM and TCG with no radio present.

In a separate group the ThinkPad displayed the one-time QR on its
own screen. The kernel reported an authorized station after 8,756 ms
and the supplicant reported `AP-STA-CONNECTED`. The helper removed the
group after 10,038 ms. The uplink carrier counter remained unchanged.
The client trial checked protected access only. It did not record client
identity, prove sustained traffic or test IP service.

Reception alone gives no evidence of Predator transmission, protected
association, application authentication, throughput, local takeover
or recovery from Wi-Fi loss. This was the same USB boot.

## Unassociated station

On the same USB boot the [Predator](x86-touch/wifi-station-physical.json)
completed the [station trial](../WIFI.md#unassociated-station) twice.
Six firmware commands took 874 and 875 µs from entering the command
loop to seeing the last reply. Each binding and release returned
status zero. All four radio cycles reported a confirmed stop,
translation off, the same dashboard state and zero retries. The
controller reconnected and verified all 47 firmware blocks and the
whole file. No blocks needed resending.

KVM and TCG each [rehearsed the new mode](x86-touch/wifi-boot-guests.json)
with no radio present. The [native test](../../tests/native/wifi_station.c)
checks all six command layouts, missing or nonzero binding status,
out-of-order replies, a disabled radio, changed channel policy and
buffer clearing. Repeat with
`python3 -m unittest tests.test_wifi_direct tests.test_wifi_board`.
These timings cover local firmware commands. No access point,
authentication exchange or transfer was involved. There was no
independent measurement of radio emissions.

## Empty transmit queue

The [first run](x86-touch/wifi-aux-physical.json) on the same USB boot
enabled an empty queue. Its scheduler status went from `0x90` to
`0x9d`, the active bit set and FIFO 5 selected. Both pointers read zero.
Version 48 supplied queue 1 but left the station and traffic IDs at
zero on disable. The fourth command received no reply in 200 ms. The
radio reported a software error with table codes `0x219f` and
`0x20000070`. The controller stopped the radio, confirmed translation
off and restored the dashboard. The initial failure is recorded.
The broken command is absent from the published runner.

Version 49 kept both IDs from the enable command. Disable echoed
`0x01080100` and the software error disappeared. The host then
rejected the fifth reply with local error 9. It had required an
empty response to station removal and received a nonempty one.
[Linux checks completion](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/sta.c#L1963-L1987)
without decoding that response. The next version samples the scheduler
after the disable reply and records the station removal word separately.

Version 50 passed the [five-command sequence](../WIFI.md#empty-transmit-queue)
twice in 755 and 768 µs. Both runs reported initial, enabled and disabled
queue status of `0x90`, `0x9d` and `0x85`. Both pointers read zero
while the queue was active. Enable and disable each echoed `0x01080100`.
Station addition returned 1. Removal returned a four-byte zero, whose
meaning was not independently verified. All eight calibration and
runtime cycles including the failed runs confirmed stop, translation
off and unchanged dashboard state with zero retries. The controller
verified all 47 cached firmware blocks and the complete digest on a
fresh Bluetooth connection. The ThinkPad's temporary group is gone.

[Guest runs](x86-touch/wifi-boot-guests.json) cover the no-radio
case in KVM and TCG. Recheck the physical reports and the
[native command and mapping tests](../../tests/native/wifi_aux.c)
with `python3 -m unittest tests.test_wifi_direct tests.test_wifi_board`.
The experiment tested an empty auxiliary queue without a peer.
It did not configure the eventual peer queue, send a frame, measure
throughput or exercise a transfer during link failure.

## Direct association

The [physical trials](x86-touch/wifi-association-physical.json) on the same
generation 13 USB boot used [one ThinkPad group per session](../WIFI.md#direct-association).
Each run repeated INIT and runtime setup. All timings below come from the
two computers themselves. The ThinkPad samples station counts on its
own interface. Neither computer records frames in the results.

| Trial version | Observation |
|---|---|
| 51 | The control accepted eight setup replies and rejected the ninth. No transmit request. |
| 52 | The time event receipt contained zero in the status field. A matching start notification confirmed scheduling. The control passed. The first active request timed out with a firmware watchdog error. |
| 53 | Enabling the scheduler and DMA channel for FIFO 3 allowed the control to pass again. The active request still timed out. |
| 54 | Enabling all eight transmit channels as in Linux gave the same result. |
| 55 | A new session stayed open across attempts. The control passed with the header length in words and both copies of the scheduler byte count. The active request still timed out. |
| 56 | The trial now stops waiting as soon as the radio reports a software error. The first descriptor's scratch field changed to 1. The error arrived 199,557 µs after submission. |
| 57 | With the nonshared antenna and management priority the watchdog fired 199,587 µs after submission. |
| 58 | The longer control never submitted a frame. The same watchdog fired 199,562 µs after confirming the beacon. Both queue pointers and the scratch field stayed at zero. The controller stopped the sequence before the active trial. |
| 59 | Supplying the group's 100 TU beacon interval in the unassociated station configuration let the control stay up for 250,014 µs after confirmation. The radio closed 36 receive buffers. The driver consumed all 36 and had posted 40. The active run received the first transmit completion, with status 0x83, both pointers at 1 and two attempts in the scratch field. |
| 60 | With the default transmit retry settings the Predator associated twice. Each run received both successful transmit completions, both positive replies and association ID 1. The two queue pointers ended at 2. |

### What each laptop saw

The final two trials took 188,316 and 124,707 µs from peer setup to
the association reply, including the wait for a beacon. Calibration
and Bluetooth delivery were outside those intervals. The earlier
250 ms control ran on version 59. The changes to the transmit retry
fields in version 60 apply only to requests submitted in the active
trial. Two successes do not establish which retry settings are necessary.

The ThinkPad's first group ran for 594.586 seconds across versions
51 through 54. The session group ran for 942.265 seconds across the
remaining versions. On that group Linux twice reported one station
authenticated and associated, then none. Its authorized count stayed
at zero. The sampled association intervals lasted about 3.3 seconds
each. The test allowed no other clients. The counts alone cannot
identify a station. The owner removed both groups after use. Its
uplink checks passed throughout. No end-to-end uplink test ran.

All 15 runs, including failures, confirmed both radio stops, translation
off and dashboard restoration with no Bluetooth retries or reported
view, pin or mouse changes. A fresh connection verified all 47 firmware
blocks and the whole file. The Wi-Fi card read `ASSOCIATED` and
`NO KEYS. OFFLINE` after the last run. This records a past exchange.
The radio is in reset. There was no WPA2 handshake, application traffic,
throughput measurement, independent RF power measurement or cold boot.

KVM and TCG ran both final modes without a radio. Repeat the
[station and controller checks](../../tests/test_wifi_direct.py) and
[native layout checks](../../tests/native/wifi_join.c) with
`python3 -m unittest tests.test_wifi_direct tests.test_wifi_board`.

### Interpreting the radio reports

Linux names `0x34` a [watchdog interrupt](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/img.c#L55-L70).
The radio reported `0x20000070` on the other core. The
[time event handler](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/time-event.c#L560-L584)
uses the event type and ID to match the start notification.
The [station layout](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/mac.h#L152-L177)
describes the beacon interval as applicable only when associated.
The [Linux driver](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mac-ctxt.c#L688-L723)
sets it even with association off. The test now supplies 100 TU
(102.4 ms) and checks that value on the air before transmitting.
The receive counters were added at the same time. The firmware's
internal reason for the watchdog is unknown.

The [transmit status table](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/tx.h#L345-L361)
names `0x83` the long retry limit. The trial switched from two attempts
to [the Linux settings](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/tx.c#L407-L427)
for authentication and association using the
[default retry values](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/tx.h#L146-L151).
The controller submits each request once. The radio can retry it.
A zero Bluetooth retry count says nothing about Wi-Fi retries.

## WPA2 authorization

The [first physical attempt](x86-touch/wifi-wpa-physical.json) on
18 December ended **before the WPA2 handshake**. The generation 13
Predator accepted the signed version 61 enrollment trial, returned its
public key and restored the dashboard with zero Bluetooth retries.
The group keys were never tested on that boot. The [later
authorization runs](#both-laptops-confirm-authorization) used new keys.

The ThinkPad kept one group on 2412 MHz for 482.757 seconds. All
1,876 samples found zero associated or authorized stations. Linux
reported the group enabled. The operator removed the interface and
temporary directory. The usual uplink stayed up and its carrier change
count stayed at 6.

The dashboard accepted the start report at 02:16:35 UTC. The radio
answered the version read and handed over to calibration version 39.
Pages 24 through 27 returned stages 2 through 5 with zero faults. The
controller lost Bluetooth while requesting page 28. Whether the
Predator finished calibration is unknown. The controller could not
confirm the radio stop, translation off, dashboard restoration or
erasure of the group key. A second progress update failed. Even
after the group was removed, the receiver did not advertise during
the recorded checks. The dashboard monitor could not reconnect.
The cause of the lost link is unknown.

The revised [procedure](../WIFI.md#wpa2-authorization) requests the
stop locally before returning the last calibration report and before
returning the station result. A link loss earlier in either trial can
still interrupt cleanup. The [next boot](#calibration-after-restart)
confirmed the local calibration stop.

The [guest runs](x86-touch/wifi-boot-guests.json) exercise enrollment,
erasure and authorization on KVM and TCG. Both guests lacked the
radio, returned zero status for both key operations and restored the
dashboard. The authorization runs confirmed shutdown on each cycle.
The [CPU tests](../../tests/native/wifi_wpa.c) exercise the handshake
with synthetic key messages. They check the expected
replies, reject changes to the nonce, counter, integrity tag, wrapped
key and security element, and check both key commands. A separate
[known-answer test](../../tests/native/wifi_pair.c) uses RFC 7748
inputs with the receiver's SHA-256 implementation. The local stop
tests check successful and missing acknowledgements. Repeat with
`python3 -m unittest tests.test_wifi_direct tests.test_wifi_board`.

The interrupted attempt provides no evidence about the data port,
delivery of an authenticated operator message, transfer rate or
recovery over Bluetooth.

## Calibration after restart

On 18 December the [new boot](x86-touch/wifi-restart-physical.json)
answered over Bluetooth with the same generation 13 dashboard digest.
The owner reported a restart. There is no independent power-off record.
The survey found translation off and 34 USB pages. The signed erase
trial returned status 2 for the dedicated Wi-Fi slot on this boot.
These observations cannot establish how the previous boot ended.

To repeat, pause any other Bluetooth operator, run the [board survey](../WIFI.md#repeat-the-trials)
and use [`wifi_pair --forget`](../WIFI.md#wpa2-authorization)
before enrolling a new group. Restore the firmware cache and check
it with `--limit 0` on a
fresh connection. Then run the queue control, command, settings and
[calibration](../WIFI.md#continuing-init), checking shutdown each time.

| Check | Measured result |
|---|---|
| Firmware | 0 of 47 blocks initially matched. All 47 verified in 329.098 seconds. A new connection verified the file again in 5.821 seconds without resending any block. |
| Queue control | No reply in 200 ms. |
| Version read | The radio returned 0x1135 in 72 µs. |
| Settings | Version 39 completed the settings reads and confirmed its stop on page 29. |
| Calibration | Version 63 received 11 records totaling 24,748 bytes. Page 28 reported completion, zero faults and an acknowledged stop together. |

All four cycles restored generation 13 with translation off. Eight
dashboard updates were acknowledged. The view, selected device and
mouse state matched before and after each cycle. There were no Bluetooth
retries. The trial did not deliberately interrupt Bluetooth. It does
not establish how the machine would recover from another link loss.

The [USB guest table](x86-touch/wifi-boot-guests.json) includes 28
rehearsals with version 63, one calibration and thirteen runtime modes
per accelerator. The guests have no matching radio. They check the
handoff, shutdown and dashboard. The [controller tests](../../tests/test_wifi_board.py)
cover a missing last report, a failed stop and a fallback stop request.


## Guest trials with Bluetooth pairing

Both accelerators entered the [new dashboard](DISPLAYS.md#bluetooth-pairing-on-the-dashboard)
without F2. The [40 guest runs](x86-touch/wifi-pairing-guests.json)
repeated the [USB procedure](#generation-13-from-usb), including the
two-block cache test, enrollment, erasure and 17 loader modes on each
accelerator. The guest used a fresh signing key on every boot. Every
test checked the pixels after returning to the dashboard. All reported
zero retries. No guest had a matching radio. No key was enrolled and
no Wi-Fi traffic was sent. Version 64 was the last station build in
this series.

At the time of this recording the new receiver added six lines to each
measured USB handoff. Version 63 measured 4,261 lines on that build.
These counts describe the releases used for those runs.

## Both laptops confirm authorization

On 18 December the [Predator and ThinkPad](x86-touch/wifi-authorization-physical.json)
completed two WPA2 handshakes in one group after the [restart](#calibration-after-restart).
Follow the [paired procedure](../WIFI.md#wpa2-authorization). Keep the
same owner running through the control and repeats. Confirm the current
station each time. It gets a different temporary address on each trial.

| Station version | Predator | ThinkPad |
|---|---|---|
| 60, control | Matched the beacon. The queue stayed idle for 250,004 µs. | No associated station. |
| 64 | Verified the integrity and key wrap in message three. Error 7 stopped key installation. | Associated, port closed. |
| 65, diagnostic | The same checks passed. Error 15 identified element 244 where the trial expected the group key. | Associated, port closed. |
| 66, first pass | Four sends completed. The firmware acknowledged the pairwise and group keys. The station trial took 139,567 µs. | Current station authorized. |
| 66, second pass | Same acknowledgements and four completions in 167,013 µs. | New station authorized. |

The station times include configuration and waiting for a beacon. They
exclude Bluetooth delivery, calibration and runtime startup. Linux
[names element 244 RSNX](https://github.com/torvalds/linux/blob/v6.12/include/linux/ieee80211.h).
Version 66 follows the [supplicant comparison](https://github.com/greearb/hostap-ct/blob/master/src/rsn_supp/wpa.c)
by requiring the optional RSN extension in the authenticated third
message to match the beacon. The [native checks](../../tests/native/wifi_wpa.c)
include mismatched, missing, duplicate and truncated extensions.
Version 65 split the old parse error into separate reasons. Its header
digest and results are recorded. That intermediate source is not archived.

In 535.339 seconds the owner collected 2,083 samples. A previous
authorized station remained in the table when the second was added.
The controller checked each new address separately. The count of two
does not imply two live radios. Both passes reported no firmware or
remapping error. No keys, addresses or packet contents are in the
record.

All ten radio cycles confirmed their stop, turned translation off,
preserved the view, pin and mouse state, and restored generation 13.
All five trials completed with zero Bluetooth retries. The owner removed
its interface and temporary directory. The uplink carrier change count
remained at 6. The separate erasure trial returned status 2. Its source
counter reported 4,281 lines while the boot builder changed on disk.
The header matched the 4,283-line enrollment build. The receiver and
dashboard on the Predator stayed the same. A new Bluetooth connection
verified all 47 cache blocks and the dashboard monitor reconnected.

The four extra KVM and TCG runs for versions 65 and 66 used the new
Bluetooth pairing receiver. With no radio, both cycles confirmed
shutdown and restored the display. On hardware the radio reset after
authorization. These trials measured neither application traffic nor
throughput. They did not test rekeying, a prolonged connection, a
power-off repeat or recovery from a lost Wi-Fi reply.

## Application delivery

On 18 December the [Predator and ThinkPad](x86-touch/wifi-application-physical.json)
verified 15 of 15 round trips. Each carried a fresh 16 KiB random object
to the Predator and the same bytes back. That is 240 KiB in each
direction across 15 separate associations. The ThinkPad compared the
returned bytes and digest. The Predator verified the downloaded digest
and the ThinkPad's final receipt. The [procedure](../WIFI.md#application-message-and-file-transfer)
uses one ThinkPad group on channel 1. The test data went directly
between the laptops.

Version 60 saw the beacon without sending. Version 66 authorized
without application traffic. Version 67 then completed two 72-byte
challenges. The replies took 182,966 and 4,191 µs from submission to
verification and transmit completion. The cause of the difference is
unknown. Each transfer began with a new challenge. The ThinkPad
verified and answered all 17.

### Transfer times

Run `python3 -m bench.wifi_rates` to check the archived results and
recompute the medians. Each row covers five runs. The requested rate
and batch size apply only to the Predator's return blocks. The ThinkPad
selects its own transmit rate. Neither laptop measured the rate over
the air.

| Version and return settings | Download ms | Return ms | Both ms | Download KiB/s | Return KiB/s | Both KiB/s |
|---|---:|---:|---:|---:|---:|---:|
| 68, 6 Mbps, one block | 14.50 | 85.63 | 108.02 | 1,103.3 | 186.8 | 296.2 |
| 69, 24 Mbps, one block | 19.13 | 56.13 | 78.35 | 836.2 | 285.0 | 408.4 |
| 70, 24 Mbps, up to three | 73.55 | 14.76 | 86.09 | 217.5 | 1,083.7 | 371.7 |

Download time starts before the first request and ends after the
whole-object hash check. Return time includes verifying the receipt.
Both times come from the Predator. For each run divide 32 KiB by the
sum of that run's two times before taking the median. Across the 15
round trips, the two directions together took 73.44–112.42 ms
with a median of 92.81 ms, or 345 KiB/s. These short measurements exclude
radio setup, the initial challenge and Bluetooth.

The first nine runs used versions 68, 69 and 70 in groups of three.
The final six used 68, 70, 69, 70, 69, 68 in that order. Download time
moved from about 13–19 ms for the first six runs to about 71–82 ms
for the next six, including one repeat of each version. The return
sometimes sped up when the download slowed. The small sample and
timing changes limit conclusions about which setting to use.

Every transfer took four read requests, 16 return blocks and one
receipt request. All 26 sends completed, including the five through
the challenge. Version 70 grouped the 16 return blocks into six
submissions. One run counted a duplicate block or repeated packet
number. No transfer timed out or rejected a packet. These are
application counters. Radio retries below this layer were not measured.

### Setup and shutdown

Each transfer required 43,704 signed bytes over Bluetooth, counting
both calibration and runtime. Upload time was 14.58–16.09 s.
The controller's UTC timestamps on the dashboard were 52–55 seconds
apart for the start and result edits, with one-second resolution.
This interval includes
loading the programs, starting the firmware twice and stopping the
radio. It excludes group enrollment and the initial firmware cache.
The 25,144-byte unsigned transfer program fits in its 32 KiB bank.
The [source count](#generation-13-from-usb) exceeds the handoff goal.

All 19 trials used the same generation 13 USB boot. Each calibration
and station cycle confirmed shutdown, turned translation off, preserved
the dashboard selection and mouse state and returned to the dashboard.
The 38 cycles reported zero Bluetooth retries. The station reported
no remapping fault. The ThinkPad sampled the active group 5,528
times over 1,424.039 s. It removed the group interface
and temporary directory. The uplink carrier change count stayed at 6.
The Predator returned status 2 for erasure of the group slot. The
controller read back `16 KIB EACH WAY` and `15/15 OK. OFFLINE` on
the Wi-Fi card. A fresh connection verified all 47 cached blocks in
5.91 s without sending one. The Bluetooth monitor returned to generation 13.

The eight no-radio guest runs covered versions 67–70 in KVM and TCG
on the new Bluetooth pairing receiver. Both cycles returned to the
dashboard and the screen checks passed. The [message](../../tests/native/wifi_message.c)
and [transfer](../../tests/native/wifi_transfer.c) replays exercise
altered payloads, stale packets, missing parts, a bad receipt and
failed transmit completions. The [controller checks](../../tests/test_wifi_direct.py)
also cover selective repeats and incomplete measurement records.

These runs did not carry user files or install a release. The radio
resets between trials. Sustained transfers, physical recovery over
Bluetooth after a lost receipt, typing during transfer and a verified
power-off repeat remain open. The [1 MiB target](../../gate/x86/ROADMAP.md#the-first-fast-link)
requires a longer session.

## USB program staging

On 18 December 2026 KVM and TCG [rehearsed two cycles](x86-touch/wifi-preload-guests.json)
of `--transfer-window` using the [dual-laptop receiver](DISPLAYS.md#one-stick-for-both-laptops).
Both guests had a modeled remapper and no Wi-Fi radio. Both finished with
translation off, a confirmed generation 13 dashboard, preserved screen
state and zero retries. They issued no over-the-air traffic.

| Cycle | Programs in order | Full signed bytes | Bytes staged over Bluetooth |
|---|---|---:|---:|
| Calibration | 20, 30, 31, 63, 28 | 15,312 | 1,560 |
| Runtime and transfer | 20, 30, 70, 28 | 32,520 | 1,288 |
| Both | 9 stages | 47,832 | 2,848 |

The total includes both version 20 guards. The earlier application
comparison omitted those guards. For those seven programs the figures
are 43,704 and 2,224 bytes. Each compact stage carries the 312-byte
signed header. Version 70 adds a 40-byte binding. The guest uses the
disabled binding. The physical group is chosen at run time. The 94%
reduction counts stage payloads only. Control packets, reports, pairing
and radio work are separate. Physical timing is pending.

The catalog occupies 218,706 bytes. The [native replay](../../tests/native/usb_catalog.c)
compared all 25 freshly compiled bodies to the installed build and
reconstructed each full stage with synthetic bindings and placeholder
signatures. It never executes the bodies. The guests exercise real
signature checks, rollback and ordinary uploads. The largest handoff
measured 5,921 source lines for version 70. The boot path alone used
3,983 lines. The separate 1,519,568-byte firmware input was already in
RAM on every Predator-profile guest. One 312-byte request verified
the whole file and all 47 blocks. No firmware block was sent.

From a checkout with the [USB build prerequisites](../../gate/x86/touch/README.md#build-and-check-the-receiver),
run the following. The archive contains one result per accelerator in
the same order. Use the [cache procedure](../WIFI.md#starting-from-the-dedicated-usb)
on the next physical Predator boot before measuring a transfer.

```sh
python3 -m tools.touch_startup --preload
python3 -m unittest tests.test_usb_programs tests.test_wifi_programs
python3 -m bench.wifi_load --dashboard preload --transfer-window --accel kvm
python3 -m bench.wifi_load --dashboard preload --transfer-window --accel tcg
```

## Eight objects on one association

On 18 December 2026 the physical Predator ran receiver
`8907c3e8ad5fe200` from the [dedicated SanDisk](DISPLAYS.md#one-stick-for-both-laptops).
The ThinkPad verified generation 13 over Bluetooth without a keypress or
microphone. A [312-byte request](x86-touch/wifi-linked-physical.json)
confirmed the whole firmware file and 47 of 47 blocks already in RAM
in 2.565 s. No firmware block crossed Bluetooth. That interval excludes
discovery, boot and the initial connection.

The [linked trial](../WIFI.md#eight-objects-on-one-association) uses
one group on the ThinkPad. Each station starts with one calibration,
association and authorization. It checks eight separate 16 KiB
objects, returning the exact bytes and verifying a receipt each time.
It pauses 100 ms after object four. The receiver stops the radio
locally after object eight or on failure. A subsequent trial starts
a fresh station. Both endpoints check all eight exchanges.

### Controls and earlier attempts

The control recognized the group, kept the queue idle for 250,011 µs
and sent nothing. The authorization control completed four sends and
opened its own station port. Neither exchanged application data.
The record keeps three earlier attempts in `prototypes`, in time order.
They used different builds of trial 71. Only the final build is pinned.

1. The first attempt associated but timed out after two sends. Its
   receive loop used the transfer condition before the first challenge.
   The [native regression check](../../tests/native/wifi_linked.c) now
   requires the first challenge at position five.
2. With the initial position corrected the first eight-object run
   completed all 180 sends. The series took 714,179 µs.
3. The repeat timed out on the third download request for the first
   object. The transmit queue showed seven completions for eight
   submissions. The driver stopped without reusing the busy buffer.
   The cause of the delay is unknown. The final build allows 250 ms
   for a data exchange instead of 100 ms. It keeps the same 2.6 s
   limit for issuing data and the same check before buffer reuse.

Both KVM and TCG rehearsed the final signed upload and recovery to the
dashboard with no Wi-Fi hardware. The [native test](../../tests/native/wifi_linked.c)
covers the seven descriptor pages, the last usable slot and packet
number continuity. The [ThinkPad endpoint tests](../../tests/test_wifi_linked.py)
cover premature advances, duplicate challenges, expiry and the limit
of eight objects per station.

### Final measurements

All five runs of the final build completed. Each station reported one
association, eight objects, 32 read requests, 128 return blocks, eight
receipt requests and 180 transmit completions including setup and
challenges. Both queue pointers reached 180. The owner reported eight
full byte comparisons and receipts on each of those five stations.
The five series delivered 640 KiB each way in total. Two series each
counted one duplicate block or packet number. Neither needed an extra
request. The application recorded no timeout or rejected packet in
these five runs. Radio retries below the application were unmeasured.

| Run | Eight objects, ms | Station setup through final receipt, ms | Program uploads, s | Dashboard interval, s |
|---|---:|---:|---:|---:|
| 1 | 599.183 | 751.338 | 10.847 | 49 |
| 2 | 538.971 | 641.007 | 10.949 | 48 |
| 3 | 953.776 | 1,221.236 | 10.788 | 50 |
| 4 | 536.884 | 632.621 | 10.535 | 50 |
| 5 | 609.275 | 782.251 | 10.889 | 51 |

Recompute from the [two endpoints' results](x86-touch/wifi-linked-physical.json)
with `python3 -m bench.wifi_rates bench/results/x86-touch/wifi-linked-physical.json`.
The owner served all attempts in one group. Its first nine objects
belong to the prototypes. The calculator checks the final build,
remaining receipts and shutdown results before reporting rates.

- Dividing all 1,310,720 payload bytes by the combined series time
  gives 3.238 Mbit/s, including the challenges and intentional pauses.
  The fastest 16 KiB transfers reached 15.275 Mbit/s to the Predator and
  11.299 Mbit/s on the return. These are short application measurements.
- The 40 challenge round trips took 3.343 ms minimum and 4.914 ms median.
  The nearest-rank 95th percentile was 55.496 ms and the maximum was
  157.293 ms. Each measurement starts at submission and ends after
  both the response check and transmit completion. The challenge
  precedes its object and never overlaps a bulk transfer.
- The operator sent eight 312-byte requests for existing USB programs
  and the full 25,400-byte station program per run. The time between
  dashboard edits includes calibration, uploads, station work, reports
  and shutdown. It has one-second resolution and excludes Bluetooth
  discovery and group enrollment. The boot path uses 3,983 lines and
  the experimental handoff uses 5,996.

Both cycles of all ten physical trials, including both controls and
the three prototypes, confirmed radio stop, translation off and
restoration of the dashboard. The view, pin and mouse state matched
before and after each cycle. There were no Bluetooth retries.
The ThinkPad sampled its uplink 2,548 times while the group ran for
656.918 s. The carrier change count stayed at six. The interface and
temporary directory were removed and the Predator confirmed erasure
of the group slot. A new Bluetooth connection rechecked all 47 firmware
blocks in 2.685 s with no upload of firmware. Another confirmed the
generation 13 digest with no pending trial or staged bytes. The operator
published and read back `8 OBJECTS PER LINK` and `40/40 OK. OFFLINE`
on the dashboard's Wi-Fi card. The count covers the final build.

This is one Predator boot. No trial left the radio associated after
returning to the dashboard. The synchronous call occupies the processor
during the exchange. Local input during transfer, longer sessions,
controller loss, cross-link recovery and independent cold boots remain
untested.

## Resident station

On 19 December 2026 the Predator booted the [new receiver](DISPLAYS.md#dashboard-with-a-companion)
from the SanDisk. A Bluetooth session confirmed receiver
`7e2b1c8d6f59557d`, generation 13, all 47 firmware blocks already in RAM
and the whole digest in 2.596 s. See the [repeat procedure](../WIFI.md#resident-station).
The ThinkPad hosted the direct group and kept its existing uplink.
Both the [guest station](x86-touch/wifi-service-guests.json) and the
[concurrent dashboard test](x86-touch/companion-guests.json) ran in
KVM and TCG. No guest had a physical Wi-Fi device.

### First boot and recovery

The [first session](x86-touch/wifi-service-attempts.json) contains two
controls and three prototypes in time order. The control heard the group
without sending anything. A separate WPA2 exchange opened the port and
ended offline. Each prototype used a different signed build of version
72. These runs are excluded from the performance results.

1. With a requested 3,515,625 TU association interval, the ninth command
   timed out after eight replies. The firmware reported `0x3063`. No
   station frame went out. The dashboard pin changed during calibration.
   Its cause was not established.
2. With 58,594 TU the station completed one round trip, the operator
   updated the Wi-Fi card and a second command completed 64 round trips
   in 4.926 s. The ThinkPad checked 65 complete objects and the Predator
   reported 1,434 transmit completions. At 20.578 s, while idle, the
   firmware signalled an error. The station stopped before the third
   request. Both of these runs ended with translation off.
3. A third build attempted to update the MAC after the handshake. The
   command builder understood position 27 but the dispatcher omitted
   it and indexed past the calibration array. The observed receive
   cursor was outside the ring. The radio acknowledged stop. The
   shutdown program could no longer validate its ownership record and
   correctly refused to release the pages. A separate read of page 24
   in the inspection and shutdown programs confirmed translation on,
   zero pending faults and an unrecognized record. The precise extent
   of the RAM change was not measured. No attempt was made to repair
   the record or force the switch. The group was removed and the
   Predator confirmed erasure of the group slot before power cycling.

The next boot reported translation off and zero pending faults on the
same two status pages. All 47 firmware blocks verified in 2.580 s.
The [dispatcher test](../../tests/native/wifi_service.c) now drives all
27 commands through the real descriptor builder, checks the complete
MAC update and reply and rejects out-of-range positions. The service
bounds the calibration index and length before copying. It checks the
command ID and size before advancing the queue.

The [associated MAC setup](../wifi_associated.h) uses the timing and
delivery interval in the matched group beacon, the radio's receive
clock and the peer's assigned station ID. It follows the
[Linux MAC context layout](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/mac.h#L166-L177)
and [delivery time calculation](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mac-ctxt.c#L598-L632).
Linux [ends session protection after beacon information arrives](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/mac80211.c#L2772-L2778).
Here the firmware's setup interval expires on its own. The initial
station used 850 TU and the revised one uses 1,800 TU. Page 50
records the MAC acknowledgement, end notification and transmit count
at that point. The final check requires traffic after the interval.

### Firmware paging writeback

The second boot in the [attempt log](x86-touch/wifi-service-attempts.json)
passed both controls. The corrected dispatcher submitted the MAC change.
The radio then stopped after the remapper refused a write. Two
read-only status checks found requester `00a3`, reason 5, a valid
ownership record with state 4 (stopped), all 14 expected queue mappings
and fault status 3. The recorded page was at offset 23 relative to the
paging CSS page, outside the command and descriptor queues. The overflow
bit means this record cannot account for every attempted access.

The switch left translation enabled. No fault was acknowledged. The
ThinkPad removed its group, the Predator erased the group slot and a
new boot confirmed translation off, zero faults and the intact cache.
For both shutdown checks, only page 24 of the existing inspection
and switch programs was requested. The record retains the classification
of the address and omits addresses and buffer contents.

Linux v6.12 [maps paging blocks for transfers in both directions](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/paging.c#L64-L79).
The [revised station](../wifi_paging.h) gives write access to a working
copy of the 59 populated data pages. The CSS and padding remain read-only.
The [receiver builder](../../tools/touch_startup.py) checks the location
of the read-only firmware in the link map. The station verifies it
against the hash-checked cache before using it as a restoration source.
The [native test](../../tests/native/wifi_service_sim.h) rejects a short
or changed source, changes one byte on each working page and checks the
entire restored file.

### Receive and transmit completion

The [third boot](x86-touch/wifi-service-physical.json) began with the
same two controls. The station heard the group and sent nothing in the
first. Both laptops confirmed authorization in the second. All five
subsequent diagnostic runs stopped the radio, restored the firmware,
turned translation off and returned to the same dashboard. These are
the first five entries in `prototypes`, in order.

| Run | What the Predator reported |
|---|---|
| 1 | One round trip passed. The radio consumed transmission 27 without returning its completion in 250 ms. The driver had processed 95 receive buffers and offered 96. |
| 2 | With no application request, the firmware reported `0x22ce` after 16.37 s. The driver had processed 55 receive buffers and offered 56. |
| 3 | With 16 buffers, the first download verified. Transmission 15 returned status zero during the return trip. |
| 4 | After waiting past the association interval, the download again verified. Transmission 26 returned status zero at the receipt request. |
| 5 | Additional counters showed four verified objects and 93 completions, 92 marked successful. The last completion named queue index 92 and next sequence 93 with status zero. |

Both early stops left one offered receive buffer. The [driver](../wifi_receive.h)
now keeps two groups of eight, so the device can continue receiving
while software replenishes a group. The eight extra buffers use the
beginning of the cache after the loader has finished with it. The driver
restores those bytes from the checked copy after stop. The read-only
bundle, firmware paging area and dashboard are disjoint from these
buffers. The observations do not establish the cause of `0x22ce`.

The [Linux transmit status list](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/fw/api/tx.h#L345-L381)
uses 1 for success. The station counts a zero response separately. Only
after key setup, with the exact queue index and matching next position,
can this response release the descriptor. It gives no credit for
delivery. A missing completion still ends the trial. A missing reply
after a zero response permits a bounded retry of the same request with
a new packet number. On return, the peer's authenticated bitmap
identifies blocks still missing. A fresh challenge cannot start until
the peer has verified every byte and the Predator has checked its
receipt. The [native test](../../tests/native/wifi_service.c) checks
missing completions, incorrect positions, an incomplete receipt and
zero responses on the challenge, data and poll paths.

### Measurements with the dashboard active

The final station started three times on one boot. The two laptops
verified **773 round trips of 16 KiB each way**. The middle run handled
11 separate requests over one association. Both other runs delivered
an object after an intentional 21-second pause. The Predator kept the
same generation 13 dashboard throughout.

The [third boot record](x86-touch/wifi-service-physical.json) lists
two controls and then all seven measurement attempts in `runs`.
The first four attempts used a 300 ms beacon wait. Two expired without
a match at 301.354 and 301.349 ms. Both stopped at stage 3 with error
5 and zero transmissions. The group was still running. The final
[station](../wifi_join.h) allows 1,100 ms for a beacon, 1,450 ms to
submit the association request and 1,650 ms for key setup. Its setup
interval lasts 1,800 TU (1,843.2 ms). All three association requests
went out within 181 ms. These samples cannot establish whether the
longer wait improved discovery.

| Start UTC | Beacon wait, ms | Requests | Verified objects | Station, s | Batches, s | Batch payload, Mbit/s | Dashboard windows |
|---|---:|---|---:|---:|---:|---:|---:|
| 21:47:01 | 300 | 1, 64, idle, 1 | 66 | 34.343 | 5.748 | 3.010 | 37 |
| 21:48:41 | 300 | 10 × 64, 1 | 641 | 84.440 | 37.342 | 4.500 | 87 |
| 21:51:13 | 300 | No match | 0 | 0.301 | — | — | 3 |
| 21:52:28 | 300 | No match | 0 | 0.301 | — | — | 3 |
| 21:54:12 | 1,100 | 1, 64, idle, 1 | 66 | 32.837 | 3.861 | 4.481 | 35 |
| 21:55:50 | 1,100 | 10 × 64, 1 | 641 | 86.309 | 39.932 | 4.208 | 89 |
| 21:58:20 | 1,100 | 1, 64, idle, 1 | 66 | 34.509 | 5.855 | 2.955 | 36 |

Recompute the results with the [two-endpoint check](../wifi_service_rates.py).
It separates the two builds by signed program identity, checks the
earlier diagnostic records separately and counts both missed starts.
Only completed associations contribute to data rates. Across both
builds five of seven starts succeeded and 1,480 objects made the round
trip. The ThinkPad also logged eight challenges from the five diagnostic
runs. Those challenges contribute no timing samples.

```sh
python3 -m bench.wifi_rates bench/results/x86-touch/wifi-service-physical.json
```

For the final build, see `resident.by_beacon_wait_ms["1100"]`.

- Each direction carried 12,664,832 verified payload bytes. Counting
  both directions over 49.649 s of batches gives **4.081 Mbit/s**.
  Batch time includes each challenge, sequential download and return,
  retries and receipt. Over the full 153.655 s of station time, including
  idle and Bluetooth requests between batches, the rate was 1.319 Mbit/s.
  The median of the twelve 64-object batches was
  4.652 Mbit/s. Each sends 1 MiB each way as 64 independent objects.
- Counting only the respective direction's transfer time gives
  6.137 Mbit/s to the Predator and 3.786 Mbit/s back to the ThinkPad.
  The fastest individual objects reached 16.873 and 10.853 Mbit/s
  respectively. The two directions ran in sequence.
- A 72-byte request and reply took **2.013 ms minimum, 3.649 ms median**,
  30.452 ms at the nearest-rank 95th percentile and 178.494 ms maximum.
  Each challenge preceded its object. This measures the application
  exchange over Wi-Fi. It excludes Bluetooth and concurrent input.
- The radio supplied 17,266 transmit completions. The station recorded
  145 zero statuses, six repeated challenges, 29 extra read requests,
  104 extra return blocks and 109 extra receipt requests. Both endpoints
  required complete objects before advancing. The 641-object run alone
  processed 26,921 receive buffers and 14,317 transmit completions.
  Both rings wrapped repeatedly.

The [operator](../wifi_service.py) used scripted terminal commands in
the long runs. It read status before and after the batches. In the two
shorter runs of the final build, the idle status came 23.364 and
23.469 s after the 64-object batch, including report reads. Each
association accepted a live Wi-Fi card edit and returned its text.
Dashboard windows count measurement intervals. In the longest run
the station got 156,363 turns, its longest turn took 330 µs and it
reported a largest gap of 6.647 ms. Only the [guest tests](DISPLAYS.md#dashboard-with-a-companion)
exercised typing and local takeover during companion operation.

For successful runs the station clock starts after the MAC update
and ends at the stop request. It excludes calibration, program upload,
association and radio shutdown. The two missed starts show time
until the discovery timeout instead.
The three final runs took approximately 84, 137 and 87 s between the
first and last progress reports. Eight 312-byte requests used the USB
catalog. Bluetooth also carried the 29,496-byte signed station once
per run. Uploads alone took 11.486, 11.054 and 11.741 s. The boot path
measured 3,995 lines and the final experimental handoff measured 6,454.

### Cleanup and limits

All seven measured attempts reported radio stop, translation off,
zero remapping faults and an unchanged view, selection and mouse
state. Each successful association changed 22 bytes on two of the
59 writable paging pages. The two missed starts changed none. After
stop the driver restored the paging and receive areas and verified
the complete firmware cache.

The ThinkPad recorded 7,583 uplink samples over 1,947.905 s with the
carrier change counter at 42 before and after. It removed the group
interface and temporary directory. The Predator reported group erasure
status 2. All 47 firmware blocks matched on the final check and the
whole 1,519,568-byte file verified in 2.565 s without sending a block.
A fresh Bluetooth connection returned the original dashboard digest,
generation 13 and no pending program. The final card read
`773 X 16 KIB. OFFLINE`.

The test used generated data and a single peer on channel 1. It leaves
Wi-Fi off between sessions. A power-off repeat of this final build,
physical input latency under load and recovery after peer loss remain
open. The next transfer test needs one larger object with one digest
and a receipt retrievable over Bluetooth if the Wi-Fi reply goes missing.

## Staging the station from USB

On 20 December 2026 the [new receiver](DISPLAYS.md#resident-station-on-usb)
added the 29,184-byte body of version 72 to the catalog. This is the
same station template as the final three physical runs above. The
controller chooses the group and signs the complete bound release for
each activation. The new receiver needs 312 bytes of signed header and
40 bytes identifying the current group and station. No group enrollment
or Bluetooth session is saved on the stick.

KVM and TCG [replayed both cycles](x86-touch/wifi-station-usb-guests.json)
of `--resident`. In each case the program versions were 20, 30, 31, 63
and 28 for calibration, then 20, 30, 72 and 28 for runtime. The same
nine releases total 51,928 signed bytes. The following counts include
both guard programs and both shutdown programs.

| Receiver | Station upload | Other eight uploads | Total staged | Guest upload time |
|---|---:|---:|---:|---:|
| [First service receiver](x86-touch/wifi-service-guests.json) | 29,496 B | 2,496 B | 31,992 B | 2.013 s |
| [Station on USB](x86-touch/wifi-station-usb-guests.json) | 352 B | 2,496 B | 2,848 B | 0.191 s |

Both accelerators reported the same totals. The 91.1% saving covers
program bytes before Bluetooth framing. The times sum the guest reports
for uploads only. The guests had no radio and used a disabled binding.
Both preserved the screen, saw no firmware ALIVE and finished with
translation off and zero retries. The physical transfer rates above
were measured on the previous receiver. The physical comparison follows.

Repeat with the [station procedure](../WIFI.md#resident-station) under
both accelerators and run `python3 -m unittest tests.test_usb_programs`
to check the totals and reconstruct every program in the native stager.

## USB station on the Predator

On 20 December 2026 in Jerusalem (19 December UTC), the Predator
booted the updated SanDisk. The [two laptops' results](x86-touch/wifi-station-usb-physical.json)
cover one boot, one temporary ThinkPad group on channel 1, a silent
control, an authorization check and five successful station starts.
The provisioned Bluetooth connection took 9.194 s from command launch
to exit. The receiver reported `9cdcf5a976972603` and the generation 13
digest. All 47 blocks matched on the initial check. The Predator
verified the whole firmware in 2.580 s without a block upload.

### Time to the first round trip

Each automatic run asked for one object, then 64, then another after
21 seconds idle. The ThinkPad timed the [controller command](../WIFI.md#timing-and-local-input)
with a monotonic clock. The clock starts just before launching `uv`.
Station ready and first receipt are elapsed times when the ThinkPad
read the corresponding progress lines. The receipt includes the time
to read back the result over Bluetooth. The last column includes the
idle interval, radio stop, dashboard update and controller exit.

| Run | Station upload | All nine uploads | Station ready | First receipt | Exit |
|---|---:|---:|---:|---:|---:|
| 1 | 149 ms | 1.261 s | 39.631 s | 40.458 s | 83.293 s |
| 2 | 150 ms | 1.306 s | 39.604 s | 40.368 s | 82.886 s |
| 3 | 151 ms | 1.384 s | 40.516 s | 41.280 s | 84.552 s |

The signed station used 352 upload bytes on all five starts. The
other eight programs used 2,496 bytes. Median total upload time fell
from 11.486 s on the [previous boot](#measurements-with-the-dashboard-active)
to 1.306 s in the three automatic runs. The earlier runs included one
interactive session. The comparison covers program uploads only.
Most of the 40.458 s to first receipt remains outside those uploads.
This clock includes connecting to the dashboard, calibration and setup.
It excludes power-on, provisioning, the cache check and group creation.
Neither interactive session contributes to the startup median.

### Delivery and foreground input

| Request sequence | Objects | Station lifetime | Time in batches | Dashboard windows |
|---|---:|---:|---:|---:|
| 1, 64, idle, 1 | 66 | 32.545 s | 3.913 s | 35 |
| 1, 64, idle, 1 | 66 | 32.745 s | 3.824 s | 35 |
| 1, 64, idle, 1 | 66 | 33.094 s | 4.274 s | 36 |
| 10 × 64, 1 | 641 | 64.473 s | 34.388 s | 67 |
| 1, 24 × 64 | 1,537 | 150.208 s | 85.640 s | 153 |

Both sides verified 2,376 round trips, **38,928,384 bytes each way**.
There were 37 full batches. Each contained 64 independent generated
objects with separate receipts. The combined payload rate over 132.039 s
of active batches was 4.717 Mbit/s. It was 1.990 Mbit/s over 313.067 s
of station time including idle and operator pauses. The median full
batch reached 5.198 Mbit/s. Over their separate transfer intervals
downloads averaged 7.295 Mbit/s and returns averaged 4.415 Mbit/s.
The best individual 16 KiB rates were 16.817 and 10.938 Mbit/s.
Challenge round trips took 2.015 ms minimum, 4.016 ms median,
30.020 ms at the 95th percentile and 182.172 ms maximum.

The driver counted 116 unconfirmed transmit statuses, two repeated
challenges, 19 extra reads, 84 extra writes and 86 extra receipt polls.
All 2,376 final receipts matched. Bluetooth reported zero retries.

The controller read aggregate dashboard counters between pairs of busy
station reports. The first interactive run had 36 such samples with no
input. After shutdown a fresh connection saw five view switches and
2,526 touchpad reports. Those counts give no evidence of input under load.

In the longer run, 86 samples yielded 62 pairs of consecutive readings
in the same batch with a completed object between them. Inside those
pairs the Predator registered **seven view switches and 4,620 precision
touchpad reports**. The controller issued no view switch. The seven
changed draw times ranged from 9,521 to 9,961 µs. The longest observed
gap between station turns was 11,626 µs. The USB mouse driver remained
in phase 1 waiting for a port, with zero reports. The dashboard's
performance state changed in both interactive runs and its pin changed
in the longer run. The three automatic runs preserved the dashboard
state. There is no external count of attempted input or measurement of
motion, lost keystrokes or time from a keypress to visible pixels.

### State after the check

Every calibration and runtime cycle confirmed stop, radio reset,
translation off and restoration with no recorded remapping fault.
The ThinkPad observed 2,858 uplink samples over 733.472 s. Its carrier
counter stayed at 42. It removed the group interface and temporary
directory. The Predator reported erasure status 2. The final firmware
check took 2.520 s with all 47 blocks present. Bluetooth reconnected
to the same generation and digest with no trial or staged bytes. The
dashboard acknowledged `2376 X 16 KIB. OFFLINE`.

Repeat the [station procedure](../WIFI.md#resident-station) and
[input check](../WIFI.md#timing-and-local-input). Recompute rates,
startup and foreground counts with
`python3 -m bench.wifi_rates bench/results/x86-touch/wifi-station-usb-physical.json`.
At this point a cold power-on repeat, one whole 1 MiB object and
recovery after peer loss remained open.

## One handbook, one receipt

On 20 December in Jerusalem (19 December UTC), the Predator received
the same 1 MiB archive five times. It committed each delivery once.
The [record from both laptops](x86-touch/wifi-handbook-physical.json)
covers one warm boot and one ThinkPad group on channel 1. The
generation 13 dashboard stayed in the foreground. A silent control
sent zero frames. Both peers confirmed authorization on the next run.
Each of the five deliveries used a fresh association and operation ID.

The tar file contains 20 public guides from commit
`084713d1b1e44e082f5956ef8773eb8abe45dd51` and a keyboard reference.
The contents occupy 890,968 bytes. Headers and padding bring the
object to 1,048,576 bytes. Its SHA-256 is
`3014b6c923b42eda1dbda66f11a6acfc7150b4cb542c861a27c44739f892afb2`.
On every run the station checked all 1,024 blocks and the entire
archive before exposing it. The operator compared five 128-byte samples
over Bluetooth, including the ends and the midpoint. The Predator
acknowledged a live dashboard edit with the recovered line
`TAB SWITCHES VIEWS. 6 SHOWS WI-FI.`

### Transfer and recovery

The Predator timed each operation from accepting the request through
publication, including the challenge and whole-file hash. The rate
counts the archive once. It excludes startup, receipt delivery,
Bluetooth readback and shutdown. The final column totals waits for
the owner's acknowledgement, including the deliberate timeout.

| Run | Station reads | Commit (ms) | Mbit/s | Whole hash (µs) | Receipt sends | Wait (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Deliberate drop | 256 | 1,413.304 | 5.935 | 6,971 | 2 | 863.121 |
| Direct | 256 | 1,551.471 | 5.407 | 6,972 | 1 | 29.112 |
| Timed 1 | 257 | 1,929.518 | 4.348 | 6,974 | 1 | 1.095 |
| Timed 2 | 256 | 1,470.421 | 5.705 | 6,973 | 1 | 1.701 |
| Timed 3 | 256 | 1,389.347 | 6.038 | 6,975 | 1 | 1.701 |

On the first run the ThinkPad authenticated the receipt, then
discarded it before application delivery and acknowledgement. At
750,349 µs the station recorded one missed acknowledgement. Reading
the cached receipt over Bluetooth took **270.032 ms** for that request
alone. The operator checked the ID, digest, length and commit number
before retrying. The transmit count advanced from 262 to 263.
The ThinkPad accepted the retry with the same receipt fingerprint as
both Bluetooth reads. The station still reported one commit. The
ThinkPad served exactly 256 reads and 1,024 distinct blocks in each
of the five runs.

The first timed run had a read timeout and two transmit completions
without confirmation. The ThinkPad saw 256 reads for the Predator's
257 requests. The records cannot locate the loss. Across all five runs
the station counted 82 duplicates and zero rejected transfer frames.
The median archive rate was **5.705 Mbit/s**, about 0.68 MiB/s. The
longest measured station turn was 7,107 µs. The final hash runs
synchronously in a single turn.

### Startup with the group ready

Version 73 used a full signed 29,496-byte upload. The USB catalog
still holds version 72. All nine stages together sent 31,992 bytes
over Bluetooth. The dedicated boot path still measures 3,995 lines.
The experimental handoff for version 73 measures 6,663 lines.
The [controller clock](../WIFI.md#timing-and-local-input) starts
immediately before launching the command. The three elapsed columns
include setup. Receipt includes the Bluetooth check. Exit includes
the readbacks, dashboard edits and shutdown.

| Run | Station upload (s) | Ready (s) | Receipt (s) | Exit (s) |
|---|---:|---:|---:|---:|
| Timed 1 | 9.271 | 48.764 | 51.435 | 68.189 |
| Timed 2 | 9.210 | 48.722 | 51.031 | 67.196 |
| Timed 3 | 9.779 | 49.383 | 51.649 | 67.722 |

### Unattended input checks

The same group served two [interactive checks](../WIFI.md#timing-and-local-input)
with version 72. No input was requested from a person during either
run. Each verified 640 generated 16 KiB round trips. Their combined
batch rate was 4.667 Mbit/s. The controller verified both the start
and end card on each run. It measured changes only between consecutive
reads within a batch with an intervening completion.

| Closing card | Samples | Intervals | View switches | Pad reports | Taps | Physical pad clicks |
|---|---:|---:|---:|---:|---:|---:|
| First | 35 | 25 | 0 | 1,850 | Unrecorded | Unrecorded |
| Revised | 38 | 28 | 0 | 2,027 | 0 | 0 |

The [dashboard driver](../../gate/x86/touch/observer.c) counts every
valid precision report. Even a repeated report can raise that count.
The revised controller uses the tap and switch counters in the same
reply. Its closing card read `0 FLIPS. 0 TAPS. 0 CLICKS`. The earlier
seven measured view switches remain evidence of input under load.
Neither report count establishes motion or a count of human gestures.

### Cleanup and repeat

All nine calibration and runtime pairs confirmed stop, translation
off and restoration. The station reported no remapping fault.
Bluetooth reported zero retries. The group lasted 752.441 s. All
2,931 uplink checks passed and the carrier counter stayed at 42.
The ThinkPad removed the group interface and temporary directory. The
Predator confirmed erasure status 2. All 47 firmware blocks were
present on the initial and final checks. The final whole-cache check
took 2.730 s. Bluetooth reconnected with the original generation 13
digest, no running trial and no staged bytes. The final dashboard
card read `1 MIB HANDBOOK` and `BT RECEIPT VERIFIED. OFFLINE`.

Follow the [handbook procedure](../WIFI.md#one-handbook-one-receipt).
For the same order, follow the first two deliveries with an interactive
input check, a timed delivery, another input check and two more timed
deliveries. The revised counter display now applies to both checks.
Rebuild the historical object and validate the recorded measurements
from a checkout containing the cited commit.

```sh
python3 -m unittest tests.test_wifi_handbook.Predator
python3 -m bench.wifi_rates bench/results/x86-touch/wifi-handbook-physical.json
```

The [guests](x86-touch/wifi-handbook-guests.json) stayed idle without
a radio. Only the in-memory tests read back every byte. This was a
public, compressible archive in one direction. Publication and the
cached receipt last only while the station runs. The injected drop
kept both radios connected. The [bidirectional target](../../gate/x86/ROADMAP.md#the-first-fast-link),
physical link loss, a power-off repeat and end-to-end input latency
remain open.

## Several guides on one association

On 20 December the Predator received the handbook and an operator
reference on the same association. Version 74 uses a single volatile
1 MiB slot. Each request releases the previous guide. The signed
program upload, calibration, runtime start and association happen only
once per station. A single private ThinkPad group stayed open across
the station runs. The silent control sent no frames. The next control
completed the four-way exchange and both laptops confirmed authorization.

The [two archives](../wifi_handbook.py) came from commit
`22b4f0f69832a6f42275aee705332db181a4dc82`. The handbook contains
20 guides and the reference contains 26. Each has one extra keyboard
shortcut file. Content accounts for 906,251 and 585,310 bytes
respectively. Tar headers and zero padding bring each to 1,048,576
bytes. Rates count those bytes once per successful operation. For
each confirmed guide, the Predator verified all 1,024 blocks and the
whole archive. The ThinkPad verified the receipt and compared five
128-byte samples over Bluetooth.

Recompute the [two laptops' reports](x86-touch/wifi-library-physical.json)
from the repository root. Omit `--summary` to include the individual
deliveries. No live session is needed.

```sh
python3 -m bench.wifi_rates --summary bench/results/x86-touch/wifi-library-physical.json
python3 -m unittest tests.test_wifi_library_records
```

### Independent requests on the Predator

The first station published the handbook, the reference and the
handbook again. The ThinkPad discarded the first authenticated receipt
before delivery. The station waited 750,444 µs. Reading the cached
receipt over Bluetooth took 285.615 ms. A retry advanced the transmit
count from 262 to 263. Both Bluetooth reads matched the fingerprint
the owner accepted. The payload took 256 reads and one publication.
The next receipt took 2.204 s. After a 21-second pause the final
receipt took 1.995 s. All three receipts had different fingerprints.

Three automatic version 74 runs launched with the group already
available. The controller saw the open station after 51.72, 51.67
and 51.13 seconds. It first read a receipt after 57.99, 58.16 and
56.83 seconds, including the initial dashboard edits. The first
reading in the deliberate drop run preceded the extra receipt send.
These startup measurements include an upload of 31,992 bytes across
nine signed programs. Each subsequent guide on the same station
needed no further program upload.

Two eleven-request runs alternated the same guides. Each
included an idle interval between requests six and seven. The operator
read status at both ends of the pause. In the first run the transmit
count stayed at 1,562 over 63.202 s. In the second it stayed at 1,558
over 62.452 s. The station kept ticking and served the next request
without a new association. The first receipt after the longer pause
took 10.547 s, including 9.662 s to publish and nine extra read
requests. The second run took 2.515 s at the same point. These
observations do not establish the cause of the longer wait.

The table gives medians for the ten follow-up requests on each run.
The station timed publication from its acceptance of an action through
the whole-file digest check. The controller timed receipt from sending
the action through checking the receipt over Bluetooth. Readiness
includes readbacks and any dashboard edit. The last column is the
median of the individual differences. All times exclude operator
think time.

| Interactive run | Publish (s) | Receipt (s) | Ready (s) | After receipt (s) |
|---|---:|---:|---:|---:|
| Live dashboard edits | 2.362 | 3.152 | 8.305 | 5.145 |
| No live edits | 1.429 | 2.333 | 4.254 | 1.929 |

Both runs checked the samples and read the challenge and transfer
reports. With live edits the controller also checked focus, posted
the shortcut from the new guide and verified the dashboard change.
The dashboard advanced 226 windows in the first run and 148 in the
second. The runs were sequential and the radio varied. The difference
between the two publication times cannot be attributed to rendering.
After an offline dependency lookup failed before the timing notice,
the ThinkPad used an already installed Bleak 3.1.0 environment for
the second run and the long runs. Refreshing the package cache
restored the normal command.

### Continuous requests

The controller read alternating titles from a file at each prompt.
The first long run delivered 60 guides with live edits. Its 61st
request failed before the first block. The ThinkPad recorded the
opening request and sent a reply. The Predator recorded completion
of transmission 15,533 and no protected reply before the 300 ms
deadline. It closed in the challenge phase with error 24. These
observations do not locate the lost or delayed reply. The failed
replacement had no publication or receipt. Both radio stops were
confirmed and the dashboard reported the timeout.

The [rate checker](../wifi_library_rates.py) requires the previous
60 receipts to match in order. It also checks the empty final request
on both laptops. It reports a failed session and excludes the failed
request from the byte and latency samples. The first request through
the last completed readback spanned 453.915 seconds including live
edits, or 1.109 Mbit/s. The 59 follow-up receipts took a median
2.128 seconds. The next prompt took a median 7.365 seconds.

The next run omitted the live edits. It confirmed 44 guides in
192.479 seconds (1.918 Mbit/s). Request 15 needed an extra receipt
send and only one publication. On request 45, the Predator verified
the entire guide. The Bluetooth operator read five matching samples
and the same receipt after transmissions 11,664 and 11,665. The
ThinkPad Wi-Fi owner never accepted that receipt. The station
reported 45 local publications. Only 44 count as deliveries.

A repeat with live edits confirmed 17 guides in 137.098 seconds.
During request 18 the station received 360 blocks before transmission
4,499 returned status `0x83`, the radio retry limit. It stopped in
the download phase with error 15 and left no partial publication.
All three long version 74 runs stopped before the 64-guide limit.

### Repeating an incomplete exchange

Version 75 keeps the same two archives and signed upload size.
When a reply is missing it can repeat an opening twice with the
same identity. A completed application transmission that reaches
the radio retry limit can use the existing bounded read loop. Only a
matching application response counts. A missing acknowledgement
allows one more cached receipt send than version 74, for three total.
The controller checks that each retry sends just one frame and the
Bluetooth fingerprint remains the same.

The ThinkPad group owner stayed open throughout the physical tests.
It ran the original code that ignores repeated openings. The new
owner's ability to return the identical reply before accepting the
first read was tested in the native simulation only.

The Predator completed **64 of 64 requests** on version 75 without
live edits. Each of the 32 handbook and 32 reference receipts matched.
The station counted 16,592 transmissions. These comprised four for
association and key setup, 70 openings including six repeats, 16,453
reads including 69 extras and 65 receipt sends. For guide 19 the
Bluetooth operator read the same fingerprint after transmissions
4,931 and 4,932. The second send was acknowledged. The station
recorded 76 unconfirmed transmissions. This counter combines zero
statuses and exhausted retries, so it cannot show how often each
occurred.

The station consumed 85,106 receive buffers and reported 1,027
duplicates, zero rejected blocks and zero remapping faults. The
dashboard advanced 293 windows. The first receipt took 47.680 s
from command launch. Across the 63 follow-ups, median publication
took 1.412 s (5.943 Mbit/s), receipt confirmation 2.309 s and
readiness for another request 4.290 s. From first request through
last readback, 64 MiB in 290.235 s gave 1.850 Mbit/s.

The next two attempts with live edits never opened a station.
Version 75 waited for the group beacon for approximately 1.1 seconds
each time. The link reports lasted 1,101,342 and 1,101,360 µs. Both
ended at stage 3 with error 5, no transmission and no request. The
checker includes them in the number of starts. Version 76 extends
the discovery interval to 2.2 s and shifts the later association
deadlines by the same amount. The download protocol stays the same.

### A full run with live dashboard updates

On version 76 the Predator completed **64 of 64 requests** with live
edits. It had already reached the second management request at
181,475 µs (`before` in the link report). This start did not need the
extra discovery time. The two earlier misses remain unexplained.
The operator confirmed the opening card and 64 updates showing a
shortcut from each replacement guide. The dashboard advanced 536
windows.

The Predator recorded 16,598 transmissions. Four were for association
and key setup, 66 for openings including two repeats, 16,463 for block
reads including 79 extras and 65 for receipts. On guide 10 the same
receipt survived transmissions 2,629 and 2,630. The station counted 88
unconfirmed transmissions, 87,172 receive buffers consumed, 1,176
duplicates, zero rejected blocks and zero remapping faults.

The station opened 53.018 s after launch. The first receipt took
61.284 s from launch. The command exited at 597.440 s. The 64 requests
spanned 529.366 s from the first request through the last readback.
This interval excludes setup and shutdown.

The first four times below are medians across the 63 follow-up
requests in each run. Each row's final column uses all 64 deliveries
and the full request interval. Publication alone gave median payload
rates of 5.943 and 6.124 Mbit/s respectively.

| Run | Publish (s) | Receipt (s) | Ready (s) | After receipt (s) | Sustained Mbit/s |
|---|---:|---:|---:|---:|---:|
| Version 75 without live edits | 1.412 | 2.309 | 4.290 | 1.967 | 1.850 |
| Version 76 with live edits | 1.370 | 2.248 | 7.844 | 5.506 | 1.014 |

At the nearest-rank 95th percentile the wait for the next prompt
was 5.881 s without live edits and 10.709 s with them. Most of the
median wait with live edits came after the receipt. Acknowledging the
dashboard write itself took a median **134.19 ms**.

The controller issues seven Bluetooth reads after the receipt for each
guide. Five check [archive samples](../wifi_handbook.py) and two read
[transfer reports](../wifi_join.py). With live edits, the controller
also checks keyboard focus, reads two [dashboard snapshots](../operator/dashboard.py)
of eight requests each, writes the card and [reads it back](../operator/progress.py).
That brings the total from seven to 26 calls. These are counts from
the controller code, excluding retries. The two runs took place in
sequence on different builds. They do not isolate the time spent
in each read or in rendering.

### Accounting and shutdown

After the two controls, 10 of 12 station starts associated. Across
all three versions the Predator received 283 requests and published
281 guides locally. Both laptops confirmed **280 deliveries** (280 MiB),
including 270 follow-ups on an existing link. The three unconfirmed
requests above contribute no bytes. Across the 280 confirmed guides
the median rate through publication was 6.185 Mbit/s and the fastest
was 7.782 Mbit/s. These figures describe padded archives in one
direction. They do not establish a maximum link rate.

For the 270 confirmed follow-ups the station timed each 72-byte
opening request through the matching reply, including any repeats.
This took 2.515 ms at best, 15.253 ms at the median and 103.666 ms
at the nearest-rank 95th percentile. The fastest full publication
took 1.078 s. The shortest time to a confirmed receipt on the
controller was 1.888 s. These minima can come from different guides.

All 28 calibration and runtime cycles confirmed the radio stop,
translation off and dashboard restoration. The view, selection and
mouse state were preserved. The Bluetooth controller recorded zero
retries. The ThinkPad kept one group open for 3,495.098 s. All 13,614
uplink samples reported continuity and the carrier change count
stayed at 42. After the final run the group interface and temporary
directory were removed. The Predator reported enrollment erasure
status 2. A complete cache check matched all 47 parts without sending
any. Bluetooth reconnected to the same generation 13 digest with no
pending trial or staged upload. The final Wi-Fi card reads
`64 MIB TWICE. OFFLINE`.

### Native and guest checks

The [native test](../../tests/test_wifi_library.py) connects the C
station's transmit and receive queues to the Python group owner.
It simulates registers, time, association, dashboard and the radio.
The files, block checks, whole-file checks, receipt handling and
request logic use the implementation that runs on the laptops.

The automatic test delivered the handbook, the operator reference and
the handbook again. The last request followed 21 simulated idle seconds.
The owner deliberately discarded the first receipt. Its retry used the
same fingerprint. The station completed 768 reads and four receipt sends.
With four association transmissions and three challenges, the station
counted 779 transmissions in all. The owner verified three distinct
receipts. A separate test compared all 1,048,576 bytes of the replacement
with the reference. The 64-request run completed 16,516 transmissions
and crossed 65,535 received packets. A 65th request was refused.

One run lost the first opening reply, simulated a read returning
`0x83` and lost the first two receipts before the owner saw them.
The station finished the guide and the next request with 513 reads
and two publications in total. A separate run delivered the delayed
original reply during the download and counted one duplicate.

Other tests withheld three successive acknowledgements, delivered a late
block after publication, stalled the second guide after one window,
expired enrollment four blocks into a replacement, cancelled with and
without a confirmed stop, and repeated old requests.
An interrupted replacement left no readable bytes. A confirmed stop
restored the simulated cache byte for byte. An unconfirmed stop left
the borrowed pages reserved.

All six [guest runs](x86-touch/wifi-library-guests.json) uploaded the
29,496-byte signed station, checked the idle state in the absence of
a radio and verified dashboard restoration and translation off with
zero retries. KVM and TCG each ran all three versions. The program body
is 29,184 bytes. The handoff measured 6,691 lines for version 74 and
6,707 for version 75. Version 76 measured 6,710 lines including
the unchanged 3,995-line boot path.
The USB catalog still ends at version 72.

The [repeat procedure](../WIFI.md#several-guides-on-one-association)
distinguishes these tests from the radio measurements. Only the
simulated test removed the peer during a transfer. Recovery across a
real disconnect, sustained bidirectional transfers of incompressible
data and a verified power-off repeat remain open.

## Fewer Bluetooth reads per guide

On 20 December the ThinkPad compared dashboard updates on the same
generation 13 receiver and version 76 station as the
[previous run](#several-guides-on-one-association). The station and
USB image stayed unchanged. Only the controller changed. See the
[repeat procedure](../WIFI.md#timing-the-dashboard-checks).

### Isolating the display update

In the [isolated measurements](x86-touch/wifi-edit.json) the station
used a blank peer binding. The loader reported stage 0 before and after
all twelve edits on each platform. The Predator reported translation
off on both sides of the trial. Each edit included a separate focus
check, one write, a readback of the card and two dashboard snapshots.
There were six edits per path in alternating pairs, with equal message
lengths and no Bluetooth retries.

The full snapshot took eight reads. The compact snapshot needed five.
Diagnostics page 1 already contains both the PAD1 marker and the
receiver build ID. The edit verifier uses neither media status nor
pointer statistics. It still compares the signed companion's digest
and version with the live record, checks the actual running version,
and checks keyboard focus, frame and edit counters, sequence and
receipt. A different retained card fails the update.

| Platform | Full, 19 calls | Compact, 13 calls |
|---|---:|---:|
| Predator over Bluetooth | 3,180 ms | 2,355 ms |
| KVM with simulated Bluetooth | 148 ms | 108 ms |
| TCG with simulated Bluetooth | 148 ms | 108 ms |

Times are medians for the entire edit. On the Predator the write
acknowledgement alone took about 120 ms on both paths. Reading the
128-byte identity page took about 300 ms each time. Both guest
[companion runs](../companion.py) also checked the visible cues, Tab,
local typing and restoration after explicit stop, disconnect and
local takeover.

### Comparing edits on one Wi-Fi association

The running [progress writer](../operator/progress.py) can go further.
It checks the boot build on the opening card and reuses that identity
for the same operator and uninterrupted connection. A changed client,
transport, connection count or retry count invalidates that check.
Both snapshots still read the release record, the active program's
own version, the keyboard destination and the dashboard status. No
active program or foreground state is carried forward.

In the [live comparison](x86-touch/wifi-edit-live.json) the silent
control transmitted nothing and both laptops confirmed authorization
in the second control. The Predator then alternated the handbook
and reference for 24 requests on one association. Within every four
requests the full check ran first and last. Each path therefore
handled six of each title. All 24 updates read back the expected
shortcut. The radio recorded four unconfirmed transmissions,
four extra reads and zero rejected blocks. The dashboard advanced
170 windows.

| Median per guide | Full | Compact |
|---|---:|---:|
| Verification on the Predator | 1.267 s | 1.217 s |
| Confirmed receipt on the controller | 2.091 s | 2.105 s |
| Bluetooth calls after receipt | 26 | 18 |
| Five archive samples and two reports | 1.957 s | 1.950 s |
| Dashboard calls including focus | 3.315 s | 1.814 s |
| Receipt to next prompt | 5.274 s | 3.773 s |
| Request to next prompt | 7.380 s | 5.925 s |

The controller timed each call after the final Bluetooth receipt and
kept the operation number, page and elapsed microseconds. The dashboard
and archive rows sum calls within each guide before taking the median.
The two prompt rows use the controller's full intervals, including
local work. The medians need not add up. The wait after receipt ranged
from 5.101 to 5.762 s with full checks and from 3.662 to 4.037 s with
compact checks. Five 128-byte archive samples alone took a median
1.582 s on the compact path. The controller still checked all five
and matched the complete archive digest and the separate Wi-Fi receipt.

### Full run with the shorter checks

The next run used the default companion writer for all 64 requests.
All 64 guides and their dashboard updates were confirmed. The station
consumed 86,660 receive buffers, counted 1,058 duplicate blocks or
replies, rejected none and advanced 391 dashboard windows. Across
16,536 transmissions there were four for association and key setup,
65 openings, 16,403 block reads and 64 receipts. Nineteen transmissions
had unconfirmed status. There were 19 extra reads. These counters
cannot establish a one-to-one correspondence.

On guide 12 the station issued a second opening. The opening interval
was 151,285 µs. The revised ThinkPad owner counted one repeated reply
on this association, the first such observation in these hardware
records. The station published the guide once. The counters cannot
tell which reply arrived first or whether the original was lost.

Across the 63 follow-up requests, median publication took 1.208 s
(6.942 Mbit/s). A confirmed receipt took 2.054 s. Readiness took
5.834 s at the median and 7.005 s at the nearest-rank 95th percentile.
The median wait after receipt was 3.663 s. The complete 64 MiB took
388.535 s of active station time, giving **1.382 Mbit/s** with live
edits. This interval begins at station opening and includes the opening
card and all requests through the local stop. It excludes calibration,
program uploads, association and the subsequent cleanup. Using that
same clock, the earlier 64-guide run with live edits measured
1.006 Mbit/s. Radio conditions differed, so use the 24-guide comparison
to assess the effect of changing the dashboard checks.

Both runs used the padded public archives from commit
`d5306d21a35d28a759c9edeece1aaf1e980d0b33`. The ThinkPad confirmed
88 distinct receipts for 88 publications. The median payload rate
through publication was 6.803 Mbit/s and the peak was 7.951 Mbit/s.
This is one-way delivery of two known archives on a warm boot.
Recovery from a physical disconnect during a download, latency of
local input under load and a power-off repeat remain unverified.

One group stayed open for 906.856 s across both controls and both
runs. All 3,516 uplink observations passed and the carrier change
count stayed at 42. All eight calibration and runtime cycles confirmed
a radio stop, translation off and restoration of the foreground with
no Bluetooth retries. The temporary interface and directory were
removed. The Predator reported erasure status 2. The cache matched
all 47 parts without an upload. A new Bluetooth connection reported
the same generation 13 digest with no trial or staged update. The
final card read `64 MIB ON 1 LINK. OFFLINE`.

Recompute the measurements from the repository root. The live
[report checker](../wifi_library_rates.py) matches the two endpoints
before computing the timing comparison. The
[tests](../../tests/test_wifi_edit.py) also rebuild the isolated timing
summaries from the individual calls.

```sh
python3 -m bench.wifi_rates --summary bench/results/x86-touch/wifi-edit-live.json
python3 -m unittest tests.test_wifi_edit
```

## A changed offer before authorization

The [revised stations](../WIFI.md#a-changed-offer-before-authorization)
build from the same 32 KiB bank layout. On 20 December 2026 the active
and earlier templates all rebuilt with their separate header digests.
The [native test](../../tests/native/wifi_wpa.c) exercised an identical
opening and changed offers before and after the second message. The
existing known-answer exchange still completed. GCC with address and
undefined-behavior sanitizers and Clang 21 ran the test. The
[host tests](../../tests/test_wifi_reassociate.py) cover the two-attempt
limit, group identity, cleanup, missing evidence, interrupted retry and
journal. The reference [supplicant](https://android.googlesource.com/platform/external/wpa_supplicant_8/%2B/354414562024b5281f61514b03569fc5eb1560c9/src/rsn_supp/wpa.c)
has separate pending and installed state. POSITRON starts over from
association because this trial has only one transmit sequence.

| Signed guest program | KVM | TCG | Bytes sent for program |
|---|---|---|---:|
| 77 authorization | [run](x86-touch/association-v2/authorize-kvm.json) | [run](x86-touch/association-v2/authorize-tcg.json) | 21,304 |
| 85 library | [run](x86-touch/association-v2/library-kvm.json) | [run](x86-touch/association-v2/library-tcg.json) | 29,496 |

Each trial used a non-transmitting binding and temporary guest keys.
Both cycles in every run reported no radio, no retry, translation off
and the same dashboard state. The guests exercise ordinary upload,
dispatch and cleanup. They cannot demonstrate a restarted handshake
or successful association. The earlier physical evidence remains
specific to those earlier programs.

```sh
python3 -m unittest tests.test_wifi_reassociate tests.test_wifi_board
for a in kvm tcg; do
    python3 -m bench.wifi_load --accel "$a" --dashboard preload --authorize
    python3 -m bench.wifi_load --accel "$a" --dashboard preload --library
done
```
