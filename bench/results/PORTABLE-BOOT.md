# A local workspace before laptop drivers

## USB transfer recovery

**29 December 2026 · portable v0.13.9.** Can a USB pointer work again
after firmware reports an error during a press? The
[guest fixture](../portable_boot/README.md#usb-transfer-recovery)
stops the current subscription with a timeout. Both drivers cancel
the pending press at (328, 110). The next report moves eight pixels
with the button still held.

| Shipped file in the same test application | Observed on KVM and TCG |
| --- | --- |
| [v0.13.8](portable-boot/v0.13.9/control.json) | Cursor stays at 328 while the keyboard selects Processor. Drivers says **Active**. After **R**, another move leaves the map waiting for its first USB report. A number key selects Bluetooth. |
| [v0.13.9](portable-boot/v0.13.9/recovery.json) | Cursor moves to 336. The interrupted press selects nothing on release. A new click selects Processor. Another interrupted press recovers from a stall. When the interface then refuses new requests, **Active** becomes **Available**. Letting requests through and pressing **R** restores **Active** and a click selects Bluetooth. |

All four guests kept `sun` editable and ended at `sunrise` without disk
writes or discards. The fixture supplies a USB I/O interface inside
OVMF. The driver files match their release digests. The host test
also refuses cancellation and halt clearing, checks repeated errors
and verifies release of a tablet whose resubmission failed.
The [EDK II mouse driver](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Bus/Usb/UsbMouseDxe/UsbMouse.c#L760-L792)
also restarts transfers on errors. POSITRON keeps the firmware calls
in its foreground loop. A silent device without a reported error can
still appear active. No physical transfer failure was induced. The
ThinkPad's firmware touchpad uses a separate path.

The [startup matrix](portable-boot/v0.13.9/portable.json) covers 18
ordinary and six replacement boots. The [copied ZIP](portable-boot/v0.13.9/kit.json)
passed on both FAT32 layouts. [22 pointer boots](portable-boot/v0.13.9/pointers/runs.json),
[USB swaps](portable-boot/v0.13.9/replug.json), [relative motion](portable-boot/v0.13.9/relative.json)
and the [Bochs tablet](portable-boot/v0.13.9/bochs/runs.json) repeated
the previous selection checks. That gives 60 guest boots including
the four fault cases. The release has 1,926 distinct lines and an
8,704-byte mouse driver.

The ThinkPad verified the enrolled SanDisk after changing the portable
entry, mouse driver and checksum list. Its [candidate](portable-boot/v0.13.9/development/candidate.json)
and [readback](portable-boot/v0.13.9/development/readback.json) returned
identical results on ten boots each. The six [trace and inventory boots](portable-boot/v0.13.9/development/runs.json)
on each copy produced identical records and pictures. Both [readback
tablet boots](portable-boot/v0.13.9/development/tablet.json) selected a
card and retained the draft. These 34 guest boots leave physical startup
and the paired copy trial open. The confirmed dashboard stays at v0.13.4.

To repeat, use the [public kit commands](#usb-pointer-reports-in-v0137),
the [fault pair](../portable_boot/README.md#usb-transfer-recovery) and
`python3 -m bench.portable_boot.relative > relative.json`. On the enrolled
controller only, follow the [refresh guide](../dev_cycle/README.md#refresh-the-enrolled-sandisk).
Check the trace in two new directories with these commands.

```sh
python3 -m bench.dev_cycle.trace_test "$TMP/before" --candidate --backup "$SAVE"
python3 -m bench.dev_cycle.trace_test "$TMP/after" --readback "$USB" --backup "$SAVE"
diff -qr "$TMP/before" "$TMP/after"
python3 -m unittest tests.test_portable_boot tests.test_portable_pointers tests.test_dev_cycle
```

## How far relative input transfers

**23 December 2026 · v0.13.8.** On the next ThinkPad boot the owner
reported that tracking worked, felt a little too fast and sometimes
appeared to disappear or pause for a fraction of a second. This is one
person's observation. There is no timing trace, measured resolution or
confirmed pair of target clicks from that boot.

The [portable map](../../gate/x86/portable/main.c) uses the first
[Simple Pointer service](../../gate/x86/portable/discover.c) returned by
firmware. It converts the two reported axis resolutions independently
and uses a fixed gain of eight logical pixels/mm. That path contains
no laptop identity, pad description, bus address, recorded samples or
trained model. The optional dashboard selection on the development stick
is separate. The firmware still has to deliver movement and buttons.
In an [earlier Predator lab run](INPUT-RADIO.md#on-the-predator) the
firmware pointer services gave 50,875 not-ready replies. No choice of
scale can recover motion from those replies. That was a different build.

**Transfer check.** The [test source](../portable_boot/motion.c) knows
no screen dimensions or card locations. It supplies an invented Simple
Pointer through a private copy of the guest services table. This exercises
discovery, motion, button handling and drawing with one test EFI binary.
The lab input learner, optional USB driver and laptop drivers are absent.
The test starts each stroke at map centre and moves 13 mm left and
21 mm up. It then sends separate press and release reports. The
[screen reader](../portable_boot/motion.py) checks pointer ink at the
expected pixel, checks it again after 200 ms, then checks button colour
and selection. The second sample does not measure continuous visibility.

| Key | Actual counts/mm X, Y | Advertised X, Y | Reports | Processor selected |
| --- | --- | --- | ---: | ---: |
| F5 | 4, 4 | 4, 4 | 1 | 4/4 |
| F6 | 37, 53 | 37, 53 | 17 | 4/4 |
| F7 | 1000, 250 | 1000, 250 | 31 | 4/4 |
| F8 | 100000, 99991 | 100000, 99991 | 41 | 4/4 |
| F9 | 37, 53 | 0, 0 | 17 | 0/4 |
| F10 | 1000, 250 | 1000, 125 | 31 | 0/4 |

In [four guest boots](portable-boot/v0.13.8/motion.json), KVM and TCG
each ran a 1024 × 768 display with a 960 × 600 map and a 1600 × 1200
display with an 800 × 600 map at double scale. The four correct encodings
landed at (376, 132) and (296, 132) respectively. F9 reproduced the
top-left jump. F10 reached the expected X but stuck at the top. These
are repeated tests of one implementation using synthetic data. They
establish neither a hardware success rate nor automatic calibration.

**Visibility.** F4 pushes the pointer to the bottom-right limit. In all
four guests the last 16 × 16 logical pixels matched the empty corner
before the move. F3 moved back 10 mm on each axis and the arrow appeared
80 logical pixels from both limits. The [arrow](../../gate/x86/portable/graphics.c)
extends down and right from the hotspot. At the last pixel only its
background-coloured tip remains. This reproduces disappearance in a
particular location. The physical symptom may have another cause.

Run `python3 -m bench.portable_boot.motion` from the repository root.
The [guest setup](../portable_boot/README.md#relative-motion) needs
QEMU, OVMF, KVM and the portable build tools. Both guest disks remained
unchanged. No release or gain change was made for this measurement.

## Relative motion in v0.13.8

**23 December 2026 · ThinkPad observations from the previous development
boot, correction tested in guests.** Two owner photos show a held
Pointer Trace and a partial I²C inventory. This transcription covers
the visible summaries. It cannot reconstruct the trajectory.

| Interface | Reading |
| --- | --- |
| EFI movement | 540 relative reports, over ten distinct values on both axes. Last (0, 0), buttons 0. Last nonzero (376832, 32768). |
| Per-axis extrema | X from −819200 to 573440, Y from −425984 to 393216. |
| Primary press → release, newest first | (−81920, −16384) → (0, 0), (49152, 0) → (0, 0), (0, 0) → (32768, −16384), (49152, 0) → (0, 0). |
| EFI position and USB | No absolute reports. Absolute bounds 0 to 65536 on each axis. USB driver unavailable. |
| I²C | Two endpoints on host 1, one catalog. Both rows showed index 5, unknown address and NO CLAIM. Host 1 matched 0000:00:15.0 (8086:7E78) in D0. The second PCI row, 0000:00:1F.5 (8086:7E23), had no host or power reading. |

D0 describes the controller. The inventory did not establish the pad's
address or readiness. The old map added raw relative counts to logical
pixels. Even 16384, the smallest nonzero component visible, exceeds
the entire 960 × 600 canvas. This explains edge jumps. The exact four
positions on an earlier boot remain unconfirmed.

[Simple Pointer](https://github.com/tianocore/edk2/blob/master/MdePkg/Include/Protocol/SimplePointer.h#L49-L57)
reports resolution in counts per millimetre. The map uses eight
logical pixels per mm, retains signed remainders and clamps at the
canvas boundary. This gain is a design choice. The photos only give
absolute bounds. For the guest test we used the relative resolution
of 65536 from the [EDK II console splitter](https://github.com/tianocore/edk2/blob/master/MdeModulePkg/Universal/Console/ConSplitterDxe/ConSplitter.c#L69-L78).
The ThinkPad's relative resolution remains unknown.

The [native check](../../tests/native/portable_efi.c) starts each
pictured click independently at (420, 120) inside Processor. It omits
any intervening reports. Raw deltas selected Processor 0/4 times.
At 16384, 32768 and 65536 counts/mm the map selected it 4/4 times
at each setting. This rules out the raw mapping for this task but
cannot choose between the three scales. Separate tests cover unequal
axes, fractional motion, changes of source and resolution, missing
metadata and signed extremes.

In [two guest boots](portable-boot/v0.13.8/relative.json), the last
nonzero pair moved the cursor from (480, 300) to (526, 304). Two
synthetic positioning moves put the cursor over the intended cards.
The photographed presses moved it by (+6, 0) and (−10, −2). Releases
selected Processor and Bluetooth. KVM and TCG matched on all seven
screen checks. [The fixture](../portable_boot/relative.c) is separate
from the kit. No model was trained or gain learned.

The [startup matrix](portable-boot/v0.13.8/portable.json),
[copied ZIP](portable-boot/v0.13.8/kit.json),
[pointers](portable-boot/v0.13.8/pointers/runs.json),
[replacement](portable-boot/v0.13.8/replug.json) and
[Bochs tablet](portable-boot/v0.13.8/bochs/runs.json) repeated the
54 boots below. The hub mouse bound at startup on both accelerators.

The enrolled SanDisk update changed the EFI entry and checksums.
[Candidate](portable-boot/v0.13.8/development/candidate.json) and
[readback](portable-boot/v0.13.8/development/readback.json) matched
across ten boots each. Two [tablet boots](portable-boot/v0.13.8/development/tablet.json)
retained the draft. Six [trace and inventory boots](portable-boot/v0.13.8/development/runs.json)
per build produced identical results. The [held trace](portable-boot/v0.13.8/development/held.png)
shows synthetic X and Y resolutions alongside raw movement.
See the [subsequent physical report](#how-far-relative-input-transfers) and the [motion, lift and click check](../dev_cycle/README.md#pointer-trace-on-the-portable-map).

Repeat the [existing matrix](#usb-pointer-reports-in-v0137) with the
current checkout, then run the commands below. Use the [enrolled
refresh procedure](../dev_cycle/README.md#refresh-the-enrolled-sandisk)
only on the dedicated controller.

```sh
python3 -m bench.portable_boot.relative > relative.json
python3 -m unittest tests.test_portable_boot tests.test_portable_pointers tests.test_dev_cycle
```

## USB pointer reports in v0.13.7

**23 December 2026 · VM only.** The portable USB driver selected
Processor and Bluetooth on the [Bochs tablet](portable-boot/v0.13.7/bochs/stock.png)
that [v0.13.6 missed](#bochs-tablet). The device advertises a boot mouse,
but switching it to boot protocol lost the high bytes of its coordinates.
The driver now reads the HID report descriptor before choosing a protocol.
This is a hand-written rule. It uses no tablet model, laptop identifier or
training data.

| Trial | Boots | Observation |
| --- | ---: | --- |
| [Bochs and OVMF](portable-boot/v0.13.7/bochs/runs.json) | 2 | The kit and [fixed-layout control](portable-boot/v0.13.7/bochs/absolute.png) saw the same ten six-byte reports and produced identical screenshots after the second selection. Dragging to the origin and releasing selected nothing. |
| [QEMU pointer comparison](portable-boot/v0.13.7/pointers/runs.json) | 22 | On KVM and TCG the USB tablet and three USB mouse setups selected Bluetooth. Two synthetic profiles per accelerator repeated the [release at zero](portable-boot/v0.13.7/pointers/origin.png). |
| [QEMU replacement](portable-boot/v0.13.7/replug.json) | 2 | In one socket the mouse selected Processor, the tablet selected Bluetooth, then the mouse selected Processor. Each removal cleared the input label and retained the selection. Editing resumed in the same draft on both accelerators. |
| [Startup and mouse replacement](portable-boot/v0.13.7/portable.json) | 24 | Nine startup profiles and three replacement runs per accelerator passed, including the text console. |
| [Copied ZIP](portable-boot/v0.13.7/kit.json) | 4 | The whole-disk and MBR FAT32 copies booted and retained edits on both accelerators. |

The mouse behind a hub initially showed **INPUT SERVICE** on KVM.
It registered input and selected Bluetooth after the draft was opened
and closed. No click appeared with PS/2, VirtIO mouse or tablet, the
driver omitted or the no-pointer control. QEMU recorded zero disk writes
or discards. Bochs USB images compared equal at exit.

The [native test](../../tests/native/portable_usb.c) also exercises a
different layout with a report ID and signed 12-bit Y before X. The
[parser](../../gate/x86/portable/hid.h) handles one Mouse application,
one input report and a primary button. Configuration and report
descriptors are limited to 512 bytes each. Unsupported layouts can
still use boot protocol if the interface advertises a boot mouse.
These trials do not establish I²C touchpad support, physical input
or a fix for the ThinkPad. The SanDisk was unchanged.

Use the [portable build tools](../../worlds/portable/README.md#try-it)
and mtools on Linux. Run the following, then the [QEMU pointer changes](../portable_boot/README.md#qemu-pointer-changes)
and [Bochs tablet](../portable_boot/README.md#bochs-tablet) commands.

```sh
./positron build --platform portable
python3 -m bench.portable_boot > portable.json
python3 -m bench.portable_boot --kit > kit.json
```

For the fast check of the recorded runs use
`python3 -m unittest tests.test_portable_boot tests.test_portable_pointers`.

## Development stick refresh

**23 December 2026.** The enrolled SanDisk first received portable
v0.13.7. The [candidate](portable-boot/v0.13.7/development/candidate.json)
and [USB readback](portable-boot/v0.13.7/development/readback.json)
matched across ten boots each. KVM and TCG both started the Predator
dashboard at v0.13.4, opened portable with **P**, edited locally on
the ThinkPad profile, and kept notes on ordinary and driverless guests.
Two additional [readback tablet boots](portable-boot/v0.13.7/development/tablet.json)
selected Bluetooth and kept `sunrise`. The driver digest matches the
public ZIP. Guests used disposable keys and disk images.

The first application ran the staged updater once on the ThinkPad.
Direct file comparisons found changes only to `BOOTX64.EFI`, `MOUSE.DRV`
and `SHA256SUMS`. The guide matched already. A remount triggered the
user service and reported the release current. The installation check
also passed after remount. The original private backup, consumed trial
payload and confirmed dashboard remain available. Physical boot and
an automatic upgrade from an older release on a later mount remain
unverified. [Repeat on the enrolled controller](../dev_cycle/README.md#refresh-the-enrolled-sandisk).

## Paired stick in v0.13.6

**21 December 2026 · v0.13.6.** The paired SanDisk starts the portable
workspace. Its driver files and boot entry passed a read-only remount
check and **12 guest boots using files read back from the stick**. The last Predator
dashboard seen on hardware is still v0.13.4.

## Touchpad interrupts and firmware inventory

**23 December 2026.** On the running ThinkPad, the only registered
action on Linux's GPIO interrupt 171 belonged to the touchpad
`SNSL0028:00`. Its ACPI controller path was `\_SB_.PC00.I2C0`.
The sole GPIO controller reported `INTC1083` at `\_SB_.GPI0` and
451 lines. The [Linux Meteor Lake table](https://github.com/torvalds/linux/blob/v7.0/drivers/pinctrl/intel/pinctrl-meteorlake.c#L354-L359)
places offsets 160 through 185 in GPP_H starting at pin 103. Applying
[Linux's offset conversion](https://github.com/torvalds/linux/blob/v7.0/drivers/pinctrl/intel/pinctrl-intel.c#L973-L991)
to 171 gives pin 114, **GPP_H_11**. This identifies the Linux pin by
inference. The firmware's active GPIO resource and its electrical level
have yet to be observed during a POSITRON boot.

| Linux observation | Interrupts | D0 samples | D3hot samples |
| --- | ---: | ---: | ---: |
| [Quiet, 3.021 seconds](portable-boot/trace-v2/quiet.json) | 0 | 0 | 75 |
| [Movement window, 55.003 seconds](portable-boot/trace-v2/motion.json) | 622 | 161 | 1,202 |

We requested about eight seconds of one-finger motion within the longer
window. The controller started and ended in D3hot. Of 120 sampling
intervals with an interrupt count change, 119 ended with a D0 reading
and one with D3hot. The counter and state reads are sequential, about
40 ms between samples. They cannot establish which transition came
first, the pad's own power state or the latency of a physical contact.
The [sampler](../hid/linux_signal.py) reads sysfs counts and power
metadata only. No input events, pointer coordinates or key data were
collected. To repeat under Linux, leave the pad still for the first
command, then move it briefly during the second.

```sh
python3 -m bench.hid.linux_signal 3
python3 -m bench.hid.linux_signal 55
```

**Development SanDisk.** [Press T then I](../dev_cycle/README.md#i2c-inventory)
for a snapshot of firmware I²C ownership and PCI controller power.
The [candidate](portable-boot/trace-v2/candidate.json) and [readback](portable-boot/trace-v2/readback.json)
matched across ten startup boots each. Only the development boot entry,
guide and checksums changed. Two [tablet readback boots](portable-boot/trace-v2/tablet.json)
kept the draft and selected a card. The public release was then v0.13.7.

The [six inventory and trace runs](portable-boot/trace-v2/runs.json)
were identical before and after installation. The actual entry and
pointer fixture both showed zero I²C endpoints under OVMF and preserved
the [held trace](portable-boot/trace-v2/held.png) across a visit to the
inventory. A [separate fixture](../dev_cycle/i2c_fixture.c) registered
one owned device without a transfer method. Its [screen](portable-boot/trace-v2/inventory.png)
showed address `0x2C`, owner BOUND and a matching host on a simulated PCI
function. A rescan displayed D0 after D3hot. The fixture supplied both
values. No physical device changed power as part of that guest test.
The inventory adds no I²C touchpad driver to the stick.

## Four pointer positions

**23 December 2026.** On a second ThinkPad boot the owner saw
**INPUT RECEIVED**. Stationary clicks landed at the upper left, near
the horizontal midpoint at the top, near the vertical midpoint at the
left, or near the middle. Movement brought the cursor back to the top.
The exact source and values remain unknown. This observation does not
date the onset of the behavior.

The [guest fixture](../dev_cycle/trace_fixture.c) supplied only 0 and
1000 on each axis while advertising a range of 0 to 2000. On the 960 × 600
map inside a 1024 × 768 framebuffer, the actual cursor appeared at
(0,0), (479,0), (0,299) and (479,299). One more zero pair brought it
back to the origin. This shows one sufficient input sequence. It does
not establish why the ThinkPad behaved that way.

The [I²C touchpad experiment](HID-TRANSFER.md#hid-over-i2c-in-the-portable-map)
tests a separate source of motion using the pad's own report format.
Only the guest fixture supplies that source so far.

The [development entry](portable-boot/trace-v1/candidate.json) and
[readback](portable-boot/trace-v1/readback.json) passed the same ten
startup boots. The ThinkPad's update service replaced the development
entry, guide and checksums on the enrolled SanDisk. The standalone
release was then v0.13.7. That build included no touchpad correction.

The [trace runs](portable-boot/trace-v1/runs.json) matched before and
after installation. Each set used KVM and TCG with both the fixture
and the development entry with a QEMU tablet. The [held screen](portable-boot/trace-v1/held.png)
kept four contact pairs even after a zero sample and a separate relative
report. After clearing, a different contact at (1345,1678) showed a
release at (0,0). In the tablet runs the press appeared under USB DRIVER.
Exiting preserved the typed note in all runs. These were disposable
guests. The [next hardware observation](../dev_cycle/README.md#pointer-trace-on-the-portable-map)
can wait until a convenient reboot.

## ThinkPad stick boot

On 23 December 2026 the owner reported a successful boot from the stick.
The keyboard and menus appeared to work. No external USB mouse was
attached. The user saw a mouse indication and an intermittent pointer
at the upper left when using the touchpad. Count this as a partial
portable boot. The exact build, label and firmware reports were not
captured. Draft retention, clicks, USB replug and the native dashboard
were not established.

The running Linux system listed both Mouse and Touchpad under the
same I²C device, `SNSL0028:00 2C2F:0028`, plus a separate PS/2 TrackPoint.
Those names describe Linux input interfaces. They do not identify the
firmware source on the earlier boot. The [portable guide](../../worlds/portable/README.md#platform-boundary)
distinguishes a loaded driver, a bound interface and an input report.

The [firmware double](../../tests/native/portable_efi.c) supplies a
press on a card followed by a release at zero. The current adapter
moves the cursor to the origin without clicking. Repeated idle reports
leave it visible. A discovery refresh hides it. Run
`python3 -m unittest tests.test_portable_boot.Native` to repeat that
sequence without a reboot. These are possible mechanisms. The report
alone cannot establish which occurred. For the next convenient boot,
capture the source, position range, press and release coordinates and
refresh events together before choosing a touchpad fix.

## Pointer diversity

**23 December 2026.** All 11 profiles agreed between KVM and TCG in
[22 QEMU boots](portable-boot/pointers-v1/runs.json). A firmware service
alone tells us very little. Even with i8042 disabled, a USB keyboard
and an empty QEMU pointer list, the map showed **INPUT SERVICE**.

| Configuration | Map at startup | Observation |
| --- | --- | --- |
| No pointer | INPUT SERVICE | Stayed idle |
| PS/2 mouse, USB tablet, VirtIO mouse or VirtIO tablet | INPUT SERVICE | No report or Bluetooth selection seen |
| USB mouse directly attached, through a USB hub or on the second board | USB BOOT MOUSE | INPUT RECEIVED and Bluetooth selected |
| Same direct USB mouse with the driver file omitted | INPUT SERVICE | No report or Bluetooth selection seen |
| Synthetic absolute input at 1024×768 and 1280×720 | INPUT SERVICE | A tap selected Processor. Releasing at zero moved the cursor to the [upper left](portable-boot/pointers-v1/origin.png) without selecting anything. Refresh hid it. |

Nine profiles ran the v0.13.6 EFI application under one
OVMF build. The default PC used Q35, QEMU xHCI and VGA at 1024×768.
The second used i440FX, NEC xHCI and VirtIO VGA at 1280×800.
The [runner](../portable_boot/pointers.py) checked QEMU's active pointer,
sent motion and a click where present and read the screen half a second
after the sequence. This samples the visible result. It cannot rule out
late events or identify which layer lost the input.

The two synthetic profiles used a [test entry point](../portable_boot/absolute.c)
to feed individual reports into the portable loop. They demonstrate one
way to produce the symptom. The [later ThinkPad trace](#relative-motion-in-v0138) showed relative motion.

In every guest, keyboard selection worked after refresh and the draft
grew from `sun` to `sunrise`. Both writable virtual disks matched their
original bytes and recorded zero writes or discards through the check.
[Repeat the comparison](../../worlds/portable/README.md#platform-boundary)
without a physical reboot.

## Independent emulation

**23 December 2026.** The [same v0.13.6 ZIP](portable-boot/independent-v1/runs.json)
ran in two PC emulators. All 14 application sessions retained `sun`
through refresh and accepted `rise` to produce `sunrise`. Two additional
boots tested firmware behavior without starting POSITRON.

### Same QEMU board, different firmware

Each row ran under both KVM and TCG on i440FX with EHCI, VGA at
1280 × 1024, a USB keyboard and the same 64 MiB MBR image. QEMU
confirmed which pointing device was present. The runner read the driver
status, sent a click where possible and checked the Bluetooth card.

| Pointer | OVMF | U-Boot |
| --- | --- | --- |
| None | Available · INPUT SERVICE | Available · NOT REPORTED |
| USB mouse | Active · INPUT RECEIVED · clicked | Available · NOT REPORTED · no click |
| USB tablet | Available · INPUT SERVICE · no click | Available · NOT REPORTED · no click |

With the mouse attached, both systems loaded the driver file. Only
OVMF showed a binding. This narrows the difference to the path before
input reaches the workspace. It does not explain which firmware service
is missing. The full-speed hub from the earlier xHCI test was incompatible
with this QEMU EHCI configuration and is excluded. No guest disk writes
or discards were recorded during these 12 boots.

### Bochs text console

Bochs 2.8 ran a Haswell CPU model and the smaller OVMF 2022.02 ROM.
Both UHCI USB and ATA boot paths reached the text console. On each,
the serial input selected Processor, edited the note, visited the device
list, refreshed it and resumed typing. The driver panel said **Needs
graphics**. This is an independent test of the text path. The
[Bochs tablet](#bochs-tablet) trial below uses a different video adapter.

Each Bochs guest had one disposable disk. The USB image stayed byte
identical. The ATA image gained a 10,367-byte `NvVars` file. The same
difference appeared when the boot executable was renamed and firmware
started its internal shell instead. All three kit files retained their
contents. These comparisons show final disk bytes. Bochs did not supply
the write counters used in QEMU. The result applies to this firmware
and disk configuration.

[Run the comparison](../portable_boot/README.md) or inspect the
[recorded console transcripts](portable-boot/independent-v1/runs.json).

## Bochs tablet

**23 December 2026.** Bochs 2.8 with Cirrus PCI graphics reached the
800 × 600 map. The virtual tablet advertised a boot mouse interface.
A [first comparison](portable-boot/tablet-v1/first.json) and a
[repeat with screenshots](portable-boot/tablet-v1/runs.json) gave the
same results for clicks and the same device reports.

| Build | Press at (310, 110) | Press at (90, 110) | Cards selected after release |
| --- | --- | --- | --- |
| [Portable v0.13.6](portable-boot/tablet-v1/stock.png) | `01 99 77` | `01 66 77` | Neither |
| [Test adapter](portable-boot/tablet-v1/absolute.png) | `01 99 31 77 17 00` | `01 66 0e 77 17 00` | Processor, then Bluetooth |

The [runner](../portable_boot/tablet.py) sends gestures to Bochs on a
separate virtual display. It reads the emulated tablet's USB log and
checks the screen independently. The first press corresponds to X 12697
and Y 6007 on a scale of 0–32767. In boot protocol this tablet sent only
the low bytes of those coordinates. The kit interprets those bytes as
signed movement. Its final label varied between **INPUT RECEIVED** and
**USB BOOT MOUSE**. The reason for the variation is unknown.

The [lab adapter](../portable_boot/tablet.c) leaves the tablet in report
protocol, assumes this particular six-byte layout and feeds the full
coordinates to the portable absolute pointer path. The cursor changed
color on press and release at each target. A separate drag from Processor
to (0, 0) and release there left the selection empty. Refresh hid the
cursor. All four sessions kept the draft from `sun` to `sunrise` and
left the virtual USB image byte-identical.

The test entry replaces the optional mouse driver and supplies its own
input source. It handles zero-length successful callbacks as empty polls.
Bochs logged UHCI status warnings while polling. The comparison changes
both protocol and adapter, so it cannot isolate every cause of a missed
click. The layout is supplied by the test, with no learning or hotplug.
This result establishes no physical touchpad support. [Repeat on
Linux](../portable_boot/README.md#bochs-tablet).

## Portable startup and driver files

The [installer](../../tools/boot_cycle/drivers.py) changed five files
on the existing FAT partition. It wrote `MOUSE.DRV`, `NATIVE.DRV`,
`START-HERE.txt` and `SHA256SUMS` before `EFI/BOOT/BOOTX64.EFI`.
The [procedure](../BOOT-CYCLE.md#portable-startup-on-a-provisioned-stick)
verified all 14 public files, checked provisioning separately, and
compared all 8,388,608 bytes of `POSBOOT.UPD` with the original.
Both confirmed records and payloads matched. The older candidate in A,
the v0.13.4 dashboard in B and the rescue image are unchanged.

The [rehearsal](../portable_boot/drivers.py) built disposable FAT32
volumes from the proposed files, then repeated with public readback
bytes and a synthetic pairing file. [The six cases](portable-boot/v0.13.6/readback.json)
matched the preview on both KVM and TCG. Each boot had a second,
writable virtual disk. Both disks finished byte-identical to their
starting images. The physical USB device was never attached to QEMU.

| Guest | Observation on both accelerators |
| --- | --- |
| Predator and ThinkPad | The portable map remained after 3.2 seconds idle. Drivers named the right model. Enter twice stayed at confirmation. Cancelling preserved `d42`. Only after **Y** did the simulated radio see a command. The generation 13 dashboard showed v0.13.4 and switched views twice. Zero operator retries. |
| Right radio on the wrong port | No hardware match. Enter and Y left the note and local input usable. |
| Ordinary PC without the radio or RDRAND | The USB driver was available. The native package found no match. |
| Boot file alone | Both drivers were absent. Keyboard input and the note worked. |
| Damaged files | Appending a byte to the mouse driver and changing one byte in the native package each produced `File check failed`. The map and note still worked. |

The [synthetic run](portable-boot/v0.13.6/drivers.json) repeated the six
cases with freshly generated guest keys. Two extra boots per accelerator
tested the transition. With an [active mouse](portable-boot/v0.13.6/native-drivers.png),
clicks on two different buttons launched the native dashboard. With no
signed slots and a damaged recovery image, the application reported
`Could not start` and retained the note. Failure after a native program
has ended firmware boot services still requires a reboot to get back
to portable.

The [reader tests](../../tests/native/portable_media.c) reject a different
device or parent, a broken path, partial reads, a wrong digest and
firmware rejection of the image. The [installer tests](../../tests/test_touch_media.py)
interrupt copying before the switch, resume it and change a staged
driver. They cannot establish flash durability across power loss.

## Signed updates through portable startup

On both KVM and TCG a [five-boot sequence](portable-boot/v0.13.6/cycle.json)
started with the same two confirmed dashboard releases as the SanDisk,
signed with a temporary guest key. Each boot reached the portable map,
waited past the retired timer, cancelled a dashboard switch, reopened
the note and verified that the entire simulated USB was unchanged
at the second confirmation screen. The guest pressed **Y** to hand
over to the selector. No modeled radio commands arrived during the
local session.

1. From v0.13.4 in B, stage the historical v0.13.5 trial in A.
2. Start A once and withhold the controller's confirmation.
3. Return to B and stage the same trial again.
4. Start A again and confirm it from the controller.
5. Boot once more. Choosing the dashboard starts confirmed A.

All four restarts per accelerator were guest requests. There were no
operator retries or virtual NVMe writes or discards. At each trial,
the selector cleared the 512-byte header for A. A first whole-disk
comparison found six additional changed bytes. They were offsets 18–19
and 22–25 of the `POSBOOT.UPD` directory entry, the access date and
last-write time and date in [Microsoft's FAT specification](https://www.cs.uni.edu/~diesburg/courses/cs3430_sp15/recitations/r07/fatspec.pdf#page=23).
The [test](../portable_boot/upgrade.py) now checks that the dates agree
and form a valid timestamp. It compares every other byte, including
the two cluster bytes between those fields. Confirmed startup permits
no disk changes. Dashboard maintenance writes were checked separately
against the requested record and payload.

The user choice at the map and the controller's later decision to keep
a trial are independent. [Repeat in guests](#reproduce) before planning
a hardware update. No physical dashboard trial was staged in this run.

## Portable image

The [public build](portable-boot/v0.13.6/portable.json) contains a
24,064-byte EFI application and a 5,120-byte mouse driver. The first
build counted 1,695 distinct source lines including generated data. The app
and driver share 332 lines. The 8,704-byte native launcher on the
paired stick is separate. The two boot applications differ in the
expected native file fingerprint. Only the launcher contains the
laptop match and signed selector.

Two builds matched. A separate build without Git history, laptop
code, radio files or keys reproduced the EFI application, mouse
driver, ZIP, disk and manifest byte for byte. The
[map](portable-boot/v0.13.6/mouse-map.png),
[list](portable-boot/v0.13.6/mouse-devices.png) and
[driver status](portable-boot/v0.13.6/mouse-drivers.png)
are unedited captures from the 1280 × 800 KVM mouse case.
**52 standalone boots** comprise 24 disk-image boots below, four
ZIP copies and 24 firmware comparison boots. Six further controls
did not start the workspace.

| QEMU hardware | Display | Local interaction | KVM | TCG |
| --- | --- | --- | --- | --- |
| Q35, xHCI | VGA 640 × 480 | i8042 keyboard, no RDRAND | Pass | Pass |
| Q35, xHCI | VGA 1024 × 768 | USB keyboard | Pass | Pass |
| Q35, xHCI | VGA 1280 × 800 | USB keyboard and mouse, no RDRAND | Pass | Pass |
| Q35, xHCI | VGA 1920 × 1080 | i8042 keyboard | Pass | Pass |
| Q35, xHCI | VGA 1920 × 1200 | USB keyboard | Pass | Pass |
| Q35, xHCI, 20 additional root ports | VGA 1280 × 800 | USB mouse only, no RDRAND | Pass | Pass |
| i440FX, PIIX3 UHCI | Bochs 1280 × 720 | USB keyboard and mouse, no RDRAND | Pass | Pass |
| i440FX, EHCI | VirtIO VGA 1280 × 800 | USB keyboard and mouse, no RDRAND | Pass | Pass |
| Q35, xHCI | Firmware text over serial, VGA removed | USB keyboard | Pass | Pass |

The [guest](../portable_boot/guest.py) attaches temporary, writable USB
and NVMe images. The harness reads QEMU block statistics and compares
both images with their starting bytes. **Zero writes or discards** were
observed on either drive across the 24 disk-image boots. This includes QEMU's
failed and invalid request counters. It makes no claim of zero reads.
Firmware can inspect devices before handing control to the application.

The [screen reader](../portable_boot/observe.py) tests specific glyphs in
QEMU framebuffer captures. It checks the title and footer before sampling
the cards. An earlier check could read a half-painted frame on TCG.
A keyboard test selects the CPU, edits `cad` into `code` with insertion
and backspace, checks the selection on return, opens the inventory,
refreshes and checks the note again. Mouse cases verify actual clicks.
Without a keyboard, the mouse reaches entry 13 in the inventory and
returns to the selected card. In text mode the harness checks synthetic
text on the serial console. It never uses an application debug channel.

### Building with Clang 18 and 21

The [initial CI build](https://github.com/elazarg/positron/actions/runs/50813974779)
failed at link time on Ubuntu 24.04. Clang 18 lowered initialization of
the driver request to a call to `memset`. The standalone image has no
C runtime. The [adapter](../../gate/x86/portable/main.c) now asks Clang
to emit the initialization inline. The hosted native tests can also
use a C compiler without that builtin.

The [Clang 21 rebuild](portable-boot/v0.13.6/clang21.json) counts
1,702 distinct lines. It reproduced the original EFI application,
mouse driver, disk and ZIP byte for byte. The paired boot application
also matched its readback digest. The [Clang 18 run](portable-boot/v0.13.6/clang18.json)
used a separate build and repeated all 24 disk-image boots on KVM and
TCG. These extra boots are outside the 52 above. Each compiler passed
the two-build comparison with `python3 -m tools.ci_images`.

To repeat the comparison, set `CLANG` to the chosen compiler path
before the build and guest commands below. The measurements used Ubuntu
Clang 18.1.8 and 21.1.8 with the project's pinned Rust linker.

### Keeping a note while replacing the mouse

Six additional boots used an i8042 keyboard and 1280 × 800 graphics.
On each accelerator the harness typed a note, attached a USB mouse,
clicked Bluetooth, unplugged the mouse, connected a replacement and
clicked Processor. It observed the inventory grow from one to two USB
interfaces, return to one, then reach two again. The selected card
survived removal. The replacement produced a fresh input report and
the note still contained `42`. No refresh key was sent.

On xHCI and EHCI the mouse moved from virtual socket 2 to socket 3.
PIIX3 UHCI offered only two sockets, one occupied by the boot medium,
so the replacement used socket 2 again. These are QEMU socket numbers.
An earlier build left the removed interface visible and missed the
replacement. The [mouse driver](../../gate/x86/portable/mouse.c) now
registers a stop callback that cancels polling and releases the claim.

Native tests separately exercise padded RGB and BGR rows, firmware
pixel transfers, output failure, missing inputs, a full note, bounded
discovery, interrupted gestures and independent USB interfaces.
Firmware doubles cannot establish whether any particular PC provides
the expected services.

### Copying the ZIP to FAT32

The [kit test](../portable_boot/kit.py) starts with the actual ZIP on
disk and checks it against a separate build. It copies all three files
using mtools, reads them back and boots from the copy. The project
disk builder does not participate in this test.

The [four boots](portable-boot/v0.13.6/kit.json) cover two 64 MiB virtual
USB layouts under KVM and TCG. One has FAT32 starting at sector zero.
The other has a single MBR partition starting at sector 2,048. All
four reached the 1024 × 768 map, accepted the same USB keyboard edits
and retained them through refresh. The USB and NVMe images remained
unchanged with zero observed writes or discards during the boots.
The ZIP and EFI hashes match the standalone record. Formatting and
copying took place before each pair of boots.

## Firmware and disk activity

**The portable entry reads optional files on its own volume. Firmware
can write to other disks.** A particular U-Boot build created
`ubootefi.var` on a simulated internal EFI system partition (ESP), even
when both disks had no boot application. The disposable preview excludes
the internal disk. No physical computer or Windows installation took
part in these tests.

The [comparison](../portable_boot/firmware.py) used the same 256 MiB
i440FX PC with VGA, EHCI and a USB keyboard on KVM and TCG. Both disks
were writable temporary files. A simulated NVMe contained either test
bytes or a GPT with an empty FAT32 ESP. Each [firmware and accelerator
pair](portable-boot/v0.13.6/firmware.json) booted all three USB layouts with
both NVMe configurations. The same USB bytes went to each pair.

All 24 application boots reached the 1280 × 1024 map. The USB keyboard
selected Processor, entered `42`, opened the device list and asked for
a refresh. Both selection and note survived. OVMF showed PCI entries.
U-Boot reported no device records at all. A working input and a
discoverable description of its hardware are independent observations.

| Simulated disks | OVMF | U-Boot 2025.10-0ubuntu2.2 |
| --- | --- | --- |
| USB whole FAT32 or MBR, unformatted NVMe | Both unchanged | Both unchanged |
| USB GPT with an ESP, unformatted NVMe | Both unchanged | 8 writes totalling 9,216 bytes on USB |
| Any of the three USB layouts, NVMe with an ESP | Both unchanged | 14 writes totalling 17,408 bytes on NVMe |

These counts cover startup through the end of the input check. Every
changed volume acquired a 528-byte `ubootefi.var` file. The write counts
include filesystem traffic. QEMU recorded no additional write, discard
or failed request between the first visible map and the last input
check. The screen does not identify the exact instant of handover.

Two U-Boot controls per accelerator repeated the GPT cases with an
empty USB ESP. Firmware found zero bootable entries and still wrote
the same number of bytes to the same drive. This matches U-Boot's
[file-backed EFI variables](https://github.com/u-boot/u-boot/blob/v2025.10/lib/efi_loader/efi_var_file.c#L46-L82).
In a third control the GPT image contained POSITRON but VGA was absent.
U-Boot stopped during video setup before loading the application.
OVMF's earlier serial-only boot shows why a text presenter helps only
if firmware reaches it.

## Optional laptop package

This section records the earlier v0.13.5 timed choice. Its
[standalone image](portable-boot/portable.json), [kit](portable-boot/kit.json)
and [firmware trials](portable-boot/firmware.json) are archived separately.
The v0.13.6 launcher has no countdown. The historical build reads the
sources from `e60b056d`. The earlier guest upgrade result reproduced
byte for byte after this change.

The [managed build](x86-touch/managed-v0.13.5.json) contains the portable
application with [a laptop matcher](../../gate/x86/touch/boot/profiles.c).
Its receiver is `7d99ef0b660487db`. The signed release keeps generation
13. [Guest rehearsals](portable-boot/managed.json) used newly generated
test keys and copies of the selector, rescue image and update file.
Guest signatures differ from the provisioned release. No owner session,
physical radio or host block device participates.

| Cold boot, once on each accelerator | Observation |
| --- | --- |
| Ordinary PC with USB keyboard and no radio | The portable note accepted `42`. |
| Predator or ThinkPad profile | The panel identified the right laptop and version. A simulated peer confirmed the receiver and generation. |
| AX211 on the wrong port, 1200-row display on the Predator, or Space during the prompt | Portable mode received `42` and the modeled radio received zero commands. |
| Predator with its Bluetooth firmware file removed | After two radio commands the native startup error was `00000421`. The recovery pad received `42`. |

The confirmed cold boots left both test disks unchanged. In a second
experiment on each accelerator the starting layout was the rescue
image v0.13.3, v0.13.4-rc.1 in A and v0.13.4 in B. The [upgrade
test](../portable_boot/upgrade.py) observed four guest-initiated resets.

1. Stage v0.13.5 in A, sending 49,955 changed payload bytes.
2. Boot it once and deliberately withhold confirmation.
3. Observe automatic fallback to B. Stage v0.13.5 again.
4. Confirm the running trial after reading back all 1,939,968 bytes.
5. Observe the confirmed v0.13.5 in A and verify the previous B copy.

An initial rehearsal exposed a missing compatibility check. The old
maintenance service knew the earlier receivers alone. The controller
now uses service 87 for the v0.13.5 receiver. Service 86 still builds
with the original header for the older receivers. Both final sequences
had zero retries and zero NVMe write or discard attempts. During the
update the only intended writes are on the temporary USB image.

The standalone workspace counts 1,340 lines. The optional workspace
with matching logic counts 1,422. Its other two independently built
images count 3,995 for the dashboard and 566 for the selector. After
deduplicating shared code, the three total **5,725 distinct lines**.
That exceeds the 4,000-line combined target. The per-image checks
pass. These figures exclude firmware and the separate maintenance task.

## Reproduce

Follow the [portable guide](../../worlds/portable/README.md) for build and
preview instructions. The commands below run from the repository root.
The guest commands need QEMU and OVMF. The ZIP and firmware tests also need mtools.
The optional managed test needs full Git history, the pinned compiler,
the laptop firmware inputs and OpenSSL. It generates its own test keys.

```sh
./positron build --platform portable
./positron bench portable-boot --screens build/x86/portable/screens
./positron bench portable-boot --kit
python3 -m bench.portable_boot.firmware
python3 -m bench.portable_boot.drivers --screens build/x86/portable/laptops
python3 -m bench.portable_boot.drivers --cycle
python3 -m bench.portable_boot.managed
python3 -m unittest tests.test_portable_boot tests.test_boot_cycle
python3 -m tools.kloc --root gate/x86 --stage stage1
python3 -m tools.kloc --root gate/x86 --stage stage2
```

The firmware command above runs the OVMF cases. To include the second
firmware and its controls, use the [x86-64 QEMU ROM](https://docs.u-boot.org/en/latest/board/emulation/qemu-x86.html)
from Ubuntu's `u-boot-qemu` package. The following commands unpack it
locally without installation. The harness also checks the ROM hash.

```sh
mkdir -p build/x86/firmware-test
(
  cd build/x86/firmware-test || exit
  apt-get download u-boot-qemu=2025.10-0ubuntu2.2 &&
  echo 'ac050a654bc606cc408a33575dcf7396c3f12f32dd7a86b1d1b6bab077eaf802  u-boot-qemu_2025.10-0ubuntu2.2_all.deb' | sha256sum -c - &&
  dpkg-deb -x u-boot-qemu_2025.10-0ubuntu2.2_all.deb files
) &&
python3 -m bench.portable_boot.firmware \
  --uboot build/x86/firmware-test/files/usr/lib/u-boot/qemu-x86_64/u-boot.rom
```

Run `python3 -m tools.ci_images` for the two-build comparison, which
also checks the four x86 gate images. To repeat the isolated build,
copy the paths listed under [inputs](portable-boot/v0.13.6/clang21.json),
`worlds/portable/START-HERE.txt` and
`tools/{portable,build_x86,live_x86,kloc,x86_media}.py` into an empty
directory, keeping their relative paths. With the same Clang and LLD,
run `python3 -m tools.portable` there. Compare the five outputs in
`build/x86/portable/` with those from the full tree.

To repeat the standalone LLVM check on Linux with Clang 21 and LLD 21
installed, run the following in a clean source archive. This limits
the program search path to three executables for that build.

```sh
mkdir -p build/llvm-only
for name in python3 clang-21 lld-link-21
do
    ln -s "$(command -v "$name")" "build/llvm-only/$name"
done
PATH="$PWD/build/llvm-only" ./positron build --platform portable
```

These two firmware builds cannot establish how a laptop vendor stores
variables or exposes peripherals. A physical boot is still needed on an
unfamiliar PC. The two laptops still need comparable input checks. The laptop match requires firmware to
publish the expected USB path before leaving boot services. Missing
evidence keeps the machine in portable mode. After native takeover only
the reduced pad is available on startup failure. Persistent notes, HDMI
selection, a portable radio driver and real mouse hotplug remain open.
