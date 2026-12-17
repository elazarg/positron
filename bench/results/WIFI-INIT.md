# Predator INIT continuation, 17 December 2026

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

To check the new header from the repository root with the receiver
toolchain, set `CLANG` and `LLD_LINK` to the compiler and COFF linker
executables if needed. Run this in Python.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from bench import wifi_board, wifi_load
from tools import touch_observer

prior = dict(generation=13, digest=touch_observer.BACKLIGHT_BUILDS[13])
with TemporaryDirectory() as tmp:
    raw, meta = wifi_board.template(
        Path(tmp), Path("bench/wifi_init.c"), 34, wifi_load.INIT_SHA,
        prior=prior, includes=(Path("bench/wifi_live.h"), Path("bench/wifi_queues.h")),
    )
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
display paths ran to completion. No trial ran on the Predator.

The [current Predator boot](DISPLAYS.md#dashboard-on-the-predator)
and these guests share a dashboard digest. Their receivers differ.
The [original](x86-touch/physical13.json) costs 3,740 resident lines.
The [USB build](x86-touch/dashboard-boot.json) costs 3,994 with the
additional driver and startup code. Adding the same 260 lines for the
loader and version read would raise the latter to 4,254. The 4,000-line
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
