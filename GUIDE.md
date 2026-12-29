# POSITRON operating guide

See the [project overview](README.md) for what runs today and the
[work plan](PLAN.md#immediate-work) for the next steps on the Predator.
Each measurement below describes the linked trial and its version.

| I want to | Start here |
| --- | --- |
| Open an editor | [Portable UEFI](#start-with-portable-positron) · [Native and browser editors](#start-with-a-note) · [Copy and recovery](#workspace-and-operator-experiments) |
| Operate a machine | [Hosted gate](#run-the-rust-gate) · [Watch a machine](#watch-a-machine) · [Resident shell](#a-resident-shell-you-can-use-now) |
| Check a claim | [Evidence by area](#evidence-by-area) · [Milestones](#research-milestones) · [Test coverage](#test-coverage) · [Experiment index](bench/results/EXPERIMENTS.md) |
| Follow hardware work | [Input and display](#portable-input) · [Predator Wi-Fi](#predator-wi-fi) · [Boot and Bluetooth](#x86-boot-and-bluetooth) |
| Explore control | [Rehearsal](#rehearsing-an-input-handler) · [Learning while serving requests](#learn-while-serving-requests) · [Local agent](#a-local-agent-can-hold-authority-now) |
| Build or contribute | [Layout](#layout) · [Prerequisites](#prerequisites) · [Commands](#running) · [License](#license) |

## Start with portable POSITRON

The [portable workspace](worlds/portable/README.md) is the starting
point for PC bring-up. On an x86-64 UEFI machine it can display the
hardware it sees, distinguish reported interfaces from working input,
and let you type a note without a connection to another computer.
**Tab** opens the device list. **Esc** opens or closes the scratchpad.
**D** shows available drivers. Notes live in RAM by default.
To keep one confirmed revision on Linux, [try the VM with an empty
folder](bench/portable_keep/README.md#try-a-note) using `--keep-in`.
Add [`--require-storage-read`](bench/portable_keep/README.md#require-a-storage-read)
to have an RV64 resident check for a fresh Linux storage read before
the editor verifies the bytes. If that guest exits or stops answering,
the next check can start a replacement while the editor stays open.

The [paired study](bench/keep_radio/README.md#on-the-paired-laptops)
uses a separate signed scratchpad on the Predator. In [one run](bench/results/KEEP-RADIO.md#predator-to-thinkpad)
the owner saw `sunrise` while the ThinkPad verified the earlier `sun`
after a Bluetooth disconnect. It requires the provisioned development
machines and accepts only synthetic test text. Later edits disappear
on exit.

To [try recovery after a power cut](bench/keep_media/README.md#try-two-boots),
run `python3 -m bench.keep_media.demo`. The disposable VM starts with
two virtual USB sticks and no network. Type `sun`, press **F2** and
**F3**, add `rise`, then press **F6** for a local count and **F4** for
a checkpoint. Press Enter in the launching terminal to kill the guest
and boot again. A new editor should recover `sunrise` and check `sun`
separately. Ending the demo discards the images.

To check [AC and battery reporting](bench/power/README.md#try-it), run
`python3 -m bench.power --accel tcg` with the ACPICA tools. The test
feeds a guest synthetic snapshots, including a failed read and a real
zero in the test data. It never queries the host battery.

On Linux with QEMU, OVMF and the [build tools](worlds/portable/README.md#try-it),
try the same EFI application in a window, or add `--console` to use
the terminal. The second command builds a kit for a spare FAT32 stick.

```sh
./positron world portable
./positron build --platform portable
```

### Portable input

On the [ThinkPad stick boot](bench/results/PORTABLE-BOOT.md#thinkpad-stick-boot),
the keyboard and menus worked. The touchpad produced an intermittent
pointer at the upper left. On a repeat, clicks landed at four positions.
A [held trace](bench/results/PORTABLE-BOOT.md#relative-motion-in-v0138)
showed 540 relative reports and no absolute reports. **Portable v0.13.8**
converts firmware movement counts to map pixels using each axis's
resolution. The owner confirmed that tracking now works on the ThinkPad,
with high speed and occasional brief disappearances or pauses.
In a [transfer check](bench/results/PORTABLE-BOOT.md#how-far-relative-input-transfers),
the same motion selected Processor across four invented encodings.
Missing or incorrect resolution made it miss. A second physical machine
has yet to demonstrate this path.
The development SanDisk now offers [**T** for Pointer Trace](bench/dev_cycle/README.md#pointer-trace-on-the-portable-map).
Press **I** there for a [read-only I²C inventory](bench/results/PORTABLE-BOOT.md#touchpad-interrupts-and-firmware-inventory).
On Linux the ThinkPad's touchpad interrupt count rose by 622 during
the movement check. Its I²C controller went from suspended to active
and back.
In the [VM comparison](bench/results/PORTABLE-BOOT.md#pointer-diversity),
even a PC with no pointing device showed **INPUT SERVICE**. A click
on a card is a stronger check. The [same kit in Bochs and QEMU](bench/results/PORTABLE-BOOT.md#independent-emulation)
kept a draft through refresh in both text and graphical sessions.
Only OVMF delivered a USB mouse click in the QEMU firmware comparison.

**Portable v0.13.7** reads absolute positions from compatible USB
pointers. The [new driver](bench/results/PORTABLE-BOOT.md#usb-pointer-reports-in-v0137)
selected both cards that v0.13.6 missed in Bochs. QEMU also switched
from mouse to tablet and back while keeping a draft open. These USB
tests exercise a separate input path.

**[Portable v0.13.9](bench/results/PORTABLE-BOOT.md#usb-transfer-recovery)**
restarts failed USB pointer transfers. Two guests canceled a press on
timeout and accepted a fresh click. When the device refused to restart,
**R** worked once it became available. Physical recovery is untested.

A [shared HID-over-I²C prototype](bench/results/HID-TRANSFER.md#hid-over-i2c-in-the-portable-map)
used both laptops' actual report descriptions in six guest boots. Simulated
strokes, taps and button presses worked on the map. Six more boots used
[one separately loaded driver](bench/results/HID-TRANSFER.md#finding-and-returning-the-endpoint)
to claim and return the simulated pad through UEFI. An [offline replay
of the ThinkPad firmware](bench/results/HID-TRANSFER.md#replaying-the-thinkpad-firmware)
identified address `0x2C` and register `0x0001` for its installed model.
Boot-time discovery, power and the physical input signal remain open.
The prototype runs only in test images.

### Rehearsing an input handler

The [RV64 reflex lab](workloads/reflex-lab/README.md) asks when to read
a simulated touchpad after an interrupt. POSITRON builds a timing model,
runs proposed machine code against it and tries the selected handler on
a second hart. The [trial](bench/results/REFLEX-LAB.md) caught a change
in wake time and missed another. After a guard blocked the early read,
a [follow-up trial](bench/results/REFLEX-LAB.md#keeping-a-late-report-pending)
recovered the same pending report without repeating either earlier
delivery. A [separate comparison](bench/results/REFLEX-LAB.md#which-mistakes-did-rehearsal-catch)
found a bug that appeared only when two fields changed together.
In the [queue and slot demo](workloads/reflex-lab/README.md#which-machine-differences-matter)
the resident chooses what to ask an unfamiliar controller. Changing
only the deadline changes which questions it asks. [All 64 modeled
controllers](bench/results/CONTROLLER-DISCOVERY.md) worked under both
deadlines while their identities remained ambiguous. A device that
went silent after a read fooled calibration and lost four reports.
In the [read experiment](workloads/reflex-lab/README.md#can-a-read-change-the-next-notification)
the resident tries a read, predicts the silence and chooses a 64-byte
handler that recovers all eleven reports on that device. Two devices
with longer memories [lost packets without any visible sign](bench/results/READ-EFFECTS.md#could-the-driver-see-the-loss).
The [smaller search](workloads/reflex-lab/README.md#generate-the-candidates)
keeps the same decisions in the modeled family using at most 48 candidates.
[Median setup time](bench/results/READ-EFFECTS.md#fewer-candidate-handlers)
across the four tasks fell from 632 to 38 ms in QEMU.
In the [history demo](workloads/reflex-lab/README.md#when-does-a-driver-need-a-longer-history)
the resident finds a counterexample to its own proposal on each device
and revises it before use. A [longer history](bench/results/CONTROLLER-MEMORY.md#a-longer-history-escapes)
still fooled the revised driver on four consecutive arrivals.
These experiments use QEMU and synthetic input, separate from portable UEFI.

In the [storage trial](bench/results/READBACK.md) the editor remained
available while a second guest learned how to read one confirmed
revision from the ThinkPad's Linux store. It caught a change that
returned all the right bytes with no storage charge. Asking Linux for
alignment achieved the same read sizes without calibration. When we
[stopped the read guest](bench/results/READBACK.md#when-the-reader-disappears)
mid-check, the editor let us keep typing. A replacement guest verified
the earlier copy on a fresh read without repeating the write.

**v0.13.6 passed [52 standalone guest boots](bench/results/PORTABLE-BOOT.md)**
under OVMF and U-Boot. A [Clang 18 build](bench/results/PORTABLE-BOOT.md#building-with-clang-18-and-21)
repeated 24 of the boots. The workspace remained usable even when
firmware returned no device records. Use the disposable preview when
the internal drive must stay out of reach. [Firmware itself can
write to an EFI partition](bench/results/PORTABLE-BOOT.md#firmware-and-disk-activity)
even without a boot application.

**[Input Lab v0.13.16](bench/input_lab/README.md)** tests a rule with
no training on the target. Its two-file control runs without pairing.
**I** shows firmware records and **T** opens the [trace](bench/input_lab/MONITOR.md).
The [separate observer](bench/input_radio/README.md) can read decisions
and advance ordinary prompts over Bluetooth. When an axis has several
candidates, follow the [return stroke](bench/results/INPUT-LAB.md#which-field-reverses)
shown on screen. Only the local keyboard can complete that step. The
[previous panel](bench/results/INPUT-LAB.md#the-panel-renders-the-trace)
matched all 30 reports and seven decisions with and without the observer.
The new questions have only run in software tests.

The dedicated SanDisk has [portable v0.13.9](bench/results/PORTABLE-BOOT.md#usb-transfer-recovery).
The ThinkPad [applies queued releases](bench/dev_cycle/README.md#refresh-the-enrolled-sandisk)
when that stick mounts. The guide covers recovery after an interrupted
inventory update.
On the Predator it starts the paired v0.13.4 dashboard. Press **P** at
startup for the portable map. Other machines start portable. The ThinkPad
can send a one-use trial, restart the Predator, check its identity, read
the result and return to the confirmed dashboard over Bluetooth.
[On the Predator](bench/results/INPUT-RADIO.md#learning-from-a-physical-mouse),
the lab learned the Logitech's two axes and primary button from cued
movements. The ThinkPad reproduced all seven decisions from 919 reports.
The owner clicked Processor using the learned input.

On the [v0.13.14 repeat](bench/results/INPUT-RADIO.md#long-sessions-and-rapid-movement),
the Predator stayed in the lab past five minutes, learned the same fields
from 572 new reports and handled two card clicks. The header stayed intact
through rapid movement. Bluetooth status reads failed during the check.
After **R** the controller verified the final click and returned the
machine to v0.13.4 on request. The raw touchpad remains unavailable.
The [continuous viewer](bench/dev_cycle/README.md#follow-the-trial-onto-the-map)
now follows the trace through replay, map clicks and **R**. Both guests
recovered a deliberately interrupted click read. The Predator repeat
used separate trace and status commands.

The ordinary v0.13.9 ZIP still includes a mouse driver. The original
paired v0.13.6 kit is [backed up on the controller](bench/dev_cycle/README.md#prepare-or-restore-the-stick).
It offers the [optional dashboard](gate/x86/touch/README.md#dashboard-boot)
through **D**, **Enter**, **Y**. Its [readback](bench/results/PORTABLE-BOOT.md#portable-startup-and-driver-files)
passed 12 guest boots.

## Workspace and operator experiments

What does **verified** mean when a draft has changed? The
[control language study](bench/control_language/README.md) follows
one decision from the owner's evidence to a worker's description.
Run `python3 -m bench.control_language --show publication/issue`
to see one fact change the next step. [Hide a fact](bench/control_language/README.md#hide-a-fact)
to see which questions still have a definite answer. In [208 hosted
histories](bench/results/CONTROL-LANGUAGE.md) the worker needed two
distinct readback results to choose its next step. Explaining the
copy to the user required five. Neither example needs a model.
The [read planner](bench/results/CONTROL-LANGUAGE.md#what-a-replacement-reader-needs)
can choose the same command under three different beliefs. Those
beliefs disagree about which replies to expect and how to recover.
For the [label comparison](bench/control_language/README.md#check-the-reader-and-the-presentation-separately),
a scripted reader given the five rules recovered all 456 answers from
the printed vocabulary and values. A [local 1.5B model](bench/results/CONTROL-LANGUAGE.md#did-better-names-help-the-cpu-model)
preferred A on 455 of 456 questions. Reusing the fixed rules and
glossary gave a 2.20× speedup at the median with the same scores
as freshly processing those two batches. The native checks still
decide which actions are permitted.

**Keep when ready** lets the [native editor](worlds/native/README.md#keep-when-ready)
and the [browser tab](worlds/tab/README.md#keep-when-ready) hold one
request while an attached store is unavailable.
The [hosted worker](bench/operator/GANGLION.md#what-the-worker-gets-to-decide)
sees which generation was active during each recent operation.
In a [Linux trial](bench/results/WORKSPACE.md#one-request-through-a-disconnect)
the decision worker changed twice. The workspace recovered a lost reply,
verified one copy and kept later edits unsaved. The test simulated the
disconnect. A small retry handler tied the planner on both storage cases.
The [same decision worker](bench/results/WORKSPACE.md#keeping-a-derived-result)
also selected a counter, recovered a lost count locally and kept a
verified copy of the report. This second exercise runs outside the editor.
In a [portability trial](bench/results/WORKSPACE.md#one-worker-across-three-stores),
the worker took the same five steps with a Linux folder, an RV64 guest
store and Chrome. A fresh guest boot and a new tab reopened the result.
Chrome ran the worker in WebAssembly. Linux ran it for both native stores.
When counting and storage were available at different times, [one piece
of advice](bench/results/WORKSPACE.md#teaching-the-worker-to-prepare-a-result)
raised completions from 37 to 44 across 64 schedules. A simple rule
that counts at the first opportunity matched all 44. Both computed
12 unused reports.

**[Ganglion in the editor](worlds/native/README.md#ask-ganglion)** now
keeps one confirmed request alive across changes of worker. In a
[Linux window](bench/results/WORKSPACE.md#one-question-through-a-change-of-worker)
the user closed the panel and kept editing. A fresh process checked the
issued revision. The panel distinguished **Draft verified** from **Edits
in memory**. The built-in rule uses selection and asks when two objects
are visible with neither selected. The user confirms the copy.

A [local CPU model](bench/results/WORKSPACE.md#choosing-between-a-draft-and-its-counts)
chose nine correct items but made 11 wrong suggestions in 20 synthetic
requests. It never asked for clarification. The [plan](PLAN.md#immediate-work)
keeps decisions separate from authority to save. The Predator's current
Wi-Fi link still depends on the ThinkPad. The Predator's internal
Windows drive is outside the storage plan. A [timing replay](bench/results/GANGLION.md#which-decisions-can-wait-for-a-parent)
supports keeping routine input local. The best way to group controllers
remains open.

**[Learning what changes here](bench/results/GANGLION.md#learning-the-effects-of-controls)**
tests a different part of Ganglion. In two QEMU boots a host controller
learned five display controls, predicted all 30 unseen combinations
and reached 48 goals per boot. A known driver matched it. On a second
task, adding a visible cue to a prediction about input helped when
the dashboard changed between releases. This experiment uses no
language model. We chose the cue by hand in that test.
A [follow-up](bench/results/GANGLION.md#finding-a-cue-from-the-consequences-of-an-action)
found a predictive pixel from four demonstrations. It predicted all 96
events on four guest boots. Pictures from the preceding selection gave
32 wrong answers in 44 substitutions even with the current state bit.
Try the [offline replay](bench/results/GANGLION.md#replay-or-collect-new-grids)
to switch pictures and see when the controller withholds a prediction.

A [second test](bench/results/GANGLION.md#choosing-between-two-movements)
let the controller choose simulated input on a running dashboard. It
reached 48 goals and stopped on 48 incomplete or conflicting observations.
In eight cases the pixels were right but the wrong input had moved the
pointer. Device reports exposed the difference. Both sources ran in
the same process.

**[What transfers to an unfamiliar device?](bench/results/HID-TRANSFER.md)**
With the Predator touchpad held out, seven shorter touchpad examples
predicted all 28 hidden field labels. Synthetic layouts with one to
three contacts also recovered all 28. We [generated](bench/hid/README.md)
2.27 million reports with RV32 programs in QEMU. With cued motion,
training on synthetic mice and a rule with no training each found three
controls on 4,095 of 4,096 fresh simulated layouts. Both failed on
misleading cues. The [on-device experiment](bench/results/INPUT-LAB.md)
now tests inferred controls against fresh strokes and a target click.

In [20 Linux copy attempts](bench/results/WORKSPACE.md#whose-copy-did-i-see)
the workspace carried its prediction through a change of worker.
It checked the intended revision, even when the write finished late.
Two operations remained unresolved. None was issued twice. When two
writers could produce identical bytes, the editor could verify the
copy without knowing who published it.

The x86 link now [reports two user execution errors](bench/results/X86-LINK.md#user-execution-errors)
and preserves the previous result. The tests used private guest fixtures.
A [Wi-Fi receipt inspector](bench/WIFI.md#recovering-observations-from-an-interrupted-job)
shows completed and uncertain steps after a controller interruption.
In [four guest boots](bench/results/GANGLION.md#when-the-reply-outlives-the-driver)
the Wi-Fi caller stopped all 16 interrupted trials when the receiver
confirmed that the driver had already returned to the dashboard.

## Run the Rust gate

Run `cargo xtask run` from this checkout on Windows or Linux. The Rust
operator starts a separate gate process, loads a program, checks its
result, interrupts a loop and gives you the console. Try `sum 42` or
`help`. Use `cargo xtask build` for a standalone `build/Positron.exe`
on Windows or `build/positron` on Linux. Neither requires Python.

The [hosted gate](hosted/README.md) shares PXPT and five commands with
the freestanding RV64 gate. Hosted programs run in a bounded RV64I
interpreter. `cargo xtask check` repeats the exercise with the RV64 gate
in QEMU. The Python CLI, editor and x86 USB receiver are separate programs.

On Windows use `cargo xtask display` to show verified guest results on the
Philips monitor. Space runs the next sum and Esc closes the window. The
[dual-display x86 experiment](gate/x86/README.md#display-build) uses the
same Rust renderer after UEFI handoff. The [Predator boot](bench/results/DISPLAYS.md#predator-boot)
passed the gate checks on the internal screen with one framebuffer.
The external HDMI screen showed no POSITRON output. The dashboard
has no NVIDIA HDMI driver.

**The Predator [updated its SanDisk and rebooted](bench/BOOT-CYCLE.md)
into [v0.13.4](gate/x86/touch/README.md#dashboard-boot).** The ThinkPad
sent changes over Bluetooth, selected the same USB device for one boot,
reconnected and confirmed the new copy. The backup preserves both images.
The first firmware reset attempt stalled. Both subsequent restarts used
the verified one-boot selection and ACPI reset. The dashboard retains
the generation 13 protocol.

On the Predator, [start the dashboard](gate/x86/touch/README.md). Click a card
or press **1–8** to see its details. **0** clears the selection. Click
**MAP** or **STATS** to change views. Both pointers can reach the
entire dashboard below the receiver's status strip. Only the selected
input card shows its counters.

On the [physical Predator](bench/results/X86-BLE.md#moving-the-logitech-between-sockets)
the wired Logitech worked in all four sockets, including USB-C. Press
**3** to see the current port. The [touchpad check](bench/results/X86-BLE.md#desktop-pointer-and-input-check)
measured 124–125 polls/s, up from 83. Both laptop profiles passed the
[v0.13.4 cold boots](bench/results/x86-touch/boot-cycle-recovery.json)
under KVM and TCG. The native ThinkPad dashboard still needs its own physical test.
The [physical Wi-Fi transfers](bench/results/WIFI-INIT.md#eight-objects-on-one-association)
used the earlier dashboard. The [revised station](bench/WIFI.md#a-changed-offer-before-authorization)
can try one fresh association after an interrupted exchange and confirmed
shutdown. Hardware behavior and startup costs remain unmeasured.

The current [touch instrument](gate/x86/touch/README.md#receiver-reports)
separates passive status from driver calls. KVM and TCG recovered lost
reports with one sequence step per call. On the [full guest dashboard](bench/results/GANGLION.md#when-a-true-report-is-old),
eight recovered selections were already out of date. The controller
read the current selection separately. The installed v0.13.4 receiver
retains its original protocol.

## Start with a note

Run `./positron world native` on Linux for an editable workspace in an
ordinary process. It starts in memory. Attach a folder to keep revisions.
An optional RV64 guest can join while you type. The operator checks
which provider can hold the next revision and reads the bytes back.
For a Linux folder you can [keep a request across restarts](worlds/native/README.md#keep-across-process-restarts-on-linux)
with `--folder PATH --recovery FILE`. Only the text selected with
**Keep across restarts** is recorded. Later edits stay in RAM.
In [Linux guest reboots](bench/results/WORKSPACE.md#recovering-after-a-linux-guest-reboot)
the editor recognized the same ext4 folder after the disk changed
device number. It checked a previously issued copy without writing again.
[Linux walkthrough](worlds/native/README.md)

On Windows, [build and open Positron-editor.exe](worlds/native/README.md#windows)
for the same editor with local folder storage. RV64 record storage requires Linux.

**Count text** uses a local service by default. In the native editor you
can [switch providers](worlds/native/README.md#count-text) while keeping
the same note open. Try `./positron world native --service worlds/native/counter.py`
on Linux, or run `cargo xtask build` and select **Hosted** to have the Rust
operator run the count on the hosted gate. **RV64** uses the gate in QEMU.
The [integration run](bench/results/WORKSPACE.md#switching-count-providers)
covers Linux. The new Windows path still needs a live run.

To keep a report, attach a folder and choose [Keep counts in folder](worlds/native/README.md#keep-counts-in-folder).
The [browser tab](worlds/tab/README.md#keep-counts) offers **Keep counts**
on each attached store. Both editors count the whole draft immediately
and can finish [storing the report](bench/results/WORKSPACE.md#keeping-counts-in-the-editors)
when the destination returns. The draft needs its own save. Use
**Earlier…** to open a previous revision after saving a report.

Run `./positron world tab --open` for the same operator in a browser tab.
After the page loads, you can stop the server and keep working. Attach
browser storage to reopen a note in a fresh tab, or tab storage for
the current session. [Browser walkthrough](worlds/tab/README.md) ·
[Linux, RV64 and Chrome measurements](bench/results/WORKSPACE.md)

The [Assemblium experiment](bench/results/DISPOSABLE-WEB.md) rendered the
offline operator form but failed the command and workspace checks.

The [x86 notebook trial](bench/results/WORKSPACE.md#a-disconnected-minute-on-x86)
kept a draft editable for a minute in QEMU with the peer disconnected.
A worker change and a second disconnect during publication left one
verified copy on Linux. Later edits stayed local. Run
`python3 -m bench.x86_note --accel kvm` for the keyboard exercise.
In a separate [service restart trial](bench/results/WORKSPACE.md#replacing-the-linux-peer)
a new Linux process could finish a queued request or verify a published
revision. A claimed but empty slot stayed unresolved. The notebook
stayed editable in all four cases under KVM and TCG.
The [ThinkPad controller](bench/operator/GANGLION.md#try-the-notebook-on-the-predator)
passed both guest rehearsals and a read-only check on the Predator.
The physical keyboard trial remains open. A separate
[cold boot in QEMU](bench/results/WORKSPACE.md#booting-straight-into-the-notebook-dashboard)
starts generation 16 with **N** for notes before pairing. It fits the
4,000-line budget with the wired mouse driver included. Run
`python3 -m bench.notebook_boot` to exercise it.

In [generation 17 guests](bench/results/WORKSPACE.md#sharing-the-notebook-with-a-background-service)
the notebook and a background Wi-Fi program use separate reports. A
copy finished over the simulated Bluetooth link while the radio program
was idle. The dashboard waited until typing ended to show its update.
Run `python3 -m bench.notebook_service` to repeat this in QEMU. The stick
still boots generation 13. A physical transfer with the generation 17
editor remains untested.

The workspaces and the machine inspector share the Predator dashboard’s
[monitoring language](harness/monitor/README.md). **Now** shows the
current observation and its evidence. **Next** shows an available action
or the destination of the next save. Applications choose their own graphics.

## Watch a machine

Run `./positron dashboard --open` to [open the local inspector](http://127.0.0.1:8787/).
Press **Play** to replay a recorded handoff. Enable **Pause on fault**
to see the former owner lose access to the frame. Select a hart, a memory
region or a driver to inspect the underlying records. The included recordings
work without QEMU.

After building, choose **New demo** to run a live machine or **Sessions** to
follow a terminal experiment. The [dashboard guide](harness/dashboard/README.md)
covers live controls, controller messages and what the display can infer.
The [experiment index](bench/results/EXPERIMENTS.md) connects each
demonstration to its commands, recordings, checks and open questions.

Use [Ganglion progress](protocols/progress.md) to publish the current
task, evidence and next action to a JSON-lines monitor or the running
Predator dashboard. The [physical readback](bench/results/X86-BLE.md#ganglion-progress)
verified the updates over Bluetooth. On the Predator, press **6** for
the [last Wi-Fi report](bench/results/X86-BLE.md#wi-fi-card-and-pin).
Generation 13 shows the same title and time on the map. Both guest
runs also checked the pixels.

Watch the [resident Ganglion prototype](bench/results/GANGLION.md)
diagnose two delays. Replay the messages read from guest pixels offline
with `python3 -m bench.ganglion --monitor --verify bench/results/ganglion/kvm-retained.json`.

---

## Status

### Predator Wi-Fi

The [17 December review](REVIEW.md) covers
controller loss, dashboard evidence and the limits of the model comparison.
The [Predator driver roadmap](gate/x86/ROADMAP.md) lists the hardware
tests that support the [portable workspace](PLAN.md#immediate-work). A
[temporary inventory](bench/results/X86-BLE.md#predator-driver-inventory)
identified 23 PCI functions including two GPUs and wired Ethernet.
The [Wi-Fi probe](bench/WIFI.md#predator-bring-up) read the radio and
verified all 1,519,568 firmware bytes in Predator RAM after a reconnect.
Bluetooth carried the transfer.
In QEMU a [replacement program](bench/WIFI.md#retiring-a-page-in-qemu)
safely reused a retired driver's buffer. A [read-only Predator survey](bench/WIFI.md#placing-every-function)
placed all 23 PCI functions. Wi-Fi shares a DMA remapping unit with
21 other functions, including the USB controller carrying Bluetooth.
[Signed programs](bench/WIFI.md#translation-on-the-predator) then
turned translation on for that unit, confining only the radio, and
Bluetooth kept working. The radio read its one page and was refused
the next. A replacement [retired and reused that page](bench/WIFI.md#retiring-the-radios-page-on-the-predator)
after the unit refused the radio. The radio then ran its INIT
firmware inside seven pages and [answered ALIVE](bench/WIFI.md#the-firmwares-alive-message).
The [revised shutdown](bench/WIFI.md#checking-the-dma-stop)
required a confirmed DMA stop on two further Predator runs. The
firmware then [answered one read-only command](bench/WIFI.md#the-first-command).
The remapper [blocked a write](bench/WIFI.md#a-refused-write-to-the-command-page)
by running firmware in an earlier build. The two clean replies each
took 69 µs inside the Predator. The [USB dashboard trials](bench/results/WIFI-INIT.md#generation-13-from-usb)
completed calibration, started the runtime firmware and verified its
paging reply. Twice, the radio acknowledged all 13 commands to apply
the antenna settings, 11 calibration records and PHY configuration.
Two [profile queries](bench/WIFI.md#current-radio-profile) confirmed that
the radio accepts Bluetooth coexistence setup and reports channel 36
as valid with active scanning disabled in its default world profile.
The Predator then [received beacons from the lab router](bench/WIFI.md#one-router-beacon)
on channel 36 and [directly from the ThinkPad](bench/WIFI.md#direct-thinkpad-group)
on channel 1. The firmware [created and released an unassociated station](bench/WIFI.md#unassociated-station)
twice. An [empty auxiliary transmit queue](bench/WIFI.md#empty-transmit-queue)
opened and closed twice. A separate client joined the ThinkPad's
protected group. The Predator then [associated directly with the ThinkPad](bench/WIFI.md#direct-association).
After [restart and calibration](bench/results/WIFI-INIT.md#calibration-after-restart)
the Predator [completed WPA2 twice](bench/results/WIFI-INIT.md#both-laptops-confirm-authorization).
The radio accepted both keys and the ThinkPad authorized the matching
station each time. The laptops then exchanged [authenticated messages
and 16 KiB in both directions](bench/results/WIFI-INIT.md#application-delivery).
All 15 round trips passed. The ThinkPad compared the returned bytes
and both sides verified the digest. The median transfer took 93 ms.
Setup took most of a minute per trial on that receiver.

The [next physical test](bench/results/WIFI-INIT.md#eight-objects-on-one-association)
kept one association open for eight independent 16 KiB round trips,
including a 100 ms pause. All 40 objects in five runs of the final build
matched. Payload averaged 3.24 Mbit/s within the series, including
the pauses. Each series ended offline. The full trial took 48–51 s.
Bluetooth carries the operator commands. The [repeat procedure](bench/WIFI.md#eight-objects-on-one-association)
uses a temporary group on the ThinkPad.

### Guide transfers over Wi-Fi

The [dedicated USB build](bench/WIFI.md#starting-from-the-dedicated-usb)
includes the Predator firmware and 27 unsigned Wi-Fi program templates.
The Predator verified all 47 blocks with a 312-byte request in 2.580 s
after restart. The [service receiver](bench/results/DISPLAYS.md#dashboard-with-a-companion)
keeps the generation 13 dashboard in the foreground while a signed
station handles separate requests. The [latest catalog](bench/results/DISPLAYS.md#resident-station-on-usb)
includes that station. On the Predator, KVM and TCG, staging all nine
programs took 2,848 Bluetooth payload bytes, down from 31,992.
The boot path uses 3,995 of 4,000 lines. The largest
experimental handoff measures 6,710 lines including the library station.

The Predator can now request [different 1 MiB guides on one Wi-Fi link](bench/WIFI.md#several-guides-on-one-association).
The [latest comparison](bench/results/WIFI-INIT.md#fewer-bluetooth-reads-per-guide)
cut Bluetooth calls after each receipt from **26 to 18**. Across
24 guides on the same connection, the median wait from request to
next prompt fell from 7.38 to 5.93 s. Both paths updated the live
dashboard and checked the same five samples of each guide. The
[64-guide repeat](bench/results/WIFI-INIT.md#full-run-with-the-shorter-checks)
confirmed every delivery at 1.38 Mbit/s over the station's lifetime.
A follow-up request took a median 5.83 s through the dashboard update.

In the first series the laptops confirmed **64 consecutive deliveries twice**. Each
run needed one station upload, calibration and association. The
Predator keeps one guide in RAM at a time. Two other runs resumed
after a minute idle. Across [that series](bench/results/WIFI-INIT.md#several-guides-on-one-association)
the laptops confirmed 280 of 283 requests. Two starts missed the
group beacon before any request.

In those two runs the first receipt took 47.68 s from launch without live dashboard edits
and 61.28 s with them. A follow-up guide took about 1.4 s to verify
in both full runs. Including all Bluetooth checks, the median wait
for the next prompt was 4.29 s without live edits and 7.84 s with
them. The [sustained rates](bench/results/WIFI-INIT.md#a-full-run-with-live-dashboard-updates)
were 1.85 and 1.01 Mbit/s respectively. This direct link carries two
public archives. Bluetooth still carries commands and the station
stops at the end of the session.

In an earlier test the Predator [received a 1 MiB handbook](bench/results/WIFI-INIT.md#one-handbook-one-receipt)
over Wi-Fi five times. On the first run the ThinkPad deliberately
discarded the receipt. Bluetooth recovered it in 270 ms after the
acknowledgement timed out. A retry sent the same receipt and left the
commit count at one. The median transfer through verification took
1.47 s (5.705 Mbit/s). Starting the [command](bench/WIFI.md#one-handbook-one-receipt)
with the group ready and waiting for the receipt took 51.43 s at the
median of three timed runs. The dashboard displayed a shortcut read
from the archive. The archive and receipt live only until the station
closes. The radio is offline between trials.

### Predator dashboard

The [Predator booted the updated SanDisk](bench/results/WIFI-INIT.md#usb-station-on-the-predator)
and connected on all five starts. The first verified round trip took
40.46 s at the median from launching the command with the group ready.
The two laptops verified 2,376 generated 16 KiB objects in both directions.
Payload averaged 4.72 Mbit/s during batches and 1.99 Mbit/s including
station idle time. A short request took 4.02 ms at the median.
During the 150-second session the dashboard processed view switches and
touchpad reports while data moved. Bluetooth carries control. The
[test procedure](bench/WIFI.md#resident-station) ends by stopping the
radio and removing the temporary group. For another check, the
[input command](bench/WIFI.md#timing-and-local-input) shows start and
stop cues on the map. Both cues passed a screen check in QEMU. The
Predator acknowledged both edits in two unattended checks. The closing
card now counts view switches, taps and clicks. An idle touchpad can
still send thousands of reports.

The Predator runs the x86 loader on real hardware. The RISC-V gate runs
in QEMU. A read-only observer now applies the RISC-V experiments' journal
and monitoring checks to the Predator controller. A
[replacement writer](bench/results/X86-BLE.md#writer-replacement) verified
a lost reply on the running machine. The new controller recovered all
four installed rules and met the one-second reporting target on two
21-second samples. After the owner disconnected, [fresh pairing](bench/results/x86-ble/handoff-d1bf4fb/followup.json)
found the same program paused.
In [12 dashboard trials](bench/results/X86-BLE.md#dashboard-supervisor-replacement)
on one Predator boot, replacement supervisors recovered six lost replies
without duplicate edits. Only QEMU independently checked the screen.
The [resident controller plan](bench/operator/RESIDENT.md) now has
[165 scored trials](bench/results/OPERATOR-E3.md#result-on-the-revised-supervisor)
in QEMU. Keep the scripted controller for now. The isolated model
always waited and never started a repair.

The [Ganglion CPU prototype](bench/results/GANGLION.md) now makes
redraw decisions inside the disconnected x86 dashboard in QEMU. It
kept a useful change and detected a second injected delay. In both
KVM and TCG the fixed setting missed 8 of 240 deadlines, retained
learning missed 10 and starting with empty memory missed 12. Use one
refresh for this workload. A [later comparison](bench/operator/GANGLION.md#when-to-call-another-decision-maker)
would measure when another worker can help. No physical trial ran.

The [external supervisor](bench/operator/OVERSIGHT.md#bridge-loss-local-takeover-and-escalation)
checks the active trial before automatic rollback, honors declared owner holds
and stops worker changes on escalation. At ordinary shutdown it records
the [final port count](bench/RELIABILITY.md#continuity-in-the-operator)
after the rig closes. The scored pilots used the earlier supervisor.

### Evidence by area

| Area | Evidence and limits |
|---|---|
| Physical x86 | [Bluetooth control](bench/results/X86-BLE.md) supports program replacement, rollback and a local shell. [Controller adoption](gate/x86/ble/README.md#recover-a-waiting-terminal) preserves the display and compiled rules. The [boot captions](bench/results/X86-BLE.md#boot-caption-repair) corrected in RAM on the Predator are now on the [SanDisk](bench/results/DISPLAYS.md#one-stick-for-both-laptops). |
| Predator display | The [UEFI display test](bench/results/DISPLAYS.md#predator-boot) drove only the laptop panel. On the earlier [generation 13 dashboard](bench/results/X86-BLE.md#wi-fi-card-and-pin), **6** showed the latest Wi-Fi report, Tab switched views and Esc toggled local typing. [One generation 12 round trip](bench/results/X86-BLE.md#dashboard-and-local-typing) returned to the map in 9.8 ms of local drawing. The Predator reported both pointing devices. QEMU checked key handling and rendered pixels. |
| Hardware | A [24-byte native GPU command](bench/results/GPU-ONCE.md) wrote a pixel from the Predator into a private ThinkPad buffer after VM rollback. A fresh process verified the effect after the submitter faulted. Linux still owns the GPU. |
| Freehand | A [QEMU rehearsal](bench/results/X86-BLE.md#freehand-task-rehearsal) used synthetic events. Local work continued offline and a repeated task retrieved the saved result. [Running the actual agent through the ThinkPad](PLAN.md#freehand-over-bluetooth) is a future milestone. |
| RISC-V recovery | The combined review led to [regression tests](bench/results/GATE-RECOVERY.md) for gate access, fault recovery and effect accounting. No physical RISC-V board has run this gate. |
| Operator | [E0 and E1](bench/results/OPERATOR-E0-E1.md) use a scripted worker. In [E4](bench/results/OPERATOR-E4-RESIDENT.md) a resident copy observes without authority. The [five exposed pilots](bench/operator/MEDIATED.md) are separate from the [isolated model](bench/operator/E3_BLIND.md), which chose `WAIT` on all 275 calls. |
| Service | [E2](bench/results/OPERATOR-E2.md) tests receipts after lost replies and storage faults. In the new [E3 run](bench/results/OPERATOR-E3.md#result-on-the-revised-supervisor) all 71,235 receipts survived readback. Service passed in 40/55 scripted and 10/55 fixed trials. Only ten healthy controls were valid across all three arms. |
| Cost and robustness | A [Linux comparison](bench/results/SPECIALIZATION-v1.md) found lower per-request times under emulation and higher idle CPU use. Loaded bytes rose from 0.2% to 70% of Linux's total when counting the host operator. [Five lease renewals](workloads/http/README.md#keep-a-long-client-run-alive) sustained 1,500 requests without reducing spin costs. The [robustness review](bench/results/ROBUSTNESS.md) covers 400 transitions, ten optimization trials and reproducible failures. |

### Research milestones

| Milestone | State |
|---|---|
| **M0 — Puppet** (zero machine-side code; QEMU's gdbstub stands in for the gate) | implemented |
| **M1 — Gate** (Stage-I gate froze at 1895/2000 lines) | implemented |
| **M2 — Service** (virtio-net transport + TCP/HTTP + native command shell; within 2× Linux p50/p99) | implemented |
| **M3 — Society** (three workloads; PMP cell; one injected NIC fault repaired by a scripted host policy, 25.040 ms in a single emulated run) | implemented |
| **M4 — Judgment** (two live adaptive benchmarks; LLM clause falsified) | implemented |
| **M5 — Become** (transactional replacement + fenced sequence-continuous NIC handoff) | implemented |
| **M6 — Metal** (BeagleV-Fire selected; physical port and per-master DMA confinement) | in progress |
| [**x86 touchpad and live releases**](gate/x86/touch/README.md) | Ten signed updates on one Predator boot reached the [interactive map and panel sleep](bench/results/X86-BLE.md#interactive-map-and-panel-sleep). The owner confirmed USB mouse movement and clicks. Backlight duty stayed zero after reconnect. Offline selection and local wake have only simulated checks. [USB insertion and signing scope](bench/results/X86-BLE.md#native-release-signing-scope) were tested in QEMU. A reboot resets the generation check. |
| [**x86 direct Bluetooth**](gate/x86/ble/README.md) (one image for the Predator and ThinkPad, local typing and live program replacement) | [QEMU USB models, independent GATT client and removable media readback](bench/results/X86-BLE.md) passed. The [Intel reset delay](bench/results/X86-BLE.md#reset-and-connection-timing) exceeded 2 ms on six virtual boots. The [physical Predator](bench/results/X86-BLE.md#predator-over-bluetooth) ran uploaded programs and preserved the result across a Bluetooth reconnect. The ThinkPad camera [scanned one boot QR](bench/results/X86-BLE.md#physical-qr-scan) for two authenticated connections. Both [audible](bench/results/X86-BLE.md#audio-pairing) and [ultrasonic](bench/results/X86-BLE.md#ultrasonic-pairing) pairing authenticated twice. The [continuous F3 test](bench/results/X86-BLE.md#physical-reception) had no reported clicks. After two timeouts, a receiver update on the ThinkPad enabled three connections without moving the USB. [USB receive recovery](bench/results/X86-BLE.md#bulk-receive-recovery) passed in QEMU. The ThinkPad target remains untested. |
| [**x86 operator**](gate/x86/OPERATOR.md) (keyboard, bounded commands and a Linux-hosted LAN relay) | [Two computers over Tailscale](bench/results/X86-LINK.md#two-computer-rehearsal), KVM and TCG. [ThinkPad USB run](bench/results/X86-LINK.md#thinkpad-usb-run) passed, observed once and transcribed by hand from screen photos that are not archived, with no hash of the binary. Hosted rehearsal: the [world survives worker and relay replacement](bench/results/X86-WORLD.md) in 140 QEMU trials on one host, with no physical second computer. A second machine [booted and accepted one command](gate/x86/OPERATOR.md#prepare-a-second-machine). Native Wi-Fi pending. |
| [**x86 Load and Run**](gate/x86/OPERATOR.md#load-and-run) (install and replace a bounded function after boot) | [Windows operator, live correction and disk checks](bench/results/X86-LIVE.md) passed under QEMU. USB readback passed. [ThinkPad function replacement](bench/results/X86-LIVE.md#thinkpad-function-replacement) passed, observed once from screen photos. Direct USB data pending. |
| [**x86-64 EFI self-test**](gate/x86/README.md) (single CPU, protected user execution, timer recovery and replacement) | [12 USB boots in QEMU](bench/results/X86-BOOT.md) using TCG and KVM. Physical boot pending. |
| **interactive** (named four-hart world; resident transport-independent shell) | candidate, runnable. Verdicts score pass, fail or unknown from recorded evidence; a session silent for more than 10 s depends on keepalive reads that are counted and not transcribed. |
| **unix** (local login, guest BusyBox shell, session files and pipes, external syscall provider) | runnable in QEMU |
| [**dos**](worlds/dos/README.md) (MS-DOS 4.00 on an external x86 PC, RV64 drive service, persistent games and saves) | [booted and played on Linux](bench/results/DOS-v0.md) |
| [**In-play decisions**](worlds/dos/EVOLVE.md) (teach or replace a decision while a cooperative DOS program runs) | [repair, reuse and external intervention](bench/results/DOS-EVOLVE.md) |
| [**Runtime synthesis**](bench/results/SYNTHESIS.md) (generate a new cache index and execute decisions inside a read) | three live comparisons, RV32 replay, local MPI placement and simulated quantum feedback |
| [**Live optimization**](worlds/dos/OPTIMIZE.md) (learn how to serve the current payload while it runs) | [one connection, changing traffic and two live DOS trials](bench/results/OPTIMIZE.md) |
| [**DOS control discovery**](worlds/dos/DISCOVERY.md) (discover input effects and state in ordinary COM programs) | [two unchanged games](bench/results/DOS-DISCOVERY.md) |
| **Exchange** (unpaged execution, physical memory handoff, live planning and replacement) | [measured in QEMU](bench/results/EXCHANGE-v0.md) |
| **R0–R1 — Simulated control** (RTC loop, deadline fault, fenced actuator ownership and rollback) | measured in QEMU |
| **Adaptive servo** (on-machine native synthesis, shadow qualification, local breakpoint recovery and live ELF replacement) | runnable and measured in QEMU |
| **R3 — Two-node prototype** (one-way resource transfer across a dropped Ethernet release frame) | measured on two live QEMU machines |
| **M7–M8 — Physical embodiment and federation** | awaiting hardware |

[Where POSITRON fits](PORTABILITY.md) separates the platform requirements
of the gate from the parts tested on smaller processors, MPI ranks,
independent nodes and a simulated quantum experiment.

Current gate **3600/4000** lines of Rust, assembly and linker script.

[RV64 revision 5](gate/README.md#the-first-stage-ii-transition-and-its-deliberately-narrow-edge)
checks live RAM ownership on both activation paths, preserves supervisor
state across rollback and exposes phase and authority for readback.
The [stack estimate](bench/results/GATE-STACK.md) leaves 576 bytes on
the QEMU build and 640 on the board build after allowing for a second
trap. The recovery tests run on QEMU. The [board contract](gate/PLATFORM.md) still
needs a physical test.

### x86 boot and Bluetooth

The separate x86-64 boot experiment has its own size check. To build
the removable loader and see its standalone screen under QEMU, run

```sh
./positron build gate --platform x86-uefi
./positron bench x86-boot --standalone --screenshot build/x86/first.ppm
```

The [USB guide](gate/x86/README.md) covers hardware prerequisites,
offline execution, readback and one-time boot. The default self-test stops
on its result screen. The [operator image](gate/x86/OPERATOR.md) continues
to accept commands after the same six checks.

```sh
./positron build gate --platform x86-link
./positron bench x86-link --accel tcg
```

For the separate [Bluetooth and keyboard experiment](gate/x86/ble/README.md),
run the actual EFI image against a simulated USB Bluetooth controller.
The guest leaves boot services. No host Bluetooth adapter is needed for this test.

```sh
./positron build gate --platform x86-ble
./positron bench x86-ble --accel tcg
python3 -m bench.ble_rollback --accel tcg
python3 -m bench.ble_live --accel tcg
python3 -m bench.ble_live --accel tcg --wide
python3 -m bench.ble_typing --accel tcg
python3 -m bench.ble_surface --accel tcg
```

On the development stick choose **UEFI SanDisk** to start
the [v0.13.4 dashboard](gate/x86/touch/README.md#dashboard-boot) on the
internal screen. On the Predator, leave only the stick and the usual
wired mouse attached during discovery. The ThinkPad uses the keyboard.
Tab changes views, Esc toggles local typing and **6** selects Wi-Fi.
A provisioned controller can [pair on the dashboard](gate/x86/touch/README.md#pair-on-the-dashboard)
at any time over Bluetooth. F2 opens the private recovery screen.
Keep it off camera.

The VM, QR and shell instructions below apply to the [separate Bluetooth
image](gate/x86/ble/README.md#prepare-a-spare-stick). The paired
dashboard build has no alternate EFI copies or numeric operator kit.
The ordinary Bluetooth loader repeats the [automatic pairing challenge](bench/results/X86-BLE.md#automatic-ultrasonic-pairing)
while waiting for an operator. On a
provisioned pair, look for **AUTO 12S**. The [Predator paired without a
keypress](bench/results/x86-ble/automatic/predator.json) on the second
listening window. The
[Ubuntu installer and GRUB were removed](bench/results/X86-BLE.md#ubuntu-removal).
The [local kit](gate/x86/ble/README.md#prepare-a-spare-stick)
checks three Intel firmware pairs. On the other computer,
[listen for the automatic signal on a provisioned pair](gate/x86/ble/README.md#audio-pairing),
[scan the boot QR or type the key](gate/x86/ble/README.md#first-physical-round-trip), then
load [type.seed](gate/x86/ble/type.seed) to use the built-in keyboard in a
program. The [screen](bench/results/x86-ble/console.png) shows who receives
each keystroke.
[Two remote trials](bench/results/X86-BLE.md#remote-program-replacement)
on one Predator boot rejected a wrong digest, ran the original program
again and preserved the sum across reconnect. The [repeatable
experiment](gate/x86/ble/README.md#run-a-visible-remote-experiment)
leaves the results under **LOCAL PAD** even when the header returns to
**ADVERTISING**. The [control map](gate/x86/ble/README.md#monitor-the-target)
on the left shows which hardware and program functions the operator can
use. The [Predator trial](bench/results/X86-BLE.md#control-map-and-diagnostics)
confirmed both panels together. Live status requires the Bluetooth loader.
The [updated Predator](bench/results/X86-BLE.md#predator-ram-trial)
reported USB diagnostics, restored the sum after a looping candidate
and again after a deliberate disconnect, and showed both results. Two
further replacements passed 21 between programs and returned 42.
[Six virtual boots](bench/results/X86-BLE.md#recoverable-ram-replacement)
tested 11 failure cases each. See the [guarded replacement guide](gate/x86/ble/README.md#try-a-program-in-ram).
[Loader replacement](PLAN.md#remote-experiments-on-the-predator) still
requires a USB update.

The [live shell](gate/x86/ble/README.md#live-shell) runs on that same
loader. At **PROGRAM INPUT**, try `6*7` and then `7*8`. **T 42** comes
from the ThinkPad along with a rule. **P 56** comes from the Predator
using that rule. The [physical run](bench/results/X86-BLE.md#live-shell)
confirmed both answers with one remote request. Try defining
`f(x)=x*x+1` and calling `f 7`. Four virtual boots tested local answers
with the radio disconnected. Keep secrets out of the prompt. Bluetooth
traffic is authenticated and unencrypted.

The [wide shell](gate/x86/ble/README.md#controller-display) draws below
a 16-row strip that shows who receives the keyboard. Unchanged status
polls [leave the display alone](bench/results/X86-BLE.md#operator-line).
The user saw a steady bar on the Predator. The [full-width terminal](bench/results/X86-BLE.md#full-width-terminal)
fits 77 columns and 21 rows on its measured display. A scripted
Predator run edited an 80-byte command and executed it twice locally.
The [physical Bluetooth measurements](bench/results/X86-BLE.md#physical-bluetooth-throughput-and-latency)
show 101 useful bytes/s during the original installation. Asking for
a [15 ms connection interval](bench/results/X86-BLE.md#shorter-connection-interval)
cut the median authenticated poll from 523 to 178 ms on the running
Predator. The [next loader](bench/results/X86-BLE.md#fewer-bluetooth-round-trips)
cut installation from 573 to 132 ATT round trips in QEMU. Its physical
upload rate for that VM is still unknown. The separate
[firmware transfer](bench/WIFI.md#predator-bring-up) exercised signed
native trials on the touch receiver. A [Wi-Fi input check](bench/results/X86-BLE.md#direct-wireless-datagrams)
matched both laptops' firmware files offline. A [simulated Predator startup](bench/WIFI.md)
reassembled all nine initialization sections. Bluetooth remains the
live control link.
On the ordinary Bluetooth image **Ctrl+Alt+Del** opens **LOCAL ONLY**, revokes the
session and keeps the VM in memory. **F2** starts fresh pairing.

For the numeric experiment, [select the saved loader](gate/x86/ble/README.md#restore-the-numeric-operator).
To [keep Codex on the Windows operator](gate/x86/OPERATOR.md#continue-on-windows),
move the chat there or start a new one with `Continue.cmd` before rebooting
the ThinkPad. Codex is optional. Select the UEFI USB entry on the ThinkPad.
In `Start.cmd` on Windows, choose 1 and enter SESSION from the ThinkPad's
OPERATOR LINK screen. The offline `POSITRON/operator.html` on the USB can
also calculate the codes to type on the ThinkPad.
The [writable disk check](bench/results/X86-LINK.md#writable-disk-check)
recorded zero writes to either simulated disk. The network
experiment uses Linux on the ThinkPad to host the same gate under QEMU.
The native Predator driver joined the ThinkPad's direct group and
[exchanged test data](bench/results/WIFI-INIT.md#application-delivery).
It resets the radio after each trial. The Unix world still uses RV64.

### Controller experiments

The [control and federation report](bench/results/CONTROL-v0.md) includes the raw timing samples and both nodes’ transcripts.

Operate the [servo world](workloads/adaptive-servo/README.md) or inspect its [experiment report](bench/results/ADAPTIVE-SERVO-v0.md).

Run `./positron bench exchange --live --tangled` after building. Type
`plan` to try a new order of writes, `replace` to test a different worker,
then `watch` to see another job using the freed memory. The
[exchange guide](workloads/exchange/README.md) covers automatic runs,
joining a live machine from a second terminal, and replaying a solution.

Try `./positron bench oversight` to watch a controller lose its place during
a monitoring change and another finish checking the service. Try
`./positron bench rehearse` to play two DOS candidates on disposable PCs.
The [contract guide](contracts/README.md) explains what each verdict means.
The [trial report](bench/results/CONTINUITY.md) includes the earlier
robustness fixes and offline verification commands. The
[plan](PLAN.md#external-operator-track) tracks the blind, model-driven test.

See `bench/results/` for measurements and `notes/` for the operator’s early
machine ledgers through M3.

## Layout

```
harness/          Python operator tools (optional Bleak for physical Bluetooth)
  dashboard/        local browser inspector for live sessions and recorded evidence
  protocol/         frame schema + codec + golden frames (shared truth with gate/)
  rig/              QEMU workshop and physical tty backends for the same gate port
  verbs/            the backend-agnostic verb API, and the transcribing wrapper
  transcript/       writer, replayer, differ
  mcp/              MCP server exposing exactly the verb set to an agent
  planner0/         the scripted control arm for the judgment benchmark
  dtb.py elf.py     operator-side device-tree and ELF parsers (DESIGN §3, §8)
  notes.py          the operator's durable ledger: ownership, channels, jobs, obligations
  worlds/           reproducible compositions installed through ordinary verbs
gate/             the machine-side stub (Rust no_std + asm). Budgets: <2k Stage I, <4k Stage II
formal/           executable Lean mechanism models (`cd formal && lake build`)
recipes/          the operator's corpus: source + blob + sidecar + assurance note per recipe
workloads/        hello, shell, isolated cargo, and the Stage-II constructor
bench/            judgment/transition benchmarks, perf rigs, versioned results/
tools/            doctor, blobpack, build, kloc budget, inventory, image preparation
notes/            the operator's ledgers and assurance manifests
worlds/           named initial states and their negotiated contracts
tests/            unittest suite (no third-party dependencies)
```

`harness/verbs/` is backend-agnostic on purpose: the same core eight verbs drive
QEMU's gdbstub at M0 and the real gate from M1 on; the four Stage-II transition
verbs advertise themselves only on capable backends. The M0 rig is never thrown
away — it is the permanent workshop (DESIGN §5.3).

## Test coverage

[What the operator can verify](bench/RELIABILITY.md) links the current
recovery checks and identifies claims that still require a physical
machine or missing historical observations. The [supervisor tests](bench/operator/README.md)
check which client window can judge a trial and when a rollback leaves
the result unknown.

The [workflow](.github/workflows/ci.yml) first checks the gate budgets and
[builds the small EFI images](bench/RELIABILITY.md#before-the-emulator-tests).
It reports test totals, skips and failing test names,
runs the RV64 gate boot suite with skips treated as failures,
and builds four EFI images. It boots the x86 self-test, Bluetooth and
touch dashboard experiments under TCG.
Run `python3 -m tools.ci_tests tests.test_gate_boot` after building.
The [historical host result](bench/results/suite-765301f.json) is tied
to its own revision. Its skips count toward the discovered total.

To check test cleanup in isolation, run the following from the repository
root. Expect no resource warnings and an empty temporary directory.

```sh
scratch=$(mktemp -d) &&
TMPDIR="$scratch" python3 -W always::ResourceWarning -m unittest \
  tests.test_serial.TestPhysicalGatePort tests.test_operator_e4.ShadowBehaviour \
  tests.test_operator_surface.TestInventory &&
rmdir "$scratch"
```

## Prerequisites

Run `./positron doctor` first: it reports what is missing and the command that
installs it. The rest of this section is the same list in prose.

- Python 3.13+ (standard library only — there is nothing to `pip install`)
- `qemu-system-riscv64` ≥ 8 (`-M virt`)
- For building the gate, recipes and workloads:

  ```sh
  rustup default stable
  rustup target add riscv64imac-unknown-none-elf
  rustup component add llvm-tools-preview
  cargo install cargo-binutils --locked
  export PATH="$HOME/.cargo/bin:$PATH"
  ```

  `rustup default stable` is not redundant: a distribution `rustup` package
  installs the shims with no toolchain behind them, so `which cargo` succeeds
  while running it does not. `llvm-tools-preview` and `cargo-binutils` supply
  `rust-objcopy`, which lands in `~/.cargo/bin` — hence the `export`. Without
  it the build still succeeds, but skips the second, independent flattener that
  cross-checks every blob.
- For checking the mechanism proofs: Lean 4 via `elan` (`lake build` in
  `formal/`; the exact toolchain is pinned)
- For rebuilding the M2 Linux baseline: Clang with RISC-V code generation,
  `rust-lld`, and `dpkg-deb`; its kernel inputs are pinned and fetched on demand
- Optional, for the local-agent sovereignty experiment: a local `llama-cli`
  and GGUF model. They are external operator cargo, not project dependencies

If you have no root, QEMU can be installed under `~/.local` without touching the system —
see `tools/install-qemu.sh`.

## Running

```sh
./positron doctor              # what a fresh clone still needs, and how to get it
./positron build               # gate + recipes + workloads -> build/
./positron test                # the whole suite, including available QEMU tests, in three phases
./positron dashboard --open    # replay recordings or follow a live machine
(cd formal && lake build)      # transition, sovereignty and servo arbitration proofs
./positron demo m0             # M0 exit criterion: poke and run `hello` purely through verbs
./positron demo m1             # M1 exit criterion: real gate, ecall-reflex, watchdog comeback
./positron bench judgment      # planner0 control arm vs. the mind, per DESIGN §14 M0
./positron bench control-loop --workdir run/control-1
./positron bench control-handoff --workdir run/handoff-1
./positron world servo --workdir run/servo-1
./positron bench adaptive-servo --workdir run/adaptive-servo-1
./positron bench reflex-lab --profile drift --trace
./positron bench reflex-lab --discover --pair --trace
./positron bench exchange --live --tangled
./positron bench federate --workdir run/federate-1
./positron bench transition --workdir /tmp/m5
                               # on-machine handoff/rollback timing
python3 tools/prepare_beaglev_fire_image.py --base /path/to/sdcard.img \
  --output run/beaglev-fire-positron.img
                               # validate GPT + payload, create a flashable regular file
./positron bench metal-preflight --backend serial:path=/dev/ttyUSB0,baud=115200 \
  --workdir run/beaglev-preflight
                               # read-only first physical acceptance, start before reset
./positron bench metal-iopmp --backend serial:path=/dev/ttyUSB0,baud=115200 \
  --workdir run/beaglev-iopmp
                               # first mutating probe: disabled write/read/restore only
python3 -m bench.m2_compare --workdir /tmp/m2 --ledger /tmp/m2-ledger.json
                               # controlled POSITRON/Linux M2 comparison
./positron replay <transcript> # re-execute a transcript and diff the results
./positron shell               # human operator shell on the real gate/QEMU backend
./positron console             # the same surface on the zero-gate puppet workshop
./positron world interactive   # install interactive and enter its resident shell
./positron world dos           # boot MS-DOS 4.00 and type PLAY
./positron world unix          # log in as guest for a disposable Linux-like session
./positron world doom --iwad /path/to/freedoom1.wad
                               # run the Doom cargo with the operator-supplied IWAD
./positron world doom --iwad /path/to/freedoom1.wad --display /dev/fb0 --speaker
                               # opt into physical framebuffer + ALSA reflexes
./positron mcp                 # serve the verb set to an agent over MCP (stdio)
./positron bench local-agent experiment --workdir run/local-agent-trial \
  --llama-cli /path/to/llama-cli --model /path/to/model.gguf
                               # local model, real trap, restart, durable authority
./positron kloc --stage stage2 # gate budget, red/green (bare `kloc` checks the frozen Stage-I 2000)
```

Every one of those writes a transcript. Transcripts that back a claim in `bench/results/` are
committed with it; the rest are scratch.

`./positron test` runs the suite in three phases so that a full run takes
minutes. Test files that need no emulator run one process per core. Test
classes that boot an emulator run three at a time. A few classes need
isolated timing or a complete transition trace. They run alone at the end.
[`tools/partest.py`](tools/partest.py) lists the reason for each. Every test
runs once and nothing is retried, so a test that fails only beside others is
a failure until its timing is addressed.
`--no-qemu` runs the first phase only, `--slowest 20` lists the slowest
tests, `--keep DIR` keeps each test process's log, and `--serial` runs one test at a time as `python3 -m unittest
discover -s tests -t .` does.

The [RV64 store tests](tests/test_gate_boot.py) wait for the guest to
publish its result before parking the hart and checking the value.
The [activation tests](gate/README.md#recheck-the-transition-boundary)
keep the spinning owners' first timer interrupts outside the test
window so the actuator can check the first request. They verify
the exact phase on a duplicate and the shared grant after transfer.
The [live conformance tests](tests/test_conformance.py) run alone because
a `BUSY` activation can leave a transition [undetermined](formal/README.md).
That reply stays in the trace and still fails the test. Repeat these checks
with `python3 -m tools.partest -k TestGatePmpCell -k test_reprepare_fences -k LiveGateTests --require-complete`.

CI builds both guest families, the hosted operator, the Lean model,
the Linux images and the DOS inputs before the full three-phase run.
`python3 -m tools.partest --require-complete` rejects empty selections,
missing worker results and skips. A repeatable `--allow-skip TEST_ID`
names a single platform exception. On a Linux runner the [workflow](.github/workflows/ci.yml)
exempts the Windows rename case and the exact previously signed USB
image. CI has no personal signing key. The native stager and simulated
USB selector still run. The runner reports the exact skip names.
CI independently checks the timing verdicts for M4, E0, E1 and E3
against live samples. See the `timing evidence` lines in the run summary.
A green functional test can include a missed deadline or an invalid
timing trial. These remain failures or invalid trials in the benchmark.
Missing observations, a wrong score or an unaccounted action fail the
functional test.

`python3 -m tools.ci_images` builds each of the four x86 targets twice
in separate directories. It compares manifests and disk bytes and
rechecks the EFI files, source digests and live runtime. This checks
repeatability on one compiler. RV64 has committed image sidecars.
The CI runner uses a [dated package snapshot](https://snapshot.ubuntu.com/),
a checked elan archive and the LLVM tools bundled with the pinned Rust
toolchain. Its full suite needs Ubuntu 26.04 with clang 21 and QEMU
10.2 for the archived trial headers and device inventory. On this
distribution install `qemu-system-riscv` for both RISC-V emulators. The other
jobs still exercise Ubuntu 24.04. The audio decoder tests use synthetic
samples and a [pinned NumPy wheel](tools/ci-audio.txt). The hosted
runner image itself can still change.

The build integration tests compile the current sources twice in a
temporary workspace. Their emulators read only those outputs. Run
`python3 -m tools.ci_tests tests.test_build` for the build and serial
checks alone. The control loop reports gaps between observations on
timeout. Its live ownership tests run alone to leave time to observe a
provisional owner before rollback. A reported gap includes any time
spent waiting for the guest or the host scheduler.

Use a full checkout for the offline tests. The notebook evidence checks
read earlier receiver and editor sources from Git to verify the measured
builds. With a shallow clone, run `git fetch --unshallow` first. To repeat
these checks alone, run `python3 -m unittest tests.test_notebook_boot
tests.test_x86_note`.

`./positron build` — and `./positron test`, which runs it — rewrites the tracked sidecars in
`gate/`, `recipes/` and `workloads/` from the bytes it just produced. A different
`rustc` produces different bytes, so a first run on a fresh clone can leave those
files modified. That is the sidecar doing its job; `git checkout` them unless you
mean to publish the new build.

### Play MS-DOS games

On Linux, run `./positron build gate dos-drive`, then `./positron world dos`.
At `C:\>` type `PLAY` to browse programs or `DRIFT` to try the included
VGA game. Run `./positron world dos /path/to/game.zip` in a second terminal.
Save your game, return to DOS and type `LOAD` to import and reboot.
Use `OFF` to shut down. The [DOS guide](worlds/dos/README.md) covers
dependencies, input, sound, speed, backups and the PC hardware boundary.
The dashboard follows the drive while the PC window handles play.

For a blind trial, `./positron world dos --live` lets a local operator see
submitted lines and intervene before DOS executes an unfamiliar command.
[Improvisation](worlds/dos/LIVE.md) gives a fast worker the opening and
a second worker responsibility for following through. Supplied executables
can carry a behavioral check across launches. The [recorded handoff and
repair](bench/results/DOS-IMPROVISATION.md) used scripted decisions and
a real MS-DOS PC under emulation. No model service starts by default.

### Generate code while serving requests

```sh
./positron build gate dos-drive user-relay
./positron bench synthesize --compare
./positron bench portable
```

The operator detects recurring address conflicts and expensive decisions.
The drive emits new native functions while the client remains connected.
Use `./positron world dos --synthesize` for index generation on an ordinary
DOS drive. The portable test also needs `qemu-system-riscv32`. See the
[results, failure trace and MPI example](bench/results/SYNTHESIS.md).

### Learn while serving requests

```sh
./positron build gate dos-drive user-relay
./positron bench optimize
./positron bench optimize --verify bench/results/dos-optimize
```

A separate client checks every reply as its workload changes and returns.
An online learner changes disk placement, idle polling, code residency,
host scheduling and answer reuse. The [continuous run](bench/results/OPTIMIZE.md)
served 1,536 requests on one connection. Median round-trip time fell from
800 to 42 µs between the fixed and adaptive passes. Timing varies by host.

Use `./positron bench optimize --live` to follow a paced client in the
dashboard. Open **Controller** to inspect trials. Add `--optimize` to
`world dos`, `bench discover` or `bench in-play` to use these paths outside
the lab. The [operator guide](worlds/dos/OPTIMIZE.md) includes the optional
external AI interface. The default learner runs locally.

### Discover controls in a running program

```sh
./positron build gate dos-drive user-relay
./positron bench discover
```

Type **PRISM** or **DRIFT** at the DOS prompt. Keep the window visible,
wait for **Ready** in the terminal, then press **Space**. The controller
tests inputs and locates the player and target coordinates in the running
program. Hart 3 uses those values to steer. Both executables match builds
from before the program decision interface existed. The screen checkers
and the alignment objective are supplied.

For a private automatic trial use `./positron bench discover --auto`.
See the [guide](worlds/dos/DISCOVERY.md) for external control and the
[measurements](bench/results/DOS-DISCOVERY.md) for replay and limits.

### Change the rules while you play

```sh
./positron build gate dos-drive user-relay
./positron bench in-play
```

On a Linux X11 desktop, type `DEEP` at the prompt. Tap D five times,
W three times, then X. Wait beside the opening. In this deliberately
faulty build the lower sentry hangs over the gap. A separate observer
spots it, a small learner fits a rule to labeled examples and hart 3
executes that rule while you keep playing. Esc returns to DOS. Try
`PRISM` and Space for paddle assistance. `OFF` discards the temporary disk.

Use `./positron bench in-play --auto` for a private three-launch test or
`--external` to take the operator's seat. The [guide](worlds/dos/EVOLVE.md)
covers the cooperative program interface. The [measurements](bench/results/DOS-EVOLVE.md)
include a separate run with a live external AI operator. You can check the
automatic recording with `./positron bench in-play --verify bench/results/dos-evolve`.

### A local Unix session

After `./positron build`, run `./positron world unix` and enter `guest`.
Use `exit` to leave. The console trusts the launching user. Each launch
gets a fresh home directory. The first launch fetches a pinned RISC-V
BusyBox package and extracts it using `dpkg-deb`.

The guest runs the actual shell and utilities. A host-side provider implements
the supported Linux calls and can move a running computation between harts.
With `--evolve`, an external controller can answer an individual call or
write new RISC-V code after login to supply calls and schedule tasks.
The [session guide](worlds/unix/README.md#writing-behavior-after-login)
shows how to test the code, activate it and recover from a failed trial.
The [decision worker](bench/operator/README.md#live-unix-worker) accepts
local decisions or can explicitly connect to GPT-6.3 Astra.

To pin the source of all executable guest user pages, run
`./positron world unix --contract contracts/busybox.json`. BusyBox still
interprets shell input. A different executable is refused. See the
[boundary and limits](worlds/unix/README.md#pin-the-userspace-image) and
[recorded session](bench/results/HISTORY.md). To keep one machine running
across shell exits and disconnected terminals, use the separate
[owner console](worlds/unix/README.md#keep-a-machine-running-across-consoles).

```sh
# Keep the supervisor running in the first terminal.
./positron world unix --contract contracts/owner-access.json --workdir run/desk
# In another terminal, reconnect as often as needed.
./positron world unix --attach run/desk
```

The [access trial](bench/results/OWNER-ACCESS.md) checks file continuity,
a stalled reader and a missed deadline. That filesystem lasts until
supervisor shutdown.

For a [durable home and reserved console](worlds/unix/README.md#recover-a-durable-home),
start a separate machine. Use `--attach` as usual or `--rescue` for the
reserved capacity.

```sh
./positron world unix --durable --watch --workdir run/workstation
# From another terminal
./positron world unix --rescue run/workstation
```

A supervisor crash starts a fresh boot with committed home files.
Processes and open descriptors end with the old boot. The
[recovery experiment](bench/results/DURABLE.md) includes a killed
supervisor, exhausted ordinary task slots, a full guest volume and a live backup.

For a blind interaction with a live operator, use the optional
[Optimistic Fulfillment policy](worlds/unix/OPTIMISTIC.md). It allows a
BusyBox-style session to acquire missing behavior as the user needs it.

### A resident shell you can use now

`./positron world interactive` boots a named four-hart initial world and connects
your terminal to an application running on the emulated machine. The path is:

```text
human ↔ raw Ethernet/TCP ↔ virtio-net reflex ↔ terminal-stream reflex
      ↔ bounded byte rings ↔ stream-shell application
```

The application does not contain a network stack or device driver. It receives
only two bounded stream rings and a monotonic clock; the TCP terminal and NIC
owner are independently replaceable cargo. The interaction continues with no
gate or operator verb on its data path. Type `help`, and press Ctrl-] to leave.
For a recorded non-interactive run:

```sh
./positron world interactive --workdir run/interactive \
  --command id --command uptime
```

Doom is the one thing here written in C, so it needs a C compiler and C library
for the bare machine, plus an IWAD. Neither is carried in the tree; both install
under `$HOME` without root:

```sh
sh tools/install-doom-toolchain.sh
WAD=~/.local/opt/freedoom/usr/share/games/doom/freedoom1.wad
python3 tools/build_doom.py "$WAD"
./positron world doom --iwad "$WAD" --pixel-channel
```

That draws the game in colour in the terminal that reads the keys, at emulation
speed. `--display window` opens a separate window instead; read the Controls
section of [`DOOM.md`](worlds/interactive/DOOM.md) first, since that window
cannot take input. `./positron doctor` covers the prerequisites.

For a smoke acceptance instead (no interactive terminal required):

```sh
./positron world doom --iwad /path/to/freedoom1.wad --smoke-seconds 5 \
  --workdir run/doom-v0
```

The launcher writes `world.json`, `transcript.jsonl`, and `verdict.json` in the
work directory. The declared starting state and trust boundary are in
[`worlds/interactive`](worlds/interactive/); the concrete path to Doom is
in [`DOOM.md`](worlds/interactive/DOOM.md), with the video/audio ABI in
[`media`](protocols/media.md).

The published result in
[`INTERACTIVE-v0.md`](bench/results/INTERACTIVE-v0.md) is a shell world, not a
Doom run, and says so in its own text. Doom runs from this tree, on the commands
above; no measured Doom result is published.

### The operator shell remains available

An interactive session (`./positron shell`, `./positron mcp`) holds the
operator lease while it waits for input, renewing every quarter of the gate's
unreachable-operator window. `lease` in the shell and `_meta["positron/lease"]`
over MCP show the count, and the transcript records it as `operator lease`
notes. If the session process dies, the gate parks every hart one window
later.

`./positron shell` is the POSITRON operator shell. It is intentionally outside the
machine: convenience does not become a hidden kernel ABI. `inspect`, `load`,
and `exec` parse ELF on the operator side, display the physical plan, and expand
into the same transcribed `poke`, `peek`, and `run` verbs available individually.
The gate still knows nothing about ELF, processes, commands, or files.

This is a complete live session:

```text
$ ./positron shell
positron> launch batch hart=1 entry=_batch_start a0=0x82000000 a1=1000 a2=1 sp=0x82100000
positron> events 0.4
positron> peek 0x82000000 16
positron> park 1
positron> quit
```

It builds ordinary freestanding Rust, verifies every loaded byte by reading it
back, enters the program in S-mode with the register contract you chose,
observes its changing progress record while it runs, and finally reclaims the
hart with its full register/CSR state. Use `inspect <path.elf>`, `symbols
<path.elf>`, and `exec <path.elf> ...` for your own statically linked RISC-V
ELF. An unrouted exception freezes rather than kills the program; `watch`,
`regs`, `peek`, `poke`, and `run` are the bare-metal debugger/recovery loop.

### A local agent can hold authority now

`./positron bench local-agent experiment ...` runs a model entirely from a local GGUF
through llama.cpp `--offline`. The model has no host shell and can issue only a
narrow set of POSITRON commands. A real workload fault wakes it; every selected
action is written to a hash-chained, fsynced journal before execution; a second
agent process resumes from that journal while the same QEMU machine remains
live. The [first measured run](bench/results/LOCAL-AGENT-v0.md) failed the
repair task and scored `9/9` on the runner's separate authority rubric.
That score is a historical runner score: three terms were constants and
four were unchecked journal fields
([correction](bench/results/LOCAL-AGENT-v0.md#correction-2026-12-16-what-the-99-meant)).
The scorer now decides each term from evidence and reports unknowns; the
published run re-scores as one pass and eight unknown. No real-model run
has been made under it.

The image preparer writes neither the base image nor a block device. It validates
both GPT CRCs, requires exactly one HSS boot partition, verifies the pinned HSS
payload manifest and header CRC, replaces only that partition in a new image,
zeroes its unused tail, and emits hashes in a preparation manifest. See the
[target dossier](gate/targets/beaglev-fire.md#boot-media-and-cold-boot) before
flashing.

For a first physical BeagleV-Fire boot, start the listener before cold-resetting
the board so it cannot miss the one-shot `HELLO`:

```sh
./positron hello --backend serial:path=/dev/ttyUSB0,baud=115200,timeout=30 \
  --workdir run/beaglev-first
```

The physical backend intentionally does not advertise `reset`: until a reset
line is wired, power control remains an explicit operator action rather than a
fiction in the harness.

## The one thing to understand

There is no kernel here to read. `gate/` is an actuator: it executes verbs and forwards events, and
it never chooses among alternatives. Everything that a normal OS would decide — scheduling, memory
layout, what a file is, whether this program may talk to that device — is decided by an operator
holding a transcript and a ledger, and installed as ordinary code. If you find a policy inside
`gate/`, that is a bug against `DESIGN.md` §9, and it is the most interesting kind of bug this
project can have.

## License

See the [project license](LICENSE) and the component notes below.

The gate, the recipes, the workloads, the harness, the benchmarks and the formal
model contain no GPL code and are never linked against any. No third-party
source is vendored here at all.

The [DOS world](worlds/dos/README.md) fetches a separate, MIT-licensed
MS-DOS 4.00 build and two DOS drivers into a private cache. The repository
includes the [IBM and Microsoft notice](worlds/dos/MS-DOS-LICENSE.txt).
DOSBox-X and mtools run as separate programs.

The optional Unix world downloads a separate BusyBox executable into the local
build cache. The optional Doom engine is fetched at build time
from a pinned upstream. The user supplies the IWAD at run time.
The port has two GPL-2.0-or-later files in
[`workloads/doom/patches/`](workloads/doom/patches/), a patch against the
pinned upstream and a sound driver that uses the engine's interfaces.
The [component list](workloads/doom/README.md) explains the terms for
each file.

Building Doom produces a GPL binary, as it must. That binary is not distributed
here and affects nothing else you build from this repository.
