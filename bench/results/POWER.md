# Can POSITRON tell a failed battery read from an empty battery?

**30 December 2026 · synthetic devices in QEMU.** Yes. A missing byte
left the percentage unknown. A complete reading of zero showed **0%**
and the critical flag. When the next reading was valid, the same EFI
program displayed the new value. Physical Predator battery status
remains unknown.

The [recording](power/guest-v1.json) covers ten boots. KVM and TCG each
booted the same 7,680-byte application five times. Two boots per
accelerator supplied 22 snapshots each. All 88 console replies matched
the [expected text](../power/study.py). The other six boots offered
no test table, a method containing an unsupported expression or two
candidate tables. All six reported `unsupported`.
A second run of all ten boots produced a byte-identical JSON file.

| Simulated observation | Guest result |
| --- | --- |
| Adapter in use, battery charging | 20,000 / 40,000 mWh, 50%, 2,000 mW |
| Unplug under load | 16,800 / 40,000 mWh, 42%, discharging at 25,000 mW |
| Adapter back, charge limit active | 80%, idle, 0 mW |
| Current instead of power | 3,000 / 5,000 mAh, 60%, 250 mA |
| Missing voltage byte in the status package | `failed _BST`, last full capacity still known |
| Only adapter read failed | AC unknown, charging at 50% |
| Other attachment or region | `wrong source` |
| 5,000 then 5,001 simulated milliseconds old | First reading shown, second marked stale with values withheld |
| Fresh reading after the failures | 25%, discharging at 9,000 mW |

## Check the interpretation independently

The [first table](../power/power.asl) uses `_BIF`. The second uses
`_BIX` and swaps the locations of remaining and last full capacity.
The same hard-coded offsets would reverse numerator and denominator.
The guest recovered both layouts from their field declarations.

ACPICA's `acpiexec` evaluated the two layouts independently on five
complete snapshots each. The harness checked both device status words,
adapter use, battery units, design and last full capacity, rechargeable
type and the four battery status integers. The recording stores the
matching readings once in `acpica_both_layouts`. The status array gives
flags, rate, remaining capacity and voltage in that order. ACPICA and
the guest share the synthetic inputs. The missing-byte and age rules
belong to POSITRON and have no ACPICA comparison.

Follow the [reproduction guide](../power/README.md#try-it). The final
checks ran with the study sources still uncommitted on `c7ec0b15`.
They used Ubuntu's ACPICA 20251212, Clang 21.1.8, Rust 1.97.1's linker and QEMU
10.2.1 with OVMF. Different compiler versions can change the file
digests. The [host tests](../../tests/native/power.c) also passed with
AddressSanitizer and UndefinedBehaviorSanitizer on GCC 15.2. They use
another field layout and check corrupt tables, missing bytes, the
firmware memory map and all 256 values of the status byte.

```sh
out=$(mktemp -d)
cc -std=c11 -O1 -Wall -Wextra -Werror -fno-omit-frame-pointer \
  -fsanitize=address,undefined -fno-sanitize-recover=all -Ibench/power \
  bench/power/aml.c bench/power/power.c tests/native/power.c -o "$out/checked"
python3 - "$out/checked" <<'PY'
import subprocess, sys
from tests.test_power import table
for extended in (0, 1):
    subprocess.run([sys.argv[1], str(extended)], input=table(extended), check=True)
PY
```

No physical firmware methods ran. The virtual controller is a supplied
array. Its register addresses, data and timestamps are invented. The
[Predator survey](X86-BLE.md#predator-driver-inventory) provides no
evidence that this restricted grammar applies to the laptop.
