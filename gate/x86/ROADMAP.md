# Making the Predator usable

The [implementation plan](../../PLAN.md#immediate-work) sets the order.
This guide gives the hardware checks. Keep local interaction usable
without a supported radio, companion computer or laptop driver.

The [public v0.13.9 kit](../../worlds/portable/README.md#try-it) boots
the portable map. The [development SanDisk](../../bench/dev_cycle/README.md)
starts the confirmed v0.13.4 dashboard on the Predator unless you choose
**P** for portable at startup. A pending trial can run once before the
dashboard. The [paired v0.13.6 tests](../../bench/results/PORTABLE-BOOT.md)
cover **D**, **Enter**, **Y** in guests. That switch discards the
portable note.

**First goal — work on the Predator while the ThinkPad comes and goes.**
Boot into a local workspace, open a file, type and save it, see power and
link status, and recover the same work after a disconnect. Send large
objects over Wi-Fi. Keep Bluetooth available to repair Wi-Fi. Treat the
external display as an optional output. The [single-framebuffer boot](../../bench/results/DISPLAYS.md#predator-boot)
showed why the normal receiver must keep the internal panel, input and
Bluetooth working even if HDMI discovery fails. Use separate media for
a standalone display test.

The targets below are acceptance tests. [Physical inventory and limits](../../bench/results/X86-BLE.md#predator-driver-inventory)
describe what actually ran on 17 December 2026.

## Hardware workstreams

**20 December 2026.** The [SanDisk maintenance loop](../../bench/BOOT-CYCLE.md)
updated the Predator to v0.13.4 through Bluetooth and restarted it
without moving the stick. Firmware selected the stick for one boot.
This covers operator-triggered maintenance. The [keyboard power menu](../../bench/results/KEEP-MEDIA.md#ending-the-session-from-the-keyboard)
handles unsaved work in disposable guests. Power-off from the physical
workspace and full-image delivery over Wi-Fi remain open.

**1C** has one [physical copy](../../bench/results/KEEP-RADIO.md#predator-to-thinkpad).
The signed editor on the Predator stayed open for a minute without a
connection. It verified `sun` on the ThinkPad with `sunrise` still
in the editor and returned to the confirmed dashboard. The same
service held the folder open throughout the trial. Replacing that
service and recovering the later draft require separate checks.

**1C and 1D in QEMU.** A [single USB guest](../../bench/results/KEEP-FILE.md#two-restarts-in-one-vm)
saved and reopened the draft with no companion. The [one-time USB test](../../bench/results/KEEP-FILE.md#when-usb-was-a-one-time-choice)
showed why a successful save alone cannot justify a restart. The
[larger disk](../../bench/results/KEEP-FILE.md#when-only-the-revision-remains)
also showed how a user can recover text without a complete checkpoint.
The [next physical test](../../PLAN.md#immediate-work) still needs
independent evidence of firmware handoff and retention. The paired
stick has no notebook.

| Area | User-visible result | Test that closes the step |
|---|---|---|
| 1A · Wi-Fi | Send a complete signed update without moving the stick. | Meet the [transfer and recovery targets](#the-first-fast-link) on both laptops. |
| 1B · Power | Show AC, battery percentage, charge state, temperature and age of each reading. | Watch unplug, load, reconnect and a failed read. Compare with an independent reference. Unknown readings never turn into zero. |
| 1C · Local work | Keep typing, running a small program and inspecting hardware while the operator reconnects. | Edit during a minute offline. Reattach a replacement controller with the same text, cursor and selected device. Store a checkpoint and restore it on a fresh boot. |
| 1D · End a session | Save, shut down or restart from the keyboard. | Show unsaved changes, let the user cancel, verify a checkpoint and stop device traffic before power-off. Recover the document after restart. |
| 2 · Everyday peripherals | Use an external display, USB keyboard, sound and removable files. | Hot-plug and remove each during a transfer. Keep the internal panel, local takeover, current document and control link usable. |
| 3 · Efficiency | Run quietly, accelerate graphics where it helps, then suspend and resume. | Compare identical workloads for frame time, input latency and energy. Resume ten times with the document intact and the radio and input devices usable. |
| Later · Optional hardware | Add camera, microphone, richer USB-C support and internal storage as workloads need them. | Require a real use case, explicit capture indicators and a recovery test for each device. |

The important shared work is small. Keep a measured boot and recovery
path, then let replaceable code own individual devices. Track the owner,
resources, last verified observation, next action and recovery action per
device. On screen distinguish **identified**, **responding**, **working**
and **stale**. A successful PCI read establishes only the first state.

Use each driver to test the [resident controller](../../bench/operator/RESIDENT.md).
Start with a decision the machine can make offline. When Wi-Fi stalls,
keep local editing responsive, label the transfer paused, retain its
verified offset and send an alert over Bluetooth. Cut the ThinkPad
controller mid-transfer. Score recovery by the file digest, one commit,
the visible status and the user's surviving edit. Compare with a fixed
retry policy before delegating a more complex decision.

## The first fast link

[This Predator](../../bench/results/x86-touch/inventory-physical.json) has
Intel 8086:A370 with subsystem 1A56:1552. Linux maps it to the
[9560 family, Killer 1550i](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/pcie/drv.c#L538).
The [initialization model](../../bench/WIFI.md) reconstructed 548,520
bytes and handled 149 timeouts. The Predator later
[answered ALIVE twice](../../bench/WIFI.md#the-firmwares-alive-message)
and then [one read-only command](../../bench/WIFI.md#the-first-command).
The [Wi-Fi card](../../bench/results/X86-BLE.md#wi-fi-card-and-pin)
shows the last controller report. Both laptops confirmed
[direct association](../../bench/results/WIFI-INIT.md#direct-association).
Bluetooth dropped before the first WPA2 attempt reached the handshake.
After a [restart](../../bench/results/WIFI-INIT.md#calibration-after-restart)
the Predator confirmed its local stop and [both peers confirmed
authorization](../../bench/results/WIFI-INIT.md#both-laptops-confirm-authorization)
twice. A later [application exchange](../../bench/results/WIFI-INIT.md#application-delivery)
carried a verified reply and a checked 16 KiB object in both directions.
The [linked trial](../../bench/results/WIFI-INIT.md#eight-objects-on-one-association)
keeps that connection for eight objects and stops the radio at the end.
The [resident station](../../bench/results/WIFI-INIT.md#resident-station)
keeps one connection through independent requests, an idle interval
and repeated reuse of both queues while the dashboard advances. It has
returned 24 full 1 MiB batches on one association. Each batch checks 64
separate 16 KiB objects. Bluetooth still carries the control requests.
The [handbook](../../bench/results/WIFI-INIT.md#one-handbook-one-receipt)
used one receipt for a full 1 MiB object on each of five associations.
The [library station](../../bench/WIFI.md#several-guides-on-one-association)
replaces that object on the same link. The Predator received 64 guides
on each of two associations and resumed after a minute idle in two other runs.
[Measurements](../../bench/results/WIFI-INIT.md#several-guides-on-one-association)
include the wait for the next prompt with live dashboard edits and
without them.
A verified power-off repeat is still due.

1. **Prove the peer first.** Try a temporary 2.4 GHz
   [autonomous Wi-Fi Direct group](https://android.googlesource.com/platform/external/wpa_supplicant_8/+/refs/heads/main/wpa_supplicant/README-P2P)
   on the ThinkPad. [The first group](../../bench/WIFI.md#thinkpad-peer)
   was disabled about 1 ms after it started. A [separately managed group](../../bench/WIFI.md#direct-thinkpad-group)
   stayed up for over five minutes. The Predator heard it twice.
   A separate [client trial](../../bench/results/WIFI-INIT.md#direct-thinkpad-group)
   confirmed a protected join with no uplink carrier change. Verify
   sustained use, Bluetooth and local takeover through joining and leaving. The
   [operator survey](../../bench/results/X86-BLE.md#thinkpad-peer-constraints)
   rules out assuming a simultaneous ordinary hotspot on the current
   channel. If group mode fails, use a separate Linux-supported AP radio
   on the ThinkPad or schedule a standalone AP test. No router is required.
2. **Give the driver somewhere to live.** Each live code bank is 32 KiB.
   The [firmware input](../../bench/results/x86-ble/wifi-probe.json) is
   1,519,568 bytes. [One live transfer](../../bench/WIFI.md#predator-bring-up)
   used unpublished scratch pages on the pinned receiver. The digest
   matched across 47 resumable blocks. The [dual-laptop USB](../../bench/results/DISPLAYS.md#one-stick-for-both-laptops)
   now seeds those blocks for the Predator and stages signed programs
   from a read-only catalog. The hardware check confirmed the initial
   whole-file digest without sending any blocks. The [updated catalog](../../bench/results/DISPLAYS.md#resident-station-on-usb)
   stages the resident station in 352 bytes in both guests and on the
   [Predator](../../bench/results/WIFI-INIT.md#usb-station-on-the-predator).
   The first receipt reached the operator in 40.46 s at the median from
   launching the command with the group ready. Measure cold startup separately
   from repeated [trial uploads](../../bench/results/WIFI-INIT.md#usb-program-staging).
   The largest Wi-Fi handoff measures 6,710 lines against 3,995 for boot.
   Keep reporting this cost while developing the link.
3. **Prove recovery before letting the radio move data.** The
   [Predator survey](../../bench/WIFI.md#placing-every-function) placed
   Wi-Fi and 21 other PCI functions on one remapper. A
   [signed program](../../bench/WIFI.md#translation-on-the-predator)
   turned translation on there with only the radio confined, and
   Bluetooth kept working. The radio read its page and was refused the
   next one. A replacement then [retired the page](../../bench/WIFI.md#retiring-the-radios-page-on-the-predator)
   and reused it after a refused probe read. Running firmware later
   [wrote only to its seven pages](../../bench/WIFI.md#the-firmwares-alive-message).
   During the [first command](../../bench/WIFI.md#the-first-command)
   the unit refused a write by running firmware to a read-only page.
   A refused write after a stop and retirement under running firmware
   are untested there.
   Preserve the 128 KiB firmware reservation for the USB controller
   carrying Bluetooth as well as its live buffers. The
   [QEMU isolation test](../../bench/WIFI.md#dma-isolation-in-qemu)
   caught a permitted write after driver rollback. A
   [successor](../../bench/WIFI.md#retiring-a-page-in-qemu) then waited,
   cleared and flushed the mapping and probed before reusing the page.
   A short deadline left the page reserved. That covers late writes,
   driver timeout and quiescence in QEMU only. On the Predator prove
   that DMA can reach only the agreed buffers and that the Bluetooth
   USB controller remains functional. Still test a completion that
   never arrives and reuse after reset. A
   [DMAR table](https://docs.kernel.org/arch/x86/iommu.html) and an
   enabled PCI bus-master bit establish neither ownership nor
   [DMA isolation](https://docs.kernel.org/core-api/dma-api-howto.html).
   The current signed native trial is cooperative. A hung driver or a
   device still writing memory can outlive its rollback deadline.
4. **Get one hardware result.** Bring up the INIT firmware and capture
   the actual [ALIVE notification](https://github.com/torvalds/linux/blob/v6.12/drivers/net/wireless/intel/iwlwifi/mvm/fw.c#L698)
   or a specific failure stage. Stop cleanly. Repeat across warm and cold
   boots. On 17 December the Predator's radio [answered ALIVE](../../bench/WIFI.md#the-firmwares-alive-message)
   twice on one warm boot and was reset each time. A third run omitted
   one register write and read a specific firmware error. The firmware then [answered one command](../../bench/WIFI.md#the-first-command)
   that reads four bytes of its stored settings. A later USB boot repeated
   the command and [configured the runtime](../../bench/WIFI.md#applying-calibration)
   twice. Two [radio profile queries](../../bench/WIFI.md#current-radio-profile)
   returned world defaults after the coexistence command. The Predator
   [received the lab router's beacons](../../bench/WIFI.md#one-router-beacon)
   and then the ThinkPad’s group while Bluetooth carried the test commands
   and results. The firmware then [bound and released a station](../../bench/WIFI.md#unassociated-station)
   twice and [tested an empty auxiliary queue](../../bench/WIFI.md#empty-transmit-queue).
   The Predator sent the two management requests and received
   successful replies. Verify a full power-off repeat.
   Respect radio disable state
   and permitted channels before transmission.
5. **Send one useful message.** The [authenticated challenge and reply](../../bench/WIFI.md#application-message-and-file-transfer)
   passed on the private link without DHCP, TCP, Internet access or
   general network services. Establish separate
   confidential session keys before sending user files or secrets.
   Keep signing native releases separate from authorizing traffic.
6. **Make it fast and recoverable.** The first 16 KiB test uses numbered
   chunks, receipt bitmaps and a whole-object hash. The station has
   [measured batch rates and request latency](../../bench/results/WIFI-INIT.md#resident-station).
   The [1 MiB handbook](../../bench/WIFI.md#one-handbook-one-receipt)
   recovered a receipt over Bluetooth after a deliberate application
   drop. One retry delivered the same receipt with one commit. The
   archive survives only for the active station. The [library](../../bench/WIFI.md#several-guides-on-one-association)
   confirmed 280 of 283 requests in the first series. The [dashboard
   comparison](../../bench/results/WIFI-INIT.md#fewer-bluetooth-reads-per-guide)
   reduced the median wait after the receipt from 5.27 to 3.77 s.
   Revisit diagnostic sampling if it delays a workspace task.
   Interrupt the link during transfer and after the commit. Check
   recovery across a real disconnect. The dashboard processed view switches and touchpad
   reports during a sustained transfer. Measure input latency and check
   input when the peer drops out. Ctrl+Alt+Del must revoke both links.
   The [earlier cross-link test](../../bench/results/X86-BLE.md#direct-wireless-datagrams)
   used a different runtime and a simulated second transport.

**Proposed performance target.** Transfer a 1 MiB incompressible object
ten times in each direction. Aim for at least 1 MiB/s median verified
payload rate and below 50 ms p95 for small authenticated requests under
load. Log pauses, retries, corruptions, CPU time and lost input. Require
byte-exact delivery and zero duplicate commits. Repeat with Wi-Fi cut
at the start, middle and final acknowledgement. Keep control usable
over Bluetooth throughout. Report setup time separately.

The [generation 12 scene](../../bench/results/x86-touch/physical12.json) took
12.63 s for 4,386 bytes including draw and verification, about 347 B/s.
At that effective rate a full firmware file would take about 73 minutes.
That estimate includes application overhead. Measure sustained radio
throughput separately. The dashboard already draws locally. Keep sending
field edits and assets.

## Power and local work

**Power.** The [first reader](../../bench/results/POWER.md) distinguished
a failed read from 0% across two synthetic SSDTs. ACPICA agreed on ten
complete examples. Its operation region was a supplied byte array.
On the Predator, resolve the active ACPI namespace, audit dependencies on the
embedded controller and serialize access. The firmware contains
[`_PSR`, `_BST` and `_BIF`](https://uefi.org/specs/ACPI/6.5/10_Power_Source_and_Power_Meter_Devices.html)
as literal names. Start with adapter online state, charging or discharging,
remaining capacity and last full capacity in consistent units. Check
`_BIX` where available. Mark stale or invalid readings, and estimate
runtime only after measuring a stable rate. Show charge state separately
from being plugged in. Leave charger, fan and thermal protection with
platform firmware. Consider an optional charge ceiling only if a documented
board interface supports it and the previous setting can be restored.

**Local work.** The [dashboard and pad](touch/README.md#dashboard-and-local-typing)
and [programmable terminal](ble/README.md#live-shell) currently run on
different images. Bring a local editor and program runner into the same
workspace. Preserve Tab, Esc and local takeover. Keep a journal of user
documents and program state independent of driver lifetimes. Explicitly
save to a ThinkPad proxy first, with clear pending and durable states.
Then add interchangeable removable storage with verified reads, followed
by interrupted-write tests on disposable media. Verify that saved work
survives loss of either machine. The current USB service reads and writes
only boot releases in one preallocated file. Leave the Windows drive untouched.

**Applications.** Expose a small set of named operations through the
ThinkPad proxy, starting with opening and saving a document. Show
which operations require the ThinkPad. Keep the editor, undo history
and input response on the Predator. Replace one proxy operation at a
time with local code as hardware support arrives. Test the same document
before and after each move.

## Untethered operation

Start the [same task](../../bench/operator/AUTONOMY.md#three-ways-to-run-the-same-task)
with the ThinkPad powered off. Leave the internal drive alone. Test one
dependency at a time, first on disposable guest media. A hosted program
using its host's network or filesystem proves only the hosted case.

1. **Start locally.** Boot the workspace, operator and local tools from
   the SanDisk without a Bluetooth command. Enter a new draft. Have the
   CPU worker choose a counter, check the resulting report and show it.
   Remain usable with both radios unavailable. This test needs no model.
2. **Reach a service directly.** Start the Wi-Fi station from local
   configuration. Join an ordinary access point and obtain a working
   address, route and DNS. The current [private link](../../bench/WIFI.md#what-crosses-the-link)
   ends at the ThinkPad. Test outbound TCP, time and certificate
   validation, TLS and an HTTPS response with a known test service.
   Test a failed certificate and an interrupted response. Keep the
   editor working. Then use a supported account flow and an inference
   endpoint. Require a new request about this boot and a completed
   answer followed by a checked local action. Report link, service
   and model availability separately.
3. **Keep work across boot.** The [two-stick guest](../../bench/results/KEEP-MEDIA.md)
   exercised steps 1 and 3 together. F6 counted the draft offline.
   The direct driver flushed the checkpoint before publishing, and a
   new boot checked the revision after interrupted writes and reads.
   A local restart recovered the cursor. A later keyboard shutdown
   preserved another edit. [Removing the virtual store](../../bench/results/KEEP-MEDIA.md#losing-the-store-while-input-stays-connected)
   during access left the wired keyboard and mouse usable. A longer
   [typing trial](../../bench/results/KEEP-MEDIA.md#typing-through-a-slow-save)
   exposed lost keys during successful saves. Servicing input between
   USB commands kept the 32 test characters separate from the saved
   draft. [F5 checked the returning device](../../bench/results/KEEP-MEDIA.md#when-the-store-comes-back)
   before F4 could save later edits. A matching USB path alone gave
   no write access. Check longer stalls and different typing rates. A physical
   persistence test needs an explicitly selected test device and an
   independent check after power loss. The [existing updater](../../bench/BOOT-CYCLE.md)
   provides no document store.
4. **Run inference locally.** With both radios off, load a measured
   CPU model as a replaceable service. Keep the weights and working
   memory outside the receiver. Compare new requests against the small
   worker and the direct service. Remove inference mid-request and
   check that input, pending work and the local controls survive.

## Display and other drivers

| Hardware seen on this Predator | First useful experiment | Defer until the first result |
|---|---|---|
| Intel UHD 630 and NVIDIA GTX 1660 Ti Mobile | Windows places [the Philips HDMI monitor](../../bench/results/DISPLAYS.md) on NVIDIA. Check the cold-boot firmware outputs and correlate hot-plug with the monitor's EDID. Mirror a supported mode and unplug it with automatic internal fallback. | Extended desktop, HDMI audio and 3D. [Hybrid graphics wiring](https://docs.kernel.org/gpu/vga-switcheroo.html) varies. Neither a GPU ID nor an audio function proves HDMI routing. |
| Internal panel | Measure brightness, wake and idle behavior. Keep local input working under display failure. | Use GPU copies or compositing only after comparing CPU redraw, power and frame times. If HDMI is wired to NVIDIA, advance its display engine independently of rendering. |
| Intel xHCI and NVIDIA USB/UCSI functions | Map actual ports. Isolate the working Intel radio, then support multiple device slots, USB keyboards, hubs and removal during a held key. | USB-C power roles and alternate modes need separate evidence. Mouse and hot-insert update media currently compete for slot 2. |
| Killer E2500 Gigabit Ethernet | Alternate bulk path or test fixture if a cable is convenient. Reuse the same object transfer and receipt tests. | No dependency on Ethernet for direct Wi-Fi. |
| Intel cAVS and NVIDIA HD Audio | Identify codecs and routes. Start with muted output, controlled speaker playback and jack detection. | Microphone capture, HDMI sound and audio power management. Pairing tones do not establish PCM playback. |
| Intel thermal functions, timers, lid and sleep hints | Read validated temperatures and lid events. Establish monotonic time, wall clock, interrupt delivery and idle energy. Measure the cost of polling. | Suspend only after every active driver can stop DMA, save state and restart independently. |
| Intel storage controller in RAID mode | Identify actual media paths without writing or changing firmware mode. No separate NVMe function appeared in this scan. | Native internal writes, partitions and boot persistence. Use a spare drive for fault testing. |

PCI labels come from the [PCI ID database](https://pci-ids.ucw.cz/).
The scan cannot establish which ports are wired, what sits behind USB
or I²C, which storage devices a controller hides or which firmware
methods can run. Recheck on a second target before generalizing any
board-specific driver.
