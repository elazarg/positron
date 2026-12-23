# What transfers to an unfamiliar pointing device?

**21 December 2026.** The target was the built-in Synaptics **06CB:CD41**
HID-over-I²C touchpad in the Acer Predator PH315-52. We held out the
whole device. We could recover the field order of its five-contact
report from synthetic examples with at most three contacts. A rule
using the common field order did just as well. The most useful transfer
between different device classes was knowing what to observe during a
specific movement.

The test used descriptions of real devices, executable simulations
and an independent USB mouse model. All movements were artificial.
The Predator, its Windows drive and the SanDisk were outside the run.
[Reproduce or export the data](../hid/README.md) from the project root.
These measurements were made with pending changes on `eb9e7afc`.
The publishing commit contains the experiment and its inputs.

## HID over I2C in the portable map

**23 December 2026.** Can the same driver turn each laptop's declared
contact fields into useful motion? In [six guest boots](hid-transfer/i2c-v1/runs.json)
it did. Each stroke ended with a lift reporting zero coordinates. The
cursor stayed where the finger left it. A simulated tap selected Processor,
then a button report selected Bluetooth. KVM and TCG agreed on every
position in the 960 × 600 map within a 1024 × 768 display.

| Layout and KVM screen | X and Y maxima | Contact ID width | After first lift | After second lift | Bus transactions per boot |
| --- | --- | --- | --- | --- | --- |
| [ThinkPad 2C2F:0028](hid-transfer/i2c-v1/thinkpad.png) | 3648 × 2112 | 6 bits | (311, 110) | (91, 110) | 22 |
| [Predator 06CB:CD41](hid-transfer/i2c-v1/predator.png) | 1236 × 896 | 3 bits | (311, 110) | (92, 110) | 22 |
| [Invented pad](hid-transfer/i2c-v1/packed.png) | 4095 × 4095 | 5 bits | (310, 110) | (90, 110) | 17 |

The [ThinkPad Linux observation](hid-transfer/i2c-v1/linux.json) found
`i2c_hid_acpi` and `hid-multitouch`. One device advertised absolute X/Y
and relative X/Y on separate input nodes. We checked capabilities only.
The 499-byte report descriptor matched the earlier ThinkPad digest.
The 665-byte Predator descriptor matched its [hardware record](x86-touch/predator.json).
Both describe five contacts. The third case tests different assumptions
with one contact, unaligned 12-bit Y before X and an extended feature ID.
No laptop identity enters the [driver](../../gate/x86/i2c_pad/).

The driver uses synchronous [UEFI I²C requests](https://github.com/tianocore/edk2/blob/master/MdePkg/Include/Protocol/I2cIo.h).
We used Linux's [transport](https://github.com/torvalds/linux/blob/v7.0/drivers/hid/i2c-hid/i2c-hid-core.c)
and [multitouch handling](https://github.com/torvalds/linux/blob/v7.0/drivers/hid/hid-multitouch.c)
as references. The [fixture](../hid/pad.py) supplies a scripted endpoint,
including invented register locations, settings and motion at 16 ms per
sample. It checks every request including restoration of the original
mode and any changed switches. After teardown and refresh the draft
`sun` could be extended to `sunrise`. QEMU recorded zero writes or
discards to the guest disk. The largest test image counted 1,966 source
lines, including the map and fixture.

This [rehearsal](../hid/README.md#hid-over-i2c) tests one confident
finger at a time, numbered parallel reports, unsigned axes up to 16 bits
and byte-sized mode settings. There is no learned component or physical
controller in the test. We still need to establish endpoint ownership,
power, the real HID descriptor register and the data-ready signal.
The [four positions on the ThinkPad](PORTABLE-BOOT.md#four-pointer-positions)
remain unexplained. No boot media changed.

## Finding and returning the endpoint

**23 December 2026.** A [second series](hid-transfer/i2c-v2/runs.json)
loaded the same 9,728-byte EFI driver in all six guests. Its 838 counted
lines include the HID parser and UEFI binding. The largest parent used
1,809 lines including the map and simulated buses. Only the parent carries
the device descriptions, bus script and simulated notification source.
The driver occupies the usual pointer file slot on disposable images.
The public boot kit and SanDisk are unchanged.

The [fixture](../hid/route_vm.c) installed two controllers in OVMF.
Another device on the selected controller shared the product GUID.
A device on the other controller also shared the target's index, revision
and bus address. The driver used the selected controller's catalog and
host child relationships, following the [EDK II I²C bus implementation](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Bus/I2c/I2cDxe/I2cBus.c).
OVMF provided the actual protocol database, image loader, ownership
checks and driver disconnection. All I²C transfers were simulated.

* With no ready callback, a mismatched bus configuration, a duplicate
  address or identity, a revision mismatch, two matching children or an
  enumeration error, binding failed before any transfer. The same held
  for an endpoint with a child or an existing driver. The owner retained
  its claim.
* With the correct route, repeated binding and an idle poll produced no
  further traffic. Ten notifications reproduced the cursor positions,
  card selections and draft from the first experiment under KVM and TCG.
  Neither other endpoint received a transfer.
* Losing the notification source cancelled input. An injected failure
  on the first restore write left the driver attached. OVMF then called
  Stop through DisconnectController. The retry restored the settings
  and released ownership. Including that retry, each laptop script took
  23 transactions and the invented pad took 18.

The [Linux observation](hid-transfer/i2c-v2/linux.json) associates
`\_SB_.PC00.I2C0.TPD0` with `PNP0C50` and PCI `0000:00:15.0`.
The matching interrupt action is on `intel-gpio`, hardware IRQ 171,
level triggered. That number alone cannot identify a GPIO register
or polarity for POSITRON. Linux [asks ACPI for the HID descriptor
register](https://github.com/torvalds/linux/blob/v7.0/drivers/hid/i2c-hid/i2c-hid-acpi.c).
The sysfs records we read do not establish that register, the actual
bus address, the firmware owner or whether the pad is powered at boot.
No guest value should be substituted for these facts.
[Repeat the tests](../hid/README.md#uefi-binding) without a reboot.

## Replaying the ThinkPad firmware

**23 December 2026.** The ThinkPad's own ACPI code selected I²C address
`0x2C`, HID descriptor register `0x0001` and 400 kHz when given the
installed pad's IDs. A second possible pad used the same address and
returned a different register. Knowing only the I²C address would have
left both candidates.

| Identity supplied to firmware | Returned device | Address | HID register | Guest reports |
| --- | --- | --- | --- | --- |
| 2C2F:0028 (installed) | SNSL0028 | 0x2C | 0x0001 | ThinkPad layout |
| 06CB:CFA8 | SYNA802E | 0x2C | 0x0020 | Invented layout |
| 04F3:32B5 | ELAN06D4 | 0x15 | 0x0001 | Invented layout |
| FFEE:ABCD | No match | — | — | Refused before boot |

**Method.** A read-only copy of the ThinkPad ACPI tables contained a
six-entry model table in the DSDT. Disassembling all tables together
reported duplicate namespace entries. We disassembled and replayed the
DSDT alone. An [offline overlay](../hid/thinkpad_acpi.asl) supplied the
vendor and product, selected the modern GPIO path and substituted pin
`0x55` for the value normally calculated during initialization. ACPICA
simulated operation regions and skipped automatic `_STA` and `_INI`.
The overlay called the firmware's own selector and HID `_DSM` revision 1,
function 1, as used by [Linux](https://github.com/torvalds/linux/blob/v7.0/drivers/hid/i2c-hid/i2c-hid-acpi.c).
We read `_CID`, `_HID` and `_CRS` in the same simulated namespace.
Each model started fresh. ACPICA reported two startup errors for an
unrelated watchdog identity method, `CWDT._HID`. The selected methods
returned results in all four cases. Two runs produced identical
[method results](hid-transfer/i2c-v3/firmware.json). The raw table
copies were deleted.

**Guest check.** The [decoder](../../gate/x86/i2c_pad/resources.h)
accepts one seven-bit I²C consumer and one exclusive active-low level
GPIO interrupt matching the supplied wiring. See the [ACPI resource
formats](https://uefi.org/htmlspecs/ACPI_Spec_6_4_html/06_Device_Configuration/Device_Configuration.html).
The [six guest boots](hid-transfer/i2c-v3/runs.json) used the identical
9,728-byte driver from the preceding experiment. Each simulated bus
required the address and register in the table. Both accelerators
reproduced the earlier cursor positions, selections and draft, including
the restore retry. The largest parent counted 1,884 lines.

**Hardware limits.** Only the first identity matched the running
ThinkPad. The other two are routing controls. Neither the substituted pin
nor the Linux hardware IRQ number proves a physical pin mapping. The
guest receives evaluated resources as inputs. POSITRON still needs
boot-time discovery, power confirmation and a working notification source.
No physical pad transactions were issued by this experiment.

The current Linux boot also logged one mismatched feature report for
the installed pad. The [Linux check](https://github.com/torvalds/linux/blob/v7.0/drivers/hid/hid-multitouch.c#L481-L515)
compares report IDs. The message omits the requested ID. A native test
injected a wrong ID before and after configuration writes. The driver
stopped before writing in the first case and restored changed settings
in the second. The warning does not explain the four cursor positions.
[Repeat the experiment](../hid/README.md#acpi-resources).

## Hold out a device

A [HID report descriptor](https://docs.kernel.org/hid/hidintro.html)
normally supplies the field meanings. Use them when available. Here
we deliberately hid the labels to measure how much the remaining
structure implies. The parser still supplied the scalar boundaries,
ranges and relative flags. The device class was available to the
experimenter choosing donors. The classifier received no usage,
class, manufacturer, model, report ID or collection name.

The [field table](hid-transfer/fields.jsonl) has 123 input reports
from 111 sources. It combines 109 literal fixtures from the
[Linux v6.18 HID selftests](https://github.com/torvalds/linux/tree/v6.18/tools/testing/selftests/hid/tests),
the Predator's 665-byte descriptor checked against its
[physical recording](x86-touch/predator.json), and the 499-byte
descriptor Linux exposed on the ThinkPad for **2C2F:0028**.
There are 13 touchpads, 89 touchscreens, six mice and three game
controllers. Sources include synthetic tests and closely related
models. The 13 touchpads have only nine distinct sequences of offsets
and widths. The authors already knew the Predator's driver.

The [classifier](../hid/transfer.py) compares width, starting bit
within the byte, sign of the minimum, bit length of the maximum,
relative flag and widths of the two fields on either side. Each
difference costs one. All nearest examples must agree on one usage.
Extra copies get no votes. Remove all reports from the test source
before fitting. Repeat for each touchpad.

| Donors | All 237 fields, right / wrong / unknown | Entire reports correct | Predator's 28 fields, right / wrong / unknown |
|---|---:|---:|---:|
| Other touchpads | 231 / 4 / 2 | 11 of 13 | 28 / 0 / 0 |
| Touchscreens | 66 / 114 / 57 | 0 of 13 | 9 / 15 / 4 |
| Mice | 0 / 65 / 172 | 0 of 13 | 0 / 7 / 21 |
| Game controllers | 3 / 109 / 125 | 0 of 13 | 0 / 16 / 12 |
| All except touchpads | 48 / 78 / 111 | 0 of 13 | 5 / 10 / 13 |
| Every other source | 198 / 9 / 30 | 7 of 13 | 28 / 0 / 0 |

[Per-fold predictions](hid-transfer/transfer.json) show that the
ThinkPad alone sufficed for the Predator. The two share usage order,
with different contact ID widths. Screens gave eight of ten coordinate
fields and the clock. Even when the non-touchpad donors collectively
included all required usages, most assignments failed. With a single
donor per trial, other pads gave 77 complete matches across 156 ordered
pairs. No individual screen, mouse or game controller gave a complete
match on any pad.

Removing all four exact Predator layout twins left eight pad donors.
Removing every 30-byte pad report left seven. Both recovered all 28
labels. Removing every pad that starts with the same five usages
left just one donor and gave 15 right, one wrong and 12 unknown.
This last grouping uses labels to select the split. Its tiny donor
pool confounds sample size with layout similarity. Swapping the tip
and confidence meanings behind the same bits made ten predictions
wrong with no abstentions. The layout alone cannot settle this.

## What synthetic examples buy

We repeated the same labeling task using only invented descriptions.
The [generator](../hid/models.py) supplies the common sequence of
confidence, tip, contact ID, X and Y, then scan time, count and button.
The [variation](../hid/diversity.py) repeats the contact group one,
two or three times. It adds no example with the Predator's five slots.
No training layout has the same sequence of offsets and widths as
any test pad. This comparison uses descriptions only.

| Synthetic training | Labeled fields | Predator, right / wrong / unknown | Entire reports correct |
|---|---:|---:|---:|
| 1,024 single-contact pads | 8,192 | 24 / 0 / 4 | 4 of 13 |
| 630 pads, one to three contacts | 8,190 | 28 / 0 / 0 | 11 of 13 |
| 1,024 pads, one to three contacts | 13,307 | 28 / 0 / 0 | 11 of 13 |
| 1,024 mice | 5,120 | 1 / 23 / 4 | 0 of 13 |
| 1,024 sticks | 5,120 | 9 / 16 / 3 | 0 of 13 |
| Single-contact pads, mice and sticks | 18,432 | 23 / 4 / 1 | 1 of 13 |
| Apply the common order by field count | 0 | 28 / 0 / 0 | 11 of 13 |

The result was identical in all eight runs. We added this exploratory
comparison after seeing the single-contact failures. The rule knows
the generator's order and declines when the field count does not fit.
It left 19 fields unresolved and made no errors. The 630-example
learner instead made five wrong predictions on the two unusual pads.
The common template explains much of this apparent success.

In a [compatibility test](../../tests/test_precision.py) the 630-example
prediction and the seven shorter real-format predictions agreed.
We used the synthetic prediction to compile a report producer. With
the two-byte I²C length prepended, 64 frames matched a hand-built
reference outside the simulated clock, including all five slots.
The existing [C decoder](../../gate/x86/touch/precision.h) produced
the same movements, taps and button events from both sequences. This
exercises packet compatibility. Sensor electronics, I²C transactions,
mode selection and calibration of the physical pad remain untested.

## Generate executable devices

The [emitter](../hid/firmware.py) writes RV32IM machine instructions
directly. A program reads normalized sensor samples, scales absolute
axes or encodes signed deltas, updates its clock and packs fields,
including ones that cross word boundaries. One variant waits for
two identical readings before changing the reported button. Each
device loop runs for 64 samples in QEMU. A Python reference using
one integer per packet checks every byte, including padding. Both
implementations share the field description and sensor convention.
For known devices we model the report format. The manufacturer's
firmware and internal timing remain unknown.

Each run has 4,429 device trials and 283,456 checked reports. Those
trials include paired exercises of the same program and 13 known pad
formats driven by simulated readings. There were 4,345–4,356 distinct
loop binaries per run. A different report ID or axis maximum can
change a binary without changing the operating principle. The 1,024
mouse examples in each run gave only 24 or 25 distinct change-count
vectors. Numbers of programs, reports and independent ideas differ.

On the ThinkPad, eight sequential [timed replays](hid-transfer/checks.json)
took 29.13 seconds total for 2,267,648 reports. The median was 3.63 s
per run. Each elapsed time covers one fresh Python process running
the synthetic check in the [guide](../hid/README.md#reproduce), with
QEMU 10.2.1 and CPython 3.14.4. This includes generation, guest execution,
verification and scoring. It excludes file export and collecting the
two USB recordings. Timings are local observations.

## Learn what changes

The second task asks for **only the first X, first Y and primary
button**. Give the [classifier](../hid/binding.py) four counts per
field. Each is the number of changes within a 12-sample block for
horizontal movement, vertical movement, pressing the button and
rest. The training data use byte-aligned axes. New layouts shuffle
fields with random gaps and introduce motion jitter. The classifier
sees neither sensor inputs nor positions. The harness still knows
the boundaries and cue schedule. A unique assignment for all three
controls is required. Check its decoded values against the stimuli
on 16 subsequent mixed samples withheld from the classifier.

The learned rule uses nearest examples by sum of absolute differences.
The original fixed rule requires three or more changes in one cue
and more than all other blocks combined. After the exploratory runs
we added a simpler rule that selects the unique largest count unless
it is idle. Both fixed rules use the experimenter's cue meanings.

| Method | Correct on 4,096 exploratory layouts | Correct on 4,096 fresh layouts | Wrong / unresolved on fresh layouts |
|---|---:|---:|---:|
| Original fixed rule | 4,076 | 4,081 | 0 / 15 |
| Largest count | 4,096 | 4,095 | 0 / 1 |
| 16 synthetic mice | 4,093 | 4,086 | 0 / 10 |
| 16 synthetic pads | 4,082 | 4,087 | 0 / 9 |
| 16 synthetic sticks | 4,089 | 4,083 | 0 / 13 |
| 1,024 examples of any one class | 4,096 | 4,095 | 0 / 1 |
| All 3,072 examples | 4,096 | 4,095 | 0 / 1 |

The largest-count rule and full models agreed on the one unresolved
case, device 334 in [seed 20261222](hid-transfer/synthetic-20261222.json).
Y changed five times in each movement block. For each complete
correct assignment, all 16 withheld readings matched. On the 13
observed pad formats, each full model and the largest-count rule got
all 12 that had a primary button. The ELAN 04F3:313A fixture exposed
only buttons two and three. They made no assignment there.

### When more data cannot answer

In the four fresh runs, each full model and the largest-count rule
gave the same results on the following controls.

| Change to calibration | Outcome across 256 cases |
|---|---|
| Second button mirrors the first | All unresolved |
| No press | All unresolved |
| Exchange horizontal and vertical cues | All wrong, all failed the later readings |
| Alternate the raw switch every sample on a filtering device | All unresolved |
| Keep each state for three samples on the same programs | All correct, all later readings matched |

The switch tests share the exact programs and motion schedule. Only
the cadence of the press changes. Both schedules were chosen by the
experimenter. Choosing an informative probe autonomously is still open.

### Check a different implementation

A [separate trial](../hid/usb.py) captured only QEMU's own emulated
USB mouse while portable POSITRON v0.13.6 ran on disposable PCs under
[KVM](hid-transfer/usb-kvm.json) and [TCG](hid-transfer/usb-tcg.json).
The x86 driver handled the mouse. The framebuffer showed Bluetooth
selected at the start and Processor at the end. Both guest disks
were unchanged. The two runs produced identical reports.

Here the candidate positions were every signed byte for each axis
and every individual bit for the switch. Training on 16 simulated
pads sufficed to locate X at bit 8, Y at bit 16 and the button at bit
0. All 16 withheld actions matched the separately recorded commands
on both boots. Both fixed rules tied this result. Two accelerators
exercise a single mouse implementation.

**Implication for Ganglion.** Use a device's declared contract first.
For an uncertain field, a familiar template can suggest a candidate.
A known movement can test that candidate even across device classes.
Keep an independent observation for detecting a misleading cue.
This experiment supplies no evidence that a neural model improves
the decision or that this procedure generalizes to arbitrary firmware.
