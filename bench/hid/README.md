# Generating pointing-device data

These experiments ask two different questions. What can we predict from
a device's description alone? What can we infer from its response to
a known movement? The [measurements](../results/HID-TRANSFER.md) keep
the answers separate. All motion is synthetic. No physical input,
probe, firmware installation or laptop-specific boot image is needed.

The follow-up [input lab](../input_lab/README.md) runs a fresh rule in
the portable workspace. Its build excludes every example and recording
from this study.

The [RV64 reflex lab](../../workloads/reflex-lab/README.md) reuses these
layouts and gestures. Its independent controller can answer new timing
queries, including ones the experimenter did not prescribe. The existing
class driver decodes the reports the proposed handler accepts.

## HID over I2C

The [shared class driver](../../gate/x86/i2c_pad/) can also run against
a simulated endpoint in the portable map. From the project root, use a C
compiler for the native tests and the [portable build tools](../../worlds/portable/README.md#try-it)
with QEMU, OVMF and KVM access for the six guest boots.

```sh
python3 -m unittest tests.test_i2c_pad
out=$(mktemp -d)
python3 -m bench.hid.pad "$out/pads"
cat "$out/pads/runs.json"
```

Compare the positions, selections, restoration and draft with the
[recorded runs](../results/HID-TRANSFER.md#hid-over-i2c-in-the-portable-map).
Each layout has its own disposable image. In this fixture alone the
runner uses F5 through F9 for the first stroke, tap, second stroke,
button and teardown. The model checks each transaction against an
ordered byte script. The host checks the resulting display in QEMU.
The images have no physical endpoint binding.

Optionally run `python3 -m bench.hid.linux_pad` on Linux with a matching
device. This reads HID descriptors, driver names and advertised input
capabilities from sysfs. It never opens an event device or detaches a
driver. The archived descriptions in [pads/](pads/) are enough for
all the automated tests.

### UEFI binding

With the same tools, run the [separate driver experiment](../results/HID-TRANSFER.md#finding-and-returning-the-endpoint)
from the repository root.

```sh
python3 -m unittest tests.test_i2c_route
out=$(mktemp -d)
python3 -m bench.hid.route "$out/buses"
cat "$out/buses/runs.json"
```

The runner builds the child once, pins it in three disposable parents
and uses the existing pointer file slot on their virtual disks. Each
parent registers simulated buses with OVMF before loading the child.
The map appears only after the refusal and ownership checks pass. F9
refreshes it only after a failed restore, a successful retry through
firmware and a check of the resulting open handles. Compare each
`runs` list with the first experiment. The retry adds one transaction.

On the ThinkPad under Linux, `python3 -m bench.hid.linux_route` reads
the ACPI device and controller links and matches interrupt names in
sysfs. Missing or inaccessible IRQ records can leave the list empty.
These observations identify the Linux configuration. They cannot
supply a usable firmware route by themselves.

### ACPI resources

Run the [firmware experiment](../results/HID-TRANSFER.md#replaying-the-thinkpad-firmware)
using the recorded method results. The same guest tools suffice.

```sh
python3 -m unittest tests.test_i2c_acpi tests.test_i2c_pad
out=$(mktemp -d)
python3 -m bench.hid.acpi "$out/resources"
cat "$out/resources/runs.json"
```

The guest parent consumes the evaluated resource bytes and descriptor
register. A separate script checks the bus address and first register
read. The two alternative identities use an invented report format.
Each selection should reproduce the corresponding `thinkpad` or
`packed` run from the UEFI experiment. The host tests also cover
incomplete resources, mismatched wiring and wrong feature replies.

To repeat the earlier offline step, use an existing private copy of the
matching ThinkPad DSDT and ACPICA 20251212 with `iasl` and `acpiexec`
on PATH. This optional command runs as an ordinary user. The script
checks the revision by digest before compiling its test overlay.

```sh
TMPDIR=/dev/shm python3 -m bench.hid.thinkpad_acpi /path/to/DSDT > "$out/firmware.json"
cmp "$out/firmware.json" bench/results/hid-transfer/i2c-v3/firmware.json
```

The overlay depends on this firmware's internal names and runs only
in ACPICA's simulated namespace. Keep raw firmware tables private.
The guest tests require neither a DSDT nor administrator access.

## Reproduce

Run from the project root with Python 3.13 or later. The archived
[fields](../results/hid-transfer/fields.jsonl) suffice for the first test.
Linux and `qemu-system-riscv32` with the virt machine are needed for
the second. The test uses a temporary RAM file, no disks or network.
Each run checks the generated machine code, sensor vectors, output
bytes and scores against the recorded hashes and measurements.

```sh
data=bench/results/hid-transfer
python3 -m bench.hid.transfer --check "$data/transfer.json"
for seed in 137 269 419 593 20261221 20261222 20261223 20261224
do
  python3 -m bench.hid.synthetic --seed "$seed" --check "$data/synthetic-$seed.json"
done
python3 -m unittest tests.test_hid_transfer tests.test_precision
```

The first four seeds were exploratory. After examining these, we added
a second rule, `peak`. We chose the four consecutive integers starting
at 20261221 for a fresh comparison with the original rule and learned
classifiers. These are random seeds. All runs use the same generator.
For each method, count correct, wrong and incomplete assignments and
report how many reproduce all 16 withheld readings. Keep all failures.

In each result, `scores` compares the motion-based assignments and
`independent_mouse` checks two x86 recordings. The later exploratory
`layout_transfer` comparison uses just the descriptions. To reproduce
its contact variation, [repeat the first group](diversity.py) once,
twice and three times in turn, moving the trailer by the same number
of bits as the added slots. Stop before the next device would exceed
8,192 training fields. This gives 630 devices and 8,190 fields. The
extra descriptions do not contribute to the RV32 report count.

## Use the data

Omit `--check` to print the result. Set `--per-family 8` for a smoke
test, or keep the default 1,024 for a complete batch. Export creates a
new directory. Choose an unused path for each run.

```sh
python3 -m bench.hid.synthetic --export build/hid-137 \
  --check bench/results/hid-transfer/synthetic-137.json
```

The manifest names each group and hashes each batch in order. In each
`group-index` directory, rows in both JSONL files and blocks in both
data files correspond by position. Each batch has up to 512 devices.

| File | Format |
|---|---|
| `device.bin` | RV32IM session at 0x80000000. One loop per device, then a completion word and the QEMU virt finisher. |
| `sensor.bin` | 64 samples of 32 little-endian signed 32-bit words per device, starting at 0x80400000. |
| `reports.bin` | 64 reports per device at 0x81000000. Each is padded with zeroes to 64 bytes. |
| `layout.jsonl` | Report ID, byte count and an ordered list of bit offset and width pairs. Offsets include the report ID. |
| `truth.jsonl` | Model name, full field geometry without usages and a parallel list of usages. |

Sensor words 0–24 hold five groups of X, Y, tip, confidence and contact
ID. Positions are integers from 0 to 65,535. Words 25–27 hold buttons,
28 the contact count, 29–30 signed motion and 31 a spare zero. Absolute
axes use the device's declared maximum. The clock advances once per
sample by the report ID plus one. The `rapid` and `held` programs have a
stateful button that changes only after two matching samples.

Use `pad`, `mouse` and `stick` for training. The other groups are for
evaluation. Never give a learner the executable, sensor values, file
names or truth for a test device. Expose only the anonymous boundaries
and the first 48 reports. Frames 0–11 exercise horizontal motion, 12–23
vertical, 24–35 the switch, 36–47 neither. The scorer retains the final
16 mixed samples. Only the scorer checks raw sensor values. In a
training batch the usage labels supply the targets.

## Independent USB device

The synthetic run replays two recorded USB trials. To collect new ones,
use the [portable build prerequisites](../../worlds/portable/README.md#try-it),
QEMU x86, OVMF and KVM for the first command. The x86 guest uses only
temporary disks. Capture is restricted to QEMU's emulated mouse.

```sh
python3 -m bench.hid.usb --accel kvm > build/hid-kvm.json
python3 -m bench.hid.usb --accel tcg > build/hid-tcg.json
```

Each recording contains the 64 commands and the four bytes of each
completed interrupt read, plus the observed selections and build
identities. The [collector](usb.py) discards timing and all other USB
traffic. Compare the events and reports independently of the local
compiler, QEMU version and accelerator. The existing portable driver
handles the pointer. The learned assignment is scored offline.

## Rebuild the field table

Only this optional step uses [hid-tools 0.12](https://pypi.org/project/hid-tools/0.12/).
Use an environment with that version installed. Supply a Linux v6.18
checkout and two raw HID report descriptors as binary files. The
[collector](corpus.py) checks file digests before using the descriptors.
It extracts only literal data from the three Linux test files and
never executes them.

```sh
python3 -m bench.hid.corpus "$LINUX/tools/testing/selftests/hid/tests" \
  "$PREDATOR_HID" "$THINKPAD_HID" > build/hid-fields.jsonl
cmp build/hid-fields.jsonl bench/results/hid-transfer/fields.jsonl
```

Each line gives the fixture or model, broad application, report ID
(−1 when absent), report length in bytes and fields in bit order.
Each field gives the bit offset, width, logical minimum and maximum,
relative flag and integer HID usage (page in the high 16 bits).
The table retains scalar variable input fields. Padding, arrays and
commands are outside this test. The archived projection has no user
events. The two original lab descriptors are local collection inputs.
