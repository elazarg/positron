# POSITRON — implementation plan

## Immediate work

**31 December 2026 · Keep working on the Predator without the ThinkPad.**
The [paired trial](bench/results/KEEP-RADIO.md#predator-to-thinkpad)
verified the original `sun` after a minute offline while the owner saw
`sunrise` on the Predator. Only the first three bytes survived exit.
In a [separate VM](bench/results/KEEP-MEDIA.md) the later draft and
cursor survived a simulated power cut and a keyboard restart.
The guest kept typing through slow saves and storage removal. When
the same virtual stick returned, the editor checked which write
had reached it and saved the new edits on request.
The [public kit](worlds/portable/README.md) still keeps
notes in RAM. Switching to the [maintenance dashboard](bench/dev_cycle/README.md)
discards the draft.

**Why a note?** The paired run gave us two different obligations
we could check independently. The user had confirmed `sun` and was
still editing `sunrise`. Saving that work is a useful test of the
Predator as a workspace. A fixed program can pass it. The [operator
research](DESIGN.md#1-vision) asks a further question. Can POSITRON
choose and replace the code doing the work while keeping those
obligations intact?

**What would close the workspace gap?** Leave the ThinkPad off. On the
Predator, confirm `sun`, checkpoint `sunrise` with the cursor after
`sun` and shut down from the keyboard. On a fresh USB boot, verify
the revision, recover the draft and insert a space at that cursor.
Check that the signed boot slots stayed intact. This is the physical
part of [local work and shutdown](gate/x86/ROADMAP.md#hardware-workstreams).
The [disposable guest](bench/keep_file/README.md) is the rehearsal.

| Priority | Evidence and next step |
| --- | --- |
| Local work | [Try the notebook](bench/keep_file/README.md#try-the-window). The guest [checks the next boot](bench/results/KEEP-FILE.md#when-usb-was-a-one-time-choice) separately from saving. Before a physical save, establish how the real firmware releases and reacquires the boot volume. The enrolled stick lacks the test layout. |
| On the next portable boot | [Check pointer motion](#physical-input) on a second machine and keep USB recovery separate from firmware input. |
| Power | [Synthetic battery readings](bench/results/POWER.md) passed on two layouts. Resolve the actual firmware dependencies and ownership before attempting a hardware reading. |
| Research | [Rehearse reflexes](#a-resident-simulator-for-proposed-reflexes) and [test what a replacement worker needs to know](bench/results/CONTROL-LANGUAGE.md). |
| Background | [How the pieces fit](#how-the-pieces-fit) · [Hardware backlog](#hardware-status-and-backlog) · [Repair history](#repair-history) · [Milestone record](#2-milestones) |

### One request from confirmation to readback

1. **Local request · passed.** The [desktop test](tests/native/portable_keep.c)
   covers selection, confirmation, editing through a refresh, stale decisions
   and a worker that keeps proposing writes. The [owner](worlds/portable/keep.c)
   keeps the original bytes and checks proposals. Without a destination
   the screen shows **RAM only**.
2. **Guest recovery · passed in KVM and TCG.** The [preview](bench/portable_keep/README.md)
   kept `sunrise` editable for a minute offline. One copy of `sun` survived
   loss of the reply and two worker changes. A fresh process reopened it.
   Readback controls showed uncertainty and conflict. The guest uses a
   dedicated virtual serial port. A [second trial](bench/results/WORKSPACE.md#returning-to-the-selected-folder)
   recovered the selected folder across socket changes and refused a
   replacement at the same name. The interactive command can publish
   one confirmed revision into an empty Linux folder.
3. **Bluetooth transport · passed in KVM and TCG.** The [one-use editor](bench/results/KEEP-RADIO.md)
   stayed editable for a minute offline, verified the original revision
   after reader replacement and returned to the confirmed dashboard.
   A longer write resumed when the same live service had every page
   sent so far. In the [4,096-byte sweep](bench/results/KEEP-RADIO.md#when-can-the-editor-keep-sending)
   the original service could rule out a write after each of 46 lost
   pages. All 626 cuts verified with one publication each. In the
   [signed trial](bench/results/KEEP-RADIO.md#a-lost-page-and-a-lost-receipt-need-different-answers)
   the controller recovered after 14 failed scans. USB Bluetooth was
   simulated. With the [first connection still open](bench/results/KEEP-RADIO.md#when-closing-the-link-fails)
   the controller waited a minute, retried the disconnect and verified
   the same copy.
   After a failed first read, [F5](bench/results/KEEP-RADIO.md#when-the-first-read-fails)
   verified the earlier revision on the current connection in both
   guests, with and without a prior radio outage.
4. **Physical copy · passed once.** The [paired procedure](bench/keep_radio/README.md#on-the-paired-laptops)
   used the same signed image as the guest. The ThinkPad confirmed
   disconnection and authenticated the trial again after 61.484 s.
   The editor verified revision 1. The [second process](bench/keep_radio/README.md#what-the-second-process-checks)
   found only `sun`. The owner saw `sunrise` and **Earlier revision verified**.
   Local exit returned to the original dashboard with no pending boot.
   Keep synthetic text on this unencrypted link and keep the Windows
   drive out of discovery, storage, checks and recovery.
5. **Local checkpoint · passed in KVM and TCG.** The [offline editor](bench/results/KEEP-MEDIA.md)
   kept one revision, the later draft and the cursor on a second
   disposable USB image. The [CPU worker](bench/keep_media/worker/README.md)
   counted the draft without media access. A fresh boot opened the
   latest complete checkpoint and checked the revision without writing.
   Firmware readback alone lost 26,112 bytes on a volatile disk.
   Direct USB synchronization preserved them. [F5](bench/results/KEEP-MEDIA.md#when-the-editor-loses-a-checkpoint-read)
   resolved a lost checkpoint read in the same boot without overwriting
   subsequent edits. An error synchronizing the write still leaves
   persistence in doubt. A physical store remains open.
6. **Local restart and shutdown · passed in KVM and TCG.** The guest
   [declined power-off](bench/results/KEEP-MEDIA.md#ending-the-session-from-the-keyboard)
   with unsaved edits or a changed device. Cancellation caused no
   storage traffic. A guest reset restored the cursor and a subsequent
   power-off kept another edit for the next VM. Physical shutdown
   from a local workspace remains open.
7. **Input during removal · passed for one queued edit.** The
   [guest](bench/results/KEEP-MEDIA.md#losing-the-store-while-input-stays-connected)
   used a keyboard, mouse and two USB sticks on the same controller.
   In six cases, losing the data stick left the keyboard and mouse
   working. An edit took 1.50–1.54 seconds to appear on that build.
8. **Editing during a save · passed at the tested rate.** In the
   [32-key comparison](bench/results/KEEP-MEDIA.md#typing-through-a-slow-save)
   the earlier build dropped keys even during successful saves. The
   revised editor kept every test character in order and saved only
   the text and cursor at **F3** or **F4**. The shorter timeout also
   stopped a slow but responsive store. A permanently blocked call,
   other rates and physical removal remain open.
9. **Returning store · passed in KVM and TCG.** After the firmware
   released the stopped interface, [F5](bench/results/KEEP-MEDIA.md#when-the-store-comes-back)
   checked the device at the same port. A different marker, changed
   revision, one changed cursor or a failed read blocked writing.
   On the original, **F4** saved the later edits without replacing the
   newest good slot. A new boot verified the earlier revision and
   reopened the draft. A byte-for-byte clone remains indistinguishable.
10. **Different screen on restart · passed in KVM and TCG.** The
    [same editor and data](bench/results/KEEP-MEDIA.md#changing-screens-between-boots)
    moved through four firmware modes. The next edit landed at the
    recovered cursor in each case. Screen dimensions alone tell us
    nothing about physical storage discovery or retention.

11. **One-stick recovery · depends on the cache policy.** The
    [signed file editor](bench/keep_file/README.md) recovered the
    draft on a write-through disk. With a volatile cache the next
    boot repeated the signed trial. Each boot still required keyboard
    selection before saving. Physical retention is unknown.

12. **Synchronization after exit · passed in KVM and TCG.** The
    [dashboard program](bench/keep_file/flush.c) synchronized the
    volatile device without sending any new block writes. The original
    confirmed B booted after losing power. A failed synchronization
    and a nonempty A were both reported. Starting the program still
    required a controller.

13. **End the session locally · passed in KVM and TCG.** In the
    [one-stick editor](bench/keep_file/README.md#power-off-from-the-keyboard)
    the first USB flush stored the whole draft before the guest got its
    reply. Conflicting bytes, a failed flush or a failed second read
    kept the session open. After a firmware handoff the only remaining
    operations on error are editing and counting in RAM.

14. **Reopen from the keyboard · passed in KVM and TCG.** Five
    [radio-free boots](bench/keep_file/README.md#open-the-notebook-without-a-controller)
    carried the surviving USB bytes from one VM to the next. The
    notebook recovered the prior or newer draft after two different
    faults. No boot record changed. Separate controls exercised the
    original signed selector, including a pending trial.

15. **Synchronize a checkpoint in the open editor · passed in KVM and TCG.**
    The [resident boot application](bench/keep_file/README.md#save-without-ending-the-session)
    released the file, synchronized the simulated boot USB and obtained
    a new filesystem handle. A cut after **F4** preserved `sunrise` at
    cursor 3. With no sync reply, cuts on opposite sides of the write
    recovered different drafts. A returned error left typing and counting
    available in RAM. Physical driver ownership and retention remain open.

16. **Typing through a driver change · passed at the measured rate.**
    The original resident notebook lost and repeated keys during slow
    reads. [The revised guest](bench/keep_file/README.md#type-through-a-save)
    kept all 32 characters in order during the test. A 1.1-second
    reply still stopped the storage path. The draft remained editable.

17. **Retry an uncertain sync · passed in KVM and TCG.**
    [F5](bench/keep_file/README.md#retry-a-checkpoint-sync) repeated the
    sync after a refusal, a timeout or a failed read after the sync.
    It wrote no notebook bytes. An edit made during recovery stayed in
    RAM until a separate **F4**. A different notebook, an older checkpoint
    or a changed boot file stopped recovery. The same checks on a
    physical device remain open.

18. **Restart from the notebook · passed in KVM and TCG.**
    The [same VM](bench/results/KEEP-FILE.md#two-restarts-in-one-vm)
    reopened `sunrise` and then `sun rise` across two guest resets.
    The editor required a fresh selection to save. Five faults on
    the final check stopped the requested reset on each accelerator.
    The [window demo](bench/keep_file/README.md#try-the-window) handles
    save, sync retry, restart and shutdown from the guest keyboard.

19. **Check the restart destination · passed in KVM and TCG.**
    When USB was a [one-time choice](bench/results/KEEP-FILE.md#when-usb-was-a-one-time-choice),
    the earlier notebook restarted into a marker on the simulated
    internal drive. The new one kept editing available, powered off
    on request and reopened the saved draft when booted from USB.
    It wrote no boot variable. The [physical record](bench/results/BOOT-CYCLE.md#physical-sequence)
    also has a USB entry below first place. The notebook has never
    tested the laptop's restart path.

20. **Use the measured capacity and cluster size · passed in KVM and TCG.**
    The [larger QEMU disk](bench/results/KEEP-FILE.md#two-drafts-in-one-cluster)
    preserved `sunrise` at cursor 3 after a checked sync. Separate damage
    to the newer draft's last sector left the first draft readable.
    Zeroing the shared cluster erased both drafts. The independent
    reader could still decode the revision `sun`. The editor showed
    an empty pad and blocked writes. The physical failure unit is unknown.

21. **Recover text when both drafts are gone · passed in KVM and TCG.**
    With [only the revision left](bench/results/KEEP-FILE.md#when-only-the-revision-remains),
    the editor reopened `sun` as unverified text in RAM. It accepted
    typing and counting. Selection, saving, restart and shutdown caused
    no storage traffic. One residual byte in either draft record or a
    damaged revision prevented this recovery. The lost draft and cursor
    remain unknown. The physical save still needs a separate trial.

### Physical input

The [ThinkPad stick boot](bench/results/PORTABLE-BOOT.md#thinkpad-stick-boot)
showed working menus and keyboard input. Touchpad tracking initially failed.
Use the [pointer comparison](bench/results/PORTABLE-BOOT.md#pointer-diversity)
to check discovery, clicks and keyboard fallback independently.
[Bochs and QEMU](bench/results/PORTABLE-BOOT.md#independent-emulation)
both kept the draft through refresh. [Portable v0.13.7](bench/results/PORTABLE-BOOT.md#usb-pointer-reports-in-v0137)
used HID report descriptors to select absolute input in both emulators.
QEMU switched between a boot mouse and a tablet in one session.
The [development SanDisk](bench/results/PORTABLE-BOOT.md#development-stick-refresh)
carried that driver. Its readback passed both guest accelerators.
The [updater](bench/dev_cycle/README.md#refresh-the-enrolled-sandisk)
can resume after an interrupted inventory rename. This has been tested
in temporary folders.
[Four positions](bench/results/PORTABLE-BOOT.md#four-pointer-positions)
can arise from two values on each axis. The ThinkPad's held trace
instead showed over ten distinct relative values on each axis.
[Portable v0.13.8](bench/results/PORTABLE-BOOT.md#relative-motion-in-v0138)
now scales relative input by the firmware resolution. The enrolled
SanDisk passed readback. The ThinkPad owner confirmed tracking and
reported excessive speed and occasional brief disappearance or delay.
[Portable v0.13.9](bench/results/PORTABLE-BOOT.md#usb-transfer-recovery)
recovered USB pointer input after injected transfer errors in both
guests. The enrolled SanDisk passed readback. Check real USB input
separately from firmware touchpad tracking on the next portable boot.
The [transfer check](bench/results/PORTABLE-BOOT.md#how-far-relative-input-transfers)
passed across four invented encodings. It also exposed an invisible
cursor at the bottom right. Keep the hotspot accurate while drawing the
arrow inside the map, then test all edges. Check timing separately.
Before changing the default gain, try the same portable build on another
machine with working firmware input. Record the **EFI counts/mm** row in
[Pointer Trace](bench/dev_cycle/README.md#pointer-trace-on-the-portable-map),
a slow stroke, lift and two targeted clicks. Distinguish empty polls,
missed redraws and clipping. A silent service needs another input source.
For future automatic diagnosis, compare candidate scales on the same
observations before changing live input. Test repeated edge clipping,
missed targets and genuine fast sweeps. Keep a deliberate move to
an edge as a control against needless rescaling.
The [HID-over-I²C prototype](bench/results/HID-TRANSFER.md#hid-over-i2c-in-the-portable-map)
passed with both laptops' report descriptors and a third synthetic layout.
The [UEFI binding](bench/results/HID-TRANSFER.md#finding-and-returning-the-endpoint)
acquired and returned a simulated pad. Linux identifies the ThinkPad's
controller, ACPI device and interrupt source. [Offline firmware replay](bench/results/HID-TRANSFER.md#replaying-the-thinkpad-firmware)
resolved the installed model to address `0x2C`, register `0x0001`.
Another possible model at that address uses register `0x0020`.
The [ThinkPad Linux check](bench/results/PORTABLE-BOOT.md#touchpad-interrupts-and-firmware-inventory)
observed movement on GPIO interrupt 171 while the I²C controller
resumed and suspended. On the stick, the controller at `0000:00:15.0`
was in D0 and matched host 1. Both endpoints showed index 5 and no
claim. Neither address resolved. Keep direct I²C work separate.
Next, resolve the active firmware resources at boot and verify both
controller readiness and the physical data-ready signal independently.
Check which feature replies are usable before changing pad settings.
Keep the firmware pointer path available when the route is incomplete
or another driver owns the endpoint. A hardware pass needs
continuous motion, stable lifts and deliberate clicks on two separate cards.
Batch remaining ThinkPad checks into the next convenient boot to avoid
interrupting other work.
The comparison still needs identical EFI and mouse driver files on both
laptops without a peer. Use the [public kit](worlds/portable/README.md#try-it)
for a clean test. The development stick also offers portable mode
(**P** on the Predator) but contains laptop support. Type `sun`, refresh
on the map, reopen the draft and append `rise`. Record screen, keyboard,
caret and draft continuity. Score a click and replug with the same mouse
separately. Record missing services and any per-machine edits. Repeat
on the integrated build. The [learned mouse](bench/results/INPUT-RADIO.md#predator-repeat)
and the ordinary mouse driver need separate evidence.

In [v0.13.16-lab](bench/results/INPUT-LAB.md#which-field-reverses)
the guest asks which axis needs another stroke. A directional field
reversed on the return while an invented distance counter kept growing.
An exact duplicate remained ambiguous. Check real noise, lifts and
multiple contacts before relying on this rule for the built-in pad.
First the device must supply raw reports.

### A resident simulator for proposed reflexes

**29 December 2026 · First RV64 trial complete.** The
[reflex lab](workloads/reflex-lab/README.md) learned synthetic readiness
timing, generated an interrupt handler, forked simulated completions and
tested the selected bytes on a second hart. In [eleven scenarios](bench/results/REFLEX-LAB.md)
six delivered gestures, three declined and two stopped at a stale timer.
The strongest simple comparison was to start each search at the previous
delay. It beat the chosen rule on the increasing schedules in the sweep.

At [fixed calibration](bench/results/REFLEX-LAB.md#which-mistakes-did-rehearsal-catch)
the ordinary rehearsal caught seven of thirteen deliberate mistakes.
Trying each bit caught twelve. A paired check added after seeing the
remaining failure caught it too. Both correct handlers passed every test.

In the [pending report trial](bench/results/REFLEX-LAB.md#keeping-a-late-report-pending),
the driver acknowledged two packets before the model failed. A second
table let the same handler recover the third packet in eight runs and
stop at the deadline in two. Allowing one tick of delay halved the
worst-case number of further checks. The simulator caught all 45 failing
table edits from that starting tick. One admitted table failed from
another tick.

The [controller discovery trial](bench/results/CONTROLLER-DISCOVERY.md)
allowed a new report to replace the first. Four probes sufficed on
64 modeled controllers at both deadlines. Choosing questions for the
job saved requests over trying to identify the machine. Fixed questions
tied the immediate service cost. One device outside the family silenced
its wire after a read and defeated all available calibration probes.

The [read experiment](workloads/reflex-lab/README.md#can-a-read-change-the-next-notification)
lets the resident observe the wire again after a read. It can now
distinguish the two slots. With a completion bit, three fixed probes
matched the lowest immediate service cost on [all 128 modeled
controllers](bench/results/READ-EFFECTS.md). On two longer histories
every lost stream looked like a successful stream with fewer arrivals.
An [exact comparison](workloads/reflex-lab/README.md#generate-the-candidates)
checked a six-bit generator against every table for this family.
[All 8,748 decisions](bench/results/READ-EFFECTS.md#fewer-candidate-handlers)
matched. Preparing all four searches took 38 ms at the median in QEMU.
Check again whenever the device family or cost rule changes.
In the [history demo](workloads/reflex-lab/README.md#when-does-a-driver-need-a-longer-history)
the resident tests the same last read after different earlier actions.
It caught both failures and retained the 64-byte handler format.
[504 of 512 proposals](bench/results/CONTROLLER-MEMORY.md) changed.
A third past read still caused silent losses. Test whether a separate
arrival count or an explicit device contract can bound that risk.
Physical input and the two-laptop workspace remain separate.

The [storage integration test](bench/results/READBACK.md) kept a VM
draft editable while RV64 chose a read method for the confirmed note.
A second check caught a missing storage charge. Declared alignment
matched all 25 learned disk reads and saved 44 probes. The
[optional preview](bench/portable_keep/README.md#require-a-storage-read)
uses a declaration when available. Otherwise the permitted read itself
can test an alignment. [Stopping the RV64 guest](bench/results/READBACK.md#when-the-reader-disappears)
between checks preserved the read method. Stopping it during a check
left the result unknown until a new guest checked a fresh read.
The [interactive check](bench/results/READBACK.md#when-the-reader-stays-alive-but-goes-silent)
recovered after a pause with the process still alive. The
editor and Linux service must stay up. The [Bluetooth study](bench/keep_radio/README.md)
exercises this check through the EFI driver in guests and in
[one physical session](bench/results/KEEP-RADIO.md#predator-to-thinkpad).
The RV64 guest still runs on the ThinkPad.

The [control language trial](bench/control_language/README.md) asks
which distinctions a replacement worker must retain. In [208 hosted
histories](bench/results/CONTROL-LANGUAGE.md) five fields preserved the
next step, copy state and restart state. Changing available space
defeated even the full description used in that trial.
For the [read planner](bench/results/CONTROL-LANGUAGE.md#what-a-replacement-reader-needs),
16 descriptions sufficed for the sequences of reads. Preserving the
predicted replies across all sizes and priors still needed nine bits.
On 19 pairs of decisions a [scripted reader](bench/control_language/README.md#check-the-reader-and-the-presentation-separately)
matched all 456 presentations using the ordered glossary. The
[CPU model](bench/results/CONTROL-LANGUAGE.md#did-better-names-help-the-cpu-model)
preferred A on 455 of 456. No naming scheme got a whole pair right
in every order. Keep the native evidence checks. In offline work,
[reusing only the rules and glossary](bench/results/CONTROL-LANGUAGE.md#what-did-reusing-the-glossary-save)
cut median time from 3.16 to 1.43 seconds. All 912 scores for each
letter matched a fresh split. Reversing the schedule changed none.

### How the pieces fit

| Part | Responsibility |
| --- | --- |
| [Workspace](worlds/portable/desktop.h) | Keep the draft and selection. Own the [confirmed snapshot](worlds/portable/keep.h), destination, attempt and result. Check each proposed action. |
| [Ganglion worker](harness/ganglion.py) | Choose one step from current evidence and available services, or wait for a change. The [hosted editor](harness/autonomy.py) carries earlier workers' observations across a handoff. The VM uses a small [local rule](worlds/portable/keep.c). |
| [Adapters and drivers](gate/x86/portable/main.c) | Keep input and drawing local. Offer communication and storage when available. Trace missing reports before trying to learn their meaning. |
| [Hosted environments](#hosted-workspace) | Test the same behavior on Linux, Windows and the web with the capabilities each host grants. |
| [Predator tools](bench/dev_cycle/README.md) | Deploy, observe and recover trials. Keep v0.13.4 for recovery. |

**Worker placement** is a separate test. Compare a local worker and
a worker reached [directly over the Internet](gate/x86/ROADMAP.md#untethered-operation)
on the same task with the ThinkPad off. Current Wi-Fi reaches the
ThinkPad. Add drivers, learning or bandwidth when a measured shortfall
calls for them. HDMI, GPU inference and a fixed hierarchy of controllers
can wait.

### How to read the rest of the plan

The work order above applies across guides. [Design](DESIGN.md) remains
authoritative. Its [research milestones](#2-milestones) test control,
workloads and replacement. Physical RV64 remains open at M6. The
[E experiments](#external-operator-track) test continuity when an
operator changes. The [R experiments](#r-track--embodied-north-star-beginning-alongside-m2)
test deadlines and physical effects. These supply tests and constraints.
The portable UEFI application runs independently of the [Rust gate](#shared-rust-gate)
and inherits none of the RV64 gate's isolation guarantees.

For research milestones, address the largest research risk first.
Review each result against the [falsification criteria](DESIGN.md#13-falsification-criteria)
before deciding whether to proceed or change the design.

## Portable POSITRON

Make the local workspace useful on the capabilities a machine supplies.
Treat the ThinkPad and Predator as optional specializations. New work
on interaction and decision-making should start with the portable
contract and name any additional device or authority it needs.

- [x] Start an offline [workspace](worlds/portable/README.md) from a
  standalone x86-64 UEFI application. Retain edits through view changes
  and discovery. [28 guest boots](bench/results/PORTABLE-BOOT.md) cover
  a text console, multiple chipsets, single-input operation and mouse replacement.
  Four of these booted copies of the ZIP on two FAT32 layouts.
  [Clang 18 and 21](bench/results/PORTABLE-BOOT.md#building-with-clang-18-and-21)
  both passed the 24 disk-image boots.
- [x] Compare [OVMF and U-Boot](bench/results/PORTABLE-BOOT.md#firmware-and-disk-activity)
  in 24 more application boots and six controls. Distinguish a working
  input from an inventory listing, and firmware writes from activity
  during local interaction.
- [x] Boot the same portable workspace on both laptops and ordinary PCs
  in emulation. Load [optional driver files](bench/results/PORTABLE-BOOT.md#portable-startup-and-driver-files)
  from the boot volume. Check the USB mouse independently of the native
  dashboard, including missing and damaged files. The paired kit has
  v0.13.6 with its signed v0.13.4 dashboard behind an explicit choice.
  Twelve guest boots used the files read back from the stick.
- [x] Preserve the historical v0.13.5 trial and fallback as a separate
  [guest experiment](bench/results/PORTABLE-BOOT.md#optional-laptop-package).
  That trial tested the earlier selector at startup.
- [x] Test a signed dashboard update through the portable entry on
  [KVM and TCG](bench/results/PORTABLE-BOOT.md#signed-updates-through-portable-startup).
  The trial stayed pending until native confirmation. Skipping the
  subsequent controller confirmation restored the earlier dashboard.
- [ ] Repeat the update on hardware after verifying portable startup.
  Keep an explicit choice at each return to the portable map.
- [ ] Check [both laptops](#immediate-work), then an unfamiliar PC with spare media.
  Record the display and independently observed input before assuming
  the firmware exposes the same devices as OVMF. Use a test machine
  without an attached internal drive where disk isolation is required.
- [ ] Give the local operator the portable inventory and current draft.
  Keep one task through a change of input, presenter or reasoning worker.
  Reuse the existing workspace tests for stale results and missing stores.
  Leave the internal Windows disk outside the storage plan.
- [x] Test [transfer between pointing devices](bench/results/HID-TRANSFER.md).
  Hold out the Predator touchpad, generate executable report producers,
  compare cued motion with layout alone and check an independent USB
  model against the portable workspace. A simple rule tied the best
  trained models at finding the two axes and button.
- [x] Choose one follow-up for an uncertain switch on a fresh device.
  In the [input lab](bench/results/INPUT-LAB.md) a held click succeeded
  on the delayed switch where another quick pair failed. Reversed strokes
  checked the mapping before the live map click. The original paired kit
  has a private controller backup.
- [x] Run the [first-contact trial](bench/input_lab/README.md#run-it-on-a-pc)
  on the Predator. Record access separately from learning. The first
  boot offered no raw HID pad collection. A follow-up traced a refused
  open on a mouse that already had a driver.
- [x] Observe the attempt from outside the learner. In [two guests](bench/results/INPUT-LAB.md#tracing-a-trial)
  the display and an emulated USB peer delivered identical pointer
  traces. The same rule reproduced the decisions. A single physical QR
  frame identified the USB refusal.
- [x] Keep the two-file study under the per-image source limit as the
  portable map grows. The [v0.13.15-lab panel](bench/results/INPUT-LAB.md#the-panel-renders-the-trace)
  rendered the same trace as both simulated peers. Mixing the last two
  versions stopped driver loading and preserved keyboard editing.
- [x] Compare the [separate radio observer](bench/results/INPUT-RADIO.md)
  with the two-file control. Both guests preserved the same reports and
  decisions. The first Predator attempt stalled during automatic startup.
- [x] Check the [separate monitor on a physical link](bench/results/INPUT-RADIO.md#on-the-predator).
  The controller observed which side advanced the cue, recovered a
  verdict after an interruption and read a keyboard-only repeat after
  restarting the observer. Long watches still lose connections.
- [x] Compare the relative services with and without the external mouse.
  Three became two and returned to three on replug. Every read was
  empty, including a repeat with the radio off.
- [x] Rehearse a [local mouse handoff](bench/results/INPUT-RADIO.md#v01311-lab).
  In both guests the previous driver received motion again. A driver
  that declined to resume produced an explicit warning.
- [x] [Try the handoff on the Predator](bench/results/INPUT-RADIO.md#the-occupied-mouse-on-the-predator).
  The lab could not establish that the mouse had no children. The
  original driver stayed in place. The observation ended before learning.
- [x] [Send one disposable experiment and recover the operator](bench/dev_cycle/README.md).
  The Predator ran a signed input lab from slot A and returned to the same
  confirmed B over Bluetooth. This needs one restart and no change of stick.
- [x] Test ordinary binding during insertion. The Predator reported the
  Simple Pointer protocol on an occupied interface. The fresh plug
  [opened successfully](bench/results/INPUT-RADIO.md#development-cycle).
  Its first synchronous read failed before the learner saw any samples.
- [x] [Learn from physical USB reports](bench/results/INPUT-RADIO.md#learning-from-a-physical-mouse).
  Callbacks delivered 919 reports on the Predator. The rule passed
  reverse movements and a target click. The user and the controller
  independently confirmed a Processor selection through the learned input.
- [x] [Reproduce the unrequested restart in guests](bench/results/INPUT-RADIO.md#long-sessions-and-rapid-movement).
  Both old trials reset near five minutes. Both new trials stayed
  available for 315 seconds and returned to the dashboard on request.
  The old Predator run has no reset witness.
- [x] Exercise a second card click after 512 rapid movement events.
  Both new guests passed. The map now records how much input it consumed,
  how many frames it presented and why it exited.
- [x] [Repeat on the Predator](bench/results/INPUT-RADIO.md#predator-repeat)
  after 317 seconds without a controller. The header stayed intact
  and the owner selected Processor and Bluetooth. After **R** the
  receipt confirmed Bluetooth. The lab acknowledged the return to B.
  Removing the simulated radio in both older guests overwrote the
  header. Both new guests kept the map. The original physical cause
  remains unconfirmed.
- [x] [Follow the trial onto the map](bench/dev_cycle/README.md#follow-the-trial-onto-the-map)
  in both guests. Recover a lost click receipt without repeating a cue
  and return to reading the menu after **R**.
- [ ] Check the continuous viewer on the Predator before **R**. Measure
  any Bluetooth gaps and distinguish loss of the controller connection
  from failure of the radio service inside the trial.
- [ ] Identify the built-in pad using an explicit
  firmware description before making any I²C transaction. A catalog
  address alone cannot establish the device type.
- [ ] Repeat on an independent machine and with a new input implementation.
  Compare the local rule with ordinary HID parsing and known drivers.
  Test whether an extra direction resolves two plausible axes.
- [ ] Verify the portable override on real hardware and repeat a clean
  two-file experiment after demonstrating physical pointer learning.

## Shared Rust gate

- [x] Use one allocation-free PXPT decoder and dispatcher for memory,
  register, run and park commands on the hosted and RV64 gates. Run the
  [same Rust operator exercise](hosted/README.md) on Windows, Linux and
  QEMU RV64. The two hosts interpret a subset of RV64I in private memory.
- [ ] Port more of the operator, including discovery of target capabilities.
  Keep privileged operations explicit. The hosted profile lacks Stage II
  replacement, device routing, hardware isolation and watchdog recovery.

## Hosted workspace

- [x] [Start in Linux](worlds/native/README.md) without a VM. Keep a
  draft live while attaching and detaching storage. Verify the same
  [save decision](bench/results/WORKSPACE.md) on a folder and RV64 guest.
- [x] Package the [Windows workspace](worlds/native/README.md#windows)
  as a standalone executable. Save and reopen numbered local revisions.
- [x] Run the same operator in a [browser tab](worlds/tab/README.md).
  [Chrome](bench/results/WORKSPACE.md#chrome) kept working after the server
  stopped. The run covered storage lifetimes, a quota refusal and two queued saves.
- [x] [Try a disposable Linux renderer](bench/results/DISPOSABLE-WEB.md).
  Assemblium produced a PNG. The command and tab checks failed.
- [x] Share the Predator's [monitoring language](harness/monitor/README.md)
  across the editors and inspector. [Check](bench/results/WORKSPACE.md#monitoring)
  the distinction between a saved copy and a proposed destination, and
  between a recorded fault and the later recovery.
- [x] Expose [text statistics](worlds/native/README.md#count-text) as a
  service. [Switch](bench/results/WORKSPACE.md#switching-count-providers)
  among local execution, an independent process and the two gate targets
  on Linux. Use the same local operation in Chrome with the server down.
- [ ] Repeat provider replacement in the packaged Windows workspace.
  Test both an unavailable service and a count that finishes after an edit.
- [x] Recover a selected Linux folder copy after process loss and
  check an issued revision before allowing another write.
- [ ] Test a physical provider separately before claiming bare-metal portability.

## Workspace and Ganglion evidence

The [autonomy proposal](bench/operator/AUTONOMY.md#where-ganglion-lives)
compares three places to run a worker. The workspace keeps the request,
conversation, wake conditions and evidence. Change where the next
decision runs without changing what “here” means.

An [experiment in sensing and control](bench/results/GANGLION.md#learning-the-effects-of-controls)
reached 48 of 48 display goals in each guest. A visible cue also
predicted an input effect across a release change. A [learner given
RGB samples](bench/results/GANGLION.md#finding-a-cue-from-the-consequences-of-an-action)
found a cue on its own. The [offline replay](bench/results/GANGLION.md#replay-or-collect-new-grids)
shows which predictions failed on stale selections.
Test a layout change before depending on a fixed location.
The [two pointer paths](bench/results/GANGLION.md#two-routes-to-one-pointer)
preserved selection through simulated input loss. A [feedback test](bench/results/GANGLION.md#choosing-between-two-movements)
reached all 48 supported goals, including eight via a second path.
The [workspace test](bench/results/WORKSPACE.md#whose-copy-did-i-see)
carried one predicted copy through a change of worker in each of 20
cases. It settled 18 correctly and left two pending. The [portable
test](#immediate-work) needs the same distinction between a returned
command, the observed effect and edits still in memory.

1. **Hosted continuity demonstrated.** The [native editor](worlds/native/README.md#ask-ganglion)
   asked a fresh process to count the selected workspace draft. A
   different file beside the worker had a different count. With the
   panel closed, the returning folder woke a confirmed task. A lost
   reply and a change of worker led to one verified copy and a warning
   about later edits. Both a late suggestion and an obsolete operation
   were [discarded](bench/results/WORKSPACE.md#one-question-through-a-change-of-worker).
   The full conversation still lives in RAM.

2. **Hosted decisions compared locally.** In the [fixed comparison](bench/results/WORKSPACE.md#choosing-between-a-draft-and-its-counts)
   the explicit control got all 20 unchanged cases right. The selection
   rule proposed seven wrong items and a warm 1.5B CPU model proposed
   eleven. All three discarded four stale replies with writes disabled.
   Keep explicit confirmation. An authorized online comparison on the
   same cases remains open. Use new held-out wording to test any change
   to the prompt or model.
3. **Local language understanding remains open.** With all networking off, try
   unfamiliar requests on the Predator. Compare a task-specific rule
   and an optional CPU model against the hosted results. Measure memory,
   load time and interference with input. Consider a GPU only after a
   useful CPU model misses a measured target.

**Test placement independently.** The [first replay](bench/results/GANGLION.md#which-decisions-can-wait-for-a-parent)
shows a cost to waiting for a remote answer on every edit. It leaves
a single local owner and cooperating local groups tied. Measure real
handoff cost, interference and staleness under the same workload before
committing to a device hierarchy.

Keep power status, cancellable shutdown and the external display on the
[hardware roadmap](gate/x86/ROADMAP.md). Always identify RAM-only work
before a reset and keep the internal screen usable. For Predator
persistence, offer only explicitly selected removable storage or a
remote service. Keep the internal Windows disk out of discovery,
verification, recovery and fallback. Without a selected store, keep
working in RAM and describe what would be lost.

The [Ganglion experiment](bench/operator/GANGLION.md#one-request-across-a-change-of-provider)
starts with known operations and an explicit request. The [first trial](bench/results/WORKSPACE.md#one-request-through-a-disconnect)
tied a small retry handler. The [next trial](bench/results/WORKSPACE.md#keeping-a-derived-result)
reused the same worker for a computed result. The [portability run](bench/results/WORKSPACE.md#one-worker-across-three-stores)
matched the decisions across three stores. The [x86 trial](bench/results/WORKSPACE.md#a-disconnected-minute-on-x86)
kept editing for a disconnected minute and verified a revision after
the link dropped inside the store.

1. [x] Record what happens today when a requested store is offline and
   when a write succeeds but its reply is lost. Add a test that requires
   completion on reconnect without a second request.
2. [x] Keep one request in memory, recheck offers on events and verify
   its effect. Replace the decision worker before and after dispatch.
   Check the real Linux editor with a temporary folder.
3. [x] Freeze the worker. Exercise a count and a new combination of
   counting and storage. Publish where the worker needed special cases.
4. [x] Replay the decisions in a browser and with a guest provider.
   Check the storage lifetime against a fresh tab and a new RV64 boot.
5. [x] In x86 QEMU, keep a draft editable for a minute without a peer,
   switch decision workers and check a retrieved revision.
6. [ ] Run the [portable copy test](#immediate-work) on the Predator.
   The [earlier notebook controller](bench/operator/GANGLION.md#try-the-notebook-on-the-predator)
   passed two guest rehearsals and a read-only check of the earlier
   station. Its installer currently
   rejects v0.13.4. A [generation 16 cold boot](bench/results/WORKSPACE.md#booting-straight-into-the-notebook-dashboard)
   meets the 4,000-line target with the original wired mouse program.
   [Generation 17 in QEMU](bench/results/WORKSPACE.md#sharing-the-notebook-with-a-background-service)
   uses separate reports for the notebook and the Wi-Fi service. The
   existing board and cache programs predate that dashboard. Before
   changing the default, verify physical input on both profiles, provide
   compatible startup checks and repeat a live transfer with the editor.
7. [x] Test [Linux folder recovery](bench/results/WORKSPACE.md#recovering-one-linux-request)
   and [replacing the Linux peer](bench/results/WORKSPACE.md#replacing-the-linux-peer)
   after process loss. A claimed but missing file still needs a decision.
   [Rebooting Linux guests](bench/results/WORKSPACE.md#recovering-after-a-linux-guest-reboot)
   also preserved the selected request on ext4. Physical power loss
   remains untested. The x86 notebook still keeps its draft in RAM.
8. [x] [Teach one missing step](bench/results/WORKSPACE.md#teaching-the-worker-to-prepare-a-result)
   when computation and storage never overlap. A local advisor and
   a fixed rule tied. Keep the simpler rule for users who explicitly
   want a report prepared at the first opportunity.
9. [x] Offer the measured rule in the [native editor and tab](bench/results/WORKSPACE.md#keeping-counts-in-the-editors).
   Keep a report while the folder is away or the browser area is full.
   Verify its bytes, distinguish it from a saved draft and preserve
   later edits. Open an earlier revision from either editor.

Pause Wi-Fi throughput tuning until a workspace task exposes a bottleneck.
Repeat the copy test during Wi-Fi traffic once both services can run
alongside the editor. Independent Internet access is a separate test.

## Hardware status and backlog

The [Predator driver roadmap](gate/x86/ROADMAP.md) gives the individual
hardware checks. Follow the [workspace test](#immediate-work) for order.
The [radio probe and resumable staging](bench/WIFI.md#predator-bring-up)
worked on one boot. [Buffer reuse after driver replacement](bench/WIFI.md#retiring-a-page-in-qemu)
passed in QEMU. The [physical survey](bench/WIFI.md#placing-every-function)
placed all 23 PCI functions and resolved both firmware reservations.
[Translation ran](bench/WIFI.md#translation-on-the-predator) on
Wi-Fi's unit with the other 21 functions passed through and Bluetooth
working. The radio's page was [retired and reused](bench/WIFI.md#retiring-the-radios-page-on-the-predator)
there after a refused read. The radio then ran its INIT firmware and
[answered ALIVE](bench/WIFI.md#the-firmwares-alive-message) with no
access refused. The [revised DMA stop](bench/WIFI.md#checking-the-dma-stop)
passed twice on the Predator. After the remapper [blocked a write](bench/WIFI.md#a-refused-write-to-the-command-page)
to the command page, giving the radio write access to that page yielded
[two clean replies](bench/WIFI.md#the-first-command) to the same four-byte
read. Keep the eight descriptor pages read-only. The earlier USB
dashboard ran the [full calibration and runtime test](bench/results/WIFI-INIT.md#generation-13-from-usb)
twice, with all 13 runtime configuration replies and confirmed shutdown.
Two [profile reads](bench/results/WIFI-INIT.md#current-radio-profile)
confirmed the coexistence command and the default channel flags.
The Predator [received the lab router's beacons](bench/WIFI.md#one-router-beacon)
on channel 36 and [the ThinkPad's temporary group](bench/WIFI.md#direct-thinkpad-group)
on channel 1 with Bluetooth connected. The largest experimental handoff
now measures 6,710 lines with the [library station](bench/results/WIFI-INIT.md#several-guides-on-one-association).
Defer size work until the link works.
The [unassociated station](bench/WIFI.md#unassociated-station)
passed two add and remove cycles. A separate client joined the
ThinkPad group, and the Predator opened and closed an
[empty auxiliary queue](bench/WIFI.md#empty-transmit-queue) twice.
The Predator [associated with the ThinkPad](bench/results/WIFI-INIT.md#direct-association).
In the [first WPA2 attempt](bench/results/WIFI-INIT.md#wpa2-authorization)
Bluetooth dropped during calibration. After a [restart](bench/results/WIFI-INIT.md#calibration-after-restart)
the Predator confirmed its local stop.
[Both laptops confirmed WPA2](bench/results/WIFI-INIT.md#both-laptops-confirm-authorization)
twice on the new boot. The [application trial](bench/results/WIFI-INIT.md#application-delivery)
verified a message and 16 KiB each way. The [next trial](bench/WIFI.md#eight-objects-on-one-association)
kept the association up for eight objects. The Predator confirmed all 47
[firmware blocks](bench/WIFI.md#starting-from-the-dedicated-usb) in 2.565 s
with one 312-byte upload. The [resident station](bench/WIFI.md#resident-station)
now serves multiple requests on one association. After the
[first three successful starts](bench/results/WIFI-INIT.md#resident-station)
of the final build, the [updated stick](bench/results/WIFI-INIT.md#usb-station-on-the-predator)
cut the station upload from 29,496 to 352 bytes on the Predator.
Five starts on this boot verified 2,376 round trips at 4.72 Mbit/s
during batches. Three automatic runs took a median 40.46 s from command
launch to first receipt. The dashboard processed seven view switches
and 4,620 touchpad reports inside active batches. KVM and TCG displayed
the [new input cues](bench/results/DISPLAYS.md#wi-fi-input-cues).
The Predator acknowledged both cues on two unattended runs. Count
view changes, taps and clicks separately from raw touchpad reports.
Measure cold power-on to first data and end-to-end input latency separately.
The [revised station programs](bench/WIFI.md#a-changed-offer-before-authorization)
can restart association once after verified cleanup. Offline checks
and no-radio guests passed. The installed catalog needs a full upload
for these programs. Measure startup separately on a physical repeat.

Five [1 MiB handbook deliveries](bench/WIFI.md#one-handbook-one-receipt)
each published a single archive in RAM. Bluetooth recovered the first
receipt after a deliberate drop. Retrying sent only the same receipt.
The median transfer took 1.47 s. Three timed commands took a median
51.43 s to the first receipt with the group ready. Version 73 still
needs the full 29,496-byte station upload.
The [library](bench/WIFI.md#several-guides-on-one-association) keeps
the station open for up to 64 independent 1 MiB requests per upload.
The Predator first reached that limit on version 75 without live
dashboard edits and on version 76 with edits. Two shorter runs each
resumed after a minute idle. The [full runs](bench/results/WIFI-INIT.md#a-full-run-with-live-dashboard-updates)
spent a median 1.97 s and 5.51 s respectively between receipt and
readiness for the next command. The [controller comparison](bench/results/WIFI-INIT.md#fewer-bluetooth-reads-per-guide)
cut that wait with live edits from 5.27 to 3.77 s on the same
association. The five archive samples still take 1.58 s. If that cost
blocks local work, compare diagnostic sampling with ordinary delivery.
Keep the check that both laptops agree on each receipt. The revised
ThinkPad owner repeated an opening reply during a [64-guide run](bench/results/WIFI-INIT.md#full-run-with-the-shorter-checks)
with live edits and one publication per request. Measure cold starts,
investigate the earlier missed beacons and check
recovery after a real disconnect and sustained bidirectional delivery
of incompressible data.
Radio startup, verification, calibration and reset still run per trial.
Prioritize the disconnected local workspace. The [power study](bench/power/README.md)
resolved two simulated battery layouts and withheld failed or stale
readings. Physical AC and battery readout remain open.
Windows associates the Philips HDMI monitor
with the GTX 1660 Ti. The [display experiment](bench/results/DISPLAYS.md)
passed on Windows and two virtual UEFI outputs. The [SanDisk readback](bench/results/DISPLAYS.md#sandisk-readback)
also passed in QEMU. The [Predator boot](bench/results/DISPLAYS.md#predator-boot)
showed one framebuffer on the internal panel and no POSITRON output
over HDMI. After [restoring the receiver](bench/results/DISPLAYS.md#receiver-restored),
the Predator ran generation 13 from a Bluetooth upload. The next build
included a [bootable dashboard](bench/results/DISPLAYS.md#dashboard-boot).
KVM and TCG reached generation 13 without a peer. The [physical boot](bench/results/DISPLAYS.md#dashboard-on-the-predator)
confirmed generation 13 after F2 pairing. The Intel panel was active,
touchpad polling advanced and mouse discovery was waiting. The
[Bluetooth pairing build](bench/results/DISPLAYS.md#bluetooth-pairing-on-the-dashboard)
kept the map visible beyond 30 seconds and authenticated without audio
in KVM and TCG. The [signed installation file](bench/results/DISPLAYS.md#signed-installation-file)
repeated both runs. The later SanDisk image was the [dual-laptop build](bench/results/DISPLAYS.md#resident-station-on-usb)
with one EFI, Bluetooth pairing, the Predator firmware and the station. Both models
passed KVM and TCG from the physical readback. Check the 1920 × 1200
viewport and local typing on the ThinkPad. The earlier Predator boots confirmed
generation 13, Bluetooth pairing on the dashboard, the firmware cache
and Wi-Fi card updates. The latest boot confirmed touchpad reports.
Check the wired mouse and visible pointer motion separately.
Treat HDMI as optional. Keep the internal desktop, local input and Bluetooth
control usable with no external monitor or a failed display probe. Check
firmware monitor identification independently of active graphics modes
before deciding whether native NVIDIA mode setting is needed.

### Repair history

For the [resident controller experiment](#resident-controller),
the 17 December review recommended
interrupting the host during an update while a local edit is open. Record
which dashboard fields changed and what a replacement can verify.
Use that experiment for order 3 below. Compare the revised supervisor
with the external reference before moving decisions on board.

The combined review of `e2e675a` reopened the implementation
claim that the operator can always recover: the default RV64 layout could
lose the port or timer, and several controllers could give the next worker
a misleading account of an effect. Orders 1a, 1b and 2 below are done on
QEMU. Order 3 and the research row are in progress.

| Order | Work and dependency | Evidence to close it |
|---|---|---|
| 1a · Gate | Restore control. Start with a fixture that keeps all harts busy. Protect reserved devices, restore trap state, park the caller, service the mailbox and use platform time. Decide constructor authority before admitting untrusted local transitions. | Booted one- and four-hart regressions show progress, bounded parking and reconnect. Unauthorized changes fail without altering the predecessor. Compare selected traces with Lean and retain the size budget. |
| 1b · CI and workshop, in parallel | Separate historical evidence from current tests, investigate the servo failure, restrict debugger scope and clean up failed starts. | Required RV64 boot tests, x86 builds and smoke tests run in CI. Report actual skips and retain failing traces. |
| 2 · Controllers and scoring | Start effect recovery and negative controls with isolated tests during 1a. Integrate against the repaired gate. | A fresh worker distinguishes refusal, partial effects, lost evidence and client failure. Each claimed success has a failing control. Recovery can continue from an accepted effect without forced rollback. |
| 3 · External worker | Run [E0](#external-operator-track), then E1 and E2 in parallel, then E3. Exercise a hosted two-computer input and display loop with the same recovery rules. | Independent client observations survive worker and relay replacement. An unseen interaction, a disconnect and a healthy run are scored separately. Keep E4 dependent on this external reference. |
| Alongside 2–3 · Research | M6 and specialization can proceed independently when suitable hardware is available. | Record the first physical RV64 hello separately from device confinement. Score criterion 3 against a tuned, matched baseline. Publish negative outcomes. |

**Status, 20 December 2026.** The [repair guide](bench/RELIABILITY.md)
covers gate revision 5 and the follow-up repairs to worker continuity, scoring,
operator tools and the workspace. It separates current tests from
earlier results.

- **1a, done on QEMU.** [Thirteen gate defects](bench/results/GATE-RECOVERY.md)
  are reproduced on the earlier gate and covered by booted tests on one,
  two and four harts. `prepare` names the one hart that may `become`
  locally. Recorded transitions replay through the Lean model with
  `python3 -m tools.conformance corpus`. CI also checks the [stack
  budget](bench/results/GATE-STACK.md) on both release images and
  the busy-hart park and rollback path in QEMU. After a
  [zero result and an inconclusive activation](https://github.com/elazarg/positron/actions/runs/50815334845/job/156823734300),
  the store tests wait for publication and the live conformance tests run
  alone. The log does not establish the cause of either failure.
  The [duplicate activation check](gate/README.md#recheck-the-transition-boundary)
  now isolates the actuator from the successor's timer and verifies the
  exact phase and surviving authority on the first duplicate.
  The live RAM check uses the same isolation, names the hart on each
  ownership refusal and reads back the exact shared grant and authority.
  Still pending are a run on the
  BeagleV-Fire, a storm test of the PLIC drain loop, and DMA confinement.
- **1b, done.** The [first CI job](bench/RELIABILITY.md#before-the-emulator-tests)
  builds the portable and study images against their budgets. A newer
  push supersedes the branch run. The next check covers recording
  history across both pushes. CI requires the gate boot suite, builds four EFI variants
  and boots the self-test, touch dashboard, Bluetooth model and unknown-radio
  fallback in TCG. The [test cleanup check](GUIDE.md#test-coverage) covers
  serial captures, resident observer logs and inventory transcripts.
  The servo failure has
  [three reproduced causes](bench/results/ADAPTIVE-SERVO-v0.md): a harness
  that slept without reading the port, a learner that faulted on exactly
  one ticket, and a handler that recorded the wrong ticket. With all three
  fixed, 0 of 442 squeezed runs failed an asserted check against 33 of 200
  before. The CI log cannot say which cause hit the original run.
- **2, done with limits.** Replay, transcript reopening, mission
  reconciliation, the mind's loader, the x86 relay, the Unix provider and
  controller, the idle lease and five scorers are repaired, each with a
  passing case, a counterexample and a missing-evidence case.
- **3, in progress.** [E0 and E1](bench/results/OPERATOR-E0-E1.md) run with a
  scripted worker, and [E2](bench/results/OPERATOR-E2.md) passes in
  emulation with no worker; see the track below for what each exit still
  lacks. The [hosted two-computer loop](bench/results/X86-WORLD.md) is
  measured in emulation with scripted workers: a relay attaches to a VM it
  does not own, and the world survives replacement of the worker, of the
  relay and of both. During [test shutdown](bench/results/X86-WORLD.md#the-last-receipt)
  the client keeps watching until the last receipt arrives, the relay
  exits or its display deadline expires. The scorer still fails a missing
  receipt for an observed effect. [E3](bench/results/OPERATOR-E3.md) compares a fixed
  policy with the scripted worker on 22 incidents. For new trials the
  [supervisor and scorer](bench/RELIABILITY.md#continuity-in-the-operator)
  use the recorded readback time to select the first full window.
  Early rollback keeps a prediction unknown. On ordinary shutdown the
  journal now covers the rig's closing note under the same 0.5 s limit.
  The E0 echo client keeps the sampler running through the final
  window even when the last reply arrives early.
  A resident copy of the scripted
  worker [shadows the external one](bench/results/OPERATOR-E4-RESIDENT.md)
  with no authority. Five [live agent pilots](bench/operator/MEDIATED.md) now cover
  two exposed cases in each workload and one repeat. The separate
  [165-trial comparison](bench/results/OPERATOR-E3.md#result-on-the-revised-supervisor)
  found no model-initiated repairs. Only the healthy controls were
  valid across all three arms.
  A [physical observer](bench/results/X86-BLE.md#observer-replacement)
  now reuses the journal and E0 scorer on the live Predator controller.
  The [first writer replacement](bench/results/X86-BLE.md#writer-replacement)
  recovered a 16-byte RAM write from authenticated NEXT, receipt, program
  digest and readback. It preserved the prompt on one Predator boot.
  Next interrupt the relay itself, journal the cleanup steps through a
  second interruption and score an independent client observation.
  A later [owner disconnect](bench/results/x86-ble/handoff-d1bf4fb/followup.json)
  left the terminal paused under a new key. Keep this case separate from
  a relay failure and require explicit intent to take back keyboard input.
  The full RISC-V supervisor still needs a separate x86 port.
- **Research: specialization measured once.** A
  [matched benchmark](bench/results/SPECIALIZATION-v1.md) against untuned
  and tuned Linux over 30 interleaved blocks found POSITRON faster per
  request under emulation, 12.8× worse in host CPU per request at 100
  requests a second, and 0.2% of Linux's loaded bytes, or 70% with the
  host operator counted. It is a guide to what to build next: a cargo that
  sleeps until an interrupt, an operator that lives inside the machine
  (track step 4), and service that continues when the operator is silent.
  [Opt-in renewals](workloads/http/README.md#keep-a-long-client-run-alive)
  now keep M2 running past ten seconds at the cost of host traffic.
  A sleeping guest still needs reliable wakeups for both shared queues.
  Repeat the paced comparison after designing a lost-wakeup test.
  The report's pass and fail thresholds are its author's and are not
  project requirements. The physical RV64 hello needs
  the board, which is not attached to the development machine.

Track each repair with its reproducer, positive and negative controls,
and remaining assumptions. Keep the original evidence available when
superseding a result. The milestone sections below retain the historical
sequence and longer-term experiments.

## Resident controller

[Experiment plan and acceptance tests](bench/operator/RESIDENT.md) ·
**Ganglion** is the working name. The goal is to teach one useful behavior
while the user works, keep it through a disconnect, then replace the
controller without losing the interaction. Try a mouse disappearing
mid-drag while the user compares two devices. Keep the selection, preserve
the recent graph and let the user finish with the pad.

[Capability priorities and evidence](bench/operator/GANGLION.md) ·
Test the CPU controller's ability to distinguish a partial repair from
a failed one. Compare retained learning with cleared memory and a tuned
fixed setting before adding a model.

- [x] [Run the CPU prototype](bench/results/GANGLION.md) in the x86
  dashboard in QEMU. Measure a partial repair and a second delay, switch
  worker state and compare retained memory, cleared memory and fixed work.
- [ ] Find a workload where choosing the setting requires a real tradeoff.
  Compare a tuned fixed setting again with unseen load and input timings.
  Measure the benefit of asking another worker before routing live requests.
- [x] [Send progress](protocols/progress.md) from a host writer. The
  [generation 12 dashboard](bench/results/X86-BLE.md#ganglion-progress)
  accepted the messages. KVM and TCG verified both views and local typing.
- [x] [Retain the Wi-Fi report on card 6](bench/results/X86-BLE.md#wi-fi-card-and-pin).
  The Predator returned the title, evidence, UTC time and state after a
  reconnect on generation 13. Other work can take over the main fields.
- [x] Publish local activity, evidence and next step while disconnected in
  QEMU. Read the changes from pixels independently of the operator.
- [ ] On the Predator, distinguish a stale host report from live work and
  coordinate local and host progress writers.
- [x] Record the owner's delegation for native experiments on this
  dedicated Predator. The existing ThinkPad lab key remains available
  to the controller. Restriction to this machine is operational.
- [x] [Test signing scope](bench/results/X86-BLE.md#native-release-signing-scope)
  with disposable keys. Eight QEMU boots confirmed key rejection and
  acceptance of a superseded release after reboot with the same key.
- [x] [Freeze 165 trials](bench/results/OPERATOR-E3.md#frozen-comparison-on-the-revised-supervisor)
  for fixed, scripted and blind model arms on the repaired supervisor.
- [x] [Score five blocks](bench/results/OPERATOR-E3.md#result-on-the-revised-supervisor)
  and audit all 275 calls. The model always waited. Its 45 degraded
  trials never reached the intended interruption.
- [ ] Measure repair initiation by a deadline. Separate timed disturbances
  from faults triggered by a specific repair. Seal fresh cases before
  scoring and preserve the common valid comparison.
- [x] [Interrupt the dashboard supervisor](bench/results/X86-BLE.md#dashboard-supervisor-replacement).
  One physical boot passed 12 trials of one log entry. The separate
  display verdict passed in eight emulator trials on generation 10 and
  eight more on each of generations 11 and 12.
- [x] [Install the interactive map](bench/results/X86-BLE.md#interactive-map-and-panel-sleep).
  The Predator reported zero backlight duty across reconnect. Two guests
  retained a local pin and graphed samples offline for a minute each.
- [x] [Repair the overlapping boot captions](bench/results/X86-BLE.md#boot-caption-repair)
  in the running Predator's artwork. The shared theme works with the
  original touch receiver. The [USB refresh](bench/results/DISPLAYS.md#one-stick-for-both-laptops)
  installed the corrected `START.PIX`.
- [x] [Separate dashboard controls from local typing](bench/results/X86-BLE.md#dashboard-and-local-typing).
  Generation 12 accepted both view switches on the Predator. Both guests
  recovered a held selection and the last complete scene after typing offline.
- [x] [Check both input devices](bench/results/x86-touch/pointers12.json).
  The Predator reported precision packets and a wired mouse on port 5.
- [ ] Check Esc, physical typing and pointer resumption on the Predator.
- [ ] Confirm wake, five-minute idle sleep, selection and pointer fallback
  on the physical panel. Measure input-to-draw time independently.
- [ ] Witness a physical handoff with concurrent local input. Confirm the
  exact event count and retention of the user's last view.
- [ ] Use the same task to test a live rule, disconnected diagnosis,
  mouse removal, touchpad fallback and resident replacement. Compare a
  tuned fixed policy and record every manual intervention. Run the Wi-Fi peer and power
  discovery work in parallel. Keep recovery checks ahead of new device writes.

## Later experiment in isolation

Run two mutually untrusted pieces of code with only one explicit message
channel. Compare separate protected executions with a single instruction
stream interleaved ahead of time. Measure true simultaneous execution on
separate cores separately. Hold inputs and the public event order fixed.
Change private inputs and check the other program's memory, outputs and
progress against a reference. State what timing and cache effects remain
outside the claim.

Minimize the trusted footprint per pair. Count verifier and scheduler
bytes, certificates, generated code, runtime guards and peak working
memory, plus build and switch costs. Remove a guard only when checked
proof covers the exact generated operations and their preconditions,
including overflow and address bounds. Try invalid proofs, changed code,
an infinite loop, faults and late messages after replacement. Require
rejection or containment with continued service by the other program.

## One-shot hardware experiment

The [native GPU trial](bench/results/GPU-ONCE.md) coupled a real
Predator VM rollback with a ThinkPad graphics command and a CPU fault.
Next test whether a replacement supervisor can recover the same evidence
when the original owner of the buffer exits. Keep privileged driver
failure and direct native execution on the Predator as separate tests.

## Freehand over Bluetooth

**Future milestone.** Start on the Predator with a task in ordinary text.
Let the user keep typing, check progress, interrupt the task or come back
for its answer. The ThinkPad can proxy a task over the current Bluetooth
link before the x86 machine has TCP. The
[first rehearsal](bench/results/X86-BLE.md#freehand-task-rehearsal)
uses synthetic events. The following stages still need real runs.

1. **Run one real task.** Start [Freehand in headless mode](https://github.com/microsoft/FreeHand/blob/main/docs/usage.md#headless-runs)
   in a disposable, unprivileged guest on the ThinkPad. Give it a scratch
   exercise and access to a metered model endpoint. Feed the task to
   `freehand -p - --json` on stdin. Return a short status and a checked
   numeric answer. Verify the answer independently. Record end-to-end
   time to acknowledgment and result, bytes, calls, cost and local input
   progress while waiting. No driver or loader update is needed for the
   line-based interface.
2. **Keep the conversation across failures.** Give each submitted turn a
   stable identifier and a journaled result. Use a separate status query
   for recovery. Only a deliberate follow-up sends new text through
   `freehand --resume ID -p - --json`. Test duplicate delivery, a relay
   restart, a missing result, cancellation during a disconnect and local
   takeover. Require visible uncertainty for missing evidence, no duplicate
   launch and a separate check that a cancelled process actually stopped.
3. **Move the decisions onto POSITRON.** Keep the model in charge of
   its context, tool choices and budget, as in
   [Freehand's design](https://github.com/microsoft/FreeHand#the-idea).
   Move one useful tool and then the turn loop into replaceable cargo.
   Repeat the same task with the ThinkPad handling only model requests,
   credentials and network transport. Compare the two runs and show
   which actions can still run with the link down.

---

## 0. Standing decisions

Fixed now so work can start (revisit only with a reason):

| Decision | Choice |
|---|---|
| Target machine | QEMU `-M virt`, RISC-V64, 4 harts, 1 GB (DESIGN.md §4) |
| Gate language | Rust `no_std` + minimal boot assembly; flat binary via linker script + `rust-objcopy` |
| Recipes / test workloads | Rust `no_std` (assembly where unavoidable), built to flat blobs with a small metadata sidecar (load addr, entry, arg registers) |
| Harness language | Python (fast iteration; RSP/QMP are trivial framed protocols). Verbs exposed to the agent as an MCP server so any agent can be the mind (DESIGN.md §5.4). Port to Rust only if measurements demand it |
| M0 control channel | Hand-rolled minimal gdbstub (RSP) client + QMP socket. No gdb dependency |
| Port protocol (M1+) | Length-prefixed binary frames, versioned; one schema file, hand-implemented on both sides, kept honest by golden frames replayed across the real wire (see M1 item 3) |
| Transcript | JSONL, append-only: `{seq, t_wall, dir: cmd\|evt\|note, name, args, result_digest}`; replayer ignores `t_wall`. `note` is operator prose and is never replayed. Events are *awaited* rather than re-injected, and `uart`/`tick` are streams whose count carries no information (see `harness/transcript/replay.py`) |
| Transcript boundary | A serialized verb can change the machine before its result is recorded. Reconcile live state before continuing. A successful replay alone cannot establish a complete history or identical events. See the [recovery checks](bench/results/CONTINUITY.md) for preflight, event matching and command outcomes. |
| Human operator surface | `./positron shell`: transparent operator-side ELF inspection, verified loading, symbol lookup, entry-state construction, launch, observation, and recovery. It expands to primitive verbs and adds no machine ABI |
| Dev host | Linux, including WSL2, for the Python harness, builds and QEMU. Windows also runs the separate x86 operator companion. |
| Repo | `git init` at M0; every milestone lands as reviewable commits |
| Embodied north star | Keep robot control out of the gate: fast loops are reflexes, adaptation is the operator control plane, and irreversible actuator effects use epoch-fenced commit paths |
| Reflex definition | Operational, not cognitive: bounded inputs, effects, latency, resources, and revocation. A reflex may be handwritten, proved, learned, or locally intelligent; the operator builds and assures it, while POSITRON defines no NN abstraction |
| Reference operator after M4 | Invariant/checker → deterministic planner → reversible machine probe/search → optional model or human escalation. Models propose; machine-checked code commits |

Deferred decisions, with their decision points:

- **TCP recipe — DECIDED at M2:** pinned, feature-minimal `smoltcp` 0.13.1.
  Ethernet + IPv4 + one heapless TCP socket produced a 21,688-byte installed
  HTTP blob and fit the existing rings without allocator or gate changes. A
  custom TCP state machine would save some cargo at the cost of owning much
  harder protocol state; revisit only if the M2 benchmark finds this material.
- **Untrusted-code isolation flavor — DECIDED at M3 start:** the required PMP
  cell comes first. wasm/SFI is deferred until a real workload needs sub-page
  sharing or more cells than harts; adding a second boundary merely for variety
  would not strengthen the M3 claim.
- **M6 target — DECIDED at M5 exit:** BeagleV-Fire / PolarFire SoC. Its four
  U54 application harts preserve the proved RISC-V M-mode/PMP mechanism; its
  per-external-master IOPMPs can confine real DMA without inventing a translated
  address namespace; and its FPGA fabric is a plausible later home for the
  machine-checkable actuator cutoff. The stock E51 HSS monitor remains powerful
  mutable firmware and is therefore an explicit provisional TCB dependency, not
  “invisible firmware.” M6 cannot exit until it is replaced or reduced to a
  small audited constitutional root. See `gate/targets/beaglev-fire.md`.
- **Formal tooling**: Lean assumed (DESIGN.md §15); model style (executable gate model + proofs) fixed when W5 starts.
- **Allowed heartbeat root (M7, not before)**: machine-checkable fixed code plus
  hardware gates actuator authority on fresh externally signed permission. Key
  hierarchy, freshness source, and cutoff hardware are deliberately deferred
  until the physical platform is known; no placeholder policy enters Stage I.

Environment status (checked 2026-07-27, **resolved**): development happened inside WSL2 (Ubuntu 25.10), not on Windows native — the harness is Linux-side and the CRLF caveat above never applied. `cargo` 1.93, `python` 3.13.7, `git` present. `qemu-system-riscv64` was missing and `sudo` needed a password, so QEMU 10.1.0 was installed **rootless** by unpacking the distribution's own `.deb` files under `~/.local`; `tools/install-qemu.sh` reproduces it. `gdb` is present but unused (hand-rolled RSP, as planned). No `pip`, no `pytest`, no `pyelftools`: the harness is **standard library only**, which suits a project whose thesis is that nothing arrives unchosen.

Two standing decisions were settled by measurement rather than at the decision point:

- **`-icount` is off by default.** It forces QEMU into single-threaded round-robin TCG, and under that scheduler a `vCont;c:p1.N` excluding the first vCPU executes zero instructions, silently — so M0's `run(hart, ...)` would be a no-op on three harts out of four. Determinism at M0 comes from fresh-boot replay instead. Measured; see `harness/rig/rsp.py`.
- **Python stayed the harness language.** Nothing measured has demanded Rust.

---

## 1. Repository layout

```
os/
├── DESIGN.md  PLAN.md  brainstorm/
├── harness/                  # mind-side software (Python)
│   ├── protocol/             #   frame schema + codec + golden tests (shared truth with gate/)
│   ├── rig/                  #   backend drivers: rsp.py + qmp.py (M0), gateport.py (M1+)
│   ├── verbs/                #   backend-agnostic verb API: peek/poke/regs/run/park/route/tick/sysreg
│   ├── mcp/                  #   MCP server exposing verbs + transcript to the agent
│   ├── transcript/           #   writer, replayer, differ
│   └── planner0/             #   scripted baseline planner (judgment benchmark control arm)
├── gate/                     # machine-side stub (Rust no_std + asm), M1+; kloc budget enforced in CI
├── recipes/                  # operator corpus: per-recipe source + sidecar + notes (the blob is built, not committed)
│   ├── ecall-reflex/  virtio-net/  rtc-tick/  media-sink/  terminal-stream/
├── workloads/                # hello, crash, hostile-spin, http, batch, untrusted-guest, ...
├── bench/                    # judgment benchmark, perf rigs, Linux baseline image, results/
├── formal/                   # Lean: executable gate model + proofs (W5)
├── notes/                    # the operator's durable ledgers & assurance manifests (per DESIGN.md §5.3)
└── tools/                    # blob packer, kloc counter, inventory reporter (reads transcripts)
```

Principle: `harness/verbs/` is **backend-agnostic** — the same verb API drives QEMU's gdbstub at M0 and the real gate port from M1 on. The M0 rig is never thrown away; it is the permanent workshop (DESIGN.md §5.3).

---

## 2. Milestones

Effort figures are rough guesses for one researcher pairing with an agent; treat as scoping, not commitments.

### M0 — Puppet (zero machine-side code) — **DONE** (`bench/results/M0-exit.md`)

**Proves:** the operator control loop exists; first data for falsification #4 (judgment pays).

Work items:
1. `git init`; commit docs as-is.
2. Install QEMU riscv64 (winget/scoop, else WSL2); `rustup target add riscv64imac-unknown-none-elf`; `cargo install cargo-binutils`.
3. `harness/rig/rsp.py`: minimal RSP client — memory read/write (`m`/`M`), registers (`g`/`p`/`P`), continue/interrupt (`c`/BREAK), and QMP for launch/reset/quit. With the MMU off, RSP addresses are physical — exactly `peek`/`poke`.
4. `harness/verbs/` mapping for M0: `peek/poke/regs/run/park` over RSP (`run` = set pc+regs, continue; `park` = interrupt, read regs). `route`/`tick`/`sysreg` unsupported at M0 — recorded as such.
5. Transcript writer + replayer; determinism aids: QEMU `-icount` and/or `savevm` snapshots (also the workshop's reset button).
6. `workloads/hello` (UART hello) and `workloads/crash` (null deref) as flat blobs + sidecars; `tools/blobpack`.
7. MCP server over the verbs; wire up the agent as operator.
8. **Judgment benchmark v0** (`bench/judgment/`): three tasks, each run by (a) `planner0` scripted control arm, (b) the agent mind. Tasks: T1 cold bring-up — given the DTB and "print hello," produce and execute a poke/run plan; T2 repair — given `crash`'s fault snapshot, patch and resume; T3 layout — given 3 job descriptions and 4 harts, produce assignment + wiring plan (executed against stubs). Score: success, wall-clock, tokens, plan quality notes.

Exit (DESIGN.md §14 M0): agent pokes+runs `hello` purely through verbs; transcript replays to identical UART output; benchmark report committed to `bench/results/`.

### M1 — Gate — **DONE** (`bench/results/M1-exit.md`, 1801/2000 lines at exit)

**Proves:** the real substrate at budget; starts falsification #1 watch (gate growth).

Work items:
1. `gate/`: boot asm (park harts in `wfi`, PMP-lock gate range, M-mode trap vector), 16550 port driver, frame codec, verb dispatch (all eight verbs — DESIGN.md §4), watchdog via CLINT `mtimecmp`, park/IPI via CLINT MSIP, `route` via `mideleg`/`medeleg` + PLIC claim/enable.
2. `harness/rig/gateport.py` backend: same verb API, now over the serial port frames; `hello` event carries memory map + hart count + raw DTB pointer.
3. [Protocol tests](gate/README.md#building-and-testing) cover the
   Python codec, one shared Rust frame and all 29 golden commands on
   the booted gate. Check exact replies and refusals, activation with
   the 112-byte descriptor and all four event kinds. Check linked HELLO
   length, TICK count and servicing IRQ hart separately. Extra synthetic
   frames are codec fixtures. Run `python3 -m unittest tests.test_gate_boot`
   against QEMU and `cargo xtask test` for hosted checks.
4. ~~`recipes/uart-echo`~~ → **`recipes/ecall-reflex`**: QEMU `virt` has one 16550 and the gate's *port* is that UART, so a reflex owning its receive FIFO would eat the operator's own frames. An exception vector is bound instead, which isolates the property better (an echo's rate is bounded by the serial line). Measured at 3.36 M events/s with ~3.7e-06 gate frames per event. `recipes/README.md` names the two proper fixes (goldfish RTC on PLIC 11, or moving the port to a PCI serial the mind enumerates itself).
5. Sovereignty demo: `workloads/hostile-spin` (S-mode, traps masked as far as S-mode can) — watchdog tick still parks it; operator regains the machine; transcript shows the comeback.
6. CI: `tools/kloc` gate budget (< 2 kloc) red/green; the golden frames replayed against the booted gate (not `cargo test` — see item 3); replay smoke test.

Exit: boot→`hello`; echo reflex works with zero gate involvement per interrupt; hostile reflex recovered without QEMU reset; transcripts replay.

### M2 — Service — **DONE** (`bench/results/M2-exit.md`)

**Proves:** reflex-only steady state at competitive performance — falsification #2, #3 first data.

Work items:
1. **DONE:** `harness/devices/virtio_net.py` drives a discovered legacy
   virtio-mmio NIC entirely through verbs. Bidirectional real Ethernet frames and
   round-trip cost are the zero-resident baseline.
2. **DONE (resident transport):** `recipes/virtio-net` is the sole virtqueue/MMIO
   owner and exports bounded sequence-committed Ethernet RX/TX rings.
   `workloads/ether-echo` runs policy on a second hart. The test parks policy
   independently, contains malformed TX before DMA, and wraps both rings across
   32 packets with no gate or mind call. TX currently busy-polls; a wakeup recipe
   is a measured optimization, not a ring redesign.
3. **DONE:** pinned, feature-minimal `smoltcp` 0.13.1 supplies ARP, IPv4,
   and one heapless TCP socket inside `workloads/http`. The installed blob is
   21,688 bytes. A raw-wire test performs ARP, the TCP handshake, and a static
   HTTP 200 with no gate or mind calls in the exchange.
4. **DONE (first shell checkpoint):** `workloads/shell` is a 22,696-byte
   alternate consumer of the proven Ethernet rings. A raw host peer opens TCP
   port 2323, receives `positron> `, executes `id` and `echo`, and receives their
   results with no mind calls in the exchange. It exposes five bounded built-ins
   and creates no gate ABI. This is a native shell, not BusyBox; Linux-ABI
   compatibility remains M3+ cargo.
5. **DONE:** `bench/m2_service.py` performs the end-to-end operator flow:
   parse the DTB, choose and record the physical layout, load both ELFs, fully
   initialize the rings, narrow the PLIC source, and run the NIC owner and HTTP
   in S-mode. The committed run records `satp=0` on both cargo harts.
6. **DONE:** `notes/m2-service/ledger.json` declares network egress
   irreversible and names Ethernet ring v1 as its commit path. The committed
   run reconciles unique TX sequences `0..3` with driver output and the ledger.
7. **DONE:** `bench/linux` builds a freestanding epoll PID 1 and deterministic
   initramfs around a SHA-256-pinned Debian stable RISC-V kernel and its exact
   virtio module closure. `bench/m2_compare.py` uses the same QEMU machine,
   socket NIC, raw client, response bytes, warmup, and 200-request window for
   both guests. POSITRON measured p50/p99 ratios of `1.128×/0.608×`, QEMU CPU
   `1.269×`, and exactly zero operator commands, mind invocations, or mind
   tokens in the window. This is a single TCG run; POSITRON was slower than
   Linux at p50 and in CPU. Repeated matched trials were
   [measured later](bench/results/SPECIALIZATION-v1.md).
8. **DONE:** `tools/inventory` accepts semantic component names only when their
   claimed poke/entry/route/backend evidence exists in the transcript. The M2
   measured and declared inventories agree with no gap.
9. **DONE (candidate initial world):** `interactive` composes the gate,
   `virtio-net`, a separate `terminal-stream` TCP reflex, and a 1.9 KiB
   transport-independent application across four harts. `./positron world
   interactive` installs the declared physical layout through ordinary
   transcribed verbs and gives a person a resident shell. Its live acceptance
   observes drained Ethernet and byte rings, `satp=0` on every cargo hart, no
   surfaced trap, and zero gate commands during interaction. This is a reusable
   starting world, not a new gate ABI. The next serious application target is a
   Doom port: add a bounded pixel/frame contract and immutable WAD region, then
   map doomgeneric's keys/time/frame edge to cargo; do not add display, files,
   allocation, or scheduling to the gate merely to host it.

Exit: **MET.** p50/p99 are within 2× of the Linux baseline; steady-state mind
tokens are zero; inventory =
`{ethernet-ring-v1, http-wiring, uart, virtio-net-reflex}`. Evidence and limits
are published in `bench/results/M2-exit.md`.

### M2.5 — Media contracts — **DONE**

The Doom platform edge is now specified as operator cargo rather than a gate
feature. `protocols/media.md` defines two-slot indexed video and bounded
PCM audio; `harness/media.py` provides the incremental host stream codec and
golden unit tests. `recipes/media-sink` is now the first replaceable consumer:
it validates and drains both rings with bounded drop accounting. The Doom cargo
and `./positron world doom` now exercise the edge: the operator supplies the IWAD,
the application publishes frames and PCM, and the host ANSI presentation
reflex forwards keys while capturing audio. The reflex remains
removable/replaced without changing the gate or Doom engine; smoke acceptance
shows non-zero frame/audio sequences with zero gate commands in the steady-state
loop. A physical display/audio reflex remains future work.

### M3 — Society — **DONE** (`bench/results/M3-exit.md`)

**Proves:** chosen-per-job isolation and autonomous healing — falsification #2 continued, #7 starts (assurance honesty).

Work items:
1. **DONE:** structurally checked `pmpcell` setting over the existing `sysreg`
   verb: one parked/frozen hart + one aligned power-of-two physical range; raw
   PMP writes remain refused; `run` outside the range is refused; CPU accesses
   outside it fault with a preserved context. There is deliberately no
   `recipes/pmp-cell`: PMP is an M-mode mechanism, not installable S-mode cargo.
   No DMA-capable device may be delegated to the cell (DESIGN.md §7 isolation row).
2. Optional wasm/SFI flavor deferred per the standing decision above.
3. **DONE:** the first ordinary job, `workloads/checksum`, runs to an
   independently recomputed result inside a 64 KiB cell with no device, queue,
   vector, page table, or DMA authority. Its transcript, verdict, and per-
   obligation assurance ledger are published in `bench/results/m3-checksum/`
   and `notes/m3-checksum/`. The exit run occupies all four harts with HTTP,
   a separate continuously progressing batch workload, the confined checksum,
   and the NIC owner. The per-obligation society ledger is published in
   `notes/m3-society/`.
4. **DONE:** the reusable executable-corruption healer requires a matching
   immutable RX corpus segment, patches only measured differences, verifies the
   full segment, and resumes the exact frozen context. The live NIC recipe
   recovered to an exact HTTP response in 25.040 ms with zero human intervention.
5. **DONE:** ingestion discipline v1 lives at the harness-wide boundary:
   reader-facing peek, serial, device-tree, and event paths use provenance-labelled
   nonce envelopes; source-level tests prevent a new console/MCP path from
   bypassing it. This is a mitigation, not a claim that prompt injection is solved.

Exit: **MET.** Three workloads ran concurrently; the device-free PMP job was
demonstrably confined; scheduled live NIC-cargo corruption was autonomously
diagnosed, minimally patched, verified, resumed, and serving in 25.040 ms; the
assurance ledger and measured/declarative inventories audited clean. Evidence
and limits are in `bench/results/M3-exit.md`.

### M4 — Judgment — **CLOSED** (LLM clause falsified)

**Proves or kills:** the point of the whole design — falsification #4 in full, #3 strengthened.

Work items:
1. **DONE:** the live scenario driver keeps exact HTTP hot while two
   measured batch residents occupy the remaining harts, then presents an
   arriving numeric work obligation. An arm may wait or temporarily borrow one
   resident's hart; the runner measures progress, maximum pause, exact context
   restoration, HTTP p99/exactness, reconfiguration time, and inventory.
2. **V1 EVIDENCE PUBLISHED:** across three fresh-machine trials per arm, static
   and the frozen M0 keyword scanner score 9/10; numeric `planner0:slack`,
   disclosed hand tuning, and a live tool-less model (reported as Sonnet; no identifier recorded), n = 3 per arm, score 10/10. The model used
   3,559 tokens/$0.020582 and 5.26–6.58 s per decision; planner0 reached identical
   quality in 0.48–2.01 ms at zero token cost. M4 also exposed and fixed hidden
   switching-cost input and the missing independent keepalive while a model
   deliberates. Evidence and invalid-run accounting are in
   `bench/results/M4-progress.md`.
3. **DONE — DIAGNOSIS EVIDENCE PUBLISHED:** `probe-repair` freezes with
   two aligned immutable in-image pointer candidates. Either repair completes;
   only the RAM result distinguishes which one satisfies the per-run numeric
   obligation. The runner tries both against revocable output, clears the
   residue, restores the original frozen register file, and executes the arm's
   final choice. Across 30 fresh machines, the old M0 adjacency and static
   policies score 11/11 on `c0` and 9/11 on `c1`; `planner0:probe`, disclosed
   hand, and the live model (reported as Sonnet; no identifier recorded), n = 3 per arm, score 11/11 throughout. Sonnet uses 58,118 billed/cache
   tokens and $0.061144 for identical quality. Evidence:
   `bench/results/m4-diagnosis-v1/`.
4. **DONE — PARTIAL NO-GO:** the review in `bench/results/M4-exit.md` finds that
   adaptation pays over static policy, but LLM-grade judgment adds nothing over
   small deterministic controls on every credible task so far. Stop expanding
   M4 and withdraw “the OS is a mind” as the reference architecture. Continue
   M5 because transactional world replacement tests independent mechanism
   claims #5/#6; use deterministic construction by default.
5. **CLOSED, NOT RE-POSED FOR A BETTER RESULT.** M0 T3 remains withdrawn because
   a keyword scanner ties the mind. A future external corpus may test latent
   intent, but this milestone will not invent a friendlier semantic task after
   its promised go/no-go.
6. **POST-EXIT SOVEREIGNTY PROBE PUBLISHED:** a local 1.5B model woke on a real
   `probe-repair` trap, exercised `run` authority four times, crossed a forced
   agent-process replacement with the QEMU world intact, and retained a valid
   hash-chained journal and gate transcript. It failed the task. The
   [reported 9/9](bench/results/LOCAL-AGENT-v0.md) requires
   stronger independent checks.
   The negative M4 judgment result stands.

Exit: **MET, CENTRAL HYPOTHESIS WEAKENED.** Reconfiguration stayed below 60 s
and met or beat static quality; the review commits the negative LLM result and
the operator-cascade revision.

### M5 — Become — **CLOSED** (QEMU reference transitions)

**Proves:** transactional self-replacement — falsification #5, #6 (virtio case), #1 (v2 budget).

Work items:
1. **LANDED — TRANSACTIONAL TRANSITION ENGINE:** Gate v2 transition engine
   (DESIGN.md §10): `prepare/activate/ack/finalize`, generation state machine,
   structural validation (gate-range untouchability, exclusive ownership, fresh
   generation, whole-cell SHA-256), predecessor freeze, deadline rollback. The
   RISC-V gate now performs that sequence for one PMP-confined successor hart:
   it snapshots every predecessor context, enters the candidate with a fixed
   register ABI, distinguishes acknowledgement from finalization, and restores
   exact predecessor progress on timeout. Ordinary mutating verbs are fenced
   throughout provisional and acknowledged phases; descriptor v1/v2/v3
   transitions refuse direct routes because neither wire form carries them.
   Local activation now proves its CPU-memory
   handoff from the caller's exact recovery/successor PMP partition and refuses
   any overlapping live hart authority. External activation remains an
   operator workshop path with ledger-supplied staging ownership. The old
   four-state sketch was inconsistent with separate `ack` and `finalize`;
   `formal/Positron/Transition.lean` now gives the executable five-phase
   reference. Lean proves its transition invariant, phase-consistent exclusive
   authority, structural validation before provisional authority, independently
   fenced external effects, durable counter monotonicity, and exact rollback
   behavior. Gate budget: total < 4 kloc, CI-enforced.
2. **LANDED — V1 WIRE FORM AND OPERATOR SURFACE:** `harness/become.py` defines a fixed
   96-byte, generation-specific successor descriptor and a self-checking opaque
   continuation capsule directory for obligations, pending events, device
   continuations, a versioned ledger, and shared immutable references. V1 is
   deliberately one PMP-confined successor hart with one hashed cell; widening
   to multi-hart regions happens only after the transition core is live. The
   protocol, CLI, MCP surface, transcripts, replay, golden frames, and live gate
   all expose the same twelve-verb interface. Descriptor v2 is the compatible
   104-byte extension: one optional checked, non-executable I/O cell, with no
   device identity or driver semantics in the gate. It is validated at
   activation but withheld until a generation-bound successor-local
   acknowledgement. Descriptor v3 is the
   112-byte extension: one additional checked, non-executable shared cell whose
   authority moves with the world while its bytes remain outside rollbackable
   RAM. Live tests transfer both locally and audit the installed PMP layout.
3. **LANDED — FIRST LOCAL CONSTRUCTOR AND OWNERSHIP HANDOFF:** one narrowly recognized S-mode
   `ecall` now invokes the same prepared-capability/descriptor transition
   mechanism without the external port; every ordinary `ecall` still freezes.
   `workloads/constructor0` is the deterministic local builder for the fixed v1
   layout: it clears and fills a physically separate cell, assembles the
   continuation capsule, SHA-256 seals the complete image, writes the
   descriptor, and consumes the prepared capability through `become`. The
   constructor's PMP cell is exactly split into a recovery child containing its
   pc, stack, and descriptor and a successor child containing staging; all other
   live hart cells must be disjoint. Live tests verify construction,
   finalization, rollback with the recovery cell intact, and refusal while an
   overlapping unconfined hart is live. This is self-construction, not yet
   general world composition.
4. **LANDED — UNIQUENESS, PHYSICAL MAPPING, AND EFFECT FENCE:** live tests
   prove bad successor (no ack) → rollback,
   replayed descriptor → refused, superseded capability → refused,
   double-activate → refused, capsule byte integrity, and a carried commit
   sequence floor. Lean now proves that any two accepted commits have strictly
   increasing sequences across arbitrary accepted intervening steps, including
   timeout rollback. Descriptor v3 now maps trusted cargo's semantic rings into
   one physical shared cell that is not copied or restored on rollback; a live
   provisional successor writes it and recovery observes the same bytes.
   This closes accidental copy rewind. The gate now also withholds descriptor
   I/O PMP authority throughout `Provisional`; `PXACKNOW` installs it on the
   calling successor hart while atomically ending rollback. Lean proves
   `provisional_cannot_commit`, and a live attempted MMIO load faults with
   `pmpio == 0`.
5. **W5 TRANSITION, COMMIT, AND SOVEREIGNTY PROOFS LANDED:** the executable Lean transition
   state machine, transition-safety theorem, rollback counter preservation, and
   commit-uniqueness theorem are in `formal/Positron/Transition.lean`.
   `formal/Positron/Sovereignty.lean` makes the gate's protected memory,
   M-mode timer/trap vector, and operator port independent reserves, proves that
   accepted transition steps preserve them, and proves an actuator opportunity
   within one watchdog period under the explicit platform premise that physical
   time advances and the reserved interrupt is delivered. The live rollback
   test observes a heartbeat while a provisional successor remains fenced.
6. **LANDED — FIRST END-TO-END DEVICE TRANSITION:** Descriptor v3 records one
   exact MMIO range and transfers one shared-state range while denying
   predecessor RAM.
   The resident virtio-net
   owner disables interrupts, drains a stopped TX producer and every device TX
   completion, resets the legacy device to a measured no-DMA boundary, performs
   a final RX harvest, and publishes a CRC-covered semantic continuation.
   `workloads/constructor-net` carries that exact record as capsule payload,
   assembles and seals a distinct 128 KiB successor, and invokes local
   `become`. The confined successor validates the record and physical ring
   cursors without MMIO, locally acknowledges to receive the withheld device
   range, then validates device identity, rebuilds implementation-specific
   virtqueues, and exchanges traffic on the unchanged 64-bit sequences. Five
   consecutive fresh-machine runs passed. The predecessor's direct route is
   explicitly withdrawn; the successor polls because its one I/O cell cannot
   also reach the separate PLIC claim page.
7. **LANDED — M5 CLOSED:** the provisional external-effect fence supplies the
   concrete enforcement required by the uniqueness theorem without teaching
   the gate application sequence formats. Guest-clocked mechanism measurements
   are published: 30/30 successful 64 KiB handoffs at
   1.583 ms p50 / 2.699 ms maximum of 30 (reported as p99), and 100/100 forced rollbacks at 6.912 ms p50 /
   8.194 ms p99 including a 5 ms deadline. A later descriptor may transfer a
   bounded generic route plus its separate I/O authority atomically; M5 does not
   smuggle PLIC access into the current one-cell descriptor merely to restore
   the fast path.

Exit (DESIGN.md §14 M5): successor entered and finalized with capsule intact; bad successor rolls back; no duplicated authority; budgets green.

Current gate: **3600/4000**, now counting the 40-line linker script. M5 exit is met on the QEMU `virt` reference
platform: the local constructor builds and enters one fixed-layout successor
with exact CPU-memory ownership, the virtio-net owner crosses a tested
reset-safe continuation boundary, bad successors roll back, and provisional
cargo has no descriptor MMIO authority. The successor resumes by polling rather
than inheriting the predecessor's direct route. Commit uniqueness and
provisional effect exclusion are proved in the executable model; shared cargo
has one physical non-rewinding mapping. The sovereignty theorem is connected to
named gate mechanisms and a live provisional-heartbeat/rollback test.
Revision 5 narrows the CPU grants, bounds interrupt service and checks the
replaced hart's supervisor registers during rollback in QEMU.
[The platform contract](gate/PLATFORM.md) still depends on actual RAM
decoding and returning hardware accesses. The model assumes progress of
the clock and delivery of the timer. Physical hardware, general DMA
confinement and interrupt-route transfer remain M6 work.

### M6 — Metal — **IN PROGRESS** (physical RV64 hello pending)

**Proves:** the model survives real hardware — falsification #6 in full.

Work items (target per standing decision at M5 exit):
1. **IN PROGRESS — PHYSICAL RV64 PORT:** retain the proved RISC-V mechanism
   for the BeagleV-Fire milestone. `gate/PLATFORM.md` now makes the boot privilege, reset ABI,
   PMP capacity, port, timer/IPI, PLIC, RAM, firmware, and cold-boot acceptance
   contract explicit. QEMU-specific runtime geometry has been concentrated in
   `platform.rs`; the compiled gate image is byte-for-byte unchanged.
   BeagleV-Fire is now selected from a pinned-source audit: HSS can enter a
   `skip-opensbi` payload in M-mode, but the separate E51 monitor remains an
   explicit TCB dependency. The isolated U54 profile and deterministic
   four-hart HSS payload now build and inspect correctly. The standard-library
   physical tty backend speaks the existing framed verb protocol and listens
   before reset without pretending to control an unwired reset line; first
   receive a cold physical `hello`, then reduce that root. The boot-media path
   validates the exact GPT partition HSS consumes and produces a separate,
   hashed image while refusing devices and HSS's unsafe LBA-0 fallback.
2. Per-master IOPMP as the DMA delegation mechanism; install and read back a
   GEM Ethernet DMA cell, then delegate the device to an untrusted partition
   and prove an out-of-cell DMA attempt is denied. This is protection rather
   than address translation, which is sufficient and smaller for POSITRON's flat
   physical namespace. A pinned, operator-side raw-register probe now provides
   fail-closed disable/stage/enable/readback ordering without adding a gate
   interface prematurely. The first physical write instrument can exercise one
   disabled GEM0 entry and restore the exact full snapshot without granting
   access; direct silicon must resolve the vendor status-bit discrepancy and
   validate denial before the trusted representation is chosen.
3. Move that device across a world transition without duplicated authority; document per-device quiescence machinery honestly (falsification #6 evidence either way).
4. Platform-reality appendix: what implicit state (APIC/MTRR/firmware) had to be confronted and where it lives — none of it in the gate's decision surface (checklist §9 audit).

Exit: DESIGN.md §14 M6; pre-embodiment falsification review across criteria #1–#7.

### Parallel x86-64 bring-up

The [USB loader and gate probe](gate/x86/README.md) boot under TCG and KVM.
The [recorded trials](bench/results/X86-BOOT.md) test two modes with one
binary. The [operator image](gate/x86/OPERATOR.md) continues from those
checks into a control loop. [Virtual keyboard, hosted relay and radio
input trials](bench/results/X86-LINK.md) passed. The prepared SanDisk is
now UEFI-only. After [Ubuntu removal](bench/results/X86-BLE.md#ubuntu-removal),
a copy booted the Bluetooth and keyboard image under both KVM and TCG.
The [writable disk
trial](bench/results/X86-LINK.md#writable-disk-check) observed zero disk
writes under KVM and TCG. [ThinkPad USB run](bench/results/X86-LINK.md#thinkpad-usb-run) passed the keyboard and recovery sequence, observed once and transcribed by hand from screen photos that are not archived; no binary hash.

| Work | Next evidence |
|---|---|
| Physical boot | Repeat the keyboard run with the system firmware revision and boot image hash recorded. |
| Live x86 changes | [Two-host function replacement](bench/results/X86-LIVE.md) passed on hosted KVM and TCG. [ThinkPad function replacement](bench/results/X86-LIVE.md#thinkpad-function-replacement) passed with two inputs per function, observed once from screen photos. Physical rejection of an invalid replacement remains untested. |
| Direct cable | The [USB-C test](bench/results/X86-LIVE.md#direct-cable) reached device mode without enumeration. Establish a bidirectional host-side transfer with verified port routing and a supported cable before depending on a native driver. |
| Operator | [Two-host reconnect and stale-command checks passed](bench/results/X86-LINK.md#two-computer-rehearsal) through a direct Tailscale connection to the hosted relay. Repeat with a native transport when ready. |
| Operator continuity | [Windows launcher checks](bench/results/X86-LINK.md#windows-continuation) passed. A Windows Codex chat guided the physical run from screen photos. Chat transfer remains untested. |
| Hardware in QEMU | The Intel function has its own IOMMU group and advertises a function reset. Prepare a local recovery path or independent network connection before testing exclusive device assignment. Validate reset, Linux recovery and guest access on hardware. |
| Direct Bluetooth | [Physical program replacement](bench/results/X86-BLE.md#predator-over-bluetooth), [QR](bench/results/X86-BLE.md#physical-qr-scan), [audible](bench/results/X86-BLE.md#audio-pairing) and [ultrasonic pairing](bench/results/X86-BLE.md#physical-reception) worked on the Predator. Follow the [remote experiment plan](#remote-experiments-on-the-predator). The ThinkPad target and physical cold-start recovery remain open. |
| Native Wi-Fi | [Predator 8086:A370](bench/WIFI.md#predator-bring-up) answered register reads. The ThinkPad reported 8086:7E40. [Page retirement and reuse](bench/WIFI.md#retiring-a-page-in-qemu) passed in QEMU only. On the Predator's remapper the radio's page was [retired and reused](bench/WIFI.md#retiring-the-radios-page-on-the-predator) after a refused read. Every probe was a read. The radio then ran its INIT firmware inside seven pages and [answered ALIVE](bench/WIFI.md#the-firmwares-alive-message). The firmware stop was acknowledged twice. The firmware [answered one read-only command](bench/WIFI.md#the-first-command), and the remapper refused its write to a read-only page in an earlier build. [Calibration and runtime setup](bench/WIFI.md#applying-calibration) passed on the USB dashboard. [Direct association](bench/WIFI.md#direct-association) passed. The [authorization trial](bench/WIFI.md#wpa2-authorization) passed twice after restart. The [linked transfers](bench/WIFI.md#eight-objects-on-one-association) returned eight 16 KiB objects intact on one association. The [USB station](bench/results/WIFI-INIT.md#usb-station-on-the-predator) processed local input during a 1,537-object session. The [handbook](bench/results/WIFI-INIT.md#one-handbook-one-receipt) passed five 1 MiB deliveries including one Bluetooth receipt recovery. The [library](bench/WIFI.md#several-guides-on-one-association) served 64 guides on each of two associations and resumed after a minute idle in two other runs. Check input and recovery during a physical link failure. |
| Containment | Exercise multiple cores, independent timer recovery and device ownership. Account for firmware and DMA before admitting untrusted workloads. |
| User environment | Add an x86-64 relay and syscall path before attempting native BusyBox. The existing Unix supervisor still assumes RV64. |

An internal installation remains deferred. The interactive probe still
has no persistent boot policy or everyday recovery mechanism.

#### Remote experiments on the Predator

**Goal.** Leave the SanDisk in the Predator. After one local boot and
pairing, the ThinkPad should be able to inspect the target, change a
program, measure the result, recover from a bad experiment and repeat.
Count the physical interventions each run needs, including USB moves,
reboots, pairing and manual recovery.

**Report dispatch.** [PAD2](bench/results/X86-BLE.md#sequenced-touch-reports)
passed the KVM and TCG touch trials. Keep the v0.13.4 receiver pinned
for recovery. A [separate signed desktop](bench/results/GANGLION.md#when-a-true-report-is-old)
passed all four guest boots and distinguished old selections from fresh
ones. [Interrupted Wi-Fi reports](bench/results/GANGLION.md#when-the-reply-outlives-the-driver)
recovered after the loader had already stopped in all 16 guest cases.
The caller now checks the active program. Exercise the same distinction
during a working radio transfer and check its shutdown independently.
The preview has no physical release entry.

**Boot maintenance.** [v0.13.4](bench/BOOT-CYCLE.md) arrived over
Bluetooth with the SanDisk in the Predator. The operator wrote and
verified the inactive slot, selected the same stick for one firmware
boot, restarted, reconnected and confirmed the new image. This cycle
needed no stick move, keypress or manual pairing. The first combined
firmware restart stalled and required a manual power cycle. The revised
sequence uses a separately verified selection and ACPI reset. Test
power interruption with disposable media. Preserve a working fallback
when changing the notebook, receiver or USB controller layout.

**Earlier runs.** The [original hardware run](bench/results/X86-BLE.md#predator-over-bluetooth)
loaded and replaced programs, retained a result over reconnect and accepted
local typing. On the [continuous F3 build](bench/results/X86-BLE.md#physical-reception)
the user reported no clicks. After two missed frames we changed only the
ThinkPad receiver, paired and verified three connections on the same boot.
The [operator procedure](gate/x86/ble/README.md#audio-pairing) keeps a
verified session private on the operator. F2 and reboot invalidate it.
Use [Bluetooth pairing](gate/x86/touch/README.md#pair-on-the-dashboard)
by default on a provisioned dashboard built with the new receiver.
Retain F2 for deliberate recovery. The ordinary BLE image also has QR.

**Where control stops.** The remote [program machine](gate/x86/ble/README.md#programming-model)
can replace 4 KiB of checked code, retain 64 KiB of data and inspect selected
PCI identity words. The keyboard pad stays private. The EFI loader, interpreter,
USB and radio drivers share privilege. They start the link after UEFI boot
services end. The original Bluetooth image has no independent recovery
path or storage writer. The newer dashboard restores boot images only. A radio failure before advertising can still
require someone at the machine.

**Step 1 passed twice on one Predator boot.** The [remote trial](bench/results/X86-BLE.md#remote-program-replacement)
confirmed the original probe still ran after a rejected install, replaced
it with the sum program and restored the five test bytes. The repeat took
about 25 seconds including discovery, reconnect and a persistent on-screen
report. Neither trial required moving the USB, rebooting or pairing again.

**Step 2 passed in QEMU.** The [control map and diagnostics](bench/results/X86-BLE.md#control-map-and-diagnostics)
separate the current link state, hardware access and last experiment result.
The user confirmed the map beside the report on the running Predator.
Three read-only samples left NEXT unchanged. The additional diagnostic
record ran on eight virtual boots and on the updated Predator in step 4.

**Step 3 passed for VM programs in QEMU.** The [RAM trial](bench/results/X86-BLE.md#recoverable-ram-replacement)
kept the old program and data intact across 11 failure cases on each of
six boots. Two consecutive replacements succeeded on each boot. A fresh
operator identified the active version. The loader retains the keyboard,
timekeeping, screen, radio and all USB DMA. Replacing native drivers or
recovering a failed loader remains open.

**Step 4 passed on one Predator boot with an operational radio.**
The [version 2 SanDisk](bench/results/X86-BLE.md#version-2-sandisk) retained
the previous Bluetooth and numeric loaders. All 97 files passed readback.
The [physical trial](bench/results/X86-BLE.md#predator-ram-trial) preserved
91 after a looping candidate and a disconnected trial. Two more programs
then committed consecutively, handed off 21 and returned 42. Nine
connections used one F3 pairing. No further USB move or reboot was needed.

**Using that session.** The [live shell](gate/x86/ble/README.md#live-shell)
replaced the halted handoff program on the same boot. The ThinkPad
verified the new program after reconnect. The user saw T 42 and P 56.
One remote request, one rule installation and one local answer were
recorded. The remote service time was 1.71 seconds for that one request.
A deterministic controller handles submitted lines and installs
reusable operations in Predator RAM, including functions defined at the
prompt. The [disconnected test](bench/results/X86-BLE.md#live-shell)
ran on four virtual boots. Next, check which operations people actually
repeat and measure the delay from Enter to the next prompt. Keep the
controller independent of model response time. Preserve an active
prompt and learned rules when changing controller behavior.

**Controller display.** The [updated stick](bench/results/X86-BLE.md#controller-display-and-local-recovery)
booted on the Predator and paired on a second F3 listening window.
The controller supplies the theme and can draw across the display below
the input and link strip. A host test found zero writes on unchanged
polls. The user confirmed the flicker was gone and pointed out that the
first layout kept the narrow pad. The [full-width program](bench/results/X86-BLE.md#full-width-terminal)
now draws the text itself. The Predator reported 960 by 524 usable
logical pixels, enough for 77 columns by 21 rows. A scripted run on
the same boot verified a correction, an 80-byte submission and recall.
QEMU tested local takeover during keyboard input and a pending
trial. Check Ctrl+Alt+Del on hardware when the session can be revoked.

**Live native runtime.** The [touchpad experiment](gate/x86/touch/README.md)
uses a separate receiver. Both [virtual runs](bench/results/X86-BLE.md#native-touchpad-and-live-releases)
replaced the pointing-device runtime without rebooting. The [physical Predator](bench/results/X86-BLE.md#physical-driver-and-dedicated-dashboard)
accepted generations 2–7 in RAM on one boot. Waking the controller and
assigning its registers exposed a Synaptics pad. The owner saw motion
and a green click indicator in generation 6, then the dashboard and a
stop on lift in generation 7. [Generation 8](bench/results/X86-BLE.md#resident-text-and-performance)
retains text and a performance view locally. The Predator acknowledged
a next-step update in 179 ms. [Generation 9](bench/results/X86-BLE.md#one-shot-wired-mouse)
drove a wired USB mouse on its first execution. Motion and press were
visible. [Generation 10](bench/results/X86-BLE.md#cached-views-and-precision-input)
released and restarted the wired mouse across a live update. The first
timed return to the map took 6.2 ms. The pad registered 15 taps and
22 physical presses. This runtime passed the [supervisor test](#resident-controller).
[Generation 11](bench/results/X86-BLE.md#interactive-map-and-panel-sleep)
added local traces and backlight control. [Generation 12](bench/results/X86-BLE.md#dashboard-and-local-typing)
added a local return from typing. Wake the panel before replacing
either runtime. The [port snapshot](bench/results/X86-BLE.md#missed-wired-mouse-on-the-station)
found the Logitech's port connected but disabled. The [V13.1 USB
dashboard](bench/results/DISPLAYS.md#v131-desktop-on-usb) starts the
mouse independently of the touchpad and keeps input counters on the
selected device. The [Predator check](bench/results/X86-BLE.md#desktop-pointer-and-input-check)
confirmed both inputs and same-socket reconnection. The [V13.2
receiver](bench/results/DISPLAYS.md#v132-usb-sockets) searches all direct
sockets for a single low-speed candidate. The owner confirmed that
the [Logitech worked in all four sockets](bench/results/X86-BLE.md#moving-the-logitech-between-sockets),
including USB-C. The [USB update](bench/BOOT-CYCLE.md) temporarily
reused the second controller slot and restored the mouse with the
SanDisk left in place. Reinsertion during maintenance remains untested.
Repeat the Wi-Fi workload with the notebook.
The CPU advertises performance counters. Reading event counts and
recovering from a failed counter access remain open. Keep the radio,
verifier and local takeover fixed for these trials.
Hardware fault containment and replacing the USB selector remotely remain open.

**Link performance.** [The current terminal](bench/results/X86-BLE.md#physical-bluetooth-throughput-and-latency)
installed at 101 useful bytes/s. A [live timing change](bench/results/X86-BLE.md#shorter-connection-interval)
reduced median poll time from 523 ms to 178 ms without a reboot. The
[next loader](bench/results/X86-BLE.md#fewer-bluetooth-round-trips) requests the
interval after authentication, queues fragments and combines a reply with
one run. Check whether the central accepts this on each reconnect. Compare
the same 3,156 code bytes and 2,216 asset bytes on hardware. Record retries,
negotiated mode, install rate and Enter to display separately from service time.

**Predator drivers.** The [read-only inventory](bench/results/X86-BLE.md#predator-driver-inventory)
returned to generation 12 on the Predator and in both emulators.
It found 23 PCI functions on the laptop, including discrete graphics,
a second USB controller, two audio functions and wired Ethernet.
Battery method names and a DMAR table are discovery evidence only.

**Direct Wi-Fi.** Both [firmware inputs](bench/results/X86-BLE.md#direct-wireless-datagrams)
passed offline checks. The [isolated sequencer](bench/WIFI.md) reconstructed
548,520 bytes, stopped on all 149 simulated timeouts and parsed synthetic
ALIVE messages. [On the Predator](bench/WIFI.md#predator-bring-up) the
signed cache recovered two blocks after a reconnect and verified all 47.
In the first attempt the ThinkPad lost the temporary 2.4 GHz group
before a client could join.
Both QEMU runs trapped a write past the mapped page and observed a legal
write after rollback. A successor then waited for the device, cleared
and flushed the mapping, probed and reused the page in both guests.
The [Predator's shared unit](bench/WIFI.md#placing-every-function) covers
22 functions, including the USB controller with a 128 KiB firmware
reservation. Bluetooth reconnected after the survey with generation 12
intact. A later program [turned translation on](bench/WIFI.md#translation-on-the-predator)
for that unit and Bluetooth kept working. The radio's page was then
[retired and reused](bench/WIFI.md#retiring-the-radios-page-on-the-predator)
there. The physical radio then loaded its INIT image and
[answered ALIVE](bench/WIFI.md#the-firmwares-alive-message) on two
recorded runs. A third left out one register write on purpose and
read the firmware's error instead. The shutdown was verified and the
firmware [answered one read-only command](bench/WIFI.md#the-first-command).
A later USB boot repeated the read, completed INIT and applied
calibration to the runtime firmware. The Predator [associated directly with the ThinkPad](bench/WIFI.md#direct-association).
After restart, the Predator reported all 11 calibration records and a
stop acknowledgement in one reply. The ThinkPad opened the data port
for the Predator twice. The [direct link](bench/results/WIFI-INIT.md#application-delivery)
then carried a fresh challenge and a generated object. The [eight-object
test](bench/results/WIFI-INIT.md#eight-objects-on-one-association) kept
the connection through multiple verified round trips. The
[resident station](bench/WIFI.md#resident-station) accepts separate
requests alongside the dashboard. The [handbook](bench/results/WIFI-INIT.md#one-handbook-one-receipt)
uses one receipt per archive. The [library](bench/WIFI.md#several-guides-on-one-association)
reuses one slot for successive archives. Resolve recovery after
station shutdown before admitting operations with lasting effects.
Defer general networking.

**Next hardware checks.** The restart established a clean state on a new
boot. Shutdown on the interrupted boot remains unknown. Repeat from a
verified power-off and record the firmware selection and USB retries.
Test the ThinkPad as a target with a second operator when available.

**Proposed order for the x86 experiment**

| Step | Work | Evidence to advance |
|---|---|---|
| 1. Remote program replacement, demonstrated | [Probe, reject, replace, reconnect and display](bench/results/X86-BLE.md#remote-program-replacement) | Two trials, no automatic retries or local recovery. The user confirmed the first report on the local pad. |
| 2. Observe failures, modeled | [Read-only monitor and hardware map](gate/x86/ble/README.md#monitor-the-target) | KVM and TCG distinguished a program fault, a dropped reply and recovered radio errors. A fresh operator verified the last receipt. A failed radio still needs local diagnosis. |
| 3. Try replaceable code in RAM, modeled | [Two VM instances and a confirmed startup slice](bench/results/X86-BLE.md#recoverable-ram-replacement) | Both accelerators recovered from interrupted, corrupt and looping candidates, link loss and timeout. Local typing and F2 worked. The separate [ring 3 tests](bench/results/X86-BOOT.md) passed on both accelerators. |
| 4. Test the supervisor on hardware, Predator passed | The ThinkPad target and physical cold recovery remain open. | Two successive replacements and one failed replacement recover without moving the stick. Separately record cold and warm starts, including whether [00200504 recovery](bench/results/X86-BLE.md#bulk-receive-recovery) actually ran. |
| 5. Decide what needs to persist | If experiments can be resent after boot, leave the boot medium unchanged. For persistent updates, first design a separately authorized, verified inactive image on removable media with a known-good boot choice and automatic fallback. | Before a physical write, show on a disposable disk that interruption at every commit boundary, a bad image and a failed reconnect all boot a working version. Verify the selected disk and exclude internal drives. |

The [automatic pairing build](bench/results/x86-ble/automatic/manifest.json)
used 1,982 of the 2,000 Stage I lines. The current ordinary BLE image
uses 1,990. Its [version 3 trial](bench/results/X86-BLE.md#separate-observation-and-confirmation)
separates monitoring from confirmation in both guests. The
[automatic pairing checks](bench/results/X86-BLE.md#automatic-ultrasonic-pairing)
cover acquisition, local typing and silence after authentication or takeover.
The Predator paired on the second listening window and reconnected with
the saved key. Measure first-window success across boots and positions.
Further growth needs a smaller trusted implementation or a change in where functionality lives. A RAM
replacement does not change the next boot. A driver that owns the only
control link needs independent recovery before it can be exchanged safely.
Keep that question separate from the application loop. Prioritize
diagnostics and recovery ahead of additional hardware families
and internal installation.

### Compatibility and operator integration

Use an [ordinary working session](worlds/unix/README.md) as an independent
client of resource changes. A command line belongs to the guest's shell.
The mechanism sees register files, open descriptions, byte streams and
capabilities. Keep the mechanism independent of particular commands and
benchmark names. The blind trial explicitly lets the decision maker infer
intent from terminal interaction.

| Work | Integration owner | Evidence needed before handing off |
|---|---|---|
| **Available** — [MS-DOS PC](worlds/dos/README.md) | External DOSBox-X hardware and a POSITRON drive on hart 1 | [Boot, save and reboot check](bench/results/DOS-v0.md). The guest serves disk reads and grants writes. The host supplies x86 execution, persistent bytes and offline imports. Compatibility with user-selected titles remains open. |
| **Experiment** — [DOS improvisation](worlds/dos/LIVE.md) | Instinct can commit an opening or whole result. Operator continues the request and follows subsequent behavior. | [Scripted handoff and repair](bench/results/DOS-IMPROVISATION.md) with live DOS file creation, revision matching and window checks. Open questions include actual model latency and coverage of unseen behavior. |
| **Experiment** — [Changing a running program](worlds/dos/EVOLVE.md) | Cooperative DOS programs publish state and available actions. A controller can teach from examples or supply a native RV64 decision on hart 3. | [In-place repair, transfer, assisted play and external AI intervention](bench/results/DOS-EVOLVE.md). Next, test a previously unseen interface and an independently stated mission. Count unnecessary interventions, missed opportunities, harmful overrides and whether the observer notices them. Arbitrary x86 programs remain outside the demonstrated boundary. |
| **Experiment** — [Runtime synthesis](bench/results/SYNTHESIS.md) | Generate native cache and decision functions on hart 1. Compare against 16 fixed profiles, matched controls and a static plan given the full trace. | Three complete comparisons and a recorded timeout. Next use blind third-party traces, charge CPU and enforce a client tail budget. |
| **Investigation** — [Portability](PORTABILITY.md) | Measure function portability separately from local authority and coordinated placement. | RV32 execution, four local MPI ranks and simulated quantum feed-forward. Next test a persistent generation through a node restart, a physical sensor update and two-host communication costs. |
| **Experiment** — [Live optimization](worlds/dos/OPTIMIZE.md) | Tune decisions, waits and resident storage from current traffic, with an optional asynchronous AI proposal. | [Two one-boot comparisons and two DOS trials](bench/results/OPTIMIZE.md). The synthesis experiment extends the fixed comparison. Blind traffic and independent CPU accounting remain open. |
| **Experiment** — [DOS control discovery](worlds/dos/DISCOVERY.md) | Find a repeated BIOS poll, identify movement effects and bind two words to screen observations. Then narrow observation to those words. | [Two unchanged COM programs](bench/results/DOS-DISCOVERY.md) with different layouts and a supplied visual goal. Next test a program with ambiguous, changing representations and measure when the controller correctly declines to act. |
| **Available** — short local session | `workloads/user-relay` and `harness/worlds/unix` | RV64 shell and independently built ELF run on POSITRON. Compare file identity, pipeline output and child status across one and three execution harts. See `tests/test_unix_world.py`. |
| **Available** — try alternate behavior live | [Unix control endpoint](harness/worlds/unix/control.py) | A separate controller can select a trusted provider using only miss counts and advertised capabilities. Check new syscall behavior, placement, descriptor continuity, stale decisions and expiry. |
| **Available** — invent behavior during service | [Worker](bench/operator/unix_worker.py) and [RV64 workshop](harness/worlds/unix/workshop.py) | Answer a single call or upload a program after login. Preview and try it, including placement changes. Exercise independent guest calls, owner guards, reused addresses, invalid grants, expired decisions and infinite loops. |
| **First blind trial completed** — [Optimistic Fulfillment](worlds/unix/OPTIMISTIC.md) | Client and external operator | [Partial success](bench/results/OPTIMISTIC-v0.md). New behavior worked in-session. Login, long holds, an incompatible library and missing system views exposed the operator. Next, measure first useful output and follow-up consistency on another undisclosed task. |
| **Next** — measure model judgment and latency | E0 supervisor and independent client | Give the model and a scripted worker the same mission, exceptions and telemetry. Vary the response deadline. Compare immediate answers, new programs and delegation on unseen clients. Report late decisions, time to install, repeat latency and client-visible errors. Feed client observations back before promotion. The optional Astra adapter has only been tested offline. |
| **After E1** — replace the decision worker | E1 supervisor | Interrupt after a settings change with a pipe active and a file unlinked but still open. The successor verifies the effect without reissuing client work. Keep provider state live. |
| **Unix prototype** — [durable home](bench/results/DURABLE.md) | Local SQLite and independent boot receipts | Exercise power loss and alternate storage. E2 record-service persistence is tested in emulation. |
| **After E3** — replace the whole provider process | World transition mechanism and E4 supervisor | Transfer task frames, mappings, descriptor aliasing, pipe bytes, terminal state and in-flight effects. Revoke the old writer. Then move the syscall path inside and measure the remaining host dependence. |

The Unix session can ship independently of E0. E0's TCP experiment still
measures cognitive oversight. A working control channel or a successful
scripted trial earns no credit for AI judgment, durable storage or disconnected
operation. Track the separate [improvisation experiment](DESIGN.md#58-when-should-the-operator-improvise)
alongside E0.

### Observing an operating machine

- [x] The [browser inspector](harness/dashboard/README.md) follows live port
  transcripts and reconstructs a recorded state at a selected command, trap
  or message. It links device discovery to interrupt routing, tracks CPU
  grants, and accepts controller messages and structured state snapshots.
- [x] Demonstrate a live Exchange handoff from the browser. Observe a Unix
  provider from a second process, including task placement, provider revisions
  and pending fulfillment. Opening a view issues no guest commands.

These views present the evidence recorded by the operator. E0 still needs
an independent client witness. A green counter or a controller's claim of
success alone cannot establish that a person received the intended behavior.
The [experiment index](bench/results/EXPERIMENTS.md) lists the checks available
for each world.

### Memory sharing under a continuing contract

- [x] [Exchange](bench/results/EXCHANGE-v0.md) demonstrates cooperative
  sharing, physical revocation, guest-checked schedules, two live external
  code interventions and unattended reuse. The measurements are specific
  to a declared data transformation. The Unix world retains its own paging.
- [ ] Next, use independent producer and consumer binaries with observable
  stream semantics. Include a writer that reuses its buffer immediately
  after returning from a write and a slow reader that retains unread bytes.
  Compare against a copying reference on unseen inputs. Check byte order,
  short writes, backpressure, EOF and peak storage. Require evidence of
  a real release before counting memory as saved. Allow an ordinary copy
  whenever the current mechanism cannot establish the lifetime.
- [ ] Record the time until a new solution becomes useful, the longest
  service gap and the cost of retaining it. Include an unchanged workload
  where no AI intervention is expected and an unseen workload where the
  existing mechanisms cannot meet the contract.

### External operator track

**Coordination.** The [first measurement](bench/results/CONTINUITY.md)
uses the RV64 record service. Keep the following responsibilities separate
when extending it.

| Responsibility | Delivered | Remaining acceptance test |
|---|---|---|
| Owner | [Goal, permitted sources, thresholds, coverage and scope](contracts/README.md) | State a new goal before selecting a checker. Measure gaps and evidence delay as well as individual calls. |
| History contracts | [Pinned Unix image trial](bench/results/HISTORY.md), correlated duties, conditional authority and [live owner access](bench/results/OWNER-ACCESS.md) | Measure attempts that never reach the supervisor. Define owner revocation and test independent recovery authority. |
| Witness | Ordered client receipts, timed samples and a disposable DOS rehearsal | Challenge the checker on an unseen failure and vary initial state. Count false positives and unobserved intervals. |
| Supervisor | Durable intent, generation checks, readback, controller replacement and replay preflight | Interrupt the actual supervisor during a device change. Reconcile from an independent receiver without repeating a committed effect. |
| Worker | Fallible scripted choice, inherited pending change, optional model adapter | Give the worker a blind incident and a no-change case. Measure unnecessary interventions and recovery cost relative to a fixed policy. |
| Evaluator | Offline regrading and negative tests for lost writes, wrong events, altered verdicts and timings | Explain the earlier isolated one-second stall with phase timings. Distinguish scheduling gaps from operator overhead. |

**Scope of the initial contract system.** The Unix launcher can enforce an
pinned image grant or supervise the lifetime of a shared Unix world.
Owner access now has independent client receipts, an explicit response
budget and negative tests for lost confirmation and changed identity.
The live experiment covers re-entry with host authority, file lifetime
and competition between local clients. Ordinary login failures remain
a modeled case. The inspection example still runs on supplied facts.

The [durable home trial](bench/results/DURABLE.md) kills a live Unix
supervisor during a command and recovers on a fresh boot. Keep its
commit boundary separate from service availability. Test a blocked
provider, a full host disk and a separately administered standby next.
A backup branch still requires a trusted copy and explicit provisioning.

The distributed and hardware extensions remain deferred. The narrower
service trials leave the TCP experiment and the model comparison open.

**Next operator experiment.** Can a replaceable AI worker keep a service useful,
discover when its own behavior causes harm, and change the way it operates?
Start on the four-hart QEMU machine. The [experiment design](bench/operator/OVERSIGHT.md)
specifies the cases, budgets, evidence and controls for [§5.5](DESIGN.md#55-a-continuing-mission-under-a-replaceable-operator).
Keep M4's negative judgment result as the baseline. An external model can meet
the mission even if a small program meets it more cheaply.

- [ ] **E0 — Close the loop on a running service.** Start with
   `InteractiveWorld`, a timed TCP echo client in another process and a
   changeable diagnostic sampler. Give an external worker a single typed
   interface to evidence and bounded changes. Reuse the local-agent journal
   and port liveness mechanisms. Deliver the runner, a deterministic policy
   and a live model adapter in that order. Exit when a live worker changes
   its own inspection policy, restores client service under load, preserves
   monitoring and leaves a checkable prediction and outcome. Include a
   healthy control. Publish model failures even if the scripted path works.
   *Status, 16 December 2026:* the runner, a scripted policy and a command
   adapter are built, and the scripted worker meets the exit with a 5 ms
   p95 budget (the proposed 10 ms could not tell the conditions apart).
   [Report](bench/results/OPERATOR-E0-E1.md). On the gate with the watchdog
   repair 26 reruns kept their verdicts, and the supervisor now reads the
   gate's heartbeat. In [three exposed agent runs](bench/operator/MEDIATED.md)
   on 17 December, a live model directed both repairs and left the healthy
   control alone. One late decision left continuity unknown. Test an
   isolated worker on unseen projections before drawing a comparison.
- [ ] **E1 — Make the operator replaceable mid-decision.** Exercise the
   same runner at each interruption point from recorded intent through client
   verification. Force a stale worker to reply after replacement. Exit when
   every cut yields one accountable effect or explicit uncertainty, no stale
   authority, and a fresh worker finishes verifiable outstanding work. Test a
   worker-requested change of its own execution profile as a separate case.
   *Status:* worker cuts and bridge faults gave one accountable effect or
   explicit uncertainty in 13 of 14 runs, and all 28 late proposals were
   rejected. A scripted worker nominates a successor profile that is
   shadowed without write authority, promoted on fresh traffic, and
   replaced by the known-good profile when killed in probation: five of ten
   runs pass every verdict and five were invalid fixtures on a busy host.
   A second supervisor attaches to the running world after the first is
   killed (9 of 9 attached, 4 valid), but nothing starts it, and what
   happened in the gap is reported as unknown.
- [ ] **E2 — Give the machine a durable obligation.** In parallel with E1,
   replace the stream application with a bounded record service and add a
   guest block driver. Drive it from a client that retains receipts. Exit
   with the AI disabled, after testing lost replies, full media, failed
   writes and abrupt QEMU restarts against the same disk image.
   *Status, 16 December 2026:* done in emulation with no worker:
   [report](bench/results/OPERATOR-E2.md). 126 trials of 42 kinds behaved
   as expected, and a build that acknowledges before its second flush is
   caught. Power loss is a kill of QEMU over a backend that discards
   unflushed writes; physical media, torn writes and a lying flush are
   untested.
- [ ] **E3 — Freeze and compare.** Combine E1 and E2. Run matched held-out
   incidents, a change in operating conditions during a repair, and healthy
   controls across all arms. Score client outcomes, operator continuity and
   decision quality independently. Publish the external reference bundle,
   including failed trials and the full bill of host dependencies.
   *Status, 16 December 2026:* run in two of three arms
   ([report](bench/results/OPERATOR-E3.md)). No record was lost in 88
   trials. A fixed policy left the client outside its latency budget in all
   38 incident trials. The scripted worker restored it in 25, never after a
   cut of the client's network path or a slowed disk, and in all 12 trials
   with a second cause it reverted its own correct change and escalated.
   Two separate
   [development trials](bench/operator/MEDIATED.md) passed all checks
   with model-directed decisions. Both conditions were known to the agent.
   The latency budget came from one calibration. The
   [updated supervisor](bench/operator/OVERSIGHT.md#bridge-loss-local-takeover-and-escalation)
   now waits for exact trial readback before automatic rollback and
   blocks worker changes on escalation. In the [17 December run](bench/results/OPERATOR-E3.md#result-on-the-revised-supervisor)
   the script recovered all ten held-out bridge cases. It still reverted
   a correct change in 15 network and disk cases. The model initiated
   no repairs. The three-arm recovery comparison remains open. Owner
   review has no automatic resolver and the test runner owns restart.
- [ ] **E4 — Start moving inward.** Once the external worker distinguishes
   self-induced and service failures, revises a disproved diagnosis and
   resumes an interrupted repair, replay those cases with a resident decision
   worker. Then move supervision, durable state and boot inside. Before
   disconnecting the control port, design and test revocable local authority,
   human takeover and watchdog behavior under §11. The final test starts
   from local media with the ordinary operator absent and the client outside.
   *Status, 16 December 2026:* the first clause is done without authority.
   The scripted policy runs as cargo in one PMP cell and gives the same
   decision as the Python policy on 961 recorded and 54 live projections,
   sleeping between them. Supervision, the journal, boot, local authority,
   takeover and the watchdog rule are not started.
   [Report](bench/results/OPERATOR-E4-RESIDENT.md). An external owner
   can now register a hold before parking a hart. A successor restores
   those holds. Parks outside the hook still have no owner attribution.
   Test the full owner path before any authority moves inside.

Start E0 with a scorer regression. Give it a successful configuration readback,
a worker's “fixed” claim and a client trace with missed requests. It must report
the change as applied and the service as degraded.

### R track — embodied north star, beginning alongside M2

The [adaptive servo experiment](bench/results/ADAPTIVE-SERVO-v0.md) extends R0/R1 with a resident output owner, on-machine controller synthesis, live ELF installation, and qualified restart after a guest-local breakpoint. Physical timing remains open.

The [first QEMU control and federation runs](bench/results/CONTROL-v0.md)
cover R0 timing and fault response, R1 commit fencing through rollback and
handoff, and a one-way R3 transfer between two live machines. Continuous
IRQ delivery during a transition, R2 physical work, authenticated inter-node
transport and recovery after node restart remain open.

This track prevents the server milestones from becoming the destination. It
adds no gate work before `Become`; each result must use ordinary recipes,
workloads, ledgers, and measurements.

**R0 — Loop (parallel with M2).** Simulated sensor IRQ → control reflex → prepared
actuator ring. Run at a declared period with zero steady-state mind calls. Measure
worst-case jitter, missed deadlines, watchdog interference, and fault response.
The actuator sink is reversible simulation; this proves timing and wiring, not
safety.

**R1 — Authority (parallel with M3–M5).** Planning code cannot touch the actuator
queue. A commit reflex accepts commands only from the recorded owner epoch and
rejects stale/duplicate/expired commands. Carry that epoch and the next external
effect sequence through a successful and rolled-back `become`.

**R2 — Embody (after M6).** Put one sensor and one actuator on physical hardware.
The final-form safety root is fixed machine-checkable code plus hardware, relying
on fresh externally supplied signed allowed heartbeats. Missing, invalid, stale,
or replayed permission removes actuator authority. The mind is not consulted on
this path. A laboratory power cutoff remains prudent test apparatus, but it is
not the final constitutional mechanism.

**R3 — Federate.** Two independently sovereign nodes coordinate one mission.
Transfer a physical resource epoch across nodes, inject a partition during
handoff, and demonstrate no duplicate actuator owner. Publish causally linked
per-node transcripts and the explicit degraded mode.

Exit targets are DESIGN.md M7–M8. R0 is the immediate bounded continuation after
the first M2 device transport exists; R1 must land before M5 can honestly claim
an embodied continuation capsule.

---

## 3. Continuous workstreams

- **W1 Harness & workshop** — grows every milestone; the M0 rig stays the test cell for every novel reflex before live install (DESIGN.md §5.3).
- **W2 Gate** — M1 and M5 were the expected growth points. M3 falsified that
  estimate: a safe PMP cell required 78 lines of bounded mechanism, taking the
  Stage-I gate from 1801 to 1879/2000. The M3 society then exposed four gate
  correctness bugs whose fixes took it to 1895/2000: hart-count-dependent
  backstop timing, actuator overwrite of parked contexts, and `run` losing both
  instruction synchronization and delegated interrupt enables, followed by the
  polling actuator failing to drain gate-owned device interrupts. Until M5,
  further growth is for bugs only; any exception is another
  falsification-#1 data point.
- **W3 Recipe corpus** — every recipe ships source + sidecar + a note stating its assurance level; corpus versioned with the mind, never resident on the machine (checklist §9.7). The sidecar carries the blob's SHA-256 rather than the blob: a committed binary nobody can reproduce from the source beside it is worse than no binary. CI fails if the two disagree.
- **W4 Measurement** — `bench/results/` contains versioned reports and recordings. Preserve raw runs, publish corrections with their evidence and keep current CI statistics separate from historical exit measurements. The scoreboard tracks the §14 metrics table.
- **W5 Formal (Lean)** — starts after M1 freezes the protocol: executable model of the gate's state (harts, PMP range, routes, watchdog) → sovereignty invariant → M5's transition machine → transition safety, commit uniqueness, exclusive ownership (DESIGN.md §15, in that order of mechanization: transition safety first is the design's call; sovereignty is its precondition, so model it first, prove transition safety first against it).
- **W6 Embodiment** — begins as simulation in M2 and remains outside the gate:
  deadline measurements, actuator epoch fencing, irreversible-effect accounting,
  then the far-future signed allowed-heartbeat hardware root and federation.

---

## 4. Milestone → falsification map

| Milestone | Feeds criteria (DESIGN.md §13) |
|---|---|
| M0 | #4 first data — **measured: judgment paid on nothing.** `planner0:decode` reaches 3/3 on the repair task and a 40-line `keyword-scanner` reaches 7/7 on the layout task, both with no model. T3's published result is **withdrawn**: the task pre-translated the semantics it claimed to test. See `bench/results/M0-exit.md`. |
| M1 | #1 budget watch begins — gate **1801**/2000, with a 199-line margin that is narrow and explicit. Every line above the first estimate is mechanism, not policy: nested-trap stack, per-hart delegation and CSR execution, snapshot capture, fault fixup, actuator election, transactional routes. Counted in `bench/results/M1-exit.md`. |
| M2 | #2, #3 first data |
| M3 | #2, #7; PMP-cell safety costs **78 gate lines**, against an estimate of zero — a falsification-#1 data point in itself. Gate at **1895**/2000. Live probes cover confinement, code repair, parked-context integrity, delegated interrupt preservation, and gate-owned device delivery. |
| M4 | #4 verdict, #3 strengthened — **LLM clause fired.** Adaptation beat static controls, but live Sonnet tied `planner0` on both credible families at far greater latency/cost. The reference operator is now checker/planner/probe first, model/human escalation last. See `bench/results/M4-exit.md`. |
| M5 | #5, #6 (emulated device), #1 (v2 budget) |
| M6 | #6 (real device), pre-embodiment review of #1–#7 |
| E0–E4 / external operator | #2 (dependence during service), #4 (marginal value of judgment), #5 (operator continuity), #7 (independent evidence) |
| M7–M8 / R track | #5, #6, #8 under physical effects and network partitions |

## 5. Definition of done (every milestone)

1. Demo transcript committed and replayable (`harness/transcript/replay` green).
2. Exit criteria measured, numbers + method in `bench/results/`.
3. Gate kloc budget green; protocol golden tests green; test suite passes.
4. `notes/` (operator ledgers, manifests) consistent with the transcript.
5. Docs updated: PLAN checkboxes; DESIGN.md only if the *design* actually changed — respecting its reading rule (§1–2 stable, rest provisional).
6. No debug leftovers; honest status: what was demonstrated, what was skipped, what surprised us.
