# POSITRON — a machine run by an operator

**P**lastic **O**perating **S**ystem **I**nstantiating **T**otal **R**aw **O**perational **N**ondependence

*An operator-based operating system with no other built-in abstractions.*

The governing image is the demon at the gate: an observer that uses information,
rather than generic policy, to decide what passes — machine-specific control in
place of a fixed mechanism that must serve every workload equally badly.

> **How to read this document.** §1–2 — the vision and the success criteria — are the stable content; they define the project. Everything from §3 onward is **provisional**: one credible realization of the vision, kept only until a more radical, simpler, or more buildable one replaces it. Disagreement with the design is expected and useful; disagreement with the vision is the interesting kind. (Superseded drafts and their cross-review are archived in `brainstorm/`.)

> **M4 research revision (2026-07-30).** This revision intentionally changes
> part of the formerly stable vision because its falsification test fired.
> Adaptation beat static policy in two live families, but an LLM-grade operator
> added no configuration quality over small deterministic planners. The
> reference operator is therefore an evidence-driven control stack: invariants
> and planners first, reversible machine experiments next, model or human
> judgment only to generate hypotheses when those mechanisms have no answer.
> See `bench/results/M4-exit.md`.

---

## 1. Vision

A traditional kernel is a bundle of frozen decisions. Scheduling policy, memory layout, page replacement, file formats, driver structure — all decided decades ago, for an average workload that exists nowhere, and burned into code because deciding at runtime used to require a human. The 1950s machine room *had* that human: the operator, who read the job cards, chose what ran next, mounted the tapes, and watched the console. Operating systems exist because human judgment was too slow and too expensive to stay in the loop.

Cheap external computation and exact machine observability have changed that
constraint. POSITRON puts an adaptive operator back in charge of the machine:

> **The kernel is a stub. The OS is the operator's evolving, evidenced world.
> Everything resident between them is optional cargo.**

One **operator control plane** holds total authority over every resource: every
byte of RAM, every hart, every device, every interrupt vector. It may contain
fixed checkers, planners, search, models, and a human escalation path; none has
privilege except through the same verb interface and transcript. The only
machine-resident code the operator did not choose is the **gate**: a stub whose
entire job is (1) hand the powered-on machine to the operator and (2) guarantee
the operator can always take it back. The gate makes **no decisions, ever**.

**What "no built-in abstractions" means — precisely.** Not that abstractions may never appear: installed code may contain any structure whatsoever; forbidding that would forbid compilation itself. It means **no software abstraction is mandatory**. Processes, address spaces, threads, files, sockets, schedulers, syscall interfaces — each exists on a given machine only where the operator built it, for a stated reason, and each is removable. The operator is the one built-in abstraction.

**The operator is a protocol role, not a model identity.** Anything that can
speak the port protocol and uphold the obligations may occupy it: a small
program, a solver, an LLM, a society of specialized agents, or a human at a
console. M4 measured the default ordering: use a deterministic mechanism when
one reaches the hand-tuned ceiling; use reversible probes to turn uncertainty
into data; invoke open-ended judgment only for the residue. Where any component
physically runs — on the machine or tethered to it — is hidden behind the port.

**The north-star deployment is an embodied machine.** A robot — eventually a
federation of cooperating machine bodies — makes every claim here concrete:
interrupt latency is a control deadline, device ownership is physical authority,
rollback cannot undo motion, and disconnection cannot be hidden behind a cloud
service. The nearer HTTP and multi-workload milestones remain because they are
cheap, comparable experiments; they are stepping stones toward a machine that
constructs, audits, and replaces its own bare-metal operating structure.

## 2. Goal and success criteria

The goal is a **working research OS** that demonstrates the model on real (or faithfully emulated) hardware — not a position paper. Three binding constraints, in tension by design:

- **Radical.** No conventional abstraction survives by default or habit. Anything that looks like a kernel facility must be traceable to an operator decision. §9 is a falsifiable checklist.
- **Simple.** The machine-side trusted base stays small enough to read in a sitting (~2 kloc for the Stage-I gate), and the platform imposes no mandatory ontology on workloads.
- **Implementable.** Milestones are ordered by research risk, and the first one requires zero machine-side code (§14). Hard physics — the mind's latency, protection, DMA, its own fallibility — is confronted in-model, not waved away.

Hoped-for corollaries — worth measuring, but not the bar:

1. **Pay-as-you-go abstraction.** General-purpose OSes charge every workload for every facility. POSITRON charges for what is installed. A single-app machine (most cloud instances) runs at unikernel-or-better overhead with no human specialization effort.
2. **Specialization performance.** Load-time binary specialization, semantic scheduling ("the backup can wait"), memory placement with known lifetimes — optimizations only a judge with context can make.
3. **A machine that heals.** Faults become conversations with an intelligence holding full state.
4. **Bounded auditability.** Every completed operator verb and every observed
   event is a frame in the port transcript — replayable, diffable, and
   explainable. A control-plane crash during a verb leaves one explicitly
   uncertain in-flight tail: the machine may have changed before the result
   could be appended. Recovery must first reconcile live state. A future
   write-ahead command protocol may close that bound; the current implementation
   must not call it total.

   This target assumes serialized calls and an intact record of the completed
   prefix. After the [robustness review](bench/results/ROBUSTNESS.md), replay
   checks consecutive numbers, payloads and command bindings before execution.
   It compares trap hart, cause, instruction and fault address. A world may
   summarize recurring events or use shared memory for its data path. Its
   service contract needs independent observations. A missing suffix remains
   indistinguishable from a shorter session without an outside receipt.

Negative results are results: if the model fails one of §13's criteria, that identifies which OS abstractions are genuinely irreducible rather than historically contingent.

---

## 3. The model

```
                 port (framed messages, fully transcribed)
  ┌────────────────────┐ ─────────────────────────────► ┌──────────────────┐
  │ OPERATOR CONTROL   │ verbs: peek poke run …         │  GATE (~2 kloc)  │
  │ check/plan/probe/  │ ◄───────────────────────────── │  on the machine  │
  │ model/human        │ events: hello trap irq tick    └───────┬──────────┘
  └────────────────────┘                                        │ installs
   location transparent                               ┌─────────▼───────────┐
   (tethered at first)                                 │ REFLEXES + WORKLOADS │
                                                       │ (operator-chosen     │
                                                       │  code and data)      │
                                                       └──────────────────────┘
```

Three parts, two of them trivial:

- **The operator** — the adaptive control plane (§5). Everything the machine
  *is* — policies, services, layout — lives in its evidenced decisions and
  durable notes. A model is an optional component, not the reference monitor.
- **The gate** — the machine-resident actuator stub (§4). An event loop: execute
  verbs arriving on the port, forward events to the port. Stage II adds one
  non-returning local entry for the final world handoff. It never chooses among
  alternatives; it has no policies to consult.
- **The port** — the wire between them, plus its transcript.

**The sovereignty invariant (default constitution, §11).** The operator
must always be able to regain control. The gate must reserve one timer,
one trap vector, the port device and its own protected memory range. A
watchdog tick (default 100 ms, adjustable within [1 ms, 10 s], never off)
runs the actuator loop regardless of what is executing. An unrouted trap
freezes the trapping context and becomes an event. After N ticks without
the operator, all workload harts must park and the machine must wait.

**How the RV64 gate keeps it.** Until `REVIEW.md` the default PMP layout
protected only the gate image, and one S-mode store to `mtimecmp`, the UART
or QEMU's power-off register took the machine away. Every layout now denies
S/U mode the devices listed in `platform::RESERVED` as well (the clock stays
readable, never writable), checked cells cannot overlap them, and the
operator's `poke` is refused there. The
[recovery record](bench/results/GATE-RECOVERY.md) lists what was reproduced,
what is tested, and what still rests on an assumption: the interrupt
controller's registers stay reachable, DMA is unconstrained (§7, §12), and
the reserved list for a physical board has not been checked on hardware.

**Boot state: the operator holds everything; the machine knows nothing.** At power-on the gate parks all harts, claims all vectors, and sends `hello` (memory map, hart count, raw device-tree blob — parsed by the mind, never by the gate). Every capability the machine ever exercises — running code on a hart, handling an interrupt, touching a device — was explicitly delegated by an operator verb, and is revocable (`park`, re-`route`). This inverts Unix, where the kernel holds everything forever and delegates nothing.

**The totality of operator-installed state — code, data, translation structures, delegations, device assignments — is called a *world*.** In Stage I the world evolves by incremental verbs. Stage II (§10) adds one heavyweight operation: atomic replacement of the whole world, which is what makes self-replacement safe.

For an embodied deployment, the reflex tier is the robot's spinal cord: sensor
ingestion, motor loops, deadline monitors, and communications continue without
the remote control plane. Deterministic planners and verified transition code
are the ordinary adaptive tier; a model may propose a new cord but does not
authorize an actuator effect. Carrying inference onboard is useful for
independence but does not change the architecture; inference runtimes and
accelerators are workloads, never additions to the gate or safety root.

“Reflex” names an operational role, not a level of intelligence. A reflex may
be a few handwritten instructions, a proved controller, or a learned neural
policy with substantial local competence. It is a reflex when it runs without
waking deliberation, has declared inputs, effects, latency and resource bounds,
and remains a versioned, inspectable, revocable part of the world. POSITRON
defines no neural-network ABI and no theory of awareness: the operator chooses
or builds the implementation, tests it against its obligations, and installs
only the resulting code and data.

---

## 4. The gate

### Hosted and physical authority

The [hosted profile](hosted/README.md) gives the operator authority over
one user execution context and a process-local address space. An address
on its port denotes a guest byte. The host OS owns scheduling, physical
memory and external devices. A program that loops yields to the port
after a bounded number of interpreted instructions. Host failure can
stop the entire instance. This profile makes no physical recovery claim.

The hosted and RV64 gates compile the [same command dispatcher](gate/src/shared.rs)
and [wire codec](gate/src/wire.rs). A Rust platform implementation supplies
resource access and context control. The operator uses the wire even when
it launches the gate on the same machine. The operator owns workload
selection, verification and the decision to replace a program. The
freestanding gate retains its privilege, protection and transition code.

### Portable workspace and optional hardware

The primary interaction contract belongs to the workspace. A platform
adapter reports what is available and supplies observations of what
worked. A laptop model can select a driver. It cannot establish that
an input arrived or a network is usable. Keep selection, work in
progress and interpretation of input independent of that choice.

The [portable model](worlds/portable/desktop.h) takes a fresh inventory
and a stream of actions. Both presenters use the same selection,
visible device list and note layout. The model distinguishes no usable
observation, a reported capability and a demonstrated effect. A refresh
replaces old observations, including input evidence, while preserving
the draft and the user's place. The published kit covers local interaction.

The [VM preview](bench/portable_keep/README.md) adds one confirmed
[request](worlds/portable/keep.h) alongside that draft. The workspace
retains its bytes, destination, expected revision and possible effects.
It rechecks availability before dispatch and records an attempt before
releasing the bytes. A decision belongs to one worker generation and
one observation. Replacement invalidates outstanding decisions without
restoring write eligibility. After dispatch only a read of the named
revision can establish a match. An absent answer leaves the result
unknown. Different bytes establish a conflict. Compare the current
draft separately when showing what is still in RAM.

In the [first adapter](gate/x86/portable/main.c), x86-64 UEFI retains
the devices. This is a firmware-hosted application with firmware's
authority and lifetime. It provides no gate isolation or program
replacement. Its standalone build has no board matcher, boot selector
or radio stack. The [file reader](gate/x86/portable/media.c) can open
two named drivers read-only on the boot application's own volume.
It never searches other volumes. The [guest harness](bench/results/PORTABLE-BOOT.md)
exercises the same image on different emulated PCs.

Storage authority also belongs to the environment. The released
workspace has no storage provider. In the opt-in VM preview the
[Linux service](bench/portable_keep/service.py) retains the selected
directory descriptor and checks its identity against the selected path.
File operations stay relative to the descriptor. The guest records a
public attachment identifier when the user selects a destination.
The service checks it on requests and the guest checks it on responses.
Changing workers or sockets preserves the attachment. Restarting the
service creates a new one. The experiment assumes a trusted VM link.

Firmware may persist its own
variables to a disk before an application starts. A requirement to
exclude the internal disk altogether needs an environment where that
disk is absent. The [firmware comparison](bench/results/PORTABLE-BOOT.md#firmware-and-disk-activity)
measures disk counters at the first map and after local work, with
separate controls that contain no boot application.

The portable entry starts the workspace on every board. Driver files
are optional. Each [build](tools/portable.py) binds an exact length
and SHA-256 digest to each installed file. The public kit leaves the
native entry empty. The dedicated stick pins its own package, so its
application differs in data. The application passes the checked bytes
to firmware and checks the parent and device of the loaded image.
These checks assume a trusted boot file. They provide neither an
independent trust anchor nor isolation between EFI images.

The [driver contract](gate/x86/portable/driver.h) separates two lifetimes.

- `MOUSE.DRV` is a resident EFI boot service driver. It offers a binding
  for one unclaimed USB HID pointer. Its [descriptor parser](gate/x86/portable/hid.h)
  accepts one Mouse application with one input report containing Button 1
  and absolute X and Y. It derives field offsets and ranges without a
  device table. `bind` and `report` return `USB_POSITION` for normalized
  coordinates from 0 to 65535. The workspace maps these to the physical
  display before removing margins and scaling. Otherwise only an advertised
  boot mouse can supply relative motion through boot protocol. On stop the
  driver attempts to restore any protocol it changed.
  Firmware notifications invalidate the sample. The foreground loop handles discovery and drawing. A stop
  cancels the outstanding transfer before releasing the interface.
  An overrun or a change of source cancels an incomplete click. The
  [replacement test](bench/results/PORTABLE-BOOT.md#keeping-a-note-while-replacing-the-mouse)
  checks continuity of work and fresh input evidence.
- `NATIVE.DRV` is an optional EFI application. Opening Drivers requests
  a [hardware match](gate/x86/touch/boot/profiles.c) and copies a
  description into the workspace. A separate confirmed action stops
  the mouse, loads and checks the package again, repeats the match and
  invokes the [signed selector](tools/boot_cycle/manager.c). Returning
  before takeover leaves the draft intact. Successful takeover ends
  firmware services and the workspace. The native program starts its
  own input and radio services. A later failed link can offer only
  the resident local pad until reboot. Only this path can consume a
  pending dashboard trial.

The [v0.13.5 experiment](bench/results/PORTABLE-BOOT.md#optional-laptop-package)
put a timed board choice in the boot path. Its recorded inputs are
pinned in Git for reproduction. v0.13.6 has no timed handoff.

The [input experiment](bench/input_lab/README.md) reuses the portable
map and its resident mouse interface. The lab replaces the usual
mouse module and the native pin is empty. On binding, the user picks
one stream. The module asks for movement and may request one longer
press. A local rule sees anonymous field boundaries and values. If two
fields track the same motion, [one return stroke](bench/results/INPUT-LAB.md#which-field-reverses)
can separate a directional signal from cumulative distance. Ask only
about an ambiguous axis, starting with the one with more candidates.
An unresolved tie ends the attempt. The rule freezes its three field
choices before checking independent opposite strokes
and a new click. Only a raw source that completes those checks can
send inferred motion through the module. A refresh discards the
assignment and preserves the note. Firmware-decoded input remains a
separate control and can also reach the ordinary map.

Record three questions independently. Did the environment provide
a stream? Did a proposed interpretation predict what happened next?
Did it work for a user action? A missing transport leaves the second
question open. Where firmware aggregates pointers, a visible cursor
alone cannot establish which device produced the action.

The [optional mouse handoff](bench/input_lab/handoff.c) separates
permission to change drivers from the choice of input. A refused open
can offer a local decision for one standalone boot mouse with a known
driver and no children. Only the keyboard can accept. The lab rechecks
the handle, interface, endpoint and owner before asking firmware to
stop that driver. It listens in the existing USB protocol. The decision
rule sees the same anonymous packet fields as for a free mouse.
On reset the lab releases its own binding, asks for the original
driver if the interface is free and verifies the recorded owner.
Reconnection is best effort. A new service inventory replaces cached
pointer handles before the map reads them. A return without reports
would establish ownership alone.

[Monitoring the input rule](bench/input_lab/MONITOR.md) is a separate
service in the experimental workspace. The input module records the
selected source, access result, anonymous layout, each report consumed
by the rule, cue boundaries and decisions up to the first verdict.
The foreground loop counts idle responses. Callbacks never transmit.
A [single encoder](bench/input_lab/observer.c) produces a 106-byte
frame at a requested byte offset for the panel and both transports.
The [panel](bench/input_lab/panel.c) converts that frame to a QR grid
inside the input module. The application pins the module's length and
digest. Its private observer protocol has a new identifier because an
older observer would write a full grid into the smaller frame buffer.
The locally enabled USB peer can select a source, finish a cue or
restart the trial. Only the local keyboard can enable that peer or
transfer control to the map. These are logical roles in a common
address space. A mismatch in a replay can show an inconsistent
decision. A matching replay cannot establish that firmware told the
truth or that the device moved as requested.

A [Bluetooth observer](bench/input_radio/README.md) can host the
unchanged control application as its child. The lab starts locally.
Only a local key asks the parent to bind one available radio interface
using firmware USB I/O. The screen shows each setup step before
entering firmware. A stall there can still block the foreground loop.
The controller
reads signed trace pages and asks for the same cue transitions as the
wired peer. A fresh connection can recover missing pages from the same
trial. A lost reply leaves the command outcome uncertain, so the observer
reads the current state before accepting another command. It never
automatically repeats an action. The learner depends on neither transport. Physical input
can be combined or delayed before reaching it. Measure local evaluation,
input delivery and independent physical actions separately. Logging a
thousand interpretations of one observation adds no new sensor data.

In the [development profile](bench/dev_cycle/README.md) the operator
and the experiment take turns. A signed, one-use image borrows the
inactive USB slot. The selector consumes the record before starting
the experiment. Its observer starts automatically. The observer can
report the image digest and current cue, arm a normal mouse binding
while no mouse is present and request return to the confirmed image.
The request names the observed image, trial and cue. The controller
checks the confirmed image and empty slot after reconnecting. This host
bypasses the ordinary map and dashboard entry points. Like them it must
stop the firmware boot watchdog before waiting for a person. A hung
application still needs a reset. Removing power after the selector
has consumed the trial leaves the confirmed dashboard selected.

The enrolled ThinkPad can [refresh the portable files](bench/dev_cycle/README.md#refresh-the-enrolled-sandisk)
when the development volume mounts. The controller packages the tested
entry, pointer driver, guide and checksums together with a fixed updater.
A private journal records the expected inventory on each side of the
switch. The updater compares the physical USB identity and volume UUID,
leaves both native slots and keys untouched and replaces the boot entry
last. The original backup remains the restore point.

The [development pointer view](bench/dev_cycle/README.md#pointer-trace-on-the-portable-map)
pauses map interaction while it polls the two firmware interfaces and
drains the optional USB driver. Only the workspace gets a private copy
of the keyboard interface. The observer pairs presses and releases by
source and counts distinct axis values in bounded RAM. No diagnostic
data is persisted. The public ZIP and the input learner are unchanged.

The input module loads a small firmware driver from embedded bytes.
It accepts one standalone USB boot mouse on insertion, without
disconnecting an existing driver. On return it closes its input and
unregisters the binding before the experiment can exit. The map processes
up to 64 reports between keyboard and radio polls. Each report updates
the clipped position in order. A button edge ends a batch so a press
and its release get separate frames. The map owns the display during
this handoff. Radio startup messages cannot paint the lab over it.

Only a click through the inferred input can set the map receipt. The
press and release must hit the same card and presentation must succeed.
The operator checks that result separately from fitting and testing the
fields. The receipt also carries counts of input reports and presented
frames, the largest batch and the reason the map closed. These survive
return to the menu until the next map starts. No coordinates, key values,
text or screen contents travel in the receipt. A successful presentation
does not establish what was visible on the panel.

The [continuous viewer](bench/dev_cycle/watch.py) follows one signed
image across input sessions. It checks the image digest, role, slot,
sequence and length on each connection. After replaying a successful
trace it switches from requesting trace pages to reading the map
receipt. Refresh starts a new input session and resumes page reads.
An interrupted read can be repeated after reconnecting. The viewer
never repeats a control whose delivery is uncertain. The last clicked
card is a snapshot. Intermediate clicks can be missed between reads.

### Display surfaces

The [shared Rust renderer](gate/x86/panel.rs) receives a writable surface,
dimensions, pixel stride and RGBx or BGRx ordering. The Windows operator
owns a process buffer and presents it through GDI. The optional x86
display image retains up to two disjoint firmware framebuffers. It maps
them writable and non-executable in the supervisor and draws the same
gate stage independently at each resolution. Guest code has no surface
mapping. Neither path needs a GPU command queue.

### RV64 reference profile

The complete Stage-I verb set (mind → gate):

| verb | effect |
|---|---|
| `peek(addr, len) → bytes` | read physical memory / MMIO |
| `poke(addr, bytes)` | write physical memory / MMIO (refused only for the gate's own range) |
| `regs(hart) → snapshot` | register file of a parked/frozen hart |
| `run(hart, pc, regs, priv)` | unpark a hart into the given state at the given privilege |
| `park(hart) → snapshot` | force a hart back to the gate (IPI), return its state |
| `route(vec, target)` | bind a trap/IRQ vector: `port` (default — forward as event) or `(pc, priv)` (enter reflex directly) |
| `tick(period)` | adjust the sovereignty watchdog within its clamp |
| `sysreg(id, rw, val?)` | curated privileged-register access plus bounded structural controls not reachable by `poke` |

Events (gate → mind): `hello`, `trap{hart, cause, tval, regs}`, `irq{n}`, `tick`.

That is the entire Stage-I machine-side interface. Estimated size: ~200 lines of boot assembly + ~1,300 lines of freestanding Rust (port codec, verb dispatch, park/IPI plumbing, watchdog). It is morally a debugger stub: **POSITRON is a machine exposed at debugger level to an intelligence** — the mind has both eyes (`peek`, `regs`, events) and hands (`poke`, `run`, `route`) on the live machine at all times.

**Reference target: QEMU `virt`, RISC-V64.** RISC-V makes the gate almost disappear into mechanisms the hardware already has:

- The gate runs in M-mode; its range is locked with **PMP**, so protecting the TCB needs *no page tables at all*. Paging is purely an operator recipe.
- One structurally checked `pmpcell` setting can replace a parked hart's ordinary
  lower-privilege view with exactly one aligned power-of-two physical range.
  Raw PMP writes remain constitution-protected. The setting is mechanism, not an
  allocator: the operator chooses the range and remains responsible for assigning
  no DMA-capable device to that hart.
- `route(vec, (pc, priv))` compiles to `mideleg`/`medeleg` + PLIC configuration: delegated interrupts enter reflexes **directly at hardware speed, with the gate not on the path**. The gate is not a microkernel forwarding messages; it sees only what defaults to it.
- Port transport: the 16550 UART (~50 lines) for bring-up; virtio-console when bandwidth matters. The transport carries no cryptography while it is a local wire; authentication enters the TCB only when the port leaves the desk (networked operation), not before.
- Parked harts sit in `wfi`; `run`/`park` are IPIs.

In Stage I the gate has **no clients on the machine**. Workloads cannot call it;
they talk to reflexes and shared-memory rings the operator wired for them, and
the gate's only client is the port. Stage II makes exactly one exception:
authoritative local code may invoke the non-returning, mechanically fenced
`become` handoff described in §10.1. It is not a service surface.

**x86-64 boot experiment.** A [separate EFI image](gate/x86/README.md)
tests the privilege boundary on one boot CPU. Firmware enters in long
mode. Once boot services end, the probe supplies its own stack, GDT,
TSS, IDT and four-level translation tree. Supervisor mappings cover
the image, framebuffer and the local APIC when it needs MMIO. The only
user mappings are an executable page and a writable stack separated by
an unmapped page. The supervisor replaces the user instructions through
a writable, non-executable alias while the user context is stopped.
The [trial](bench/results/X86-BOOT.md) checks a denied read, timer
preemption and subsequent execution at the same virtual address.

The test sequence is a fixture embedded alongside the mechanism. All
its code counts toward that binary's size. It assumes trusted probes
and firmware. In particular it leaves other processors and DMA outside
the experiment. Its optional serial challenge checks one external
round trip.

The [x86 operator experiment](gate/x86/OPERATOR.md) gives a controller
a narrow observation and action interface. An accepted action consumes
one sequence number. A fault or timer return is an observation that the
controller can act on. Disconnecting leaves the current value in place.
A returning controller must observe the gate before deciding again.
The relay owns a virtual UART and compares actual returns to predicted
ones. A missing or inconsistent gate reply ends that virtual run. This
provides no durable replay protection across boots.

The [bounded x86 function](gate/x86/OPERATOR.md#load-and-run) adds
one volatile program slot. Load validates the entire digit frame,
token vocabulary and stack effects before replacing the slot. The
compiler emits fixed straight-line templates with immediate literals,
up to 24 stack pushes and one final return. Run copies the code to the
user page and consumes the current 64-bit value. No instruction grants
I/O, arbitrary memory addressing or loops. This compiler is trusted and
counts toward the gate budget. Reconnection reads the complete function
from the UART. Example selection, qualification, repair and deciding
whether to leave an installation alone belong to the external operator.

On a physical boot the same action parser uses local keyboard input.
The loader records firmware interface availability and checks optional
radio files before handoff. The gate then checks PCI identity once.
A future radio driver will need separate device ownership, memory and
interrupt handling. The small gate budget includes the current probe.
A driver handling DMA and external traffic should have an independently
recoverable execution context. Its failure must leave a local means
to observe and control the machine. General delegation and recovery
under privileged work remain open on x86.

For the [direct Wi-Fi experiment](bench/results/X86-BLE.md#direct-wireless-datagrams)
the unit of transfer is one complete authenticated request or reply.
Two physical paths would share one serialized dispatcher, one sequence
and one cached receipt. After losing a reply the operator can repeat the
identical bytes over Bluetooth. This requires no IP layer in the gate.
The current host test substitutes a local datagram pair for the second
radio. A hardware driver must also honor local takeover, trial rollback
and the existing boot key lifetime.

The [x86 driver roadmap](gate/x86/ROADMAP.md) separates recoverable
control traffic from bulk objects. The proposed bulk path stages
bounded chunks into a separate data area. Only a verified whole
object can be committed, with one effect receipt across transports.
Code authorization stays with the release verifier. Driver handoff
must preserve device memory ownership until DMA has stopped. These
are design requirements for the next experiment. The current
[read-only inventory](bench/results/X86-BLE.md#predator-driver-inventory)
can identify devices without claiming them or changing the dashboard.

The [9560 prototype](bench/WIFI.md) stays outside the gate. A freestanding
sequencer describes one initialization transfer at a time. Its caller
must supply a verified, immutable image and a single isolated 4 KiB page.
Each operation has a completion ticket and deadline. The host model
checks addresses and reconstructs bytes. Actual device ownership, DMA
confinement and quiescence after failure remain open.

The [Predator trials](bench/WIFI.md#predator-bring-up) separate firmware
storage from DMA buffers. On this pinned boot, temporary signed code
expands each block into unpublished RAM. Rehashing those bytes against
a signed list reconstructs progress after a disconnect. Firmware stays
data and every consumer must check its entire digest before use.
Rolling back the runtime deliberately leaves these bytes in RAM.

Keep device mappings and ownership records alive beyond a driver trial.
A QEMU device completed a permitted write after the dashboard returned.
An abandoned page remains reserved until the owner can stop new work,
drain or reset the device, revoke mappings and finish invalidations.
If those steps cannot be verified, quarantine the pages for the boot.
Changing the shared remapper also requires preserving the USB controller
and every other affected requester. The QEMU test passes every other
requester through one shared table and exercises two of them.

The receiver does not call a program it rolls back, so retirement
belongs to the successor. In [QEMU](bench/WIFI.md#retiring-a-page-in-qemu)
a second program adopted the record, waited for the device, cleared
the mapping, flushed and probed before it reused the page. A write
issued before the flush still landed. The probe is therefore part of
the procedure. An expired deadline leaves the page quarantined. The
[Predator](bench/WIFI.md#retiring-the-radios-page-on-the-predator)
repeated this with its radio's loader, which only reads. A read before
the flush still succeeded there too. A radio whose read was refused
did not confirm a stop request, so the replacement resets it.

A device's reach can grow one program at a time. For the
[first firmware start](bench/WIFI.md#the-firmwares-alive-message) a
later program added entries beside the first one and marked the
record so that earlier programs refuse it. Adding an entry needs no
flush on a unit that does not cache absent ones, and the translation
program accepts no other kind. The radio stayed awake between two
programs, held only by the mappings and the record. Firmware bytes
cached in RAM are hashed by the program that hands them to the
radio. When the firmware stopped without a message, the fault record
was empty and the cause came from the radio's own error tables. A
bring-up program should be able to read those before it resets the
device.

A reset request alone gives the next program no evidence that the
radio acknowledged a DMA stop. The [revised shutdown](bench/WIFI.md#checking-the-dma-stop)
leaves the firmware record quarantined until that acknowledgement and
the reset sequence. A separate program checks the record and drains
the unit before it switches off translation. This still relies on
cooperative signed programs. It does not prove a late write was denied.

The switch clears only the fault it expects. When the [first command](bench/WIFI.md#the-first-command)
left a different one, the switch refused and every page stayed
reserved. A passive program read the record back, and a separate
request cleared that one kind of fault before the unchanged switch
ran. Keep inspection, acknowledgement and shutdown as separate steps.
A host command that fails during cleanup must still print what the
device had already answered. This hardware writes back into the
first buffer of a send, so that buffer is mapped writable and holds
nothing the host needs afterwards.

The [Wi-Fi trials](bench/WIFI.md#continuing-init) now identify the
receiver and the confirmed dashboard separately. Several receivers can host
the same generation 13. The controller counts the actual resident build
and each candidate together. For this experiment, 4,000 lines is a
reported target. Each signed program still has a 32 KiB bank.
[Program selection](bench/wifi_programs.py) owns the version, header
digest and source inputs. The [controller](bench/wifi_load.py) binds
current peer data and signs the actual program before enabling translation.
[Report decoding](bench/wifi_reports.py) stays separate from the
[operator messages](bench/wifi_modes.py).

A receive buffer can contain several firmware messages. Drain all frames
before reposting the buffer. Keep calibration records outside the radio's
DMA mappings across the reset between INIT and runtime. The [runtime trial](bench/WIFI.md#runtime-paging)
temporarily aligns the cached firmware for read-only paging. A resident
station additionally needs writable paging data. The original in the
boot image, CSS and padding stay outside the writable mappings.
Runtime configuration uses only the records collected in this cycle.
The [radio profile](bench/WIFI.md#current-radio-profile) comes from
the Predator's running firmware. Keep the controller's own connection
settings separate. Reading a valid channel flag grants no authority to
initiate radio traffic.
For the [first reception test](bench/WIFI.md#one-router-beacon), the
controller binds a signed trial to its current access point with a fresh
salt and digest. The radio trial checks frame integrity and compares
the transmitter and network addresses locally. The dashboard receives
the outcome. No frame data or network identifiers belong in the journal.
For the [direct link](bench/WIFI.md#direct-thinkpad-group), the ThinkPad
hosts a temporary protected group on a second interface. The controller
checks that interface's role, channel and address at both ends of the
trial. A matching beacon indicates reception only. The dashboard must
distinguish reception, association and authenticated data delivery.
Bluetooth stays available while testing the faster path.
An [unassociated station](bench/WIFI.md#unassociated-station)
is a local firmware resource. The radio returns separate status
for binding its channel and for releasing that binding. Check both
before reporting that the station test passed. The test has no peer
or network session. The [empty auxiliary queue](bench/WIFI.md#empty-transmit-queue)
has a separate lifetime. A queue command must match its station and
traffic identifier on both enable and disable. Read the active bit
and both pointers directly. A successful empty queue test says
nothing about frame delivery.

The ThinkPad owns one group for a testing session. Reuse it across
Predator resets so the operator can observe both sides without asking
Linux to create an interface for each trial. The experimental helper
exits on request, EOF or loss of its local operating conditions.
A future operator service should own this lifetime and reconnect
a returning peer within the same session. Bluetooth is the control
path. Losing it can prevent cleanup on the Predator.

The [association trial](bench/WIFI.md#direct-association) binds a signed
program to the current group and a fresh station address. Both addresses
and the group name are public over the air. The program carries no key.
Check the radio's transmit completions and the peer's replies separately.
The owner reports counts of authenticated, associated and authorized
stations without publishing identifiers. An 802.11 Open System
exchange can succeed before either side has proved possession of the
WPA2 key. Keep the dashboard offline until the operator can verify an
authenticated application exchange.

For the [WPA2 trial](bench/WIFI.md#wpa2-authorization), exchange fresh
public keys over the authenticated Bluetooth link. Bind the group name
and both keys into the derivation. The private group key stays outside
the releases, reports and process arguments. It occupies an unmapped
scratch page between trials on the Predator. Ending the group and
erasing that slot are separate operations on different machines.
Report each result independently. Enforce a one-hour use limit even
when the erase request never arrives.

Before installing keys, compare the authenticated security information
in message three with the matched beacon. Require the same RSN element
and, when present, the same RSN extension. Accept only the expected
group key and padding after those elements. Confirm both key commands,
the final transmit completion and the current station's authorization
on the ThinkPad. A stale station count cannot establish that last fact.

A changed offer before mutual confirmation terminates this fixed
transmit sequence. [One new association](bench/WIFI.md#a-changed-offer-before-authorization)
requires observed cleanup, no application work and the same enrolled
group. A change is observable before the identity of its source is
established. Keep the first attempt separate in the record. Never
continue the first exchange with a different challenge.

The [application trial](bench/WIFI.md#application-message-and-file-transfer)
uses a unicast datagram bound to the same pair. Check a fresh challenge
in both directions before counting application delivery. Record the
radio's completion, the ThinkPad's receipt and the Predator's reply
verification separately. A timed trial resets the radio even after a
valid reply. The dashboard can show that success and the current
offline state together.

For the first transfer, stage one random 16 KiB object outside DMA.
Track received chunks with a bitmap and verify the complete digest
before returning the bytes. The owner compares the entire returned
object and authenticates a final receipt. This is an in-memory test
with no application side effect. A durable effect still needs one
receipt across Wi-Fi and Bluetooth. A new association must start with
fresh keys and packet numbers. Keep the link test independent of the
signing key for native releases.

The [eight-object trial](bench/WIFI.md#eight-objects-on-one-association)
separates the lifetime of an association from that of a transfer.
The station keeps its queue positions and packet numbers through all
eight exchanges. Each object gets a fresh challenge, transfer key and
pair of receipt bitmaps. Neither endpoint advances without checking
the previous object. The station clears the old staging area before
starting the next object. The peer accepts at most eight distinct
challenges on this station. The station limits both time and queue
space, requests a local radio stop on exit and reports the timing
of each exchange in a single page. The synchronous call delays local
input.

The [resident station](bench/WIFI.md#resident-station) uses a separate
activation path in [the receiver](gate/x86/touch/transition.h). On a
confirmed generation 13, update 65531 asks the signed entry point to
accept the `SVC1` role. The receiver records trial state 2 only on an
exact acknowledgement. The prior dashboard owns local input, actions
below 32768 and its display reports. The companion gets actions at or
above 32768, the version report and pages 24 and up. Each gets one
turn in the polling loop. No third program can stage or confirm while
the companion occupies the second bank. An ordinary trial still has a
20-second deadline and receives no exit call.

The operator checks the exact receiver, foreground and signed service
before using the shared connection. [Progress](bench/operator/progress.py)
can edit the Wi-Fi card while that companion runs. One operator serializes
edits, data requests and readbacks. Reading a counter never repeats a
request. For [input measurements](bench/wifi_input.py), the operator
reads station progress before and after reading aggregate dashboard
counters. Count changes only between readings inside the same batch
with at least one intervening completion. This excludes pauses for
operator commands and keeps local text and contact data on the laptop.
The interactive `input` command uses two ordinary progress edits to
mark the interval on the map. It leaves view selection to the person
at the laptop. The [replay](bench/wifi_startup.py) checks the edits'
positions in the progress stream and recomputes the counts for each
interval from its own batches.
Rollback, local takeover and link loss call the companion's
pause operation once before returning the bank. This is cooperative
scheduling of trusted code. A stalled callback can still stall the machine.

After synchronous setup, [the station](bench/wifi_service.h) processes
at most eight receive buffers and submits at most three commands in a
turn. Reuse a transmit slot only after completion. The
[receive queue](bench/wifi_receive.h) alternates two groups of eight
buffers, reposting a group only after consuming all eight. The 256 transmit slots and 512
receive entries wrap independently of the packet numbers. Scratch page
438 supplies the last 32 transmit descriptors, read-only for the radio.
The station compares the full firmware cache to the receiver's immutable
copy before loading it. After runtime startup it uses the first eight
cache pages as the second receive group and 59 other pages as firmware
paging data. After a confirmed stop it restores both areas from the
immutable copy and rechecks the whole digest. The radio never has a
mapping to that copy.
The station keeps the one-object staging area and returns timings for
the latest batch. A local stop runs on explicit close, a device error,
expiry or cancellation. The controller must check the acknowledgement
before the separate translation switch can release the mappings.

The [handbook trial](bench/WIFI.md#one-handbook-one-receipt) gives
one public 1 MiB object a single commit on the Predator. A Bluetooth
action carries a fresh 32-byte operation ID and the expected SHA-256.
That ID also identifies the Wi-Fi challenge. The station requests
missing blocks from successive 16 KiB windows. Only the whole-object
digest check publishes the archive. The station authenticates a receipt
with the per-operation message key. The receipt covers the ID, digest,
length and commit number. The owner acknowledges its fingerprint.

After a missing acknowledgement, the operator reads the receipt over
Bluetooth before repeating the action. The same ID and digest can
send the cached receipt once more. A different action is refused.
The record lasts for one live association. A reset, local takeover
or lost control connection ends it. There is no durable journal.

The [library station](bench/WIFI.md#several-guides-on-one-association)
keeps that single slot across up to 64 requests. The ThinkPad packs two
fixed sets of public guides from one commit. The operation
ID starts with a little-endian 32-bit serial and one volume byte. The
remaining 27 bytes are fresh for each request. The challenge carries
that ID under the `POS1OPEN` label. Both peers check the sequence,
starting at one. The receipt and its acknowledgement carry the serial.

An exact retry refers only to the current operation. A new serial
releases the previous guide after the owner has acknowledged its receipt
and the hardware has completed every transmission. The station hides
the slot immediately and starts a fresh digest check for the entire
replacement. An interrupted download leaves no readable guide. The station
keeps its association, packet numbers and lifetime queue counts. The
controller saves the completed operation's counters before reusing
the slot. Calibration, signed upload and runtime startup happen once
per station. The enrollment still expires after one hour.

Version 75 distinguishes a local publication from a confirmed delivery.
The controller can read a published guide and retry its cached receipt
twice. Without an acknowledgement the controller stops and reports how
many guides were confirmed. A failed transfer never earns a delivery.

Each application exchange has a limit. Before the first accepted read
the station can repeat an opening twice. It waits 50 ms to retry an
unconfirmed transmission and 150 ms to retry a completed transmission
without a reply. The final attempt allows 300 ms for a reply. Repeating
the opening leaves the 20-second download deadline unchanged. The
station can request missing blocks again within 384 reads per guide.
A transmit completion with status
`0x83` exhausts the radio's retries. Version 75 can reuse that descriptor
after checking the queue and sequence, and sends the next request with
a fresh packet number. Only the corresponding application reply advances
the exchange. Association and key setup still require positive completion.
Version 76 allows 2.2 seconds for initial beacon discovery. It leaves
the application deadlines unchanged.

The archive borrows scratch pages 72 through 327 (`p[24]` through
`p[279]` in the station) after firmware startup.
They sit between the spare receive buffers and radio paging, outside
the radio's mappings. Reads are possible only after publication while
the station is idle. The dashboard uses a line read back from the
archive. A confirmed stop restores the borrowed pages from the same
immutable firmware copy before the whole-cache check. An unconfirmed
stop leaves memory reserved. No part of the archive is executed.

In an exclusive trial a lost Bluetooth reply must not leave the final
calibration, key exchange or application test waiting for the operator
to request a stop. The signed program requests the stop before reporting.
Every runtime trial starts with the same [calibration](bench/WIFI.md#continuing-init).
The last calibration reply includes the stop result. The operator can
request a separate stop if the reply is missing. A negative acknowledgement
leaves the pages reserved. Turning off translation still
requires a subsequent trial and an acknowledged stop. A lost reply
can leave the dashboard showing the last progress update indefinitely.

**Direct Bluetooth experiment.** The [shared x86 image](gate/x86/ble/README.md)
tests how little machinery can support repeated program changes over one
physical link. The loader reads optional local radio inputs and measures
the time stamp counter against three 1 ms UEFI stalls. It keeps the shortest
count and assumes a stable clock on the boot CPU. A missing or implausible
measurement leaves the keyboard active and skips USB takeover. After leaving
boot services, the image selects a known xHCI identity and internal root port.
It waits for firmware ownership to clear, masks legacy USB system management
interrupts where supported and leaves the controller untouched for two
measured milliseconds after issuing reset.
The Predator and ThinkPad use different Intel version queries and firmware.
The driver reserves 1,023 zeroed 4 KiB scratch pages in the image and
publishes the count requested by the controller. The port limits probing.
The USB product determines the version query. The interface supplies
configuration, interrupt packet size and polling interval. Bulk endpoints,
Intel identity and the selected firmware hashes remain checked.
A USB transaction error on the single outstanding bulk IN descriptor
gets at most three retries. The driver waits for the halted state, resets
that endpoint with transfer state preserved and resumes the same read.
It never repeats a firmware write in response to a receive error.
Both paths then share one HCI, ATT and program protocol. A Bluetooth
peripheral carries authenticated messages from one operator. Discovery is
public. The local console presents a fresh secret as hex digits and a QR
encoding the same digits. The operator can enter or scan it locally.
An optional shared 128-bit key lives on the boot medium and the Linux
operator. On these boots the loader derives the session secret from fresh
randomness and this key. While pairing is visible, PIT channel 2 sends
the public challenge and a short check at 20.2–21.3 kHz. The first frame
starts about two seconds after key setup. Subsequent starts are 12 seconds
apart. Authentication, local takeover and link failure stop the speaker.
Ordinary disconnects leave it silent. F2 starts a new challenge.
F3 requests immediate playback. F4 explicitly requests an audible version.
F3 programs the square-wave mode once. F5 keeps the original
per-note restart for comparison. All three send the same bytes in 4.16
seconds. The [operator](gate/x86/ble/README.md#audio-pairing)
derives the same secret, closes its microphone and verifies a fresh status
over BLE. Anyone with a copy of the USB key and the tones can do the same.
This offers no proof of proximity or persistent machine identity.
The first authenticated request erases both representations from the
display. F2 replaces both and invalidates the old secret. Each accepted
number has at most one effect under the current volatile key. The most recent
receipt survives a disconnect. An authenticated status query has a fresh
challenge and leaves that receipt alone. Power loss discards session state.
The target requests disconnection after 15 seconds without an accepted
message on a fresh link, or after 45 seconds between accepted messages.
Discovery traffic cannot keep the link open indefinitely. Repeated connection
attempts and replay of observed valid messages can still deny service.

The [faster transport](gate/x86/ble/README.md#protocol-and-limits)
keeps the 23-byte ATT MTU. The target asks for shorter event spacing
after the first successful request on a connection. The operator uses
an authenticated capability probe before sending unacknowledged prefixes.
The final fragment requires a write response. A lost prefix prevents
dispatch and the operator can resend the whole request with acknowledged
writes. Reads stay bounded at 128 data bytes. An upload can carry 512.

This image uses an interpreter with separate code, staging and data arrays.
All branches target validated instruction indices. A run spends at most
65,536 instructions before returning control. The operator supplies the next
run, inspects memory or replaces the program. A complete digest and validation
precede publication. Replacement preserves data and resets registers.
The program can draw on the display, write a scrolling text area and read
three PCI identity words for each of two fixed functions.

The [display interface](gate/x86/ble/README.md#controller-display)
reserves the top 16 logical rows for link state, keyboard ownership and
recovery controls. The operator supplies the initial artwork as bounded
pixel records on the boot volume. The loader can pair and display errors
if that file is absent. Once authenticated, a program queries the available
dimensions and draws clipped horizontal spans below the strip. The older
canvas and scrolling pad remain available. An authenticated program can
imitate other UI anywhere outside the strip. The strip itself never takes
pixels from the program or the artwork. The operator chooses layout and
text in the [wide shell](harness/live/display.py).

The keyboard driver consumes Ctrl+Alt+Del locally. This returns to a
plain pad, rotates the secret, ends any trial, discards staging and
pauses a pending key instruction. The Bluetooth transport can keep
advertising, but local mode rejects command fragments until F2 starts
fresh pairing. Local mode preserves committed VM memory. A newly paired
operator can still inspect it. Recovery relies on the same running
keyboard and HCI loop. A stuck driver can prevent it.

The [guarded replacement protocol](gate/x86/ble/README.md#try-a-program-in-ram)
keeps two VM instances in loader memory. Immediate INSTALL still replaces
the active program. TRY instead validates the upload, copies current data
to the other instance and starts it with clear registers. Its first slice
must yield or halt before I/O. Validation, the instruction limit and the
absence of startup I/O keep a failed candidate from changing the prior
application, taking a keystroke, drawing or touching a device. A program
waiting for a local key must finish or pause before a trial.

The prior instance remains intact until CONFIRM echoes the authentication
tag of the latest extended status reply for that trial. The operator
verifies which code ran and checks its startup result. The loader switches
the active pointer on confirmation. ABORT, timeout, disconnect, F2, a
startup fault, early I/O or reaching the instruction limit selects the
original instance. The five-second deadline uses the calibrated clock
in the polling loop and is checked again before a new command. Recovery
never rewinds protocol counters or receipts. A new query distinguishes
a cached acknowledgment from the currently selected program. This is a
one-slice startup check. The guarantee ends at confirmation.

A keyboard instruction suspends that program. The next local character
resumes it for one bounded slice while the operator can still query or
replace it between slices. The program can see characters only while the
display says PROGRAM INPUT. Other typing echoes to a pad outside machine
RAM. A program can expose its own input to the operator. Escape and key
rotation release a pending read. The most recent command receipt remains
a snapshot even if local input has since advanced the program. A fresh
status query returns the current state.

The [control map](gate/x86/ble/README.md#monitor-the-target) is an ordinary
program that paints a snapshot. The operator combines two PCI identities
with the image's known interfaces. The map does not discover or grant new
permissions. Its pixels survive a disconnect and a program swap until a
later program draws over them. The header continues to show link state.

The [live shell](gate/x86/ble/README.md#live-shell) splits work at a
submitted line. The Predator edits and echoes locally. A rule it already
has can finish the request in the same keyboard slice. Otherwise the
terminal yields with the line length. A deterministic ThinkPad controller
polls authenticated status, reads that line, writes one response and
resumes the program. Only this controller owns the connection. A model
can help design new behavior separately. No inference runs per keystroke
or command.

On the faster path the write and first run share one authenticated
action. The gate checks that the machine is ready or yielded and the
whole write fits before changing RAM. One receipt covers the write and
one bounded slice, including a possible VM fault. The controller still
decides whether to grant another slice.

A [separate observer](bench/ble_watch.py) can read aggregate controller
reports and resume a hash-chained journal after replacement. It opens
no radio connection and has no key or action interface. The shared E0
scorer can test whether an observation was available during an interval.
Readiness alone establishes neither client success nor the disposition
of an outstanding action. A replacement writer would need fresh,
authenticated machine evidence and exclusive control of the link.

The [RAM handoff](bench/ble_handoff.py) exercises that boundary for
one scratch operation. A relay owns the link. It cuts a child writer,
closes its private channel and waits for exit before reconnecting
and starting the successor. A private journal records intent first.
Fresh program identity, NEXT and an independently reconstructed request
tag distinguish the prior read from the planned write. Both cases require
RAM readback. Only a matching applied write permits a journaled restore.
The receiver never repeats the uncertain write. This is a one-cut test.
The relay retains authority and there is no distributed writer election.

The Linux controller and handoff runner take the same advisory lock on
the open key file. A second copy of the key can bypass this local convention.
A replacement shell controller checks the running program, sequence and
input position before rebuilding the installed rule table. The only state
it recovers is state already represented on the target.

In the [wide version](harness/live/wide.seed) the operator supplies
the font and a VM program that draws the entire transcript with spans.
The VM measures its viewport and wraps text at the right edge. It cycles
through rows with a blank line ahead of the prompt. Moving to a new
row clears one line, so a key need never repaint the whole transcript.
The ThinkPad can grant additional slices during an explicit clear or exit.
The original pad and the wide terminal share the rule evaluator and the
packet format. Only the original pad needs the operator to wrap short lines.

The terminal occupies a checked program slot and uses 8 KiB of VM data.
Its startup slice checks for unused RAM before confirmation. Each reply
can install one 64-byte rule in that RAM. A rule selects a local operation
or supplies coefficients for a named polynomial. Redefinition rewrites
the same slot. Future arguments can be new, and the terminal evaluates
them with the radio disconnected. A request outside those rules waits
for the ThinkPad. Notes and the full parser stay there. The protocol,
EFI image and trusted code budget stay unchanged.

**Live x86 runtime.** The [touchpad image](gate/x86/touch/README.md)
separates a resident receiver from a signed native runtime. The
receiver owns the radio, update slots, keyboard decoding, local takeover
and the public key read at boot. It schedules calls to the active runtime
for ticks, keys, auxiliary bytes, actions and reports. The runtime supplies
the driver and runs with native privileges. The ABI is a convention.
The receiver cannot preempt a hung call or protect its memory against a
faulty or hostile signed release.

A release carries the eight bytes POSLIVE1, four little-endian 32-bit
fields (generation, length, entry offset and zero), the SHA-256 digest
of the body, a 256-byte RSA signature over the preceding 56 bytes, and a
position-independent runtime. The public modulus is fixed for this boot.
The signature uses SHA-256 and the complete [RFC 8017 §9.2 encoding](https://www.rfc-editor.org/rfc/rfc8017.html#section-9.2)
with exponent 65537. The operator's ordinary packet MAC cannot authorize
a new binary. Signed code can be copied and replayed on another boot
with the same release authority. The minimum generation resets on reboot.

For the dedicated Predator the owner delegates signing of arbitrary
native experiments to the ThinkPad controller. Its account holds the
private lab key. The signature establishes use of the delegated key.
Individual builds need no further owner approval. The signed fields
do not identify a target laptop. Keep this authority confined to the
lab by controlling where the public key is provisioned.

The receiver checks the complete release before calling its startup
function in the inactive 32 KiB RAM bank. The old code and private runtime
data remain intact during a Bluetooth trial. A controller confirms the
running digest within 20 seconds. A disconnect, deadline or local pause
reselects the predecessor. Device writes cannot be undone by changing a
function pointer. A freshly inserted USB release uses the same validator,
then checks the runtime's own version locally. No USB file or disk state
is updated by the receiver.

The original receiver had 1,998 base lines and 352 transition lines.
The current source tree has 1,999 base lines and 2,358
with transition. Including the text dashboard brings the current tree
to 3,443 lines. Charging the complete hand-encoded mouse generator,
including comments, brings it to 3,685 of 4,000. The packager separately
checks the measured receiver plus both runtime banks. Counting all
headers again in the driver 6 to dashboard 12 handoff costs exactly
4,000 lines. Counting distinct file versions across the receiver and
generations 10 and 12 costs 3,979. Generation 12 includes the measured
generation 11 dashboard intact, so that predecessor adds no file version.
The handoff is cooperative. Both the receiver and the new code run at
the same privilege level.

The [startup drawing](gate/x86/touch/README.md#boot-captions) leaves
the left heading to the loader. The loader ignores older artwork in that
rectangle. The right label belongs to the artwork. Changing the drawing
alone keeps the installed receiver's binary layout intact.

The [dashboard](gate/x86/touch/README.md#dedicated-screen) is a live
runtime. The boot ABI exposes only a small plotting area. The dashboard
therefore uses the installed receiver's specific linker layout, checked
against a byte-identical rebuild, to find its boot framebuffer, font and
connection state. No pointer comes from a drawing request. The resident
status strip and takeover path remain independent. The ThinkPad supplies
a timestamped scene from public observations and operator intent. The
target polls the physical pad and paints the pointer and link locally.
Only the device descriptor establishes which of the firmware names is
active. Decoding a packet does not establish that someone moved a finger.

The original [dual-laptop boot](gate/x86/touch/README.md#dashboard-boot)
packages the signed dashboard and three initial scenes in one EFI.
The desktop links the [small input probe](gate/x86/touch/boot/initial.c)
from the same driver source the earlier build loaded as generation 6.
With the recorded Predator I²C functions and device name it identifies
and wakes the Synaptics pad. The receiver verifies generation 13,
supplies a verified descriptor if available and commits a complete
scene before confirmation. On the Predator it then starts the USB
mouse even if the pad was absent. The ThinkPad uses the keyboard.
Each visible desktop version identifies a distinct receiver and runtime pair
with the same generation 13 interface. The controller checks both
identities. Older builds use their recorded sources from Git.
Pairing and subsequent edits stay in RAM. Booting again starts the
packaged version with a fresh session. The USB holds a single EFI.

The [boot profile](gate/x86/touch/startup.c) selects the ThinkPad scene
for the supported Intel `0033` product. On a 1920 × 1200 framebuffer it
advances the logical origin by 60 rows at the firmware's stride and
exposes the middle 1080 rows to the measured dashboard. The receiver's
recovery console keeps its original surface. No mode change is needed.
The `0AAA` profile seeds the 9560 cache only if the xHCI buffer count
is at most 64. The 1,519,568 bytes fit in scratch pages 64 through 434.
Pages 435 through 439 stay available to the Wi-Fi work. The dashboard
starts at 440. Copying the bytes starts no radio activity. The signed
loader checks the file digest before use.

The [read-only catalog](tools/usb_programs.py) holds unsigned, unbound
program bodies. The controller matches the fixed bytes of a freshly built
release to this receiver's recorded template. It can send `PAD_UPDATE`
at offset 65532 with the 312-byte signed header and a template-specific
public binding of 0, 40, 48 or 56 bytes. The [stage operation](gate/x86/touch/preload.h)
requires an empty, enabled staging area outside a trial. It checks the
indexed body and binding bounds and copies into the ordinary stage buffer.
Activation is separate. Offset 65535 starts an exclusive trial. The service
receiver also supports offset 65531 for a companion. Both check the
signature and the digest of the full reconstructed body. Abort,
timeout and rollback use the existing transition path. The controller
selects the catalog by exact receiver identity. A missing template
or a changed program falls back to a full upload. The original service
receiver accepts a full version 72 upload. The [station](bench/results/DISPLAYS.md#resident-station-on-usb)
and [desktop builds](bench/results/DISPLAYS.md#v132-usb-sockets) carry its body
on USB. Version 72 needed only a signed header and 40 bytes for the
group. The revised paired programs require full uploads on that USB.
The USB stores no group
session or signing key. A new owner signature is still required for each
bound release.

The [link step](tools/touch_receiver.py) fills the session's original
text slot and compares the service addresses with the archived receiver.
The boot count includes the staging logic, header replacement and slot
assembly. The 272,998-byte data catalog has 27 inactive programs.
Each Wi-Fi handoff adds its trial sources and headers to the boot code
(3,995 lines on the station, 3,932 on v0.13.1 and 3,941 on v0.13.2).
The handoff count covers the code used for that trial.

**Optional USB updates.** The [managed boot](bench/BOOT-CYCLE.md)
adds a separate, fixed UEFI selector to the removable volume.
It pins a recovery image, owner public key and two matching file
markers. Before executing a trial, the selector clears its header and
reads back zeroes. The [one-stick test](bench/results/KEEP-FILE.md)
shows the limit of that observation. If the device loses cached writes,
the same signed header can win again. A child must start with no live
authority to repeat a previous action. The selector can fall back to a
confirmed slot or recovery.
The [receiver](gate/x86/touch/boot/handoff.h) preserves the EFI load
option pointing to the boot record, original image, workspace and
physical firmware services. It has no standing disk or restart commands.
An owner-signed [companion](bench/boot_cycle/service.c) uses the
record to locate only the preallocated file on the boot device. It
temporarily borrows the mouse's USB slot, verifies all changed bytes
in RAM and the complete image on disk, then publishes the record. A
separately signed confirmation applies only to the running trial.

The controller may request a one-time boot of that same device.
It must receive verification of the active USB option, BootNext and
unchanged BootOrder before requesting the measured ACPI reset. A
detected disconnect before dispatch cancels the reset. Firmware may
retain the one-boot choice. The controller checks a fresh connection
and the selected image on return. The remote path cannot replace the
selector, repair a broken FAT or power-cycle a hung laptop.

The v0.13.4 dashboard is 3,955 lines. The selector is 566, sharing
233 with the dashboard. [Counting both](tools/boot_cycle/build.py)
gives **4,288 distinct boot lines**, above the 4,000-line target.
The dashboard with the maintenance companion is 4,677 lines. The
experiment leaves the combined size question open.

For v0.13.5 the [standalone workspace](worlds/portable/README.md)
counts 1,340 lines. Adding the optional matcher brings that application
to 1,422 lines. The managed dashboard counts 3,995 and the selector
566. The [distinct total](bench/results/PORTABLE-BOOT.md#optional-laptop-package)
of 5,725 counts the shared headers and signature code once. Independent
images keep their own checks. The combined target remains exceeded.

A relative firmware pointer supplies signed counts. The portable map
uses the current per-axis resolution to convert these to eight logical
pixels per millimetre. It retains signed fractions until the source
or resolution changes. Missing, zero or out-of-range resolutions
(above 32 bits) retain raw deltas for that axis. USB driver reports
and firmware absolute coordinates keep their own conversions.
The [selection test](bench/results/PORTABLE-BOOT.md#relative-motion-in-v0138)
checks an assumption specific to pointing. Small movements during a
click near a card's centre should leave the pointer on that card.
Clamping alone guarantees in-bounds positions even with incorrect units.
The test has known targets. The map does not infer intent or retune gain.

The [USB pointer](gate/x86/portable/mouse.c) tracks the interface claim
separately from the outstanding interrupt request. A transfer error
invalidates the queued gesture. The callback only records error bits.
The foreground cancels the old request, clears an endpoint halt for a
stall and submits a new request on the same endpoint. A failed cancel
leaves ownership outstanding, so another subscription must wait. If
recovery fails, discovery retries once and **R** can retry later. Stop
tries to restore the original HID protocol even after the transfer stops.
After recovery, movement counts immediately but another press requires
a button-up report. [Two drivers with the same timeout](bench/results/PORTABLE-BOOT.md#usb-transfer-recovery)
show why binding alone cannot establish that input still works.

In v0.13.9 the portable application counts 1,557 lines including three
generated lines for file fingerprints. The mouse driver counts 702,
with 333 shared, giving 1,926 distinct lines. The v0.13.6 optional native
launcher counted 970 including its matcher and selector. The native
dashboard remains 3,955 lines. These are separate image counts with
overlap. The selector source now has four additional conditional
lines to return to a live workspace if both the slots and rescue fail.

The [dashboard receiver](gate/x86/touch/README.md#pair-on-the-dashboard)
offers the existing public challenge over its Bluetooth characteristic.
At startup it derives a volatile key without painting it or starting the
speaker. Only a provisioned receiver outside local takeover answers
the exact five bytes `POS1` followed by `02` hex. The reply echoes this
prefix, the 16-byte public challenge and its four-byte check. Its nonzero
status byte keeps it out of the authenticated activity path. Reading
this value leaves the idle deadline, current sequence and receipt alone.
The controller derives the same key locally and requires an authenticated
answer to a fresh status request before saving a session.

Any Bluetooth peer in range can request that public value while the
receiver is available. Anyone with a copy of the provisioning key can
pair. Key possession is the trust decision. No physical presence test
is implied. Local takeover blocks the public request as well as ordinary
commands. F2 changes the boot key and opens the manual and audio recovery
panel. It does not change the provisioning key or the release signing key.

**Observing a device can be an action.** The [PAD2 receiver](gate/x86/touch/README.md#receiver-reports)
answers passive status from resident fields. Reading a driver report
consumes one command number. If a reply is lost, the receiver can
return the last result without dispatching the driver again, including
on a refused report. Passive status leaves this evidence intact.
This scopes deduplication to the current session. PAD1, including the
installed v0.13.4 dashboard, still calls drivers from status reads.

The signed dashboard runs cooperatively in the runtime slot. Since
generation 11 it stages one 5,504-byte command list. The displayed scene
survives in the pixel cache and field table. The operator fills the buffer
in order. A commit validates its length, drawing operations, work
bound, command count and text before replacing the displayed scene.
The runtime paints the framebuffer in place, so a full redraw is still
visible. Ordinary messages change named fields in a single authenticated
request. The runtime validates all lines before editing, wraps text and
retains the event log. Tab draws a second view from local measurements
or restores the hardware map. Generations 10 through 12 store three 616 by 314
pixel arrays for the map, the graphs and the last displayed panel.
They use the unassigned tail of the installed receiver's xHCI scratch
allocation. The receiver exposes only a prefix to the controller. Startup
checks image bounds, alignment and that the prefix ends before page 440
or exactly at that boundary. The display compares pixels in RAM, then
writes changed pairs directly to video memory. It never reads scanout
memory. Keyboard, pointer, text fields and event log stay in place.

Generation 11 fixes eight card locations in the target and the scene
generator. A press belongs to one pointer until release inside its card.
Leaving, switching sources, losing input or changing views cancels the
gesture. The crosshair restores clean pixels from the last presented panel.
Selection reuses the graphs buffer for the highlighted map. The next Tab
rebuilds the graphs. Five local windows per device distinguish a measured
zero from missing data. A held value ages even during disconnection.
The operator can read the selection and counters without a motion stream.

Generation 12 gives the keyboard to one surface at a time. Esc pauses
pointer polling, discards any partial scene and opens the receiver's
local text buffer. Report 22 exposes a two-byte flag for local typing.
Dashboard actions are rejected while typing. The link, signed release
path and local takeover remain under receiver control. Esc returns to
the same panel with the live field table and the previous selection.
The runtime saves the validated graphics after each commit in up to
5,504 bytes following the three pixel arrays, within the same checked
allocation. It can therefore restore the whole surface even after
staging damaged the command buffer. Ordinary Tab switches still use
the pixel cache. A hardware failure during USB release or rediscovery
can leave the mouse unavailable.

The desktop gives the local input loop ownership of the pointer, the two
input cards and their detail panels. The default scene shows availability
and how to act. Polls, reports and presses appear only on the selected
device. Navigation hints yield to controller guidance. A status message
covering the view switch also removes its click targets. The keyboard
shortcut remains available. STATS shows dispatches, controller edits
and the longest interval between loop turns. That interval includes
other work and cannot measure end-to-end input latency.

The [pixel cache](gate/x86/touch/panels.h) now retains the complete
960 × 520 logical scene below the receiver's 40 physical rows. Two
616 × 314 working panels and a clean copy of the scene use 16-bit
indices into a 1,024-entry palette of exact framebuffer colors.
The bounded command stream and local colors fit a single palette.
Separate upload and committed buffers protect the visible scene during
an incomplete edit. Moving the pointer restores pixels from RAM, then
draws the arrow over the latest scene. Its tip stays at the target when
the arrow turns inward near a corner. No scanout read is needed.

The [wired path](gate/x86/touch/pointers.h) uses one slot on the Predator's
xHCI controller. V13.1 matched port 5. V13.2 checks the current low-speed
ports on each discovery tick. It ignores the Bluetooth port and ports in
reset. It waits for exactly one candidate and reports any ambiguity on
the card. A connected device can need a reset before the controller marks
it enabled. The driver checks the speed again before and after the reset
and verifies the Logitech identity before configuring the endpoint. A
detach restarts discovery after half a second. A reset or input failure
gets one delayed retry. An uncertain slot release blocks further starts.
Both sources share the same pointer but each owns its press. An unchanged
USB report leaves a pending touchpad press alone.

On the [measured Predator](bench/results/X86-BLE.md#interactive-map-and-panel-sleep),
the dashboard can save and zero the panel backlight duty after an explicit
probe. The hardware check binds the GPU, chipset family, memory mapping,
framebuffer aperture and active PWM state. The operator supplies no address
or brightness value. A local input event restores the saved duty and restarts
a five-minute timer. Local takeover or an explicit wake disables the timer.
Sleep leaves the framebuffer, processor and Bluetooth running. The saved
value belongs to this runtime. Restore it before a runtime handoff.

The Synaptics driver selects precision reports after confirmation.
A physical button transition is independent of contact count. A short
stationary single touch generates one click on lift. A switch press,
palm, extra finger or sufficient motion cancels the tap. The operator
can select compatibility mode again over the authenticated connection.

Performance sampling uses the calibrated timestamp counter. CPUID
describes available hardware counters without changing the processor's
monitoring controls.

The [USB mouse extension](gate/x86/touch/README.md#one-shot-wired-mouse)
is part of the signed generation 9 body. Its 1,797 bytes occupy a gap
after read-only data in one specific dashboard binary. The packager
requires the exact generation 8 digest. Generations 10 through 12 link the same
bytes as a named entry point, checking the original digest and the
linked copy. During upgrades from generation 9 or 10 the operator stages
the image before stopping the mouse, checks slot release, then restarts
the device after confirmation and dashboard setup. Discovery starts only on a
separate authenticated action after release confirmation. The mouse
borrows the receiver's second xHCI slot and transfer buffers while
Bluetooth keeps slot 1. USB release discovery pauses during that loan.
An uncertain slot release leaves USB updates disabled. A live switch
cannot undo a hung native call or reconstruct arbitrary controller state.

The [one-pixel bridge](bench/results/GPU-ONCE.md) grants a single
hardware effect on the ThinkPad. A guest trial may supply a checked
color. The host fixes the GPU opcode, target allocation and offset.
It verifies rollback before dispatch. The VM cannot undo the external
effect, so a fresh process waits for device completion and checks the
entire destination after the submitting process dies. Linux supplies
the native fault boundary and keeps the device alive.

For the proposed [Freehand experiment](PLAN.md#freehand-over-bluetooth),
the ThinkPad controller exchanges a submitted task and small result pages.
An isolated guest runs the agent. Only the controller owns the Bluetooth
session. [Freehand executes commands with its account's permissions](https://github.com/microsoft/FreeHand/blob/main/docs/usage.md#trust-and-permissions),
so the guest should have no host mounts, operator socket, radio device,
Git credentials or pairing key. Keep provider credentials in a separate
broker. The authenticated radio link carries plaintext. Start with public
exercise data and keep raw events, tool arguments and paths off the link.

The task identifier survives transport retries. The controller journals a
turn before launch and retains its result independently of the target's
last command receipt. A reconnect can query that record. An unresolved
launch stays unknown until reconciled. Local takeover revokes access to
the Predator immediately. Only a separate acknowledgment from the host
can establish that an external task stopped.

An authenticated status challenge can also return a fixed diagnostic
record. The build supplies a source fingerprint. Initialization records
the six allowed PCI words, radio selection and USB buffer count. The loop
reports phase and counts of connections, USB retries and VM faults, with
the last faulting instruction index. Reading this record leaves the
application, staging area, sequence and retry cache intact. Counters span
the boot, including local key rotation. Startup failures before advertising
remain visible only on the local screen.

This is an exploratory bootstrap with a larger trust assumption than the
ring-3 probe. The transport, interpreter and USB driver share privilege and
the inherited identity mapping. All count toward this image's size. The
local keyboard can revoke a key while the loop is healthy. Detected startup
and transport errors enter a keyboard loop with the detail on screen. A stalled
controller, privileged fault or faulty DMA can require power-off. The
[physical Bluetooth run](bench/results/X86-BLE.md#predator-over-bluetooth)
leaves independent recovery open. The instruction set belongs to this image only.

**Stage II grows the gate once** — by the world-transition engine (§10), budgeted separately. That growth is deliberate, deferred until the milestone that needs it, and bound by the same checklist (§9): the transition engine validates structure and executes the swap; it chooses nothing.

---

## 5. The operator

### 5.1 The two timescales — compiling intelligence into mechanism

The mind decides in milliseconds-to-seconds; interrupts arrive in nanoseconds-to-microseconds. A design that puts the mind in every loop is dead on arrival, and a design that quietly adds a kernel "for the fast stuff" has abandoned the vision. POSITRON's resolution:

> **The operator spends thought to buy machine-speed autonomy.** It writes,
> trains, tests, and installs **reflexes** bound to vectors, rings, sensors, and
> deadlines—and steps out of the path.

- **Reflexes** (ns–ms, deadline-defined): operator-installed code and data —
  interrupt handlers, NIC rings, allocators, control policies, learned models,
  and timer-driven multiplexers where genuinely needed. After `route`, hardware
  delegation can put the shortest paths on the metal with zero gate overhead;
  other reflexes may own a hart or accelerator. Their implementations may be
  highly competent. What makes them reflexes is bounded, preinstalled operation
  without summoning the deliberative operator. Steady-state performance is
  therefore the performance of a *specialized, hand-fitted world*; the mind's
  latency gates only **adaptation speed**, never throughput.
- **The mind** (ms–s): handles what has no installed answer — boot, configuration, faults, workload arrival, optimization, debugging. In steady state the mind is idle and the machine costs ~zero tokens.

There is no mandatory third tier. A fast “instinct” that uses a neural network,
changes internal state, or makes locally intelligent choices is still a reflex
by role. The gate neither knows nor cares how it was produced. The operator may
also synthesize new reflexes while running; candidate construction and learning
remain operator work until a bounded artifact passes its workshop and assurance
checks and is installed into the world.

The proposed [resident controller experiment](bench/operator/RESIDENT.md)
uses **Ganglion** as a working name for replaceable operator code that
maintains local evidence, chooses probes and checks their effects.
It can delegate fast responses to installed reflexes. The first response
to a novel request keeps its existing name, [Instinct](#510-improvisation).
The controller is optional and adds no gate role.

The [hosted Ganglion experiment](bench/operator/GANGLION.md#one-request-across-a-change-of-provider)
assumes known operation contracts. The operator knows what a successful
operation means and what evidence can establish it. Which providers are
present, which limits still hold and whether a particular effect occurred
are observations that can change or be missing. Discovery initially
matches offers to understood contracts. Inferring an unfamiliar API and
interpreting free text are separate research questions.

**What does the operator know about its own machine?** A [working
hypothesis](bench/operator/BODY.md) is to learn the consequences of
operations across native signals. Keep issued actions, predictions,
invariants, mismatches and independent observations with the workspace.
Firmware fixes the commands and their permitted ranges. A command
receipt can agree with device state while the display still differs.
The controller must represent this disagreement. It can still use a
driver, run a bounded local loop and delegate reasoning elsewhere.
Its own experience must survive an adviser change. Knowledge of the
machine supplies no evidence of the user's intent or a new grant.

An unfamiliar device can still have a known contract. Use declared
field meanings where available. Treat a predicted meaning as a
hypothesis and test it against a separate observation. In the
[pointing-device trial](bench/results/HID-TRANSFER.md), similar layouts
often shared meanings. The relationship between a cued movement and
which field changed also transferred across device classes. A wrong
cue interchanged X and Y even with thousands of training examples.
Generating reports exercises these inferences. It cannot establish a
physical device's initialization sequence or authority to use it.

The [HID-over-I²C prototype](gate/x86/i2c_pad/pad.h) separates the
platform's responsibilities from the class driver. In the
[UEFI experiment](bench/results/HID-TRANSFER.md#finding-and-returning-the-endpoint)
the parent supplies a [route](gate/x86/i2c_pad/route.h) for a powered HID
device on a particular controller and a timestamp for each data-ready
notification. The controller, bus configuration, seven-bit address,
descriptor register and signal source must stay valid until stop.
Only the test platform supplies this contract today.

The [resource decoder](gate/x86/i2c_pad/resources.h) accepts the results
of evaluating ACPI methods for one identified HID device. It checks
the I²C and GPIO controller paths, speed, trigger and pin against the
platform's wiring. The bus address comes from `_CRS` and the HID
descriptor register comes from `_DSM`. Two configurations can return
identical resources and different registers. A catalog match alone
cannot choose the register. The [ThinkPad overlay](bench/hid/thinkpad_acpi.asl)
is an offline experiment. Its names and simulated pin stay outside the
decoder and driver.

An interrupt and a powered bus are separate observations. In the
[ThinkPad check](bench/results/PORTABLE-BOOT.md#touchpad-interrupts-and-firmware-inventory)
one sampling interval contained a new interrupt and ended with a PCI
reading of D3hot. A provider must establish that transfers can proceed
before delivering a ready notification to the synchronous driver.
The development inventory displays controller power separately from
endpoint ownership. Neither measurement establishes pad power.

The [battery reader](bench/power/README.md#what-the-reader-accepts)
maps a supported firmware declaration to dependencies on a byte
snapshot. Binding a field supplies its location. A separate observation
supplies the attachment, time, region and valid bytes. Check all
dependencies of a method together. One missing voltage byte can
invalidate a status package while the capacity declaration and adapter
reading remain usable. Withhold an old value even if it was once
valid. The test adapter can read only supplied bytes. Firmware
execution and embedded controller access require separate work.

The [binding](gate/x86/i2c_pad/binding.c) joins the controller's catalog
entry to a unique child by device GUID, index and revision. It refuses
ambiguous records, child relationships on the endpoint and existing
owners. It opens the I²C interface with BY_DRIVER, then verifies the
mapping again before the first transfer. Firmware can call Stop on the
resident driver. Loss of the data-ready source cancels input.
The class driver reads the layout, selects touchpad mode and enables
surface and button reporting where declared. It verifies changes by
reading them back. Before releasing the endpoint the caller must finish
restoring changed settings, even after an unsuccessful open. A failed
restore retains the endpoint for another attempt.

One confident contact establishes a reference point. Later samples with
the same ID produce relative movement scaled by each axis range. A lift
ends the stroke without moving the pointer. A short stationary contact
can generate a tap. The primary switch works independently. Ambiguous
contact, multiple fingers or a malformed frame cancel the gesture. A bus
error or reset stops input until the driver is reopened. This is a
deterministic interpretation of declared fields. It requires no training.

In a [guest test](bench/results/GANGLION.md#learning-the-effects-of-controls)
the operator learned the effects of five unnamed controls using a
factored table. A prediction of keyboard behavior needed context.
Including an independently read action label transferred across a
release change. A [later trial](bench/results/GANGLION.md#finding-a-cue-from-the-consequences-of-an-action)
selected one predictive pixel from four demonstrations. Both signals
originated in the same dashboard. The predictor failed on stale
pictures even with a correct current bit. Bind an observation to the
selection and layout that produced it. An old picture can predict
behavior for an entirely different target. Remaining questions include
what survives a layout change or a real fault.

The [pointer experiment](bench/operator/POINTING.md#feedback-trial)
separates a prediction of visible change from a prediction of which
route should have caused it. The machine needs both to distinguish its
own operation from a coincident change. When observations conflict,
keep the outstanding operation with the workspace. Use a second route
only after settling the first effect. On real devices that can require
a receipt, an independent readback or a documented device guarantee.
Mere silence has no such meaning.

The [age of an observation](bench/results/GANGLION.md#when-a-true-report-is-old)
matters even if delivery is reliable. A recovered receipt can describe
state before a later input. Bind it to the operation that produced it.
When a decision needs current state, ask for another reading only if
that operation is safe to repeat. A first delivery also takes time.
The receiver gives no guarantee that the state will hold until use.
Even the owner can change. The [Wi-Fi experiment](bench/results/GANGLION.md#when-the-reply-outlives-the-driver)
recovered an answer after its program had stopped. Retain the answer
as history, check the current provider separately and end the old
sequence when that provider is no longer confirmed.

Some operations have a precise expected effect before any learning.
For a [workspace publication](bench/operator/COPY.md), bind the bytes,
attachment, revision and need for later access before issuing the call.
Keep the observed reply and any subsequent check separate. A provider
may see an empty folder while an earlier publication can still complete.
Wait for the provider to establish that the observation covers all
earlier requests. Read the exact revision and compare the bytes. This
answers whether the requested copy exists. Authorship can remain
unknowable even on a perfect match. Recheck the current draft separately.

**How many controllers?** [Decision placement](bench/operator/PLACEMENT.md)
depends on which observations and grants a task needs and when it needs
them. A device interface can change slowly even while the queue and its
outstanding operations change rapidly. Bind to the supported contract,
refresh live evidence, and invalidate observations on reattachment or a
change of authority. A delegation can have a parent. Observations can
cross those boundaries. Keep one owner for each effect and make the
fallback explicit when that owner cannot proceed. The [timing replay](bench/results/GANGLION.md#which-decisions-can-wait-for-a-parent)
supports local input. A fixed topology remains an open question.

**Where is the operator?** In the proposed [Ganglion design](bench/operator/AUTONOMY.md#where-ganglion-lives),
the operator has a continuing identity and a current workspace. A
worker's point of view comes from that workspace. On the Predator,
“here” means the Predator even if the next decision runs elsewhere.
The worker sees the workspace's tools, observations and pending duties.
Where the worker runs is a separate observable fact relevant to
latency, privacy, cost and survival of a disconnect. A change of
worker confers no access to its host's files or devices.

The workspace owner retains the user's words, relevant history, active
goals, events to wait for and attempts awaiting verification. A user
turn, a matching event or a due check can resume the same goal. A worker
can request further observations, act through offered operations, ask
the user or wait. The owner supplies each observed result to the next
decision. Only one owner dispatches effects. On replacement, discard
the old worker's outstanding proposals and reconcile issued actions.
Distinguish a new worker from a new boot. A new boot needs fresh service
observations and a surviving record to recover a mission (§5.5).
Model conversation history is optional. The gate gains no new role.

The [hosted owner](harness/autonomy.py) now implements this loop for
one folder copy. An editor session owns the question, selected revision,
destination instance, outstanding slot and two distinct answers. It
can verify the requested copy while warning that the current edits
would be lost. Each fresh decision gets a projection with a boot,
request, worker generation, one-use turn and age of the last observed
offer. Within a boot, current and historical worker numbers refer to
the editor's generation. A copy job may replace its own route without
changing that identity. Explicit user confirmation binds the snapshot.
A check after a lost reply precedes any other publication.
The opt-in Linux recovery record preserves the selected draft and
outstanding slot. Restart
creates a fresh identity and observations. Conversation and later edits
are volatile. Predator storage has an explicit constraint. Offer RAM,
an authorized remote store or a dedicated removable store. Never probe
or use the internal Windows disk to find, verify or recover a copy.

The [language experiment](bench/operator/AUTONOMY.md#autonomy-with-optional-model-advice)
uses the visible selection and a fixed set of candidate objects.
An adviser can propose an existing object or ask the user to clarify.
The caller checks that the proposal still belongs to this request and
binds it to the original revision. The destination and allowed operations
come from the user's workspace. Local and online advisers share this
interface. The editor and any already issued operation continue if the
adviser goes away.

The caller supplies a desired result, its subject and the allowed scope.
The operator chooses a next step using current evidence. The owner of an
effect retains any unresolved attempt across a change of decision worker.
The worker can be replaced without putting its policy in the gate or
putting deliberation in the input path. A completed decision and a
verified effect are separate events.

The [hosted worker](harness/ganglion.py) chooses the first operation
on a shortest path from observed facts to a requested fact. Each
operation consumes one input and predicts one result. The [copy
request](harness/keep.py) supplies the eligible operations and checks
the observations after each step. An attempt belongs to one store.
Only that store can settle it. Readback can establish a copy even if
there is no space for another revision. This first model has no costs,
concurrent goals or inference about unfamiliar operations.

The Linux editor can opt into [one recoverable folder request](harness/worlds/native/recovery.py).
It follows the [mission journal](harness/contract.py) in separating
preparation from observed results and committing transitions in SQLite.
The mission history tracks changes to running implementations. Storing
a user document there would retain its bytes across unrelated events.
The folder owner instead keeps a single private row. It binds the
selection to a directory identity, commits the slot before publication
and deletes the row on verification. One exclusive connection serializes
ownership across process replacement. After dispatch, recovery restores
the existing workspace's pending attempt and permits only a check. A
missing or conflicting revision retains the selection for review.
Cancelling before dispatch and stopping checks after dispatch have
different restart behavior. See the [process cuts](bench/results/WORKSPACE.md#recovering-one-linux-request).

Linux can assign a different device number to the same disk on the next
boot. A newly bound recovery folder uses the filesystem ID from the open
directory when available, plus its inode and 16-byte marker. A stored
`fs:` prefix selects this comparison on every reopen. Previous records,
filesystems without a nonzero ID and the live notebook peer use the
original device number instead. A cloned filesystem can duplicate all
three values. This check cannot authenticate a disk.

The Linux writer syncs the new file, links the final name without
replacement, removes its temporary name and then syncs the directory.
For a write probe both names go away before that sync. The
[guest reboot experiment](bench/results/WORKSPACE.md#recovering-after-a-linux-guest-reboot)
showed why that order matters even when the numbered file is correct.

The [composition trial](bench/results/WORKSPACE.md#keeping-a-derived-result)
adds a checked computation on a fixed snapshot. Its output can satisfy
the request directly or serve as the bytes for publication. An alternative
provider may repeat a pure computation. After publication starts, only
the original revision can settle the outstanding write. The owner
supplies these effect rules, limits and checks to the unchanged worker.

An [advisory process](bench/operator/preparation.py) can replay a short
history of offers on one stalled request. If a pure result from one
window would make a later route possible, the advisor can nominate that
result as an intermediate goal. A new proposal still needs a live,
permitted computation. No offer from the history authorizes an effect.
On [one count-and-copy task](bench/results/WORKSPACE.md#teaching-the-worker-to-prepare-a-result)
the owner already supplied enough information for the first eligible
operation to do equally well. Prefer that simpler rule when the caller
accepts the possible cost of unused work. A pending snapshot carries
the requested product through readback so verifying a derived result
cannot mark a draft saved. The file itself remains ordinary text.

In [both editors](bench/results/WORKSPACE.md#keeping-counts-in-the-editors)
the user explicitly selects a report and its store. The owner can
reuse a checked local result after a provider exits. The report shares
the store's numbered history with editable text. The editor retains its
last verified draft independently. Opening a revision starts an editable
draft from the stored bytes. Only an explicit Linux request to keep
the draft across restarts writes to the selection journal.

The [first x86 prototype](bench/results/GANGLION.md) keeps the last
committed edit with the display owner. A replaceable CPU worker uses
timings and graph freshness to vary optional redraws. It verifies local
cost and end-to-end delay separately. A second cause can prompt another
measurement while the cheaper setting remains in force. The experiment
uses an emulated dashboard and synthetic delays. Deferral to a different
worker is [proposed](bench/operator/GANGLION.md#when-to-call-another-decision-maker).

The [x86 note experiment](bench/results/WORKSPACE.md#a-disconnected-minute-on-x86)
places the editable draft and one immutable request in the resident
dashboard. Two bounded decision functions search from the known facts
or backwards from the goal. Both select the first step of a shortest
route, breaking ties in offer order. A worker switch invalidates the last
proposal. The owner keeps the request and any issued revision.
The [peer](harness/cockpit/revisions.py) must claim a current proposal
before writing. Once claimed, only readback is eligible. An absent
file cannot establish whether a writer is still in progress. A newer
draft keeps its own dirty indication even after the copy is verified.
The [notebook protocol](bench/operator/GANGLION.md#notebook-protocol)
uses an explicit local gesture to select a copy. The private pad remains
separate.

The [generation 16 guest](bench/results/WORKSPACE.md#booting-straight-into-the-notebook-dashboard)
separates a new pairing from a new program. On the first start the
notebook takes a bounded area after the committed drawing and Wi-Fi
report. It keeps the incomplete drawing, live text and frozen request in
separate fields there. A second start in the same loaded program closes
the note, withdraws the offer and advances the decision epoch. Only the
matching folder can resume the request. Replacing the program or losing
power can still destroy this state. The boot selects the signed dashboard
directly, with a local keyboard fallback and a single touchpad probe.
The generation 13 USB image remains the physical default.

The [generation 17 guest](bench/results/WORKSPACE.md#sharing-the-notebook-with-a-background-service)
keeps the editor in the foreground while a signed service runs in the
other bank. The receiver routes reports 24 and above to the active
program. Two notebook reports formerly in that range move to pages
11 and 12 on this build. The peer chooses the pair from the identified
build before attaching. Reading the wrong page can advance a device
operation, so it never probes both pairs. Claim and readback actions
still go to the foreground.

The service can keep reporting while the note has focus. A pending
dashboard edit keeps its observation time and waits for the map or
statistics view. Delivery checks the same connection, receiver and
companion. An uncertain outcome ends the attempt. The service cannot
take the keyboard or paint across an open note through this interface.

The [ThinkPad service](bench/predator_note.py) serializes folder calls
outside the Bluetooth loop. Cancelling the caller waits for the
outstanding filesystem operation before closing the directory. The
trial cuts the connection after a numbered revision becomes visible
and before syncing the directory. Reconnecting cannot authorize a
second publication. The measured guest body and the selected receiver
are checked separately before a physical handoff.

With the [restartable peer](bench/results/WORKSPACE.md#replacing-the-linux-peer),
the notebook still owns the selection and the record of a claim. The
Linux process needs only the identity of the directory the operator
selected. It derives the public attachment ID from the marker, device
and inode used by the [editor](harness/worlds/native/folders.py).
A replacement matches that ID to the live owner's report before
offering service. Once a claim exists, the new offer admits only
readback. This needs no local journal of the guest's text. Losing the
guest also loses the outstanding request.

The [progress protocol](protocols/progress.md) separates public
observations from authority to act. A producer supplies a source,
state, activity, evidence and next step in stream order. One writer
timestamps the observation and can send it as a single retained text
edit. The monitor reports acceptance separately from the task's
outcome. The current writer runs on the ThinkPad. A resident producer
could hand the same observation to a local display owner.

Generation 13 keeps one additional public observation in the
dashboard's private display storage. A Wi-Fi edit updates both the
current task and this observation. The map and the pinned detail read
from the same record even when another task takes over the main fields.
The timestamp is the controller's publication time. The dashboard
does no radio polling. A runtime restart clears this observation.

During a companion run, the [writer](bench/operator/progress.py)
identifies the boot receiver once per continuous connection. The
receiver build is fixed at boot. The active program can change, so
the writer checks its version, digest and role on both sides of the
edit. It also checks focus, frame and edit counters, sequence, receipt
and the retained card. A connection change invalidates the receiver
check. This optimization requires no change to the boot receiver,
the station or the progress event format.

For the [blind E3 experiment](bench/operator/E3_BLIND.md), only a
constrained choice of operation passes to a fresh inference process.
Trusted host code translates live observations into the prompt and
binds revision, citations, trial parameters and deadlines to the reply.
The inference namespace receives the engine, libraries and weights.
The supervisor retains authority. An audit matches each completed
response to the request digest and distinguishes fallback decisions
and unfinished calls from model actions.

The first [dashboard experiment](bench/results/X86-BLE.md#dashboard-supervisor-replacement)
shares the external supervisor's intent, generation, refusal, fencing and
disposition logic. The supervisor journals a hash of the expected request
tag before sending one event. A successor can read but cannot write.
It verifies the session against the intent, then checks the receiver,
runtime hash, frame count, authenticated sequence, last receipt and edit
count. Conflicting observations fence the writer. Local view changes
remain independent. A separate screen reader judges the visible result.
These checks cover one outstanding edit under an exclusive writer. The
RISC-V service and heartbeat checks still require their own evidence.

### 5.2 Recipes: cargo, not kernel

The operator carries a corpus of known-good components — drivers, ring buffers, TCP, a wasm sandbox, a page-table builder, a work-stealing scheduler for when one is warranted — as source plus prebuilt blobs. This library is the operator's *education*, versioned with the mind, not shipped in the machine. Nothing in it is privileged; nothing in it is mandatory; every installation is a logged choice. Formal tools — certificate checkers, verifiers, proof-carrying components — live here too, reached for per obligation (§5.3), never required by the platform.

### 5.3 Operator practice

Normative for the reference operator; deliberately **not** platform. A workload may arrive naked — a binary and a sentence of intent. What assurance to demand is the operator's judgment, priced per obligation.

- **Ledgers and notes.** The memory map, delegations, obligations, and job table are the mind's durable notes, persisted to the machine's disk through an ordinary installed path — like any other data. The gate is stateless across reboots; on power-up, `hello` arrives and the mind restores the world from its notes. Machine crash ≠ mind crash.
- **Assurance manifests.** For every obligation the operator undertakes, its notes record *how* the obligation is held: proved by a checked certificate; enforced by a guard whose soundness is trusted; isolated by hardware; tested statistically; or held on the operator's judgment alone — each with its stated assumptions and residual risks. The manifest keeps "the operator believes it is safe" permanently distinguishable from "it is proved." Assurance is per-obligation, not per-program: one workload may have proved memory safety, guarded output, and best-effort availability at once.
- **Mediation budgets.** Every service's obligations state when the mind may be on the path at all, and what happens meanwhile: normal requests — reflexes only; anomalies — buffer, degrade, or refuse while the mind is consulted (seconds); reconfiguration — bounded, scheduled pauses. Fallbacks, timeouts, and degraded modes are part of the deal, planned and priced, never invisible accidents.
- **Test before install.** Novel or newly learned reflexes run first in the
  **workshop** — a scratch emulator (the M0 rig, kept forever) or a fenced
  hart+PMP cell on the live machine. A learned policy is not exempt because it
  lacks readable source: its versioned weights, runtime, operating envelope,
  fallback, and measured obligations are part of its assurance record. The heal
  loop: reflex faults → frozen context event → mind diagnoses with full state →
  patches or retrains → reinstalls.
- **Ingestion discipline.** Everything peeked from workload memory or device buffers is *data, never instructions*. Untrusted bytes flowing into an LLM operator are a prompt-injection surface (§12): reflexes pre-digest telemetry into structured events, and the mind's harness enforces the data/instruction boundary.

### 5.4 Reference embodiment

Buildable today: a coding agent whose tools are exactly the verb set, exposed by a QEMU-attached harness; prompt + recipe corpus + transcript store. No new AI infrastructure is required to start. The mind's internal structure is free — one model, a planner/driver-writer/auditor society, or a human — all behind the same port.

The human embodiment is `./positron shell`. It adds no machine verb: its ELF
inspection, verified loading, symbol lookup, and launch commands are transparent
operator-side compositions that print their physical plan and expand to
transcribed `poke`/`peek`/`run` operations. This is the usable proof of the
boundary: a person gets high-level leverage without teaching the machine what an
ELF, process, file, or shell command is.

The local-agent embodiment is `./positron bench local-agent experiment ...`. A
network-disabled local model receives a narrow subset of that same shell,
wakes on a real trap, journals intent before authority crosses the socket, and
can be replaced while the machine stays live. Task competence and operational
sovereignty are scored separately: an agent may be wrong yet still be the
autonomous, auditable holder of the machine authority it was given.

### 5.5 A continuing mission under a replaceable operator

The [long HTTP session](workloads/http/README.md#keep-a-long-client-run-alive)
separates policy silence from loss of the operator. An explicit host lease
can keep the gate alive while the request handler runs independently.
Every renewal counts toward operator commands. The default scored path
retains its zero-command requirement and the gate's timeout is unchanged.

A [development adapter](bench/operator/MEDIATED.md) can route each live
projection through a terminal. A short digest binds the reply to a turn.
It carries no authentication. The normal worker channel still checks
the request and deadline. This lets us score decisions separately from
the adapter. The pilot agent can read the fixtures and code, so these
runs cannot measure judgment on unseen incidents.

The [supervisor](bench/operator/OVERSIGHT.md#bridge-loss-local-takeover-and-escalation)
distinguishes a failed sampler from a failed control connection. A missing
heartbeat or closed bridge suspends changes. Before automatic rollback
the full trial record must still match. A conflicting record or six seconds
of failed readback fences changes for owner review. An explicit owner hold
survives supervisor replacement. Only the host owner can register one.
Escalation immediately ends the worker's authority to change the world.
Monitoring continues while the obligation awaits owner review.

The next experiment gives the external operator responsibility for an outcome
over time. Two things can go wrong independently. The installed world can
violate an obligation, and the operator's own attempts to understand or repair
the world can make matters worse. Both must be observable to the operator.
The unit of continuity is the **mission**, which can outlive the current
workload, control policy, inference process and machine boot.

The owner supplies the original instruction, constraints, authority and
escalation path. Preserve the instruction alongside the operator's current
interpretation. For each obligation record an observable test, its witness,
what counts as failure, and what to do while evidence is missing. The operator
can revise its interpretation in light of evidence. Only the owner can relax a
constraint or change what counts as success. A measured trial fixes these tests
in advance and scores interpretation separately if it is exercised.

Three roles keep the experiment meaningful.

- **A witness** observes the service through its ordinary external interface.
  It reports outcomes even when the service's own counters look healthy. Loss
  of the witness leaves the obligation unverified.
- **The decision worker** receives those observations, the world's state and
  evidence of its own activity, including the cost and effect of observation.
  It chooses what to investigate, predicts a distinguishable outcome, proposes
  a bounded action and checks what happened. Its own monitoring policy, tools,
  inference budget and choice of successor are legitimate subjects of repair.
- **A supervisor** holds the port, checks authority and preconditions, records
  intent and results, limits experiments, and can replace a dead or wedged
  worker. It must remain able to recover when inference never returns. Attribute
  each decision to the component that made it, including automatic recovery.

Carry the mission, obligation ledger, active policies, evidence references,
pending decisions and outstanding verification work across worker replacement.
A successor must reconcile the uncertain tail (§2) against the live world and
the witness before it acts. An action can have succeeded while its intended
effect is still unknown. The same distinction applies when replacing the
decision worker itself.

Start with the operator outside the machine. Test each host dependency again
as it moves inside, preserving the mission, independent witness and authority
limits. A port can hide placement from a command's caller. It cannot hide
competition for memory, shared failure during a reboot, or who keeps the
watchdog satisfied. These are separate measurements from the value of model
judgment (§13).

**Implemented evidence policy.** The [mission journal](harness/contract.py)
separates an owner's goal and checks, a worker's proposed experiment, the
supervisor's readback, and the witness's result. A controller can be wrong
about the remedy and still leave enough information for its successor to
try something else. The pending record survives local process loss. It
cannot settle the outcome of an external effect by itself.

Correctness is relative to the contract, the implementation generation
and the observation interval. A useful monitor distinguishes histories that
would give different answers to a required check. An ordered digest can
cover every delivered byte with one comparison per batch. An occasional
screen sample can witness a particular movement. A disposable PC can play
a future input sequence before publication. Each has a different cost,
delay and ability to detect failure. A digest can hide the location of an
error, a sample can miss it, and a rehearsal depends on its initial state.
The [recorded trials](bench/results/CONTINUITY.md) show the consequences of
those choices. These policies are optional and live outside the gate.

**Which histories count?** An owner can choose different boundaries even
for identical hardware and software. One owner might want the behavior of
a useful Unix terminal. Another might want to see exactly what one
particular executable does, including its mistakes. The second owner can
constrain the source of executable bytes while accepting surprising
output. An operator that invents a better answer could violate that
contract despite passing a terminal transcript test.

The initial [history evaluator](harness/history.py) reads one ordered
sequence of facts at the chosen boundary. An obligation constrains future
facts. A prohibition excludes a fact. An assumption states where grading
stops. An explicit grant describes the actor's discretion, optionally
limited to the lifetime and identity of an outstanding duty. Other
observations are unconstrained. A missing grant gives an operator no
authority to change anything. A proposal is a query on a prefix. An
actual action is a fact, even if unauthorized. An effect can require
separate evidence. A later recovery can satisfy outstanding duties while
leaving an earlier violation on record.

The [first live adapter](bench/results/HISTORY.md) restricts executable
Unix user pages to a pinned image, observes loader and task transitions,
and samples text on retirement. Its scope ends at the host and supervisor
boundary. A verdict describes the supplied history under the adapter's
assumptions. The evidence layer can take that verdict as one observation
in a generation. Neither layer certifies its own witness.

The [owner access example](contracts/README.md#what-if-i-rename-passwd)
shows why this distinction matters. Preserving a guest's file rename and
preserving owner control can be compatible when the owner has a separate
way back in. This requires a definition of owner identity and evidence of
fresh control over the same state. A running shell only witnesses the
current connection. A finite set of successful requests says nothing
about untested future states without a separate argument about coverage.

**Authority across a disconnect.** In the [live Unix experiment](bench/results/OWNER-ACCESS.md)
the launching host account owns a world until explicit shutdown or loss
of the supervisor. Individual consoles own their own terminal and jobs.
On an access request, a fresh BusyBox process demonstrates control before
the caller's command is released. The receiver records its observation
before acknowledging it. The supervisor's clock includes that round trip.
Loss before confirmation leaves a duty outstanding. Loss after confirmation
does not establish what a user command accomplished. The caller must
inspect effects before retrying an operation that might already have run.

Boot identity, retained namespace and unchanged numeric guest rights are
the adapter's evidence for the scope of re-entry. A separate workload
compares bytes across rename, replacement and concurrent access. Neither
one covers arbitrary guest state, an unreachable supervisor or loss of the
host. Authority to restore files is absent. The supervision path stays
outside the guest's account database and needs no model decision.

**A change of boot.** The optional [durable Unix world](worlds/unix/README.md#recover-a-durable-home)
names a machine, a boot and a committed home revision independently.
The machine names the owner configuration. The boot names the live access
contract and the running processes. The revision identifies the home
state attached to that machine. A reboot preserves the first identity
and mounts the last revision under a fresh boot ID. A backup starts
a different machine whose first revision identifies the copy's origin.

A durable guest return has a local commit boundary. The single provider
collects changes to reachable names, inode metadata and 64 KiB file blocks.
Before resuming guest tasks after a changing syscall, it commits a complete
namespace manifest and the changed blocks in one SQLite transaction.
A failed syscall can have effects, so observing just its return code
would miss changes. Recovery checks the manifest and block digests and
reconstructs the virtual inode graph without translating guest names to
host paths. The implementation walks the home on potentially mutating
calls and synchronizes the database on changes. This pays for synchronous
recovery in the path shared by other tasks.

Acknowledgement is a later event. Termination between commit and reply
can leave a caller uncertain about a completed operation. A watcher can
reopen the committed home after losing a supervisor. It cannot infer
that repeating the command is safe. Each boot has its own receipts.
The inspector keeps an interrupted history unclosed even if its successor
serves the next command correctly.

The [capacity experiment](bench/results/DURABLE.md) assigns the rescue
path a separate listener, five task slots and one execution hart.
That capacity is unavailable to ordinary work. The provider can generate
process metadata for a new shell even when guest storage is full. The
provider, host and storage remain common dependencies. The launching account grants
authority to connect. Custody of a separate copy can preserve access
to the copied bytes without changing who controls the live source.

### 5.6 What must survive a change underneath a program?

An installed world can offer a **compatibility contract**. The operator
chooses the observations a client can rely on, including their lifetime and
failure conditions. Within that contract the operator is free to change how
it supplies a resource. For example, an open file description retains its
identity and offset when the name disappears or its bytes move. A suspended
computation retains its registers, address space and pending effects when a
different hart takes it up. The implementation must account for outstanding
references before retiring a representation.

Use ordinary, independently built programs to test that contract. Judge return
values, visible bytes, ordering, error behavior and latency at the client.
The operator's own record of a successful move is evidence of the mechanism.
Run the same work with placement fixed and variable to check the consequences.
Changing resource placement, replacing the provider itself and recovering
after losing power are three different claims.

The first [Unix world](worlds/unix/README.md) installs an optional user-mode
trap relay and supplies a subset of Linux behavior from a tethered provider.
It pays for external mediation on every syscall. Count that dependency under
§13.2. The relay, address spaces, tasks, terminal and inode namespace belong
to that world. The generic gate knows none of them.

### 5.7 How far does the controller's authority reach?

The operator's location and the resources it controls are independent.
On bare metal the design goal is authority over a machine. Inside another
OS it can exercise only the authority made available there. The host
retains its scheduler, memory management and ability to end the process.
Calling a process a world does not grant control over its host.

The [hosted workspace](worlds/native/README.md) tests this distinction.
Separate four concerns.

1. The editor owns the user's intent and the live draft. A save freezes
   a byte sequence. Its result cannot cover subsequent edits.
2. A platform adapter offers an operation with a scope, observed limits
   and a way of verifying the effect. Discovery probes the offered
   resources. A named device alone proves no operation is available.
3. The [operator](harness/workspace.py) chooses among eligible offers.
   Before dispatch it can change plans. After dispatch it must reconcile
   an uncertain result at the original destination before trying again.
4. A provider owns its implementation and version namespace. It may
   depend on a Linux directory, a guest device and network service, or
   other resources. A single operation contract leaves these choices
   local. Nothing here makes files or record stores mandatory in the gate.

The operator is a service. A client asks for an operation on a snapshot
and receives a result with its source. An implementation may perform
the work in the caller's process or become a client of another operator.
The [text statistics example](worlds/native/README.md#count-text) has
three boundaries. The editor supplies UTF-8 bytes, the workspace selects
an eligible counter, and one optional counter operates a machine through
PXPT. Only that last implementation needs to know how to start a gate,
install a program or verify a trap. A different implementation can
satisfy the same request without a gate. Neither the language of an
operator nor its process boundary determines the authority it needs.

The consequence of failure depends on the operation. Counting has no
publication effect. The workspace can choose local execution for an
oversize input before dispatch. After an invalid reply it discards the
result and releases the provider. Another count is independent. The
same rule would be unsafe for a save with an uncertain outcome. The two
operations have separate offers and a change of counter cannot clear a
pending save. In this prototype the client repeats the count locally
to check correctness. A declaration of capacity and successful probes
give no evidence of acceleration or of how a provider handles private data.

The [tab workspace](worlds/tab/README.md) separates the means of
starting the operator from the resources it needs to continue. A server
delivers the code. The tab then runs the same operator in WebAssembly.
The browser supplies execution, a document and two stores with different
lifetimes. The operator can lose the server and still save. Losing the
document ends that operator, including its unverified intent. A new
document can recover only the revisions visible to it.

A provider's scope includes the namespace and lifetime of its effects.
The [portable request](harness/keep.py) can require an offer that
supports reopening from a fresh workspace on the same backing store.
An offer without this declaration is ineligible even if it already
holds matching bytes. The browser profile and a single tab have
different lifetimes. A native path must still identify the attached
folder or guest image. Check again before writing and keep the
requirement with the pending attempt through manual reconciliation.
This check concerns the current binding. A [later independent read](bench/results/WORKSPACE.md#one-worker-across-three-stores)
tests actual retention over a specific interval.

A successful write to tab storage establishes no claim about a future
tab. Two operators sharing a browser origin serialize publication under
a common lock and probe again inside it. Each preserves the text that
its user asked to save. Ordering those snapshots provides no rule for
merging them. The editor displays both the last verified copy and the
destination proposed for the next operation.

The [monitoring language](harness/monitor/README.md) belongs to the
operator's own views. Keep the source, the current observation with its
evidence, and the next available action recognizable across displays.
For example, a trace cursor determines what “now” means in a replay.
An earlier successful write cannot settle a later uncertain one. A
monitor may report either case without authority to change it.

Presentation is optional. The gate specifies no window system, display
list or application style. A workload can choose its own visual language
or use the whole display. The observer can map a report to a framebuffer,
a text console, a native window or a browser. Sharing this vocabulary
implies no shared session and publishes no local information.

The shared contract today covers one note and its revisions. It neither
emulates the full gate nor moves arbitrary workloads between machines.
The recovery boundary remains the one the enclosing environment supplies.

Treat the installed components as an initial state. The durable constraints
are the mission, effects already committed, live promises to clients and the
chosen constitution. A client may rely on a particular interface while any
number of implementations satisfy it. Equally, a component that looks idle
can own the only copy of state that matters on the next request.

The target is to let the controller propose a replacement for **any installed
component**, including its own decision worker. Telemetry can trigger that
proposal. Past observations alone cannot specify future obligations. For
example, two histories with identical file contents and offsets can have
independent opens or a pair of duplicated descriptors. The next seek has
different consequences. A successor must preserve that relationship even
if no probe has exercised it.

For each replaceable component expose its current owner and generation, the
observations it supplies, its obligations, state it owns, a handoff boundary,
and how to check or reverse a trial. A candidate may come from a catalog or
be built by the operator and tried in the workshop. Quiesce the old writer,
account for pending effects, validate the successor against independent
observations and transfer authority once. If state cannot be carried across,
the operator can keep the old implementation for existing clients and direct
new clients to the replacement where their resources allow it.

The [Unix controller](worlds/unix/README.md#changing-a-live-provider) is the
first narrow implementation. It can change behavior at a dispatch boundary
because the session retains the objects both implementations use. Transferring
those objects to another runtime, replacing a device owner, and replacing the
operator require their own continuations (§10.3). The recovery root and the
owner's authority over the mission are outside the controller's mandate.

### 5.8 When should the operator improvise?

Assume the operator can invent an implementation during service. It can
answer a specific request, synthesize a program for a family of requests,
delegate to existing code or accept a failure. The owner's contract can be
counterfactual. A service may have to behave like a particular software
release while excluding a defect of that release. Naming the release
supplies a default for unspecified behavior. Explicit exceptions and
already published effects take precedence. Record what was actually tested
and which obligations still rest on the operator's judgment.

That judgment can be wrong. Leave room for a trial whose full consequences
are unknown. Enforce cheap, explicit invariants before publishing the result.
Check richer properties at the client, including relationships across calls.
Once the client has seen a wrong answer, restoring a prior implementation
only changes future behavior. A successor needs the history of that mistake.

Give the operator two clocks. One measures the remaining time to serve this
client. The other measures the cost of improving the next answer. A decision
can miss the first deadline and still produce valuable reusable code. Report
decision time, activation time, repeated execution cost, observed client
latency and failures separately. Keep a way to continue when inference stalls.

In the [Unix experiment](worlds/unix/README.md#writing-behavior-after-login),
a single call can wait for a worker while other tasks proceed. Alternatively
the worker can install new user-mode code for calls and placement. It may
revise both at once. The session retains ownership of the underlying objects.
The experiment does not yet let a worker replace that owner or the worker
supervisor. The gate has no knowledge of the decision protocol.

The [DOS world](worlds/dos/README.md) puts the boundary at a disk instead.
An external PC runs Microsoft’s command processor and applications. A
supervisor hart owns a cache and decides whether to grant writes, while
a host provider supplies backing blocks and commits the granted writes.
When the PC reboots to import new games, the provider changes the cache
generation and keeps the drive owner running. The gate knows only the
ordinary memory grants and execution context. The PC and its persistent
storage remain outside the gate’s recovery and rollback scope.

### 5.9 Optimistic Fulfillment

This optional policy lets the operator satisfy the next observation while
parts of the implied capability remain unrealized. An early answer creates
obligations. If the machine exposes a command, a later invocation should
work. If it returns a handle, the next operation on the handle must agree
with what came before. The operator can change representations, generate
code, supply data, answer directly or leave ordinary behavior in place.
An acknowledgment of an external effect still requires that effect.

In the [blind terminal trial](worlds/unix/OPTIMISTIC.md) the client expects
the experience of a small BusyBox system. The implementation of each
command is deliberately unspecified. The operator learns intent from the
session as it unfolds. The client chooses the task and follow-ups privately.
An unsupported operation, contradiction, noticeable pause or request to
repeat a command is evidence about the policy. Keep that evidence even
when a later correction succeeds.

### 5.10 Improvisation

In [the DOS experiment](worlds/dos/LIVE.md), the first answer can
establish a new fact. The slower operator inherits that fact as part of
the mission. For example, an invented dock number becomes an input to
the implementation of a later query. Reversibility is a choice for a
particular effect. A useful first move need not be reversible.

Ordinary behavior runs without a decision. At a new boundary, **Instinct**
has a short opportunity to answer completely or commit an opening.
**Operator** inherits the visible prefix, prediction and remaining budget,
then checks what the player can actually observe.
The two roles can use different models. The request has one final release.
A slow response cannot recreate a consumed request. An unfinished opening
remains in the evidence even if the responsible worker disappears.

Supervision continues after publication. A file can be
accepted, requested for execution, observed to fail, repaired on a later
turn and used again. Track each fact separately. Identify revisions by
content, attach a check to the actual revision when possible and record
unobserved outcomes explicitly. A checker is itself fallible. Keep its
identity and observations with the intervention so later operators can
question its interpretation. Preserve established behavior where the
mission permits it. When a result violates the mission, address the
consequences and retain the contradiction in the record.

The DOS guest, local worker processes and observers implement this policy
above the gate. A deployment can demand stronger controls before an
irreversible external action. Neither a fast answer nor its continued
acceptance inside a simulation grants external authority.

### 5.11 Changing a decision while the program continues

The program that owns the state can delegate a decision at a point where
any of several next actions is legal. It publishes a sequence number, a
small set of named observations, the currently allowed actions and a local
fallback. The operator can supply a function of those observations while
the program runs. This separates the timescale of choosing an implementation
from the much shorter timescale of using it. A late operator can shape the
next relevant choice. It cannot change a choice the player already saw.

In the [first implementation](worlds/dos/EVOLVE.md), a DOS program makes
the call and applies the result. The function runs as user code on another
processor with a different instruction set. The operator can also label
recent calls and ask the system to construct the function. Both paths enter
the same execution and observation loop. The system first runs the code
against recent inputs without publishing a result. It then checks each
output against the current action mask. Past inputs cannot establish
correctness on future states.

Distinguish three observations. A function returned an action. The caller
echoed that choice at its next boundary. An independent observer saw the
predicted effect. Each can occur without the next. A journal retains
contradictions even after a successful repair. A visual check has its own
sampling interval and blind spots.

A trial lasts for this launch by default. The operator may time-limit it,
withdraw it for future calls or deliberately keep it across matching
launches. An invalid response or execution fault selects an earlier
implementation or the program's local behavior. No transition here
restores the board, clock, disk or interaction history. A mission can
choose to live with an unexpected consequence and build on it.

### 5.12 Discovering the decision boundary

A program can delegate a decision implicitly by asking an existing service
for input. [DOS control discovery](worlds/dos/DISCOVERY.md) starts with a
known service family and a visual objective. Which program site matters,
which controls have the desired effect, and what small part of state
predicts the display are empirical questions. The observer and controller
work from different evidence. The observer measures the displayed result.
The controller tests candidate actions, then correlates internal values
with those measurements across changes.

This changes what the machine needs to observe. At first the selected
small program's loaded image is available at its BIOS poll. Once exactly
two distinct locations explain the measurements the DOS extension sends
only those two values and the poll metadata. A synthesized interface
then admits the same live rules as a cooperative program. The rule sees
internal state even while an object is visually obscured. A separate
observer continues looking for contradictions.

The evidence has limits. An input can cause a visible change while two
internal values remain indistinguishable. An internal value may be a copy
useful for prediction. The experiment exercises authority only over
inputs the program already accepts. It does not establish that writing
any correlated value would have the desired effect. Ambiguity prevents
activation and persistent disagreement ends it.

### 5.13 Optimizing under a running payload

Changing the meaning of a decision and changing its implementation are
separate powers. A mission can permit the operator to change how a result
is obtained while requiring the same visible result, in order, on the
same connection. Service time, resource use and observation cost are
part of the experiment. Include exploration in the client measurements.

The [first implementation](worlds/dos/OPTIMIZE.md) learns at the drive
and decision boundaries. A completed request can supply evidence for a
different implementation on the next request. The storage worker owns
its tags, placement and idle loop. The decision provider can keep code
resident when its compiler establishes that the code only reads inputs.
It can reuse a previous answer on an exact match of the rule's dependencies.
The current action mask and an independent interpretation still apply.
A new rule binding retires that evidence. The application never has to
save or reconstruct its state to change strategy.

A slower worker can offer parameters for a new strategy while the current
one runs. The learner measures each trial and retains separate cost
estimates for different observed working sets. A bad optimization can be
discarded before publishing an answer. A decision the caller already acted
on remains part of the history. The gate needs no knowledge of the rules,
the worker or the performance objective.

A separate client checks all completions and measures gaps. The machine
transcript records the observed workload summaries and choice sequence.
These let an evaluator reconstruct the learning decisions, detect recorded
interruptions and challenge the objective. A finite trace cannot guarantee
a deadline or show that two independent local optimizations give a global
optimum.

### 5.14 Generating a replacement at the data source

A placement and a function can be optimized together when a service
owns all required data for the duration of a call. The operator can
identify redundant transfers by tracing where inputs become available.
It needs an explicit contract for interpreting those inputs and checking
outputs. Correlation alone gives no authority to relocate effects.

The [record service](bench/results/SYNTHESIS.md) searches a space of
address expressions from completed accesses. It checks predicted misses
against held-out keys. It can also move an ordered rule into a read.
A bounded compiler on the serving hart emits native code for the chosen
placement and rule, with fixed control flow and bounded field accesses.
The processor publishes both between requests. The caller still checks
each action. This enlarges the trusted drive implementation, leaves the
gate unchanged and preserves the application's history through a trial.

Portability has several levels. The gate needs its [hardware
contract](gate/PLATFORM.md). A compiled function needs the semantics of
its instructions, arguments and memory. A change spanning multiple owners
needs an agreement and effect boundary. [The platform study](PORTABILITY.md)
tests each claim separately. A classical controller can participate in a
quantum experiment without observing unknown quantum state.

### 5.15 Rehearsing a reflex on an inferred machine

An operator may carry a small simulator in its own world. It can
implement just the firmware behavior that matters for the next decision.
For a read after an interrupt, that might be one timer, an estimate of
when data becomes ready and the fields needed to recognize a completed
transfer. Another task may need a different machine. The gate gains no
device vocabulary, simulator or installation policy.

Keep observations distinct from predictions. Several models may explain
the same history. A useful next probe separates their predictions at
an acceptable cost. Charge the experiment for external observations,
including attempts to disprove the chosen model. If a new sample
contradicts an assumption, withdraw conclusions that depended on it.
A change of device can invalidate even previously measured facts.

Fork a local state before a consequential choice. Run the proposed code
against the different continuations with bounded resources, private
effects and a check of the resulting behavior. Retain a failing input,
the observed effect and the expected effect. Try the repair against the
earlier cases too. When possible, preserve the exact tested instructions
and data for a separate trial. A different interpreter or real processor
can expose mistakes in execution as well as in the firmware model.

The [RV64 experiment](bench/results/REFLEX-LAB.md) places the learner,
simulator and generator on one hart. Another hart runs the same handler
against a separately implemented adapter. The [operator](workloads/reflex-lab/README.md)
can revise the model, retry once or stop. An external check still gates
each transfer. One change inside a previously uniform interval escaped
the model and its boundary checks. A successful rehearsal grants no
authority to act, and copying simulated state cannot reverse a real
effect. Compare missed changes and unnecessary refusals as well as
successful trials, time, memory and external operations.

Vary the tests independently of the proposal. A program can pass them
by checking just the bit that the simulator always changes. A combined
check of two fields can miss cancelling errors. At [fixed calibration](bench/results/REFLEX-LAB.md#which-mistakes-did-rehearsal-catch)
both mistakes survived local trials. Testing the rejected proposals
in the second cell as well let us check for mistaken refusals.

Carry the current observation into the rehearsal. If two reports have
already reached the client and the third is still pending, a new model
must start from that pending request. In the [continuation trial](bench/results/REFLEX-LAB.md#keeping-a-late-report-pending)
the operator knows only that the first ready tick lies in the future.
It forks on the next status, keeps the original deadline and changes a
local table without repeating either delivery. This depends on a device
that holds the report until one read and offers a separate status check.
Moving the first check by one tick exposed an early read in a table
that had passed every test from its previous starting point. Keep the
starting conditions with a proposal and recheck it when they change.

An operator can represent a belief by a set of possible machines and
their states. Each machine predicts both what an action will do and
which part of the result the operator will observe. Keep machines with
the same visible history together when choosing an action. A simulator
can know which of them it is executing. Giving that knowledge to the
reflex can make an impossible policy look successful.

A proposed experiment partitions those possibilities by the reply
the operator could receive. Rehearse the next decision in each group.
Only an observation from outside the rehearsal can select the live
group. If the same reflex works equally well across the possibilities,
there may be no reason to distinguish them. If all predictions fail,
retain the contradiction. A [bounded trial](bench/reflex_lab/DISCOVERY.md)
tests this policy with uncertain timing, storage and notifications.
Which differences matter can depend on the caller's deadline.

The [working example](workloads/reflex-lab/README.md#which-machine-differences-matter)
uses one bit per possible controller. Each controller predicts a reply
to each experiment. A branch carries a smaller set of controllers and
one less observation to spend. The resident compares the best driver
it can make now with the drivers it could make after each possible
reply. This is a finite search over a supplied family. It assumes a
reset between experiments, reliable observations and an unchanging
controller. The selected 56-byte handler retains two notification bits.
It needs neither the model family nor the planner while serving input.

An observation can depend on the operator's last action. In the
[muted slot trial](bench/results/CONTROLLER-DISCOVERY.md#when-the-act-of-reading-changes-the-wire)
reading a packet suppressed the next notification. The calibration
interface always reset after a read. Every experiment it allowed gave
the same answer on an ordinary slot. A consistent belief can therefore
exclude the real machine from the start. The experiments a simulator
can propose and the observations a real adapter can return both limit
what the operator can learn.

When an action can change a later input, replaying one recorded
sequence of signals on every candidate can give a false assurance.
Fork before the action. Apply each candidate's request to its own copy
of the controller and let that copy generate the next signal. A
[controlled experiment](bench/reflex_lab/EFFECTS.md) varies the
ability to intervene during calibration separately from the handler's
access to read results. Its evidence for a predicted effect is a pair
of experiments differing only in the intervening read.

The [read experiment](workloads/reflex-lab/README.md#can-a-read-change-the-next-notification)
separates three kinds of state. The resident keeps a set of possible
wire and storage rules. A simulated branch also needs the pending
report, clock phase and previous read outcome on that branch. The
generated handler remembers just one bit of its own, whether it asked
for service. If the interface supplies the result of that request,
the handler can distinguish a quiet tick after an empty read from one
after a successful read. Even a discarded result can affect what the
device does next. Include it in the model when the handler cannot see it.

The [handler search](bench/reflex_lab/EFFECTS.md#follow-up-after-examining-the-winners)
can use a much smaller vocabulary than the simulator. A six-bit index
generates a proposal. Its meaning depends on the clock and completion
interface. The host checks the cost and winning table against all
possible programs of this form for every partial assignment. The
resident still rehearses the emitted code against the surviving
machines. Recheck the generator when the family or cost rule changes.

An observed history can remain consistent with the model after a
failure. On [two controllers with longer memories](bench/results/READ-EFFECTS.md#could-the-driver-see-the-loss)
every lost stream looked like a successful stream with fewer arrivals.
A monitor given the same observations would face the same ambiguity.
To test for that failure the operator needs a different experiment,
an independent observation of arrivals or a more conservative action.

A [test of hidden memory](bench/reflex_lab/MEMORY.md) lets the
operator construct two histories with the same last read outcome.
If both can precede an arrival but the signals differ, that handler
must read on either signal at an immediate deadline. It can still
skip elsewhere. A longer history in the operator's model need not
increase the deployed handler's memory.

The [resident planner](workloads/reflex-lab/examples/memory/plan.rs)
uses the same observations in two ways. Their values decide which
wire level to trust. The number in agreement, or a contradiction,
decides whether another question in this group could save a read.
Compacting the search that way depends on equally weighted wire rules
and a fixed deadline. The operator retains the original observations
to check the chosen instructions.

In the [longer-history trial](bench/results/CONTROLLER-MEMORY.md#a-longer-history-escapes),
a broader set of experiments allowed the resident to skip some reads.
An unmodeled third outcome then mattered. For real deployment, record
which bound on hidden history justified dropping a precaution and what
independent evidence supports that bound. An experiment can refute a
short bound while leaving the upper limit unknown.

An experiment can be separate from the operation that matters. The
[workspace readback trial](bench/readback/README.md) probes a disposable
file while the editor holds a pending revision. The operator can reuse
what it learned about a read method when a worker changes. It must still
check the new operation. The same file contents can arrive without the
expected storage charge. The adapter may decline to pass those bytes on.
Conversely, an observed charge alone cannot establish that the bytes
match the user's confirmed revision. The workspace checks that claim.
A model of how to obtain evidence can outlive an individual check. The
result of that check belongs to its own request and observation.

Sometimes doing the work is itself a permitted experiment. The
[optional revision check](bench/readback/README.md#use-the-revision-itself)
has a narrower grant than the scratch experiment. It may read the
selected revision and has no calibration file. An alignment declaration
limits candidate commands. Both a charged read and a read without the
required evidence remain possible. The resident can predict a separate
successor belief for each outcome before issuing the command. Only the
observed outcome chooses one. A rejected transfer can justify a larger
attempt within the same read grant. A missing observation leaves the
result open. Extending this strategy to a write or to a device that
consumes input on a read would require a new argument about its effects.

Silence leaves both the cause and the result unresolved. The folder
service can still retire a silent read guest because the service owns
that VM and the VM has no authority to publish a revision. A timeout
discards the method for this attachment. A subsequent check starts
with a new guest and obtains fresh evidence. This recovery depends on
the editor and the folder service retaining the original request and
the fact that the write was already issued.

The [Bluetooth workspace](bench/keep_radio/README.md#what-crosses-the-link)
separates the lifetime of the request from the lifetime of a connection.
The editor holds the revision and the folder's attachment identity. The
open Linux service remembers whether it spent its one publication attempt.
A fresh connection can carry a new query for the same work. A different
directory at the old name cannot supply the answer. Both ends discard
partial answers and the editor numbers new reads across connections.
This also gives the recovery rule a test. Cut each exchange before
delivery and again before the reply reaches the controller. Count which
cuts leave the request unresolved, which hand out bytes twice and which
actually publish a file. Silence alone cannot distinguish a lost write
from a lost receipt.

A request to disconnect can also have an unknown outcome. The controller
withholds the receipt and pauses even if the backend cannot confirm the
close. It reports the uncertainty, keeps the service alive and requires
a new authenticated session before more folder traffic. An error during
final disconnect cannot erase a verification, an identity rejection or
cancellation. The [separate trial](bench/keep_radio/README.md#repeat-the-guest-trial)
keeps the first connection open on purpose.

The editor's verification and a [later check by another process](bench/keep_radio/README.md#what-the-second-process-checks)
answer different questions. The editor saw a match during its numbered
read. The second observer has to find the same directory by name and
check its contents afresh. The first answer can remain true when the
second check fails. Neither observation authorizes another publication.

An observation can also rule out an effect. Between preparing a
header and giving the radio its first page, the editor still knows
that no confirmed bytes have left. An interruption there permits
a new folder query before dispatch. The [mailbox](bench/keep_radio/mailbox.c)
records the possible effect when the radio first requests the bytes.
It does so before releasing any part of the snapshot. A lost reply
to that request leaves delivery uncertain.

Between pages of the same write the two sides have different evidence.
The editor knows how far it has sent. The service knows how much it
received. On reconnect the live service can name the attachment,
request, frame length, next offset and checksum of the prefix. If those
agree with the editor's immutable snapshot, it can send the next page.
The service publishes only a complete frame. A lost page leaves a gap,
so the service abandons that frame. Agreement about a prefix cannot
establish that a file exists.

The service has a second observation the editor lacks. It knows
whether it has called the storage operation at all. It records that
attempt before entering the call and retains it through every radio
outage. On a numbered check, the same live attachment can report that
it never made the call. Only then can the editor recheck the slot
and send the confirmed snapshot in a new frame. This depends on a
single synchronous service with no outstanding background publication.
Even an empty directory after a failed call cannot recover this right.

Across a reboot, the [local USB study](bench/keep_media/README.md#what-survives)
keeps the request, a possible publication attempt and a checkpoint
of the draft and cursor. The confirmed bytes and later edits can
disagree. The owner alternates two checkpoint slots, checking the
previous generation before advancing. The publication has a separate
slot. A fresh owner starts uncertain, opens the expected device again
and compares the publication with the confirmed bytes. Finding a
checkpoint can recover work even when the publication is missing.
It gives no permission to repeat the publication. The local worker's
cached count and outstanding decisions disappear on restart.

The running editor knows more than its successor. When the checkpoint
write and synchronization complete but readback fails, it remembers
the intended record's digest. [A new read of both slots](bench/results/KEEP-MEDIA.md#when-the-editor-loses-a-checkpoint-read)
can establish which generation it wrote. This advances the editor's
knowledge of the store while leaving its current draft and cursor
alone. Only the still-running owner knows if the first checkpoint
interrupted the operation before publication. In that case a separate
confirmation can finish the request once. A failed synchronization
never qualifies for this recovery.

A storage model needs to distinguish volatile and retained bytes.
Both can produce the same immediate read. In the [power cut experiment](bench/results/KEEP-MEDIA.md)
firmware reported success on the flush, yet a new guest recovered
nothing. A disk witness saw no synchronization request on that path.
The direct path sent the request explicitly. The screen distinguishes
readback by the writer from verification by a later boot.

The [session menu](bench/keep_media/finish.h) separates a local
request to stop from the last observation that makes stopping safe.
Opening the menu and cancelling require no storage traffic. The final
key requires a visible prompt, a clean draft and fresh checks of both
journal slots and the confirmed revision. An unreported change in
the draft or cursor also fails the comparison. The synchronous USB
driver must identify, synchronize and release the device before
firmware can receive a power request. A failed check leaves the
editor running. [A separate witness](bench/results/KEEP-MEDIA.md#ending-the-session-from-the-keyboard)
observes the reset or shutdown and the next boot's contents.

The guest gives a [mouse click](bench/keep_media/session.c) one local
effect. A press and release on **Count draft** can run the CPU worker.
The keyboard still owns selection, saving and power. The two USB
drivers have separate bindings. Losing storage can end one binding
while the other keeps working. On shutdown both must stop. They
share a controller and the editor still makes synchronous calls.
[Delayed input](bench/results/KEEP-MEDIA.md#losing-the-store-while-input-stays-connected)
can therefore outlive an operation without being displayed promptly.

The [keyboard comparison](bench/results/KEEP-MEDIA.md#typing-through-a-slow-save)
showed that even a successful save can lose input. The editor now
freezes the proposed checkpoint before the first read. Only the
live draft and local count can change between USB commands. This
keeps the journal's scratch buffers and the power menu out of reach
of a nested keypress. On readback the owner compares the live text
and cursor with the frozen record. A difference still needs a save.

The same timeout can leave two different histories on disk. A read
can time out before any write. A final synchronization can complete
and lose its reply. Both stop that USB binding. The owner keeps the
draft available and leaves the checkpoint unverified. Only a later
observation can distinguish the two histories.

The [return test](bench/results/KEEP-MEDIA.md#when-the-store-comes-back)
puts that observation in the same editor. Losing a binding stops
all commands on it. Once firmware has released the old interface,
**F5** can inspect a new one at the original port. The adapter blocks
writes during this check. The owner requires the same revision digest
and a history consistent with the last verified checkpoint. The only
acceptable advance is the exact pending record, including the cursor
and boot label, with its predecessor intact. This resolves which slot
can receive the next checkpoint. It gives no evidence about an
unacknowledged synchronization. The live draft stays in memory until
the user explicitly saves it again.

The [signed file editor](bench/keep_file/README.md#what-the-editor-can-touch)
shares this journal with the two-stick study. It confines all file
operations to one preallocated notebook on the loaded USB partition.
The selector owns the boot records. The editor can observe an earlier
checkpoint but needs a new local selection even if its bytes are intact.
It compares the entire file before each write and stops on a mismatch.
The filesystem still owns the mapping to physical blocks.

After returning to the confirmed dashboard the native driver can
[check the stick and request cache synchronization](bench/results/KEEP-FILE.md#after-returning-to-the-dashboard).
It accepts no block address or payload. Rechecking the boot records
answers whether the device still presents the same selection. A
successful synchronization is a separate observation. Losing power
after it and reading the file again tests a third claim. This
controller-dependent sequence leaves the whole editing interval exposed.

The [keyboard variant](bench/keep_file/README.md#power-off-from-the-keyboard)
makes the final action explicit. Before confirming, firmware still
owns the USB storage and the editor can return to its selector. At
confirmation it rechecks the draft, cursor and revision and gives a
second EFI application the digest of the file. That application may
disconnect one identified driver on the synthetic USB. This is a
one-way transition even if disconnect reports an error. A stale handle
could otherwise take the editor back into a partially dismantled
filesystem. The only remaining storage operations are direct reads,
one device synchronization and release. The parent can request power
off only on a successful second comparison and release.

The [two failure runs](bench/results/KEEP-FILE.md#power-off-from-the-editor)
give the same advice to the user. Keep editing in RAM and do not
power off. They leave different evidence. When the device refused the
sync the old bytes survived. When the next read failed the new bytes
survived. Neither observation authorizes rewriting the file.

The [local boot experiment](bench/keep_file/local/chooser.c) separates
opening a workspace from changing the boot selection. The first EFI
file contains the editor and the original development entry. Only
an explicit keyboard choice on a recognized virtual disk can launch
the editor. Both presentation and acceptance of that choice require
the expected digest of the entire update file, with empty A and the
original confirmed B. The digest comes from the build. Changing either
slot sends control to the normal startup path. A real installation
would need an explicit way to provision and maintain that binding.

The local editor has a [distinct handoff](bench/keep_file/source.h).
It carries the path and public selector binding, with no payload,
staging buffer, boot number or slot to act on. The two builds reject
each other's handoff. After opening, neither a valid file nor a previous
selection permits a new write. The operator selects the destination
anew in each session.

The [resident application](bench/keep_file/active/chooser.c) can keep
that session open through a change of drivers. It keeps a copy of the
partition path and a build-time digest of the update file. The editor
closes the file and retires its volume handle before asking for a sync.
The application checks the update file, takes the USB interface, compares
the notebook with the editor's digest, synchronizes the device and
compares the notebook again. Only firmware writes file contents.

A successful sync says nothing about which filesystem is now safe to use.
The [handoff](bench/keep_file/active/remount.c) checks that the old
mount is gone, offers the prior driver first and checks which driver
actually claimed the interface. UEFI [ConnectController](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html#efi-boot-services-connectcontroller)
can try other drivers. The application looks up the partition again
and checks the whole update file. The editor independently compares every
byte of the notebook through that new handle. Only then may another save
begin. A failed handoff leaves the editor in RAM.

The editor can also lend the [resident application](bench/keep_file/active/link.h)
one keyboard callback for the duration of an interactive save. The
resident can yield between complete USB commands and between 64 KiB
reads of the open, read-only boot file. The editor closes its own
notebook handle before it checks input. Neither side can ask the
callback to write storage, approve a power action or change the
checkpoint under review. The callback expires before the top-level
keyboard loop resumes. A power request gets no callback.

In [two cuts without a reply](bench/results/KEEP-FILE.md#cut-power-with-the-editor-open)
the operator has the same observations through the last request. Its
model must allow both the old and new checkpoint. The observer running
the experiment can see which one survived. That private observation
cannot justify an action in the guest. A fresh boot can narrow the
possibilities by reading the surviving journal, but writing still
requires a new selection.

The [resident editor](bench/keep_file/README.md#retry-a-checkpoint-sync)
can also act before it learns the outcome of the first sync. Either the
device applied the checkpoint or those exact bytes still need a sync.
Both cases allow the same action if the entire notebook still matches.
If the bytes disappeared, the comparison fails even when the medium
holds a valid earlier checkpoint.

Only a complete direct comparison and a successful release of the USB
interface can leave an interactive retry available. A reported command
failure or timeout during sync or the following read qualifies. A short
reply, inconsistent status, changed contents or failed release keeps
storage closed. **F5** consumes one offer. The boot application must
find the same interface, driver and partition again. After a timeout it
first reclaims the interface for [Bulk-Only reset recovery](https://www.usb.org/sites/default/files/usbmassbulk_10.pdf#page=16).
It uses no port reset or data writes. The reopened notebook, pinned
boot file and independent FAT walk must all agree before a new sync.
An affirmative result refers to that new sync. Any later typing still
requires a separate save. Terminal power requests cannot offer a retry.

In the [single-device restart test](bench/results/KEEP-FILE.md#two-restarts-in-one-vm)
the guest owns the decision to restart. **F10** only displays a choice.
A separate **R** or **P** requires a visible prompt, an unchanged draft
and cursor, a verified revision and a new storage check. Only then can
the editor request a firmware reset or shutdown. If the firmware call
returns, the editor stays in RAM. Neither action writes a boot variable
or a slot record. The next boot reads the file anew and grants no
write authority until the user selects it again.

Saving the draft and predicting the next boot need different evidence.
In the [one-time USB test](bench/results/KEEP-FILE.md#when-usb-was-a-one-time-choice),
both guests verified the same text and cursor. The earlier one then
started the internal loader. The [resident program](bench/keep_file/active/route.h)
now reads the current boot number, the full active option and the
ordered list when attaching the editor. The current entry must be first
and match the boot USB path. Any pending one-time choice rules out a
restart. The program compares the option and list again at **F10**,
on **R** and after the storage handoff. The editor receives a yes or
no answer from the resident program. Firmware still owns
the next boot and can fall back if the selected device disappears.

Two records in a file need separate checks for damage. In the
[larger QEMU disk](bench/results/KEEP-FILE.md#two-drafts-in-one-cluster),
the draft records start at sectors 64 and 96 of the file. Each spans
17 sectors. Both fit inside the same 64-sector FAT cluster. The
confirmed text starts at sector 128. It can survive even if both draft
records disappear. The device's physical failure units remain unknown.

When [only a revision survives](bench/results/KEEP-FILE.md#when-only-the-revision-remains),
the journal can supply text without restoring a request. Both checkpoint
records must read successfully and contain only zeros. The revision must
pass its own checks and have a different boot label. Its bytes become
an editable RAM draft with a new caret at the end. The editor shows the
writer's label and an explicit warning. There is no saved cursor, peer,
selection, verification or right to write. A failed read or any competing
record rules out this path. A digest alone cannot establish freshness
or authorship.

The checkpoint describes a cursor in the text. Pixel coordinates belong
to the current boot. The [editor](bench/keep_media/view.h) sizes its
canvas once from the firmware mode, centers it and scales whole pixels.
It checks the mode again before dispatching a save or ending the session.
A mode change or failed redraw invalidates the prompt. Acting on it
requires a full repaint in the original mode. A [fresh boot](bench/results/KEEP-MEDIA.md#changing-screens-between-boots)
can choose a different size without changing a stored byte.

There is no need to nest a whole simulator for each outside actor.
Give the rehearsal a way to predict what that actor might do next and
what would become visible. A queue needs a few state variables. For a
person, silence after a prompt might mean they are busy, they missed it
or they want to leave the task alone. If keeping a draft works in all
three cases, the operator can keep it while the reason remains unknown.
Sending the draft still requires permission. A prediction of the user's
response supplies no such permission. The trial above models firmware
only, with deterministic replies. It makes no test of human behavior.

### 5.16 A language for control decisions

The operator uses several languages. The port names commands and
events. A history contract names duties and grants. A worker can name
an operation by what it requires and what it predicts. Their common
problem is how to let another decision maker understand a machine
from a partial observation.

Give a claim a subject, an observer and a scope. Keep the operation
proposed, permission to issue it, the attempt, the predicted effect
and the observed effect distinct. For example, a worker can know
that the editor issued a write while publication is unknown. The
folder may already know more. A later comparison can verify the
confirmed copy while the live draft still needs a separate decision.
An update to one claim need not invalidate all of them.

The [vocabulary study](bench/control_language/README.md) tests a
shorter description by looking for two histories that become
indistinguishable yet require different actions. Conversely, if an
observer has identical evidence in two possible worlds, a change in
the description must have a source. A simulator may expose which world
it selected to the evaluator while withholding that fact from the
worker. A useful term helps a reader make these distinctions. Its
meaning still comes from the native observations and the owner that
checks the action.

The question determines which observations can share a name. For the
[hosted copy](bench/control_language/README.md#hide-a-fact), a missing
revision and an occupied slot containing different bytes both end the
attempt. The editor needs the distinction to explain what happened.
Even a description that preserves today's next action may fail when
the folder fills up. Keep the underlying evidence for later questions.

The [revision reader](bench/control_language/README.md#hand-a-read-to-another-worker)
illustrates three different questions about a belief. Two beliefs may
prescribe the same first read and differ on the next read after a
refusal. They can even prescribe the same sequence yet disagree on
whether an uncharged result was possible. A reader that needs to
detect a contradiction must keep the predictions as well as the plan.

---

## 6. Effects, ownership, and irreversibility

The transcript makes every action *recorded*; it does not make every action *undoable*. The operator's authority over the machine is total, but the world outside the machine has no rollback. Three disciplines keep that honest:

**Linear ownership.** At every instant, each non-shareable resource — a hart, a RAM range, a device queue, disk-write authority, an externally visible sequence number — has exactly one authoritative owner, recorded in the ledger. Delegation transfers ownership; nothing duplicates it.

**Irreversibility classes.** Every external channel is declared in the ledger as one of:

- **revocable** — private memory, speculative computation;
- **rollback-safe** — idempotent or transactionally buffered effects;
- **compensable** — cannot be undone but has a defined remedy;
- **irreversible** — emitted packets, missed deadlines, actuator motion.

**Commit discipline.** Effects on compensable or irreversible channels do not happen by raw `poke`. The producing code writes the intended effect into a prepared buffer; a commit reflex (or, for low-rate channels, the mind) validates or authorizes it, stamps the channel's next sequence number — each number commits at most once, ever — and releases it to the device. For a workload whose output obligation is proved, validation compiles down to a direct branch; the discipline costs nothing where assurance already exists. Rollback of internal state must never be described as recovery from a committed irreversible effect.

**Embodied authority.** An actuator command additionally names its owning world
generation, resource epoch, and expiry. The device-side commit path rejects stale
epochs and expired commands. This makes handoff and rollback mechanically
meaningful: after authority moves, the predecessor may still exist in preserved
RAM but cannot move the body.

The intended final safety root is an externally supplied, signed **allowed
heartbeat**. Fixed machine-checkable code plus hardware verifies the signature,
machine/resource scope, monotonic epoch, and freshness, and physically gates the
actuator commit path. A missing, stale, replayed, or invalid heartbeat removes
actuator authority without asking the mind to interpret anything. This is a
far-future constitutional mechanism, not a Stage-I gate feature; its public keys,
clock assumptions, hardware cutoff, and failure mode are part of the trusted
base and must be counted as such. It is permission to continue, not a claim that
already committed motion can be rolled back.

---

## 7. Classic OS functions, re-derived as operator behavior

| Traditional | POSITRON |
|---|---|
| **Scheduler** | None by default. Space-sharing first: modern machines have many harts, and most deployments have fewer hot jobs than cores — the 1960s reason for time-sharing (one expensive CPU) is gone. The operator assigns harts to jobs. If jobs exceed harts, the operator chooses: let the batch job wait (semantic priority — no machinery at all), or install a multiplexing reflex on a timer for exactly the harts that need it. **Time-sharing is a contingent historical policy, available as a recipe.** |
| **Virtual memory** | Optional per job. Separate placement, address translation, access control and transfer of ownership. A fixed-address binary or a fork can make translation valuable even when memory is plentiful. Trusted endpoints can cooperate on physical storage. Enforce revocation with hardware or checked code when a missed handoff would violate the contract. |
| **File system** | None. Disk is a big byte array plus a virtio-blk reflex; layout is the operator's ledger, and the ledger itself is persisted there (§5.3). Purpose-built formats per need: an append-only journal here, a fixed region there. POSIX files, when legacy code demands them, are a libfs recipe linked into that workload — a compatibility costume, not an OS layer. |
| **Drivers** | Recipes. The mind reads the device tree from `hello`, picks or writes drivers, installs them as reflexes, wires their rings to consumers. |
| **Syscalls / ABI** | None. There is no fixed interface between a workload and "the OS" — there is a **negotiation**. An app states its needs (a manifest, or a sentence); the operator wires exactly that: rings mapped, entry registers set. Optionally the operator *specializes the binary at load time* — patching I/O call sites to jump straight into reflex entry points, erasing the user/kernel boundary tax for trusted code. |
| **Faults / signals** | Any unrouted trap freezes the context and wakes the mind with full registers and memory access. The mind *is* the pager, the OOM killer, and the debugger — with intelligence. A segfault stops being a death sentence and becomes a conversation: map the page, patch the bug, kill the job, or ask the human. |
| **Isolation** | Chosen per threat model, priced per job: the gate's bounded PMP-cell control (this hart + one aligned physical range is yours; near-zero cost), software fault isolation / wasm sandbox recipe, or full paging. A DMA-capable device delegated to an untrusted job bypasses CPU-side protection: such jobs get no DMA devices unless the platform has an IOMMU or per-master IOPMP, whose translation or protection state is then part of the delegation. |
| **Users / security model** | One machine, one operator, root of all authority. Human owners state intent to the mind; the mind is the reference monitor. Multi-tenant machines are federations of partitions whose contracts the operator enforces. |
| **Legacy** | Run Linux itself as a guest in a partition — the operator as hypervisor-brain — while native workloads enjoy the bare machine. Compatibility is a workload, not a constraint on the design. |

The [exchange experiment](bench/results/EXCHANGE-v0.md) distinguishes three
levels of intervention. A checked schedule can change the lifetime of an
original value without changing the program. When every schedule exceeds
the scratch budget, a replacement program can choose a smaller unit of
work. When the new program succeeds, the operator can revoke the old
memory grant and give it to a concurrent job. The contract must say which
values can still be observed. A trace of past reads alone cannot establish
that a future read will never occur.

The unifying rule: **every abstraction is pay-as-you-go**, and omission — which only a judge with context can choose safely — is where the performance lives.

---

## 8. A day in the life

Goal stated by the human: *"serve HTTP on port 80; give me a shell."* QEMU `virt`, 4 harts, 1 GB.

1. Gate boots, parks harts, sends `hello` with the DTB. The mind parses it and notes UART, virtio-net, virtio-blk, 1 GB RAM at `0x8000_0000`.
2. The mind plans the machine in its notes: gate keeps hart 0; the NIC owner gets hart 1; HTTP gets hart 2; shell gets hart 3. No untrusted code → **no page tables anywhere**; flat physical addressing. The network channel is declared *irreversible* (packets, once sent, are sent); its commit path is the NIC reflex's sequence-marked ring protocol.
3. The mind pokes its virtio-net reflex (recipe corpus) at a chosen address, allocates its bounded RX/TX rings, narrows the PLIC source to hart 1, and `route`s the NIC IRQ to it. Likewise a UART console reflex.
4. The operator loads the HTTP server: its external ELF parser displays the
   physical plan, pokes and verifies each segment, wires the two Ethernet rings,
   sets entry registers, then `run(hart2, entry, S-mode)`. Each primitive call is
   visible in the transcript; no loader is resident on the machine. The server
   never sees a virtqueue or device register.
5. Shell likewise on hart 3, wired to the UART ring.
6. Steady state: mind idle. Packets flow NIC → reflex → ring → server with no kernel, no context switches, no syscalls. The transcript records nothing but watchdog ticks.
7. A week later the server hits a null read. Trap → no route → context frozen, mind wakes: reads registers, peeks the code, recognizes an off-by-one, patches the binary, files a note, resumes the hart. Downtime: one conversation.
8. Load doubles. The mind moves the shell to a small time-multiplexing reflex on hart 3's timer and gives the server harts 2–3. Total machinery added: one reflex, because and only because it became necessary.

Abstraction inventory of this machine, week two: `{uart-reflex, virtio-net-reflex, ethernet-ring-v1, http-wiring, tiny-mux}`.

---

## 9. Anti-requirements — the radicalism checklist

Falsifiable, and binding on every future revision of this design. The **gate** must never contain:

1. **A choice among runnable things.** The watchdog preempts *to the actuator loop*, unconditionally — a comeback, not a schedule.
2. **A memory policy.** No allocator for others, no mapping on behalf of workloads, no layout opinions. Its own footprint is fixed at link time. (The Stage-II transition engine's staging/predecessor bookkeeping is mechanism under this rule: it tracks ownership as instructed and allots nothing.)
3. **Persistent state or formats.** The gate never touches the disk. Stateless across reboot.
4. **A namespace.** No PIDs, FDs, paths, or ports — only physical names: addresses, hart ids, vector numbers (plus, in Stage II, world generation numbers, which the transition protocol requires).
5. **A general workload-facing interface.** No files, messages, allocation,
   clocks, or other services are callable in the gate. Stage II has exactly one
   non-returning local `become` entry; it accepts the same prepared capability
   and descriptor as the port verb, performs no semantic work, and either
   transfers the whole world or freezes the caller.
6. **Drivers**, beyond the port transport and its one timer.
7. **Mandatory on-machine components.** The recipe library ships with the mind, not the machine; a POSITRON machine with zero recipes installed is valid (and useless, like a lathe without a machinist).
8. **Self-modification.** The gate is fixed at build; it never generates or patches code. Gate upgrades are operator-driven replacement through an A/B slot-and-reset path — which relocates the trust floor, never removes it.

And the **platform** must never contain:

9. **A mandatory admission ontology.** A workload need not arrive with contracts, certificates, manifests, or budgets. Those are operator practice (§5.3) — demanded by judgment when stakes warrant, never required by the machine.

---

## 10. Stage II — self-replacement

Everything above runs with the mind's continuity *outside* the machine. Stage II confronts the remaining dependence: can the system replace **the whole world — including whatever local autonomy runs inside it — under its own control**, safely?

The key decomposition: an agent can control its own future execution *provided a smaller, non-intelligent mechanism performs the final atomic handoff*. You cannot intelligently supervise your own brain surgery; the surgeon must be dumb and reliable. That surgeon is the gate's one Stage-II addition, the **transition engine**.

### 10.1 The `become` operation

A constructor (the mind, or local code acting for it) builds the successor world
inside a hardware-confined builder cell. For the local RISC-V path that cell is
the exact union of two adjacent PMP children: a recovery cell holding the live
constructor and a disjoint staging cell holding the successor. The gate checks
that partition and that every other running hart has disjoint PMP authority,
then invokes the non-returning primitive:

```
become(transition_capability, successor_descriptor, continuation_capsule) -> !
```

On RISC-V the local spelling is one S-mode `ecall`: `a7` is the fixed
`PXBECOME` selector, `a0` is the prepared capability, and `a1/a2` identify the
fixed descriptor bytes. This is the unavoidable one-instruction aperture
between an on-machine constructor and the dumb surgeon. It is deliberately
non-returning on success and offers no sub-operations; a malformed, stale, or
synchronously failed local request freezes like any other unrouted fault. If a
provisional successor later times out, rollback resumes the predecessor at the
instruction after `ecall`: replaying the consumed capability would immediately
turn recovery into a stale-call fault. Calling it a syscall would hide the
important distinction, but denying that it is a workload-to-gate entry would be
dishonest—anti-requirement §9.5 is therefore stated narrowly.
**Who may call it is the operator's decision, stated in `prepare`.** A
capability is a small sequential number, so possession proves nothing. With no
argument `prepare` yields an identity only the port's `activate` can use.
Naming a constructor hart grants that hart the local entry, bound to the PMP
world (cell, I/O cell, shared cell) it holds at that moment, to this one
generation, and to a lifetime. The gate checks the grant before it reads
anything the caller supplied. Any other caller, a changed world or an expired
grant freezes at the `ecall` with the refusal reason in `tval` (an `ecall` has
none of its own), and nothing about the prepared identity changes: the named
constructor, or the operator, can still use it. A descriptor that passes
those checks and then fails the cell hash is different: the gate has already
captured the predecessor, and undoing that spends identity and grant
together. A grant ends with its
identity, on finalize, rollback or the next `prepare`, so a successor builds
the next world only after the operator names it. The grant does not identify
the constructor's code; the operator chose what runs in the cell it named.
`a3` names the recovery child cell. The trapped pc, stack, and descriptor must
all lie inside it; the descriptor's successor cell must be the other exact
child of the caller's installed PMP cell. Thus rollback code and data cannot be
overwritten by a provisional successor, and no unnamed gap changes ownership.
Descriptor v2 may also name one checked I/O cell. PMP grants that range RW but
not execute, denies every unnamed interval, and requires the local caller to
hold the identical I/O cell before handoff. Activation validates and records
the range but deliberately withholds it from the provisional successor. After
validating inherited state using only its RAM and shared cell, the successor
invokes a second narrow lower-privilege `ecall`: `a7=PXACKNOW`,
`a0=generation`. The gate checks that the caller is the named provisional hart,
installs the recorded I/O PMP range on that same hart, ends the rollback window,
and returns after the `ecall`. External `ack` remains available for RAM-only
transitions but is refused for an I/O-bearing descriptor; remotely changing PMP
on a running hart would create the race this boundary exists to remove. The
range has no device type in the gate: quiescence and the semantic continuation
remain ordinary cargo concerns.

Gate verbs added in Stage II: `prepare([constructor, lifetime]) → (generation, capability)`,
`activate(capability, descriptor)`, `ack(generation)`,
`finalize(generation)`; rollback is automatic on a provisional deadline.
Failed validation leaves the predecessor authoritative; another `prepare`
abandons that prepared identity and consumes fresh numbers. A capability is
linear because the gate allocates it monotonically
and accepts it only in the one prepared state that names it; it is not a secret
or an authentication token. Authority to use it locally is the grant in §10.1.

Identity is allocated before the descriptor is sealed for a concrete reason:
the continuation capsule names both generations, and its bytes are covered by
the descriptor's hashes. Returning the successor generation from `prepare`
lets the constructor finish that capsule before `activate` validates it; taking
the descriptor in `prepare` would create a hash/allocation cycle or require the
gate to understand and patch semantic capsule state.

**The transition capability is linear**: generation-bound and one-shot. It makes the following impossible by construction: two branches both becoming the successor; replay of an old descriptor; one device owned by two worlds; authoritative commits from both old and new worlds; stale acknowledgement. Generation and capability numbers are consumed by `prepare`, not by successful finalization, so a rejected or rolled-back candidate is never issued again.

```
Running(g) --prepare()--> Prepared(g,n,cap) --activate(cap,desc)--> Provisional(g,n)
    ^                    | failure/timeout                    | failure/timeout
    |____________________|                                    v
    |_____________________________________________________ Running(g)

Provisional(g,n) --ack(n)--> Acknowledged(g,n) --finalize(n)--> Running(n)
```

### 10.2 Activation and rollback

On `activate`, the gate checks the descriptor, parks the old world,
captures its state, checks the staged bytes and enters the successor
with an acknowledgement deadline. The transition lease covers confirmation
of launch. The gate validates structure. The constructor is responsible
for the successor's behavior.

On [RV64 revision 5](gate/README.md), both activation paths restrict
executable and provisionally shared cells to the platform's RAM window
`[0x8000_0000, 0xc000_0000)`. This must contain no device aliases.
Recorded I/O stays unavailable until local acknowledgement. The local
constructor partitions its own cell exactly into recovery and staging
children. The port refuses unconfined running harts and conflicting live
grants. Only the target's exact auxiliary grants can transfer in place
in the same roles. The operator accounts for placement, parked users,
what the shared bytes mean and any peers or devices that can still act
on them. CPU protection alone cannot stop DMA. Device cargo must reach a
quiescent boundary before transition. General DMA isolation remains M6 work.

A timeout before acknowledgement restores the predecessor's integer
context, privilege, PMP grants and the replaced hart's ten supervisor
registers. Live interrupt lines and optional register extensions fall
outside the RV64IMAC contract. The gate reports `phase` and `authority`
through separate reads. Read the actual permissions as well when checking
a device grant. The [platform contract](gate/PLATFORM.md) reserves the
interrupt controller except for the local supervisor claim word. A port
pass can claim at most four sources before deferring work.

Acknowledgement ends the rollback window but does not free storage. For an
I/O-bearing transition, granting that external-effect authority and entering
`Acknowledged` are one machine-side operation while the successor is trapped:
no lower-privilege instruction executes between them. The separate
`Acknowledged` state makes retained predecessor storage observable: only
`finalize` releases those pages and returns to ordinary `Running`. A duplicate
activation, stale acknowledgement, rollback after acknowledgement, or duplicate
finalization is mechanically refused by its phase. The reference state machine
and its preservation theorem are in `formal/Positron/Transition.lean`.

Rollback restores *internal* state only. Effects already committed on compensable or irreversible channels (§6) stay committed — sequence numbers do not repeat across rollback, and the design must never pretend otherwise.

The executable model proves strict sequence growth across arbitrary accepted
steps, including timeout rollback, assuming its `nextCommit` state is durable.
Descriptor v3 supplies trusted cargo a non-rewinding physical shared cell, and
a live timeout proves its bytes survive restoration of predecessor authority.
The gate deliberately does not parse that state or prevent committed cargo from
lying about an application counter. Instead it now enforces the other sufficient
boundary: the model's independent `effectsEnabled` bit is false in
`Provisional`, and concrete PMP withholds all descriptor I/O until local
acknowledgement simultaneously ends rollback. A live candidate faults when it
tries MMIO before that point; the NIC successor validates RAM first and touches
the device only after acknowledgement returns. This prevents effects from a
world the machine may later roll back. It does not make a committed malicious
driver honest, and it remains conditional on the predecessor's device-specific
DMA quiescence until M6 supplies general IOMMU/IOPMP confinement.

### 10.3 The continuation capsule

What crosses the transition is **semantic state, not implementation stacks**: schema version, generations, pending obligations and events, device continuations, the versioned mutable ledger — plus immutable bulk (e.g., model weights) shared physically by both worlds. Preserving an exact instruction pointer is allowed when implementations happen to be compatible; it is not the contract. The governing principle: **hidden state is incompatible with self-replacement.** Any state that cannot be named in the capsule — in devices, in generated mechanisms, in the gate — is a bug in the design, and finding such state is one of Stage II's measurements.

The first concrete device record follows that rule narrowly. The virtio-net
owner drains a stopped Ethernet TX producer and all submitted descriptors,
resets the legacy device to withdraw its queue PFNs, harvests final RX already
in RAM, and carries negotiated features, MAC, semantic ring sequences, and
monotonic observations in a CRC-covered record. Virtqueue indices and
descriptor tables do not cross: a successor rebuilds them. The gate sees only
the descriptor's checked I/O range and opaque capsule bytes. Interrupt routing
is separate owned state and must also be withdrawn or installed before the
successor is authoritative. The first live device transition withdraws the
predecessor route and starts the confined successor by polling: one checked I/O
cell reaches the NIC MMIO but not the physically separate PLIC claim page. This
preserves functional ownership without hidden authority. Restoring the direct
fast path atomically requires a later generic route continuation and enough
checked I/O ranges to name both resources.

### 10.4 Honesty about local intelligence

Stage II demonstrates **self-replacing worlds**: local constructor code — reflex-grade, deterministic — building and entering its own successor with rollback protection. It does not put inference on the metal; an on-machine LLM-grade mind implies accelerator drivers and an inference runtime on bare hardware, which is out of scope. The port makes mind location transparent, so nothing in Stage II's results depends on where intelligence lives; "the machine that rebuilds itself while the mind that commands it stays elsewhere" is the honest description, and it is enough.

The transition engine roughly doubles the gate (budget: < 4 kloc total). It is accepted because self-replacement is exactly the case where "recover by letting the durable external mind rebuild from notes" is not available — the thing being replaced includes the machinery of recovery itself.

### 10.5 Beyond one machine

A federation is a set of independently sovereign POSITRON machines, not one large
gate. Each node retains local recovery and a local port. Fleet coordination,
membership, placement, and consensus remain operator-installed cargo above those
gates.

There is no fictitious global atomic transition under an arbitrary network
partition. Cross-machine changes use prepare/commit where possible and explicit
compensation where not. Exclusive physical authority is fenced by resource epochs
and expiring leases; an actuator fails closed when it cannot renew permission.
Transcripts form a causally linked graph of per-machine histories rather than a
single supposedly authoritative wall-clock order. A partition therefore produces
a named degraded mode, not two owners silently controlling one resource.

---

## 11. Constitutions

Which guarantees survive a wrong — or adversarial — operator is a configuration of the gate, fixed at gate build time and called the machine's **constitution**:

- **Recoverable** (default, and the only mode used until M5): the gate permanently retains its protected memory, the watchdog, the port, rollback of provisional transitions, and reset. The operator wins, and so does the human at the rescue console.
- **Constitutional**: operator authority bounded by a small set of immutable rules (e.g., leases expire; certain secrets are non-delegable; rescue stays reachable) enforced by the gate's structural checks.
- **Absolute** (experimental): the operator may explicitly and irreversibly renounce rescue — consume the reserves, disable rollback. Coherent, scientifically interesting, and incompatible with any recovery guarantee; a design must claim one or the other, never both.

For the embodied constitutional form, actuator permission is narrower than
operator sovereignty: even the operator cannot manufacture an allowed heartbeat.
Its fixed verifier and hardware cutoff are a constitutional root alongside the
gate. The external signer decides only whether scoped authority remains live; it
does not schedule, steer, or become a remote robot controller.

---

## 12. Threat model

**Trusted initially:** the gate binary and the boot chain that loads it; the port transport and the operator endpoint behind it; the ISA's documented privilege mechanisms; physical possession of the machine. In the future embodied constitution, also the allowed-heartbeat verifier, its public-key and monotonic-time storage, and the hardware path that actually removes actuator authority.

**Untrusted:** workloads and everything they influence — their code, their data, their device interactions, addresses they produce; malformed reflex candidates (caught by workshop testing and sovereign recovery, not by faith).

**Named and deferred, not denied:**

- **A malicious or compromised operator.** Stage I's answer is the constitution (§11) plus the transcript; a genuinely adversarial mind is future work, and the design says so plainly.
- **Prompt injection through telemetry.** The root authority is (today) a language model that reads workload-derived bytes — logs, packet contents, fault payloads. Adversarial content steering the operator is a first-class attack surface of this whole class of systems. Mitigations in §5.3 (ingestion discipline, structured pre-digestion); solving it is open research.
- **Platform substrate.** SMM, management engines, device firmware, DRAM disturbance, microarchitectural side channels. A POSITRON machine is sovereign relative to the ISA privilege model while remaining subordinate to hidden firmware; claims are scoped accordingly.
- **Permission-service failure.** A signed allowed heartbeat makes external
  authorization machine-checkable, not infallible. Key compromise, clock failure,
  signer unavailability, and coercion are part of the safety and availability
  analysis. The default failure is no actuator authority.

---

## 13. Falsification criteria

The architecture is substantially weakened if experiments show:

1. **Gate growth** — realistic device and transition support forces scheduling, allocation policy, a driver framework, or semantic policy into the gate (checklist §9 violations accumulate rather than shrink).
2. **Runtime dependence** — useful workloads need frequent mind intervention; reflex-only steady state is unachievable, making execution slower or less predictable than ordinary OS mediation.
3. **No specialization benefit** — operator-built worlds consistently beat neither the best fixed mechanism for the same job (microkernel, unikernel, tuned Linux) in overhead nor in simplicity. *Measured once, in emulation only ([SPECIALIZATION-v1](bench/results/SPECIALIZATION-v1.md)). Latency beat untuned and tuned Linux. Host CPU per request at a paced load was 12.8× worse because the cargo polls in spin loops. The machine loads 0.2% of Linux's bytes, or 70% once the host software that builds the world is counted. No microkernel or unikernel was compared. The pass and fail thresholds in that report were chosen by its author for that run; this section sets none, and the measurement is a guide to what to build next, not a verdict on the design.*
4. **Judgment doesn't pay** — the operator's configurations are no better than static defaults; an LLM-grade mind adds nothing over a page of heuristics (measured from M0 onward, §14).
5. **State opacity** — world self-replacement cannot be made general because critical state stays hidden in devices, generated mechanisms, or the gate.
6. **Device intransigence** — safe quiescence and exclusive transfer of real devices require so much per-device machinery that world replacement ceases to be generic.
7. **Assurance dishonesty** — in practice, manifests fail to keep operator judgment distinguishable from proof, and confidence inflation creeps in.
8. **Embodiment leakage** — useful closed-loop control or machine-checkable
   actuator safety forces device semantics, mission policy, fleet membership, or a
   natural-language judgment path into the generic gate.

Each of these, if it fires, is publishable: it locates the boundary between historically contingent and genuinely irreducible OS structure.

**M4 result:** criterion #4's LLM-grade-judgment clause fired, while its
static-adaptation clause did not. Adaptive controls beat static defaults, but
a live model (reported as Sonnet; no identifier recorded, n = 3 per arm) tied tiny planners on both credible M4 families at much greater
latency and nonzero cost. The original “OS is a mind” thesis is therefore
withdrawn. The mechanism thesis—an external operator constructing minimal,
specialized, auditable worlds through a tiny gate—continues to M5 without
assuming that operator intelligence is an LLM.

---

## 14. Implementation plan

Reference target: QEMU `virt` RISC-V64 — cleanest boot, PMP, hardware interrupt delegation, no legacy. Milestones ordered by **research risk**: the mind is in the loop from day one; hypervisor-grade engineering comes last.

| # | Milestone | Machine-side code | Exit criterion |
|---|---|---|---|
| 0 | **Puppet** | **zero** — stock QEMU's gdbstub/QMP stands in for the gate | The mind pokes a bare-metal program into a running QEMU and executes it; the transcript replays deterministically. From day one this rig also runs the *judgment benchmark*: scripted planner vs. LLM operator on the same tasks (falsification #4). The rig stays forever as the workshop. |
| 1 | **Gate** | the real stub (~1.5–2 kloc) | Boot to `hello`; mind installs a UART echo reflex via `route`; watchdog demonstrably recovers from a hostile spin-loop reflex. |
| 2 | **Service** | unchanged | virtio-net reflex + TCP recipe serve HTTP. Steady-state p50/p99 within 2× of minimal Linux+epoll on the same VM; zero mind tokens in steady state. |
| 3 | **Society** | + bounded per-hart PMP-cell control (78 lines; the earlier “unchanged” estimate was false), then 16 lines of context/watchdog/interrupt repairs exposed by the society | Three workloads, one untrusted (operator picks the isolation: PMP cell or wasm). Injected reflex crash → autonomous heal < 5 min, no human. **Met: 25.040 ms.** |
| 4 | **Judgment** | unchanged | **Met, with a negative central result.** Workload shift and ambiguous live repair both beat static policy through adaptation; a live model (reported as Sonnet; no identifier recorded, n = 3 per arm) tied deterministic planners in quality and lost sharply on latency/cost. Falsification #4's LLM clause fired; evidence is `bench/results/M4-exit.md`. |
| 5 | **Become** | + transition engine (gate < 4 kloc) | Local constructor builds a successor world (new layout, new local autonomy), `become`s into it, capsule intact, predecessor released only after ack. A deliberately bad successor misses its deadline and rolls back. Sequence numbers provably do not repeat across the rollback. |
| 6 | **Metal** | physical RISC-V port | BeagleV-Fire with its retained E51 firmware reduced to an explicit constitutional root: one real DMA-capable device confined by its per-master IOPMP, delegated to an untrusted partition, and moved across a world transition without duplicated authority. |
| 7 | **Embody** | unchanged generic gate; separate constitutional safety root | A physical sensor→control→actuator loop runs entirely in reflexes at its declared deadline. Actuator commands are epoch-fenced. Fixed code plus hardware accepts only fresh, correctly scoped, externally signed allowed heartbeats; stale and replayed permission fail closed. |
| 8 | **Federate** | unchanged per-machine gates | Two independently sovereign machines coordinate one mission; resource authority transfers across a world and network transition without duplicate actuator ownership. Network partition behavior and the causal transcript are explicit and measured. |

Metrics (targets, honestly not yet results): gate < 2 kloc Stage I (closed at 1,895); < 4 kloc with transitions; steady-state overhead ≤ 1× the specialized fixed baseline by M3; reconfiguration < 60 s of mind time; heal < 5 min; mind cost ≈ $0/day in steady state, measured per reconfiguration otherwise; transition downtime and rollback reliability at M5; abstraction inventory enumerated for every deployment; control-loop worst-case jitter and missed deadlines at M7; safe-stop latency, stale-heartbeat rejection, and duplicate-authority attempts at M7–M8.

---

## 15. Formal targets

Small, mechanizable statements about the *mechanisms* — deliberately not about workload semantics. Suited to an executable gate model plus proofs in Lean.

- **Exclusive ownership.** Each non-shareable resource has at most one authoritative owner per epoch.
- **Authority safety.** Every committed external effect was authorized by that resource's owner at that epoch.
- **Commit uniqueness.** Each external channel sequence number is committed at most once — across rollback included.
- **Transition safety.** If the gate's invariants hold, the candidate passes structural validation, and the protocol completes, then gate memory was never reachable, ownership was preserved, and exactly one of {predecessor, successor} is authoritative.
- **Sovereignty.** Under the recoverable constitution, from any reachable machine state, control returns to the gate's actuator loop within a bounded interval.
- **Actuator permission** (future embodied root). Every committed actuator effect
  carries a fresh resource epoch and is covered by a valid, fresh, correctly
  scoped allowed heartbeat; after expiry or epoch transfer, the old authority
  cannot commit another effect.

The [Lean model](formal/README.md) checks accepted transition steps.
Reserve preservation assumes the modeled effects of candidate validation,
including protection of the interrupt controller. Given timely interrupt
delivery, any finite interleaving of accepted actions and clock advances
without a watchdog entry lasts less than one period. Missing delivery can
leave the same world in control. This bounds the opportunity to act.
Hardware delivery, UART latency and correspondence of every Rust access
path to the model remain outside the proof.

Gate version 5 exposes phase, executing authority and PMP state. The
[projector](tools/conformance.py) compares observed facts and labels
gate attestations and assumptions separately. In particular, the earlier
port's exclusive ownership requires an operator assumption. A short host
interval makes an inferred deadline undetermined. A compatible interval
alone cannot prove recovery.

---

## 16. Risks and open problems

- **Operator evidence is the ceiling.** M4 rejected “model quality” as the
  default answer. A controller with incomplete observations still makes bad
  choices; sovereignty, transcripts, reversible probes, checkers, and explicit
  obligations bound and expose them. Open-ended model judgment remains an
  escalation mechanism, not a source of authority.
- **Prompt injection through telemetry** (§12) — an OS whose root authority reads attacker-influenced bytes is a new security genre.
- **Reflex assurance.** Mind-written interrupt handlers will have bugs. Workshop + library-first + manifests today; verifier recipes and proof-carrying reflexes tomorrow; the honest description is "tested and sovereign-recoverable, not verified."
- **Device quiescence.** Real devices keep DMAing after CPUs stop, and some device state cannot be read back. M5–M6 use one carefully chosen device; unsupported devices are non-migratable resources, stated as such.
- **Reproducibility vs. nondeterministic minds.** The transcript replays *operations* exactly; *decisions* may not replay. Mitigated, not solved.
- **Economics.** Reconfigurations cost tokens; a thrashing mind is a cloud bill. Measure from M0; cost-aware operation (and any pricing of assurance) is future work.
- **Platform reality.** Commodity x86 carries implicit state (APIC, MTRRs, power management, firmware services) that the clean model must confront at M6 without letting it leak backward into the gate.
- **Federation reality.** Partitions forbid a generally available, globally
  atomic world transition. The design must prefer explicit leases, fencing, and
  degraded modes over a false single-machine analogy.
- **Allowed-heartbeat dependence.** A machine-checkable external permission root
  deliberately trades availability for bounded authority. Cryptography does not
  answer who holds the signing key, how freshness survives clock failure, or how
  hardware proves motor power is really removed.
- **Out of scope, named:** multi-operator authority negotiation; adversarially
  robust natural-language intent; formally verifying the mind itself.

---

## 17. Precedents

- **Human operators, 1955** — the model; POSITRON re-automates them at machine-compatible latency via installed reflexes.
- **RC 4000 Nucleus** — mechanism/policy separation; POSITRON takes *all* policy out, including multiplexing itself.
- **Exokernel** — closest kin, but exokernels ship in-kernel multiplexing policy (ownership tables, packet filters); POSITRON's ownership table is the mind's ledger.
- **Synthesis (Massalin)** — runtime kernel specialization without intelligence; reflex installation is Synthesis with a mind.
- **eBPF** — installed, checked fast paths inside a fixed kernel; POSITRON is reflexes all the way down.
- **seL4** — the TCB-minimization gold standard with a rich fixed abstraction (caps/IPC). The gate is smaller and abstraction-free, but seL4 is verified and the gate is not, and every POSITRON result also depends on host software that [the gate's size does not count](bench/results/TRUSTED-BASE.md). Verifying the gate is a worthy successor goal.
- **Unikernels** — specialization decided by humans at build time; POSITRON decides at runtime, per machine, continuously.
- **Theseus** — state management for live evolution; the no-hidden-state principle of §10.3 is its lesson taken to whole-world scope.
- **Proof-carrying code** — expensive proof, cheap checking; in POSITRON this lives in the operator's toolbox (§5.2–5.3), not at the platform's front door.
- **kexec / live update** — whole-environment replacement without firmware reboot; `become` is kexec with linear ownership, a semantic capsule, and rollback.
- **"LLM-as-OS" systems (AIOS et al.)** — LLMs scheduling agent calls *on top of* Linux. POSITRON is the inverse: the mind sits *below* every abstraction, with no kernel to fall back on. That inversion is the thesis.

---

*The operator holds everything; the machine knows nothing; intelligence is compiled into mechanism on demand. Everything else is commentary.*
