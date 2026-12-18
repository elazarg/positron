# Predator INIT and runtime, 17–18 December 2026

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
