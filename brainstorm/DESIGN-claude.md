# POSITRON — a machine run by a mind

*An operator-based operating system with no other built-in abstractions.*

Status: independent design draft, 2026-07-26. Written **without** reading `DESIGN-GPT.md`, to be compared against it afterward. The governing image is the demon at the gate: an intelligence, replacing statistical policy with per-event judgment, converting information into order.

---

## 1. Thesis

A traditional kernel is a bundle of frozen decisions. Scheduling policy, memory layout, page replacement, file formats, driver structure — all decided decades ago, for an average workload that exists nowhere, and burned into code because deciding at runtime used to require a human. The 1950s machine room *had* that human: the operator, who read the job cards, chose what ran next, mounted the tapes, and watched the console. Operating systems exist because human judgment was too slow and too expensive to stay in the loop.

That constraint has fallen. POSITRON puts judgment back in charge of the machine:

> **The kernel is a stub. The OS is a mind. Everything in between is cargo the mind installs.**

One intelligent agent — the **operator** (or *mind*; an LLM today, any sufficiently smart agent or society of agents in principle) — holds total authority over every resource: every byte of RAM, every hart, every device, every interrupt. The only machine-resident code the operator did not choose is the **gate**: a stub whose entire job is (1) hand the powered-on machine to the operator, and (2) guarantee the operator can always take it back. The gate makes **no decisions, ever**.

Claims this document must defend:

- **Radical** — no scheduler, no virtual memory, no file system, no drivers, no syscalls, no processes are built in. §8 is a falsifiable checklist.
- **Simple** — the machine-side trusted base is ~1.5–2 kloc. §3.
- **Implementable** — milestone 0 requires *zero* lines of machine-side code. §9.
- **Worth it** — pay-as-you-go abstraction, specialization-level performance, a machine that debugs and heals itself, total auditability. §10.

---

## 2. The model

```
             port (framed messages, fully transcribed)
  ┌────────┐ ─────────────────────────────────────────► ┌──────────────────┐
  │  MIND  │        verbs: peek poke run park route …   │  GATE (~2 kloc)  │
  │ (agent)│ ◄───────────────────────────────────────── │  on the machine  │
  └────────┘        events: hello trap irq tick         └───────┬──────────┘
   off-machine                                                  │ installs
   at first;                                          ┌─────────▼──────────┐
   location is                                        │ REFLEXES + WORKLOADS│
   an impl detail                                     │ (all operator-chosen│
                                                      │  code & data)       │
                                                      └─────────────────────┘
```

Three parts, two of them trivial:

- **The mind** — the intelligent operator. Runs anywhere; the reference embodiment is an off-machine agent speaking the port protocol over a serial link. Everything the machine *is* — its policies, its services, its layout — lives in the mind's decisions and notes.
- **The gate** — the machine-resident actuator stub. An event loop: execute verbs arriving on the port, forward events to the port. It never chooses among alternatives; it has no policies to consult.
- **The port** — the wire between them, plus its transcript. Every change ever made to the machine is a frame in this log.

**The sovereignty invariant — the single built-in policy.** The gate guarantees: *the operator can always regain control.* Concretely: the gate keeps for itself exactly one timer, one trap vector, the port device, and its own (write-protected) memory range. A watchdog tick (default 100 ms, operator-adjustable within [1 ms, 10 s], never off) runs the actuator loop regardless of what code is executing; a trap with no installed route freezes the trapping context and becomes an event; if the operator is unreachable for N ticks, all harts park and the machine waits. Nothing installable can lock the operator out. This is the whole trust model: **the operator wins.**

**Boot state: the operator holds everything; the machine knows nothing.** At power-on the gate parks all harts, claims all interrupt vectors, and sends `hello` (memory map, hart count, raw device-tree blob). Every capability the machine ever exercises — running code on a hart, handling an interrupt, touching a device — was explicitly delegated by an operator verb, and is revocable (`park`, re-`route`). This inverts Unix, where the kernel holds everything forever and delegates nothing.

---

## 3. The gate

The complete verb set (mind → gate):

| verb | effect |
|---|---|
| `peek(addr, len) → bytes` | read physical memory / MMIO |
| `poke(addr, bytes)` | write physical memory / MMIO (refused only for the gate's own range) |
| `regs(hart) → snapshot` | register file of a parked/frozen hart |
| `run(hart, pc, regs, priv)` | unpark a hart into given state at given privilege |
| `park(hart) → snapshot` | force a hart back to the gate (IPI), return its state |
| `route(vec, target)` | bind a trap/IRQ vector: `port` (default — forward as event) or `(pc, priv)` (enter reflex directly) |
| `tick(period)` | adjust the sovereignty watchdog within its clamp |
| `sysreg(id, rw, val?)` | privileged register access not reachable by `poke` |

Events (gate → mind): `hello`, `trap{hart, cause, tval, regs}`, `irq{n}`, `tick`.

That is the entire machine-side interface. Estimated size: ~200 lines of boot assembly + ~1,300 lines of freestanding Rust (port codec, verb dispatch, park/IPI plumbing, watchdog). Comparable to a GDB stub, which is what it morally is: **POSITRON is a machine exposed at debugger level to an intelligence.**

**Concretization (reference target: QEMU `virt`, RISC-V64).** RISC-V makes the gate almost disappear into hardware mechanisms that already exist:

- Gate runs in M-mode; its range is locked with **PMP** — so memory protection of the TCB needs *no page tables at all*. Paging is purely an operator recipe.
- `route(vec, (pc, priv))` compiles to `mideleg`/`medeleg` + PLIC configuration: delegated interrupts enter reflexes **directly at hardware speed, with the gate not on the path**. The gate is not a microkernel forwarding messages; it only sees what defaults to it.
- Port transport: the 16550 UART (~50 lines) for bring-up; virtio-console when bandwidth matters.
- Parked harts sit in `wfi`; `run`/`park` are IPIs.

The gate has **no clients on the machine**. Workloads cannot call it — there is no syscall into the gate. Workloads talk to reflexes and shared-memory rings the operator wired for them. The gate's only client is the port.

x86-64 is a port target later (it needs page tables merely to be in long mode and has no PMP analogue, so its gate is a little fatter and its "no paging" floor is "one static identity map"). Nothing in the model changes.

---

## 4. The two timescales — compiling intelligence into mechanism

The mind decides in milliseconds-to-seconds; interrupts arrive in nanoseconds-to-microseconds. A design that puts the mind in every loop is dead on arrival, and a design that quietly adds a kernel "for the fast stuff" has abandoned the vision. POSITRON's resolution:

> **The operator spends thought to buy machine-speed autonomy.** It writes, tests, and installs **reflexes** — small dumb programs bound to vectors and rings — and steps out of the path.

- **Reflexes** (ns–µs): operator-installed machine code: interrupt handlers, NIC rings, allocators, timer-driven multiplexers if needed. After `route`, hardware delegation puts them on the metal with zero gate overhead. Steady-state performance is therefore the performance of a *specialized, hand-fitted kernel* — the mind's latency gates only **adaptation speed**, never throughput.
- **The mind** (ms–s): handles what has no installed answer — boot, configuration, faults, workload arrival, optimization, debugging. In steady state the mind is idle and the machine costs ~zero tokens.

There is no third tier. On-machine "autonomy" of any kind is just another reflex. The gate stays policy-free.

**Recipes: cargo, not kernel.** The operator carries a corpus of known-good components — drivers, ring buffers, TCP, a wasm sandbox, a page-table builder, a work-stealing scheduler for when one is genuinely warranted — as source + prebuilt blobs. This library is the operator's *education*, versioned with the mind, not shipped in the machine. Nothing in it is privileged; nothing in it is mandatory; every installation of it is a logged choice. The mind may also write novel reflexes and must then test them (§7) — but between library, synthesis, and specialization, *what code exists on the machine is 100% operator-chosen*.

---

## 5. Classic OS functions, re-derived as operator behavior

| Traditional | POSITRON |
|---|---|
| **Scheduler** | None by default. Space-sharing first: modern machines have many harts, and most deployments have fewer hot jobs than cores — the 1960s reason for time-sharing (one expensive CPU) is gone. The operator assigns harts to jobs. If jobs exceed harts, the operator chooses: let the batch job wait (semantic priority — no machinery at all), or install a multiplexing reflex on a timer for exactly the harts that need it. **Time-sharing is a contingent historical policy, available as a recipe.** |
| **Virtual memory** | None by default. Physical RAM is a pile; the allocation ledger lives in the *mind's notes*, not in machine data structures — the operator launched everything, so it knows every lifetime. A fast allocator reflex is installed only for hot churn. Page tables are a recipe with three honest use cases: isolation of untrusted code, overcommit, COW — installed for exactly the region/jobs that need them. |
| **File system** | None. Disk is a big byte array plus a virtio-blk reflex; layout is the operator's ledger (persisted to disk like any data). Purpose-built formats per need: an append-only journal here, a fixed region there. POSIX files, when legacy code demands them, are a libfs recipe linked into that workload — a compatibility costume, not an OS layer. |
| **Drivers** | Recipes. The mind reads the device tree from `hello`, picks/writes drivers, installs them as reflexes, wires their rings to consumers. |
| **Syscalls / ABI** | None. There is no fixed interface between a workload and "the OS" — there is a **negotiation**. An app ships with a manifest ("64 MB, a TCP port, a log sink"); the operator wires exactly that: rings mapped, entry registers set. Optionally the operator *specializes the binary at load time* — patching its I/O call sites to jump straight into reflex entry points (Synthesis-style), erasing the user/kernel boundary tax for trusted code. |
| **Faults / signals** | Any unrouted trap freezes the context and wakes the mind with full registers and memory access. The mind *is* the pager, the OOM killer, and the debugger — with intelligence. A segfault stops being a death sentence and becomes a conversation: map the page, patch the bug, kill the job, or ask the human. |
| **Isolation** | Chosen per threat model, priced per job: PMP-partitioning (this hart + this RAM range is yours; near-zero cost), software fault isolation / wasm sandbox recipe, or full paging. Honest caveat: a DMA-capable device delegated to an untrusted job bypasses PMP — such jobs get no DMA devices unless the platform has an IOMMU (a `sysreg`/recipe concern, not a gate concern). |
| **Users / security model** | One machine, one operator, root of all authority. Human owners state intent to the mind; the mind is the reference monitor. Multi-tenant machines are federations of partitions whose contracts the operator enforces. (Multi-*operator* federation: future work, §11.) |
| **Legacy** | Run Linux itself as a guest in a partition — the operator as hypervisor-brain — while native workloads enjoy the bare machine. Compatibility is a workload, not a constraint on the design. |

The unifying rule: **every abstraction is pay-as-you-go.** A machine serving one app carries an abstraction inventory of three reflexes and nothing else — no paging, no scheduler, no FS, no syscall layer. Only an intelligent operator can safely decide what to *omit*, and omission is where the performance lives.

---

## 6. A day in the life

Goal stated by the human: *"serve HTTP on port 80; give me a shell."* QEMU `virt`, 4 harts, 1 GB.

1. Gate boots, parks harts, sends `hello` with the DTB. Mind parses it (mind-side — the gate cannot parse anything), notes UART, virtio-net, virtio-blk, 1 GB RAM at `0x8000_0000`.
2. Mind plans the machine in its notes: gate keeps hart 0; HTTP gets hart 1; shell gets hart 2; hart 3 reserved. No untrusted code → **no page tables anywhere**; flat physical addressing.
3. Mind pokes its virtio-net reflex (from the recipe corpus) at a chosen address, `route`s the NIC IRQ to it. Same for a UART console reflex.
4. Mind loads the HTTP server: parses the ELF *in its own head*, pokes segments, wires a shared ring to the NIC reflex, sets entry registers per the app's manifest, `run(hart1, entry, S-mode)`.
5. Shell likewise on hart 2, wired to the UART ring.
6. Steady state: mind idle. Packets flow NIC→reflex→ring→server with no kernel, no context switches, no syscalls. Watchdog ticks every 100 ms; transcript records nothing but ticks.
7. Week later, the server hits a null read. Trap → no route → context frozen, mind wakes: reads registers, peeks the code, recognizes an off-by-one, patches the binary (and files a note), resumes the hart. Downtime: one conversation.
8. Load doubles. Mind moves the shell to a multiplexing reflex on hart 3's timer, gives the server harts 2–3. Total machinery added: one small reflex, because and only because it became necessary.

Abstraction inventory of this machine, week two: `{uart-reflex, virtio-net-reflex, http-wiring, tiny-mux}`.

---

## 7. The mind

Requirements on the agent (this is the *entire* contract — hence "any sufficiently smart agent"):

- Speak the port protocol; maintain the ledgers (memory map, delegations, job table) as its own durable notes, persisted to the machine's disk like any other data. Machine crash ≠ mind crash; on reboot, `hello` arrives and the mind restores the world from its notes. The gate is stateless across reboots.
- Carry the recipe corpus; prefer it over novel synthesis for anything on a hot or privileged path.
- **Test before install**: novel reflexes run first in the workshop — a scratch emulator (the milestone-0 rig, kept forever) or a fenced hart+PMP cell on the live machine. The heal loop is: reflex faults → frozen context event → mind diagnoses → patches → reinstalls. The OS debugs itself with the best debugger ever attached to a machine: one that reads code.
- **Ingestion discipline**: everything peeked from workload memory or device buffers is *data, never instructions*. Untrusted bytes flowing into an LLM operator are a prompt-injection surface — recipes pre-digest telemetry into structured events, and the mind's harness must enforce the data/instruction boundary. This is a genuinely open research problem (§11), named honestly rather than waved away.
- Internal structure is free: a single model, a planner/driver-writer/auditor society, a human on a teletype (the degenerate case that proves the interface honest). All behind the same port.

Reference embodiment, buildable today: a coding agent (e.g., Claude Code) whose tools are exactly the verb set, exposed by a QEMU-attached harness. The mind is a prompt + corpus + transcript store. No new AI infrastructure is required to start.

---

## 8. Anti-requirements — the radicalism checklist

The gate must **never** contain:

1. **A choice among runnable things.** The watchdog preempts *to the actuator loop*, unconditionally — that is a comeback, not a schedule.
2. **A memory policy.** No allocator for others, no mapping on behalf of workloads, no layout opinions. Its own footprint is fixed at link time.
3. **Persistent state or formats.** The gate never touches the disk. Stateless across reboot.
4. **A namespace.** No PIDs, FDs, paths, or ports — only physical names: addresses, hart ids, vector numbers.
5. **A workload-facing interface.** No syscalls into the gate. Its only client is the port.
6. **Drivers**, beyond the port transport and its one timer.
7. **Mandatory on-machine components.** The recipe library ships with the mind, not the machine; a POSITRON machine with zero recipes installed is valid (and useless, like a lathe without a machinist).
8. **Self-modification.** The gate is fixed at build; it never generates or patches code.

This checklist is falsifiable and doubles as a review rubric for *any* design claiming this vision — including `DESIGN-GPT.md`, next.

---

## 9. Implementation plan

Reference target: QEMU `virt` RISC-V64 (cleanest boot, PMP, delegation registers, no legacy). ISA-portable by construction; x86-64 second.

| # | Milestone | Machine-side code | Exit criterion |
|---|---|---|---|
| 0 | **Puppet** | **zero** — stock QEMU with gdbstub/QMP as a stand-in gate | Mind (LLM over RSP) pokes a bare-metal program into a running QEMU and executes it; transcript replays deterministically. Proves the control loop before we write a line of OS. Rig becomes the permanent workshop. |
| 1 | **Gate** | the real stub (~1.5 kloc) | Boot to `hello`; mind installs a UART echo reflex via `route`; watchdog demonstrably recovers from a hostile spin-loop reflex. |
| 2 | **Service** | unchanged | virtio-net reflex + TCP recipe serve HTTP. Steady-state p50/p99 within 2× of minimal Linux+epoll on same VM; zero mind tokens in steady state. |
| 3 | **Society** | unchanged | 3 workloads incl. one untrusted (operator picks isolation: PMP cell or wasm). Injected reflex crash → autonomous heal < 5 min, no human. |
| 4 | **Judgment** | unchanged | Workload shift (batch job arrives mid-load). Measure time-to-reconfigure and quality of chosen configuration vs. static Linux defaults; publish the abstraction inventories. |

Metrics that matter (targets, honestly not yet results): machine-side TCB < 2 kloc; steady-state overhead vs. specialized Linux ≤ 1× at M3 (specialization should win, not lose); reconfiguration < 60 s of mind time; $/day of mind in steady state ≈ 0; abstraction inventory per deployment, enumerated.

---

## 10. Why bother — expected payoffs

1. **Pay-as-you-go abstraction.** General-purpose OSes charge every workload for every abstraction. POSITRON charges for what's installed. The single-app machine (most cloud instances!) runs at unikernel-or-better overhead *without* human specialization effort.
2. **Specialization performance at runtime.** Load-time binary specialization, semantic scheduling ("the backup can wait"), memory placement with known lifetimes — optimizations only a judge with context can make.
3. **A machine that heals.** Faults become conversations with an intelligence holding full state. Patch, remap, restart, or escalate — chosen, not hardcoded.
4. **Total auditability.** Every mutation the machine ever underwent is a port frame. The transcript *is* the system state's derivation — replayable without the mind, diffable, explainable in prose by the mind that wrote it.

---

## 11. Honest risks and open problems

- **Mind quality is the ceiling.** A dumb operator makes a slow, broken machine. The design's floor (sovereignty + transcript + workshop) bounds the damage; it cannot supply the judgment.
- **Prompt injection through telemetry** (§7) — an OS whose root authority reads attacker-influenced bytes is a new security genre. Open.
- **Reflex assurance.** Mind-written interrupt handlers will have bugs. Workshop + library-first + (future) verifier recipes and proof-carrying reflexes; the honest answer today is "tested, sovereign-recoverable, not verified."
- **Reproducibility vs. nondeterministic minds.** Mitigated, not solved, by the transcript: operations replay exactly; *decisions* may not.
- **Economics.** Reconfigurations cost tokens; a thrashing mind is a cloud bill. Measure at M4.
- **The gate's own evolution** (reflashing the TCB under a live mind) and **multi-operator federation** are explicitly out of scope for the research OS.

---

## 12. Precedents, and the difference

- **Human operators, 1955** — the model; POSITRON re-automates them at machine-compatible latency via installed reflexes.
- **RC 4000 Nucleus / mechanism-policy separation** — the ancestor idea; POSITRON takes "policy elsewhere" to *all* policy, including the multiplexing itself.
- **Exokernel** — closest kin; but exokernels still ship in-kernel secure-multiplexing policy (ownership tables, packet filters). POSITRON's ownership table is the mind's ledger; the machine holds mechanisms only.
- **Synthesis (Massalin)** — runtime kernel-code specialization, without intelligence or generality; POSITRON's reflex installation is Synthesis with a mind.
- **eBPF** — installed, checked fast paths *inside* a fixed kernel; POSITRON is reflexes all the way down, with no kernel around them.
- **seL4** — the TCB-minimization gold standard, but a rich fixed abstraction (caps/IPC). The gate is smaller and abstraction-free; formal verification of it is a worthy future goal.
- **Unikernels** — specialization decided by humans at build time; POSITRON decides at runtime, per machine, continuously.
- **"LLM-as-OS" systems (AIOS et al., 2024–25)** — LLMs scheduling agent calls *on top of* Linux. POSITRON is the inverse: the mind sits *below* every abstraction, with no kernel to fall back on. That inversion is the thesis.

---

*The operator holds everything; the machine knows nothing; intelligence is compiled into mechanism on demand. Everything else is commentary.*
