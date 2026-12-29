# Read AC and battery status in a disposable UEFI guest

The [Predator survey](../results/X86-BLE.md#predator-driver-inventory)
found `_PSR`, `_BIF` and `_BST` in ACPI table bytes. Which device owns
each name? Which fields does it read? What should the operator display
if one byte is missing?

This study answers those questions on a [synthetic machine](power.asl).
The guest finds the table, resolves the field references and reads supplied
snapshots in RAM. No part of the reader can issue an embedded controller
command. The [results](../results/POWER.md) concern this guest alone.

## Try it

From the repository root, use a host C compiler for the first check.
The guest trial also needs the [x86 build tools](../../worlds/portable/README.md#try-it),
Linux, QEMU with OVMF and the ACPICA utilities `iasl` and `acpiexec`
from Ubuntu's `acpica-tools` package. Use `--accel tcg` for a machine
without KVM. The default runs both accelerators.

```sh
python3 -m unittest tests.test_power
out=$(mktemp -d)
python3 -m bench.power > "$out/power.json"
cat "$out/power.json"
```

Read the `console` entries for `unplug`, `under load`, `reconnect`,
`missing status byte` and `recovered`. An online source can coexist with
an idle battery. After a failed status read, the full capacity can still
be known while the percentage is unknown.

The [runner](__main__.py) builds one EFI application and boots it from
a temporary read-only USB image. QEMU receives a fresh copy of OVMF
variables on each boot. The guest has no other disk or network. This
command never installs a firmware table on the host. Leave both ASL
files in this test. The [stimulus method](oracle.asl) belongs only in
`acpiexec` with its default operation region simulation enabled.

## What the reader accepts

1. [UEFI](guest.c) follows the ACPI 2.0 configuration entry through the
   RSDP and XSDT. Referenced structures must fit within ACPI reclaim
   memory or NVS. Exactly one test SSDT must have the OEM identifiers
   `POSITR` and `PWRSENSE`. These labels select test input and confer no
   authority. The reader checks bounds and checksums before binding.
2. The [AML recognizer](aml.c) accepts one complete, ordered grammar
   within 4 KiB. The system bus scope declares a single embedded
   controller region of at most 32 bytes, named 8/16/32-bit fields in
   byte access mode, an ACPI0003 adapter and a PNP0C0A rechargeable
   battery. Methods can return constants, field values or packages in
   the supported shapes. The battery supplies either `_BIF` or `_BIX`
   (revision 0 or a non-swappable revision 1 pack). Even a bitwise AND
   in `_PSR` prevents binding. There is no general AML interpreter.
   See the [AML grammar](https://uefi.org/specs/ACPI/6.5/20_AML_Specification.html).
3. The [reader](power.c) checks the attachment, region and synthetic
   timestamps before using the bytes. The test supplies a fresh
   snapshot for each case. The guest withholds values more than five
   simulated seconds old. This cutoff is a test parameter. Timing,
   frame coherence and attachment identity come from the fixture.
4. [Device status](https://uefi.org/specs/ACPI/6.5/06_Device_Configuration.html)
   gates the individual readings. A working battery bay can be empty.
   A missing byte invalidates all values of the affected method. The
   [power objects](https://uefi.org/specs/ACPI/6.5/10_Power_Source_and_Power_Meter_Devices.html)
   distinguish adapter use, charge direction, critical state and charge
   limiting. Capacity and rate use mWh and mW or mAh and mA. Percentage
   is the integer part of 100 times remaining capacity divided by last
   full capacity. Unknown units, an invalid denominator or remaining
   above full suppress the percentage. A measured zero remains visible.

The [inputs](study.py) reach the EFI text console as a colon, hexadecimal
data and a period. The prefix carries the attachment (4 bytes), region
base (1), validity mask (4), observation time and evaluation time
(4 each), in big-endian order. Bit zero marks the first region byte
valid. The rest is the region in address order. Only the supplied RAM
array can satisfy a field reference.

## Before a Predator trial

The current [physical evidence](../results/x86-touch/inventory-physical.json)
establishes neither an active namespace nor a register layout. An actual
adapter would need to resolve the active device paths and dependencies
across tables, check ownership and synchronization with firmware, and
collect a coherent, timestamped observation. A method named like a query
can still have side effects. The test region address is invented.

Keep the [physical checks](../../gate/x86/ROADMAP.md#power-and-local-work)
open until independent observations agree during AC removal, load,
reconnection and failed reads. Temperature, runtime estimates, sleep and
charge control are outside this experiment.
