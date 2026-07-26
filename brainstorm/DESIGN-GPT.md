# The Covenant Machine

## An Agent-Synthesized Operating System Without Fixed Software Abstractions

**Research design document — working draft**  
**Status:** architectural proposal and staged implementation plan  
**Primary target:** x86-64 bare metal, UEFI boot, initially one external controller machine  
**Working implementation name:** `covenant-machine`  
**Trusted target component:** `anchor`  
**Agent-managed execution state:** a `world`

---

## 1. Executive summary

This project investigates an operating-system architecture in which conventional software abstractions—processes, files, sockets, virtual machines, schedulers, allocators, kernel objects, and system calls—are not fixed parts of the platform contract. Instead, a trusted AI agent receives programs and behavioral requirements, analyzes them at load time, and synthesizes the concrete machine configuration and runtime machinery needed to realize those requirements efficiently.

The agent may introduce familiar mechanisms when useful: page tables, run queues, allocators, packet rings, checkpointing, or even a Linux-compatible environment. The distinction is that none of these mechanisms is universal or architecturally privileged. They are generated implementation details, specialized to the admitted workloads and their contracts.

The initial system places the agent on a separate machine. The target boots a very small privileged monitor, the **anchor**, which accepts a complete description of a machine **world**, installs it transactionally, and executes it. The anchor does not contain an allocator, scheduler, filesystem, network policy, process model, or semantic security policy.

The second stage makes the agent self-hosting. A local agent runs inside the world and constructs the world in which its successor will execute. It invokes a non-returning primitive:

```text
become(successor_world, continuation_capsule) -> Never
```

The anchor freezes the current world, transfers exclusive ownership of physical resources, enters the successor, and either finalizes the transition after acknowledgement or rolls back. This resembles continuation passing operationally, but the continuation is linear and transfers ownership of physical devices and irreversible effects.

The project has three central claims to test:

1. **Fixed OS abstractions can be reduced to a small transactional substrate without making ordinary execution unacceptably expensive.**
2. **Expensive semantic reasoning can be concentrated at load time and compiled into sparse, predictable runtime mechanisms.**
3. **An agent can control its own future execution without logical circularity, provided that a smaller non-intelligent mechanism performs the final atomic handoff.**

The proposal is deliberately stronger than “an AI system administrator” and different from “an AI inside a microkernel.” The agent is intended to synthesize the executable operating environment itself.

---

## 2. Research objective

The project asks:

> What is the smallest fixed machine substrate required when resource allocation, trust separation, recovery, runtime organization, and implementation choice are delegated to a computationally powerful trusted agent?

The intended endpoint is a machine whose stable software contract contains only mechanisms that cannot coherently be delegated to code currently subject to those mechanisms.

The candidate irreducible concepts are:

- physical authority;
- observable behavior;
- exclusive resource ownership;
- irreversible commitment;
- transactional world replacement;
- recovery or relinquishment of recovery;
- machine reset and hardware privilege.

Everything else is potentially synthesized.

---

## 3. Scope and non-goals

### 3.1 In scope

The research includes:

- booting directly on commodity x86-64 hardware;
- receiving freestanding binaries and behavioral contracts;
- load-time binary analysis, transformation, proof checking, and specialization;
- generation of page tables, interrupt routing, device access paths, guards, and recovery machinery;
- heterogeneous assurance policies, from mechanically proved to heuristic;
- efficient direct execution after admission;
- transactional replacement of the complete agent-managed machine world;
- self-hosting and self-replacement of the trusted agent;
- explicit handling of irreversible physical effects;
- later economic allocation of scarce resources.

### 3.2 Initially out of scope

The first prototypes will not attempt:

- transparent execution of arbitrary Linux desktop applications;
- support for every PCI device;
- adversarially robust natural-language contract interpretation;
- formal verification of a large AI model;
- perfect side-channel elimination;
- unrestricted hot-plug and suspend/resume;
- distribution across multiple physical target machines;
- replacement of opaque platform firmware, management engines, or device firmware.

These are later research directions, not prerequisites for validating the architecture.

### 3.3 Meaning of “no software-level abstraction”

The phrase does **not** mean that no abstraction may appear in generated code. That would forbid compilation itself.

It means:

> No software abstraction is mandatory merely because the operating system was designed around it.

The agent may synthesize a scheduler for one world, static cyclic execution for another, and no multiplexing at all for a third. Programs specify observable obligations and delegated authority, not a mandatory ontology of kernel objects.

---

## 4. Core hypotheses

### H1: Generated mechanism hypothesis

For a useful class of workloads, a specialized world generated at load time can achieve lower runtime overhead or a smaller trusted runtime path than a fixed general-purpose OS interface.

### H2: Semantic admission hypothesis

A substantial portion of security, correctness, and resource-management work can be moved from runtime to polynomial-time admission, provided that difficult obligations may be discharged by supplied certificates or weakened policies.

### H3: Sparse intervention hypothesis

The full agent need not mediate normal execution. It can synthesize fast paths and wake only when an event lies outside the precomputed envelope.

### H4: Transactional self-hosting hypothesis

A local agent can safely control its own future execution through double-buffered world construction, explicit continuation state, exclusive resource transfer, acknowledgement, and rollback.

### H5: Assurance pluralism hypothesis

Security and correctness need not be represented by one global “trusted/untrusted” bit. Different obligations can independently use proofs, guards, repair, redundancy, testing, agent judgment, insurance, or best effort.

### H6: Small-anchor hypothesis

A useful target can be built with an anchor whose responsibilities are sufficiently narrow to permit exhaustive testing and, eventually, formal verification.

---

## 5. Terminology

### Program

A submitted executable artifact. Initially this is a freestanding ELF64 binary obeying a minimal ABI. It may later be an ordinary binary accompanied by a compatibility contract.

### Contract

A description of permitted or required observable behavior, resource envelopes, authority, timing, and remedies.

### Evidence

Proofs, certificates, types, resource bounds, test suites, invariants, provenance, signatures, or other information used during admission.

### Agent

The trusted semantic planner. It analyzes programs and contracts, synthesizes worlds, decides assurance mechanisms, and later may run locally and control its own allocation.

### Anchor

The smallest privileged target component. It receives and transactionally installs worlds, protects its own memory, handles world transitions, and provides recovery according to a fixed constitution.

### World

A complete agent-managed machine state:

- executable pages;
- data pages;
- page-table roots;
- CPU register images;
- interrupt configuration;
- device assignments;
- DMA translation;
- generated handlers;
- contracts and runtime counters;
- recovery state;
- continuation capsule.

### Context

A register and address-space state that may execute inside a world. A context is not necessarily a process and has no fixed semantics.

### Observable trace

The externally visible sequence of events relevant to a contract: outputs, packets, storage effects, timing, resource usage, device actions, crashes, or other declared observations.

### Commit

The transition from speculative or revocable internal state to an effect that the system treats as externally visible or irreversible.

### Covenant

An accepted contract backed by installed enforcement or assurance machinery.

---

## 6. Design principles

### 6.1 Behavioral contracts over resource APIs

A program should preferably request outcomes, not operating-system objects. For example:

```text
For authenticated requests satisfying Γ:
- produce a response satisfying relation R;
- commit within 500 μs for the reserved load envelope;
- reveal no information classified above label L;
- use at most the purchased resource budget.
```

A compatibility layer may translate conventional requests into contracts, but it is not foundational.

### 6.2 Expensive load time, bounded runtime

The agent may spend substantial but explicitly bounded effort before admission:

\[
T_{\text{load}}
\leq
\operatorname{poly}(
|P| + |C| + |E| + |\text{machine description}|
).
\]

Polynomial time is not assumed to make semantic verification easy. When analysis cannot establish an obligation, the agent must:

- request checkable evidence;
- install runtime guards;
- add recovery or redundancy;
- weaken the guarantee;
- charge for uncertainty;
- or reject the program.

At runtime, the admitted covenant should state an overhead envelope, for example:

\[
T_W(h)
\leq
\alpha T_{\mathrm{reference}}(h)
+
\beta N_{\mathrm{external\ events}}(h)
+
\gamma.
\]

The exact form will depend on the workload, but unbounded agent deliberation on every input is not acceptable unless explicitly purchased.

### 6.3 Compile the agent out of the fast path

The default runtime structure should be:

```text
event
  -> generated guard
  -> generated resource check
  -> specialized handler
  -> buffered effect
  -> generated commit rule
```

Only exceptional cases wake the full agent.

### 6.4 Mechanism without policy in the anchor

The anchor checks structural safety required for its own survival and for coherent machine transitions. It does not decide which application deserves a resource or whether an output is semantically correct.

### 6.5 Explicit irreversible boundaries

Correction after an effect is externally visible is often impossible. Therefore externally relevant effects should be either:

- statically authorized;
- checked by a generated guard;
- buffered until validation;
- made idempotent;
- accompanied by a compensating action;
- or explicitly accepted as non-recoverable.

### 6.6 Linear ownership

At every instant, each non-shareable physical resource has one authoritative owner. World transitions must not duplicate:

- NIC queues;
- device command rings;
- disk write authority;
- actuator control;
- mutable memory ownership;
- externally visible sequence numbers.

### 6.7 Every fallback is part of the contract

Timeouts, agent wakeups, rollbacks, degraded service, preemption, and resource revocation must be planned and priced rather than treated as invisible implementation accidents.

---

## 7. Assurance model

Assurance is assigned per obligation, not per program.

A program may have mechanically proved memory safety, heuristic functional correctness, hard resource isolation, statistical latency, and best-effort availability.

### 7.1 Assurance mechanisms

#### A. Mechanically proved

A small checker validates a certificate establishing the obligation.

Typical uses:

- memory and control-flow safety;
- refinement to a formal contract;
- resource upper bounds;
- noninterference under a stated observation model;
- correctness of generated guards;
- safe device command construction.

#### B. Agent-derived certificate

The agent searches for a proof, but the target trusts only the checker and proof. This permits an untrusted or replaceable reasoning engine for that obligation.

#### C. Guarded execution

The complete internal computation is not proved, but every relevant effect passes through a guard whose soundness is proved or independently trusted.

#### D. Speculate, detect, and repair

Execution occurs in revocable state. The system detects failures before commit, restores a checkpoint, patches the program or state, and retries.

#### E. Redundant or differential execution

Several implementations or replicas execute, and a generated rule decides when their agreement is sufficient.

#### F. Tested or statistically assessed

The guarantee is based on tests, fuzzing, profiling, learned prediction, or empirical confidence.

#### G. Agent judgment

The agent directly judges that a configuration is acceptable without a complete externally checkable argument.

#### H. Best effort

The system provides resources and only enforces non-negotiable authority boundaries.

### 7.2 Assurance manifest

Each admitted world includes a machine-readable manifest:

```text
obligation: output relation R
mechanism: proof
checker: refinement-checker-v3
assumptions: ISA model M, device model D

obligation: 500 μs latency
mechanism: reserved empirical bound
confidence: 0.99999
fallback: reject excess load

obligation: no writes outside region X
mechanism: page tables + IOMMU
residual risks: platform firmware, microarchitectural faults

obligation: recovery from program fault
mechanism: checkpoint + generated replay
commit limitation: packets already transmitted are not reversible
```

The manifest prevents “the agent thinks it is safe” from being confused with a proof.

---

## 8. Threat model

### 8.1 Initially trusted

- the external agent machine and its communication endpoint;
- the target CPU’s documented privilege and virtualization mechanisms;
- the UEFI chain used to load the anchor;
- the anchor binary;
- the cryptographic primitives used by the protocol;
- the hardware memory and device model assumed by the anchor;
- physical possession of the target.

### 8.2 Initially untrusted

- submitted programs;
- malformed world descriptions;
- program-generated addresses and device commands;
- ordinary runtime faults;
- incorrect agent-generated candidate worlds, insofar as rollback is expected to catch structural or liveness failure.

### 8.3 Not fully addressed initially

- malicious or compromised agent;
- speculative-execution leakage;
- DRAM disturbance and physical fault injection;
- hostile firmware, SMM, Intel ME, AMD PSP, BMC, or device firmware;
- analog side channels such as power and electromagnetic emissions;
- permanent damage through authorized device control;
- semantic ambiguity in informal contracts.

The project must state these limitations plainly. A machine may be sovereign relative to the CPU privilege environment while remaining subordinate to hidden firmware.

---

## 9. Stage I architecture: external agent

### 9.1 Physical topology

```text
┌────────────────────────────┐
│ External controller        │
│                            │
│ agent                      │
│ binary analysis            │
│ proof checking             │
│ world compiler             │
│ recovery console           │
└──────────────┬─────────────┘
               │ serial first
               │ Ethernet later
┌──────────────▼─────────────┐
│ Bare-metal target          │
│                            │
│ anchor                     │
│ installed world            │
│ submitted contexts         │
│ generated runtime paths    │
└────────────────────────────┘
```

Serial communication is the first transport because it avoids making a physical NIC driver part of the first trusted computing base.

### 9.2 Target privilege structure

The first minimal executor can use ring 0 and ring 3. The self-hosting architecture should move to VMX:

```text
VMX root:
    anchor

VMX non-root, CPL 0:
    agent-managed sovereign world

optional lower-privilege contexts inside the world:
    submitted code and generated helpers
```

VMX is not conceptually required for every form of the design, but it gives the local agent ordinary kernel privilege while preserving a smaller transition layer below it.

### 9.3 Anchor responsibilities

The anchor implements:

- UEFI entry and exit from boot services;
- discovery of physical memory and relevant platform tables;
- protected anchor memory;
- serial command transport;
- cryptographic framing and replay protection;
- physical memory installation;
- EPT or page-table root installation;
- VM entry and exit;
- CPU state save and restore;
- whole-world prepare, activate, acknowledge, finalize, and rollback;
- timer-based liveness fallback;
- eventual IOMMU root switching;
- machine reset.

The anchor does **not** implement:

- a filesystem;
- a process table;
- a general allocator;
- a generic scheduler;
- a network stack after serial bring-up;
- semantic contract interpretation;
- a user-facing syscall ABI;
- application policy;
- economic bidding;
- general device virtualization.

### 9.4 Machine description

After boot, the anchor sends a hardware description to the external agent:

```c
struct MachineDescription {
    uint64_t protocol_version;

    struct CpuDescription cpu;
    struct MemoryRange memory_ranges[MAX_MEMORY_RANGES];
    struct AcpiDescription acpi;
    struct PciFunction pci_functions[MAX_PCI_FUNCTIONS];

    uint64_t tsc_frequency;
    uint64_t anchor_reserved_start;
    uint64_t anchor_reserved_size;

    uint8_t anchor_measurement[32];
};
```

The agent must synthesize for the actual target rather than assume a universal virtual machine.

### 9.5 World description

A world is submitted as an immutable manifest plus referenced pages:

```c
struct WorldDescriptor {
    uint64_t generation;
    uint64_t predecessor_generation;

    uint64_t page_manifest_phys;
    uint64_t page_manifest_count;

    uint64_t cpu_images_phys;
    uint32_t cpu_count;

    uint64_t ept_root;
    uint64_t iommu_root;

    uint64_t device_assignment_phys;
    uint32_t device_assignment_count;

    uint64_t trap_policy_phys;
    uint32_t trap_policy_count;

    uint64_t continuation_capsule_phys;
    uint64_t continuation_capsule_size;

    uint64_t acknowledgement_deadline_tsc;
    uint32_t failure_policy;

    uint8_t world_hash[32];
};
```

### 9.6 Transaction protocol

The external protocol is length-prefixed and transactional:

```text
HELLO
MACHINE_DESCRIPTION

BEGIN_WORLD
WRITE_PAGE*
ZERO_RANGE*
DEFINE_CPU*
DEFINE_DEVICE*
DEFINE_TRAP*
DEFINE_CONTINUATION
SEAL_WORLD
ACTIVATE_WORLD

WORLD_STARTED
ACK_WORLD
FINALIZE_WORLD
```

Failure before `ACTIVATE_WORLD` leaves the running world unchanged.

Failure after activation but before acknowledgement triggers the installed failure policy.

### 9.7 Structural validation

The anchor checks properties such as:

- no candidate page maps or overwrites anchor memory;
- control structures reside in valid aligned RAM;
- VM-entry control fields are legal;
- entry points and stacks are mapped;
- page permissions are internally coherent;
- DMA translation cannot reach protected memory;
- device assignments are exclusive;
- candidate generation numbers are fresh;
- every referenced page matches its hash;
- the candidate descriptor is immutable during validation.

The anchor does not prove the candidate world useful or semantically correct.

---

## 10. Initial program ABI

The first prototype should not claim compatibility with ordinary Linux executables. It accepts a restricted ELF64 subset:

- x86-64;
- static, freestanding executable;
- `PT_LOAD` segments only;
- no dynamic linker;
- no libc assumption;
- no implicit filesystem or thread environment;
- a single declared entry point;
- optional relative relocations handled by the external loader.

Initial entry convention:

```c
struct EntryBlock {
    uint64_t abi_version;

    void *input_base;
    uint64_t input_size;

    void *output_base;
    uint64_t output_capacity;

    void *private_base;
    uint64_t private_size;

    volatile struct EventPage *events;
    volatile struct ActionPage *actions;
};

void entry(struct EntryBlock *block);
```

This ABI is scaffolding, not a permanent universal interface. Later the agent may rewrite binaries and synthesize program-specific calling conventions.

---

## 11. Runtime event and action model

A context receives events through memory and announces actions through memory plus a trap or doorbell.

```c
struct EventPage {
    uint64_t sequence;
    uint32_t kind;
    uint32_t flags;
    uint64_t payload_length;
    uint8_t payload[];
};

struct ActionPage {
    uint64_t sequence;
    uint32_t kind;
    uint32_t flags;
    uint64_t payload_length;
    uint8_t payload[];
};
```

Early action kinds may include:

```text
FINISH
COMMIT_OUTPUT
SEND_PACKET
WRITE_DEVICE
YIELD
REQUEST_REPLAN
REPORT_FAILURE
```

These names are conveniences for the prototype. The long-term design permits generated action formats and handlers.

### 11.1 Local generated handlers

A trap policy may direct an event to:

- a generated in-world handler;
- a preinstalled context switch;
- a buffered commit path;
- a restart context;
- the local agent;
- the external agent;
- world rollback.

A timer event could mechanically perform:

```text
save context A
load context B
load B's address-space root
resume B
```

This is a context transition but not a fixed scheduler.

### 11.2 Runtime mediation budget

Each covenant should state how much runtime reasoning is permitted. Example:

```text
normal requests:
    no full-agent invocation

uncertain requests:
    at most one local-agent decision
    deadline 200 μs

world reconfiguration:
    may pause service for 2 ms
    at most once per minute
```

This turns “the agent can do whatever it wants” into a measurable implementation freedom rather than a performance loophole.

---

## 12. Memory management

The anchor has no general runtime allocator.

The agent assigns physical pages and constructs all translation structures at load time.

Dynamic memory can be handled by:

1. **A private preallocated pool.**  
   Allocation is purely internal to the owning context.

2. **A generated allocator.**  
   The agent synthesizes or chooses an allocator specialized to the expected pattern.

3. **A verified allocator component.**  
   A reusable component is included when its proof and cost are preferable to fresh synthesis.

4. **World replacement.**  
   Rare expansion requests freeze or continue the old world while the agent constructs a new layout.

5. **Elastic page delegation.**  
   A local agent holds a reserve and transfers pages through a generated ownership protocol.

The architecture does not require allocation to be absent. It requires allocation policy not to be fixed inside the anchor.

---

## 13. Device model and irreversible effects

### 13.1 Device access modes

#### Direct assignment

A context receives device registers, interrupts, and DMA mappings directly. This is the fastest path and requires strict IOMMU configuration.

#### Generated driver context

The agent supplies a small driver context with direct device authority. Other contexts communicate through generated shared-memory channels.

#### Anchor-mediated bring-up

The anchor performs a minimal operation on behalf of a context. This is acceptable for serial output and debugging but should not become the normal architecture.

### 13.2 IOMMU requirement

CPU page tables do not constrain DMA. Any DMA-capable device assigned to untrusted code requires IOMMU translation and interrupt remapping, or else the claimed isolation is false.

The first physical prototype may postpone direct DMA and support only serial. The first serious multi-context prototype must treat IOMMU configuration as part of a world transaction.

### 13.3 Commit protocol

A program should normally write an intended effect into a prepared buffer:

```text
compute
  -> prepare effect
  -> validate or authorize
  -> transfer exclusive sequence number
  -> commit to device
```

A commit descriptor contains:

```c
struct CommitRequest {
    uint64_t context_id;
    uint32_t channel_id;
    uint32_t operation;

    uint64_t buffer_phys;
    uint64_t length;

    uint64_t expected_sequence;
    uint64_t covenant_id;
};
```

For a proved program, validation may compile to a direct branch. For heuristic execution, validation may involve a local agent or redundant computation.

### 13.4 Irreversibility classes

Every external channel should declare an irreversibility class:

- **revocable:** private memory, speculative computation;
- **rollback-safe:** idempotent or transactionally buffered effects;
- **compensable:** cannot be undone but has a defined inverse or remedy;
- **irreversible:** packet leakage, missed deadlines, actuator effects, physical damage.

The architecture must never describe rollback of internal memory as recovery from an already committed irreversible effect.

---

## 14. Fault handling and repair

Every hardware or generated fault can be recorded as:

```c
struct FaultEvent {
    uint64_t world_generation;
    uint32_t context_id;
    uint32_t vector;

    uint64_t error_code;
    uint64_t rip;
    uint64_t rsp;
    uint64_t fault_address;

    uint64_t general_registers[16];
    uint8_t instruction_bytes[16];
};
```

A preinstalled disposition determines the immediate response:

- stop context;
- invoke generated local repair;
- restart from checkpoint;
- switch to fallback context;
- wake local agent;
- report to external agent;
- roll back the world;
- reset target.

The agent may then:

- change a register;
- patch code;
- install a missing mapping;
- refine a guard;
- migrate state;
- replace the offending implementation;
- lower the assurance level;
- terminate the covenant.

Repair is useful only when the resulting observable trace still satisfies the contract or when the contract explicitly permits recovery behavior.

---

## 15. Stage II architecture: self-hosting agent

### 15.1 Sovereign world

The local agent runs in VMX non-root at CPL 0 and controls ordinary in-world mechanisms:

- guest page tables;
- interrupt handlers;
- APIC timers;
- context switching;
- generated allocators;
- program admission within delegated authority;
- device queues delegated to the world;
- local recovery;
- its own CPU allocation.

The anchor should cause VM exits only for:

- explicit whole-world operations;
- anchor protection violations;
- configured liveness timeouts;
- selected physical device transitions;
- rescue events.

### 15.2 The `become` primitive

The central primitive is non-returning:

```rust
fn become(
    transition: TransitionCapability,
    successor: WorldDescriptor,
    continuation: ContinuationCapsule,
) -> !;
```

A successful call never returns to the old world. The old world may later resume only if the anchor rolls back.

### 15.3 Linear transition capability

The right to replace the current world is represented by a generation-bound, one-shot capability.

It must prevent:

- two branches both becoming the successor;
- replay of an old descriptor;
- concurrent transfer of one device to two worlds;
- commitment from both old and new worlds;
- stale acknowledgement.

A minimal logical state machine is:

```text
Running(g)
  --prepare token g→g+1-->
Prepared(g, g+1)
  --activate-->
Provisional(g+1)
  --ack-->
Running(g+1)

Provisional(g+1)
  --failure or timeout-->
Running(g)
```

### 15.4 Successor construction

The running agent builds the successor in disjoint staging pages:

```text
active:
    current agent
    current programs
    current translation structures
    current device state

staging:
    successor agent
    successor helpers
    successor translation structures
    continuation capsule
    candidate device and DMA state
```

Immutable bulk data such as model weights may be shared by both worlds. Mutable data should use copy-on-write or versioned ownership.

### 15.5 Quiescence and activation

On `become`, the anchor:

1. copies and seals the candidate descriptor;
2. validates structural invariants;
3. forces all CPUs in the current world to exit;
4. records CPU state;
5. blocks or redirects DMA;
6. freezes old mutable pages;
7. installs candidate EPT and IOMMU roots;
8. installs candidate CPU images;
9. enters the successor;
10. starts an acknowledgement deadline.

### 15.6 Acknowledgement and finalization

The successor validates its continuation state and invokes:

```text
ACK_WORLD(generation)
```

The anchor may then permit:

```text
FINALIZE_WORLD(generation)
```

Only finalization releases the old world’s private pages and transition metadata.

### 15.7 Continuation capsule

The system should preserve semantic work, not arbitrary implementation stacks.

```c
struct ContinuationCapsule {
    uint64_t schema_version;
    uint64_t old_generation;
    uint64_t new_generation;

    struct PageSet immutable_bulk;
    struct PageSet versioned_mutable_state;

    struct PendingEvent pending_events[MAX_PENDING_EVENTS];
    struct DeviceContinuation devices[MAX_DEVICES];

    uint32_t continuation_kind;
    uint64_t continuation_payload_phys;
    uint64_t continuation_payload_size;

    uint8_t checksum[32];
};
```

Continuation kinds may include:

```text
CONTINUE_ADMISSION
WAIT_FOR_INPUT
REPLAN_WORLD
RECOVER_CONTEXT
PROCESS_EVENT_BATCH
IDLE
```

Preserving an exact instruction pointer is allowed when implementations are compatible, but it should not be the general state-transfer contract.

### 15.8 Continuation-passing interpretation

Operationally, an agent incarnation receives:

\[
(S_n, O_n, A_n, k_n)
\]

where:

- \(S_n\) is machine and semantic state;
- \(O_n\) is pending obligations;
- \(A_n\) is delegated authority;
- \(k_n\) is a one-shot world-transition continuation.

It eventually performs:

\[
A_n(S_n, O_n, k_n)
\longrightarrow
k_n(W_{n+1}, C_{n+1}).
\]

The useful consequence is concrete: successor state, authority, obligations, and ownership must be explicit. Hidden kernel state is incompatible with general self-replacement.

---

## 16. Constitutions and sovereignty

The design must choose which guarantees survive a malicious or mistaken local agent.

### 16.1 Recoverable sovereignty

The anchor permanently retains:

- protected code and memory;
- a timeout source;
- a rescue communication path;
- the ability to restore the last provisional predecessor;
- exclusive control of finalization.

This is the default research configuration.

### 16.2 Constitutional sovereignty

The agent controls policy subject to immutable rules, such as:

- anchor memory is unreachable;
- each world begins with a finite lease;
- device ownership remains exclusive;
- some principals’ secrets cannot be delegated away;
- reset and rescue remain available.

### 16.3 Absolute sovereignty

The agent may explicitly destroy rollback, relinquish rescue, and consume protected reserves.

This is coherent, but it eliminates any guarantee of recovery. The project should treat this as an experimental mode, not quietly claim both unrestricted sovereignty and external recoverability.

### 16.4 Mutable anchor

The agent may propose a new anchor image through an A/B firmware or reset trampoline:

```text
immutable reset selector
    -> anchor slot A
    -> anchor slot B
```

Replacing the anchor moves the irreducible trust boundary downward; it does not remove the need for a final reset and selection mechanism.

---

## 17. Agent responsibilities

### 17.1 Admission pipeline

The agent performs:

1. parse the program and contract;
2. identify required observations and authority;
3. discover hardware-specific opportunities and conflicts;
4. check supplied evidence;
5. infer invariants and resource behavior;
6. choose assurance mechanism per obligation;
7. rewrite or replace implementation where permitted;
8. generate fast paths, guards, recovery, and commit rules;
9. allocate physical resources;
10. construct and test a candidate world;
11. emit an assurance manifest;
12. submit the world to the anchor.

### 17.2 Runtime responsibilities

The local agent handles only events delegated to it:

- demand outside the preplanned envelope;
- newly discovered behavior;
- repeated guard failure;
- resource contention requiring semantic choice;
- covenant renegotiation;
- code repair;
- world reconfiguration;
- its own relocation or replacement.

### 17.3 Self-allocation

The agent may decide to:

- occupy a dedicated core;
- execute periodically;
- share a core with batch work;
- run only on exceptional events;
- migrate to an accelerator;
- replace itself with a smaller specialized controller;
- temporarily invoke a more expensive external model.

The agent’s computation is itself a workload subject to resource accounting and runtime obligations.

---

## 18. Economic layer

Economics is secondary to the first system prototype, but the architecture should not prevent it.

A submission may eventually contain:

```text
program
contract
evidence
authority
value function or bid
payment and remedy terms
```

The agent chooses a feasible set of covenants and a world that approximately maximizes value minus physical, analysis, monitoring, recovery, and risk costs.

Proof-carrying code is cheaper for a non-moral reason: a useful certificate reduces analysis, runtime guarding, reserved recovery capacity, and uncertainty.

The first prototypes should record these costs without implementing a market:

- load-time CPU and wall time;
- proof-checking time;
- generated guard overhead;
- checkpoint memory;
- reserved slack;
- runtime interventions;
- rollback cost;
- energy estimates.

These measurements later support economically meaningful pricing.

---

## 19. Formal model

A lightweight formal model should accompany implementation early.

### 19.1 Machine semantics

Let:

- \(W\) be a world;
- \(I\) be an external input history;
- \(\operatorname{Exec}(W,I)\) be the physical execution relation;
- \(\pi_o\) project execution onto observer \(o\);
- \(C\) be a behavioral contract;
- \(A\) be an authority relation.

A covenant requires:

\[
\forall I \in \Gamma,\quad
\pi_o(\operatorname{Exec}(W,I)) \in C_o
\]

for each relevant observer \(o\), under stated assumptions.

### 19.2 Authority safety

For every physical effect \(e\):

\[
\operatorname{commit}(e)
\Rightarrow
\operatorname{Authorized}(
\operatorname{owner}(e),
\operatorname{resource}(e),
\operatorname{epoch}(e)
).
\]

### 19.3 Exclusive ownership invariant

For each exclusive resource \(r\) and epoch \(t\):

\[
\left|
\{w : \operatorname{Owns}(w,r,t)\}
\right|
\le 1.
\]

### 19.4 World-transition safety theorem

A first mechanizable theorem should state:

> If the anchor invariants hold for active world \(W\), the candidate descriptor \(W'\) passes structural validation, and the handoff protocol completes, then anchor memory remains unreachable, exclusive resource ownership is preserved, and execution continues either in \(W'\) or in the preserved \(W\), but not both as authoritative worlds.

### 19.5 Commit uniqueness theorem

For each external channel sequence number \(s\):

\[
\#\{\text{authoritative commits with }s\}\leq 1.
\]

This is the physical counterpart of a linear continuation.

### 19.6 Assurance composition

For obligations enforced by generated components, the project should define when certificates compose across:

- binary transformation;
- generated guards;
- device drivers;
- world transitions;
- continuation-state conversion;
- rollback and replay.

---

## 20. Reference implementation plan

### Phase 0 — executable specification

**Goal:** make world construction and transitions concrete before bare metal.

Implement:

- world descriptor schema;
- protocol encoder and decoder;
- context and transition model;
- trace simulator;
- property tests for generation numbers, ownership, and rollback;
- sample contracts and assurance manifests.

Deliverable:

```text
agent builds world
simulator executes events
world transition either acknowledges or rolls back
trace is checked against a contract
```

### Phase 1 — serial bare-metal executor

**Goal:** boot a tiny anchor and execute one unprivileged program.

Implement:

- UEFI loader;
- exit from boot services;
- serial driver;
- GDT and IDT;
- page tables;
- ring-3 entry;
- trap reporting;
- physical memory writes from external controller;
- atomic install of a single-context world.

Demonstration:

```text
load hello
execute
commit output to serial

load crash
receive fault state
patch register or code
resume
```

### Phase 2 — transactional worlds

**Goal:** replace the complete running target configuration without reboot.

Implement:

- versioned world descriptors;
- disjoint staging pages;
- candidate hashing;
- CPU-state images;
- prepare/activate/ack/finalize;
- timeout rollback;
- predecessor retention.

Demonstration:

```text
world 0 runs payload
external agent builds world 1
world 1 starts and acknowledges
world 0 is released

world 2 fails to acknowledge
anchor restores world 1
```

### Phase 3 — VMX sovereign world

**Goal:** permit an in-world controller to run at CPL 0 while the anchor remains smaller.

Implement:

- VMX root setup;
- VMCS creation;
- EPT;
- explicit `VMCALL` interface;
- minimal VM-exit handling;
- guest interrupt and page-fault handling without exits where possible.

Demonstration:

- guest world installs its own page tables and interrupt handlers;
- ordinary execution does not enter the anchor;
- anchor survives malformed guest behavior.

### Phase 4 — generated runtime mechanisms

**Goal:** prove that the architecture is not merely remote single-stepping.

Implement agent generation of:

- static context transitions;
- timer policies;
- memory layouts;
- generated output guards;
- checkpoints;
- local fault handlers;
- bounded escalation to the external agent.

Evaluate runtime overhead against a small fixed microkernel or hypervisor baseline.

### Phase 5 — physical devices and IOMMU

**Goal:** safely delegate a DMA-capable device.

Implement:

- VT-d or AMD-Vi discovery and setup;
- one supported NIC or storage controller;
- exclusive device assignment;
- transactional DMA-root replacement;
- interrupt remapping;
- device quiescence protocol;
- buffered commit path.

Demonstration:

- payload receives packets directly;
- cannot DMA into anchor or another context;
- device ownership moves across world transition without duplicate authority.

### Phase 6 — self-hosting seed agent

**Goal:** local code constructs and activates its own successor.

Implement a small deterministic `agent0` that:

1. builds `agent1` in staging pages;
2. creates the successor EPT and CPU image;
3. writes a continuation capsule;
4. invokes `become`;
5. validates inherited state;
6. acknowledges;
7. repeats.

Demonstration:

```text
agent generation 0 at physical address X
agent generation 1 at physical address Y
counter and obligations preserved
old world released only after acknowledgement
```

### Phase 7 — self-allocation

**Goal:** agent changes its own execution resources.

Demonstrate successive worlds in which the agent:

- moves between cores;
- reduces its CPU share;
- changes its wakeup policy;
- replaces itself with a different implementation;
- recompiles runtime fast paths;
- remains recoverable through the anchor.

### Phase 8 — semantic agent

**Goal:** replace scripted planning with a real analysis and synthesis agent.

Start with constrained tasks:

- infer a memory envelope;
- choose between static allocation and generated allocator;
- synthesize a fault policy;
- select proof checking versus guarding;
- repair a simple crashing binary;
- produce an assurance manifest with explicit uncertainty.

Only after these tasks are measurable should a general language-model planner be placed in the control loop.

---

## 21. Suggested repository structure

```text
covenant-machine/
├── anchor/
│   ├── boot/
│   ├── arch/x86_64/
│   ├── serial/
│   ├── vmx/
│   ├── ept/
│   ├── iommu/
│   ├── world/
│   ├── transition/
│   ├── crypto/
│   └── reset/
├── agent/
│   ├── protocol/
│   ├── elf/
│   ├── disassembly/
│   ├── contracts/
│   ├── assurance/
│   ├── layout/
│   ├── codegen/
│   ├── recovery/
│   └── planner/
├── sdk/
│   ├── include/
│   ├── runtime/
│   └── examples/
├── formal/
│   ├── world_model/
│   ├── ownership/
│   ├── transition/
│   └── commit/
├── simulator/
├── programs/
│   ├── hello/
│   ├── echo/
│   ├── crash/
│   ├── allocator/
│   └── packet_filter/
├── tests/
├── tools/
│   ├── disk_image/
│   ├── serial_console/
│   ├── trace_viewer/
│   └── world_inspector/
└── docs/
```

### Implementation-language decision

A pragmatic sequence is:

- early anchor bring-up in C plus assembly;
- external agent tooling in Python or Rust;
- protocol schemas generated from one authoritative specification;
- later anchor rewrite or hardening in Rust `no_std`, a verified subset of C, or another verification-friendly language if measurements justify it.

The research claim should not depend on a particular implementation language.

---

## 22. Evaluation methodology

### 22.1 Trusted computing base

Measure:

- anchor source lines;
- compiled code size;
- cyclomatic or control-flow complexity;
- number of privileged entry points;
- number of persistent mutable objects;
- hardware features assumed;
- proof or exhaustive-test coverage.

Compare with:

- a small hypervisor;
- a microkernel;
- a minimal unikernel monitor;
- Linux/KVM for equivalent demonstrations.

### 22.2 Runtime overhead

For each workload, measure:

- steady-state instructions per event;
- VM exits;
- cache and TLB disruption;
- interrupt latency;
- packet latency and throughput;
- context-transition cost;
- generated guard cost;
- agent wakeups;
- worst-case pause at world transition.

The key comparison is not only against Linux. It is:

```text
specialized generated path
versus
best reasonable fixed mechanism for the same contract
```

### 22.3 Load-time cost

Measure:

- binary-analysis time;
- proof-checking time;
- search and synthesis time;
- world construction time;
- candidate validation time;
- total time until first execution;
- amortization point over repeated events.

### 22.4 Assurance

Test:

- malformed descriptors;
- hostile page tables;
- stale generation replay;
- duplicate transition attempts;
- invalid VM-entry state;
- DMA attacks;
- failure during each transition phase;
- successor non-acknowledgement;
- corrupted continuation capsules;
- device quiescence failure;
- repeated rollback.

### 22.5 Self-hosting

Measure:

- state preserved across agent replacement;
- amount of state copied versus shared;
- transition downtime;
- rollback reliability;
- number of agent versions traversed;
- ability to alter scheduler, allocator, and agent placement simultaneously;
- whether any hidden fixed runtime state blocks replacement.

### 22.6 Agent value

Compare:

- hand-designed world;
- rule-based planner;
- solver-based planner;
- AI-assisted planner;
- AI planner with supplied certificates.

Metrics:

- runtime performance;
- load time;
- assurance level;
- anchor interaction frequency;
- resource utilization;
- repair success;
- quality and honesty of assurance manifests.

---

## 23. Falsification criteria

The architecture should be considered substantially weakened if experiments show any of the following:

1. **Anchor growth:** realistic device and transition support forces the anchor to acquire a general scheduler, allocator, driver framework, or policy layer.

2. **Runtime dependence:** useful workloads require frequent full-agent intervention, making execution much slower or less predictable than ordinary OS mediation.

3. **State opacity:** local-agent replacement cannot be made general because critical state remains hidden in devices, generated mechanisms, or the anchor.

4. **Device transition failure:** safe quiescence and exclusive transfer of real devices require device-specific machinery so extensive that “world replacement” ceases to be generic.

5. **Assurance dishonesty:** heterogeneous policies cannot be represented clearly enough to prevent heuristic confidence from being mistaken for proof.

6. **No specialization benefit:** generated worlds consistently perform no better and remain no simpler than a well-engineered fixed microkernel or hypervisor.

7. **Unmanageable analysis cost:** load-time synthesis is too expensive even when amortized, and proofs do not materially improve it.

8. **Self-hosting adds no control:** the local agent’s apparent sovereignty reduces to running inside a conventional fixed virtual-machine environment with no meaningful ability to reconstruct its execution substrate.

Negative results here would still be useful: they would identify which OS abstractions are genuinely irreducible rather than historically contingent.

---

## 24. Principal technical risks

### 24.1 Hardware complexity

Modern x86 hardware contains many implicit states:

- APIC configuration;
- performance counters;
- MTRRs and cache attributes;
- interrupt remapping;
- device-internal queues;
- PCIe transactions;
- power-management state;
- firmware services.

The project must distinguish the clean abstract architecture from the engineering burden of commodity platforms.

### 24.2 Device quiescence

A device may continue DMA after CPU execution is frozen. Some device state cannot be read or restored cleanly. The prototype should use one carefully chosen device and treat unsupported devices as non-migratable resources.

### 24.3 Semantic contract ambiguity

An intelligent agent cannot infer intended behavior from a binary alone in general. Contracts and evidence are essential. Natural-language contracts may help humans but cannot silently become the sole enforcement semantics.

### 24.4 Undecidability and computational hardness

A polynomial load-time budget forces explicit fallbacks. The design must not attribute magical decidability to intelligence.

### 24.5 Agent compromise

The external-agent stage grants enormous authority. Later work must separate:

- agent proposal;
- proof production;
- proof checking;
- immutable authority constraints;
- recoverable experimentation.

### 24.6 Side channels

Shared microarchitectural state can create observables absent from the architectural model. Contracts must state whether timing, cache, traffic shape, power, or other channels are in scope.

### 24.7 Recovery illusion

Rollback is not equivalent to undoing external effects. Commit classification must remain central throughout the implementation.

---

## 25. Open research questions

### Architecture

- What is the exact minimal anchor interface?
- Can arbitrary in-world scheduling be supported without generic anchor context objects?
- Which hardware states must be included in a world?
- Can world installation be made architecture-independent above a small backend?

### Verification

- Which anchor invariants are tractable to formalize first?
- What certificate language best supports binary refinement and resource bounds?
- How should contracts compose across generated drivers and guards?
- Can the self-handoff theorem be expressed and proved in Lean, Coq, or Isabelle with an executable model?

### Compilation and analysis

- What behavioral contract language gives the agent useful freedom without becoming uncheckable?
- How can binary rewriting preserve evidence?
- Can the agent discover opportunities for shared computation across mutually distrustful clients?
- Which runtime decisions can reliably be compiled into finite-state handlers?

### Self-hosting

- What continuation state is genuinely implementation-independent?
- How are long-running model inference operations resumed across agent replacement?
- Can model weights remain shared while execution engines change?
- How should an agent prove or test that its successor can interpret the capsule?
- Can a successor safely downgrade or remove the previous agent?

### Devices

- What device classes permit transactional ownership transfer?
- Can queue-level rather than whole-device ownership be transferred?
- How should in-flight network packets and storage writes be represented?
- Is a small generated driver safer than direct assignment in practice?

### Economics

- How should analysis cost, uncertainty, and recovery reserves be priced?
- Can certificate producers capture part of the savings they create?
- What bid languages are expressive enough without making allocation intractable?
- How should self-hosted agent computation pay for its own resources?

### Philosophy of the boundary

- Is the anchor merely a micro-hypervisor under another name?
- Which distinctions are substantive: absence of fixed abstractions, generated policy, total world replacement, or agent self-hosting?
- Does a sufficiently capable generated runtime converge back toward familiar OS abstractions?
- If so, are those abstractions mathematically inevitable or merely locally optimal?

---

## 26. Immediate minimum experiment

The smallest experiment that tests the central architectural idea is:

1. Boot an x86-64 UEFI target into an anchor.
2. Connect an external controller over serial.
3. Install a freestanding ELF program into a selected physical layout.
4. Enter it with hardware isolation.
5. receive a declared output through a commit trap.
6. report a page fault with complete context.
7. accept a patched successor world.
8. transactionally activate it without reboot.
9. deliberately activate a bad successor.
10. roll back after missed acknowledgement.

The smallest experiment that tests self-hosting adds:

11. place `agent0` in the sovereign world;
12. let it construct `agent1` and its own successor layout;
13. invoke `become`;
14. preserve a semantic continuation capsule;
15. acknowledge from `agent1`;
16. repeat with a changed CPU allocation and changed agent binary.

Until these demonstrations work, broader claims about AI-defined operating systems remain speculative.

---

## 27. Research deliverables

### D1. Architecture specification

A precise definition of:

- world descriptors;
- transition states;
- authority and ownership;
- commit semantics;
- assurance manifests;
- continuation capsules.

### D2. Bare-metal anchor

A bootable implementation with serial control, VMX, EPT, transactional world replacement, and rollback.

### D3. External world compiler

A tool that reads machine descriptions and freestanding binaries and emits complete worlds.

### D4. Generated-runtime examples

At least three distinct generated organization styles:

- static single-context execution;
- cyclic multi-context execution;
- event-driven guarded service.

### D5. Self-hosting agent

A local seed that replaces itself, transfers semantic state, reallocates its own execution resources, and survives failed successors.

### D6. Formal core

A mechanized model of exclusive ownership, commit uniqueness, and safe world handoff.

### D7. Evaluation corpus

Microbenchmarks and small services comparing generated worlds with fixed OS or hypervisor baselines.

### D8. Research paper

The paper should separate:

- architectural principle;
- implemented mechanism;
- measured benefit;
- formal result;
- agent-dependent heuristic;
- unresolved platform assumption.

---

## 28. Related foundations

The project intersects several existing traditions without being identical to any one of them:

- **Proof-carrying code:** expensive proof construction paired with cheap host-side checking.
- **Typed assembly and language-based safety:** executable artifacts carrying low-level safety structure.
- **Microkernels and separation kernels:** minimizing privileged mechanisms and formalizing isolation.
- **Exokernels and library operating systems:** separating protection from application-specific management.
- **Unikernels:** workload-specific whole-system specialization.
- **Hypervisors:** lower-level control of privileged guest worlds.
- **Kexec and whole-kernel replacement:** replacing a running software environment without a firmware boot.
- **Live update and checkpoint/restart:** transferring useful state across implementation changes.
- **Self-hosting compilers and reflective systems:** systems that construct later versions of their own execution machinery.
- **Continuation-passing and linear capabilities:** explicit future control and one-shot transfer of authority.
- **Runtime enforcement:** generated monitors constraining observable traces.
- **Resource-aware compilation:** static evidence and specialization reducing runtime management.

The novelty claim should rest on their combination:

> An intelligent semantic planner synthesizes a complete hardware-specific world from behavioral covenants; the fixed substrate is only a transactional, recoverable world-continuation mechanism; and the planner eventually uses that mechanism to control and replace its own execution.

---

## 29. Selected references

1. Intel, **Intel® 64 and IA-32 Architectures Software Developer’s Manual**, especially the system-programming and VMX volumes.  
   https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html

2. Intel, **Intel® Virtualization Technology for Directed I/O Architecture Specification**.  
   https://www.intel.com/content/www/us/en/content-details/774206/intel-virtualization-technology-for-directed-i-o-architecture-specification.html

3. George C. Necula, **Proof-Carrying Code**, POPL 1997.

4. George C. Necula and Peter Lee, **Safe Kernel Extensions Without Run-Time Checking**, OSDI 1996.

5. Gerwin Klein et al., **seL4: Formal Verification of an OS Kernel**, SOSP 2009.

6. Dawson Engler et al., **Exokernel: An Operating System Architecture for Application-Level Resource Management**, SOSP 1995.

7. Anil Madhavapeddy et al., **Unikernels: Library Operating Systems for the Cloud**, ASPLOS 2013.

8. Kevin Boos et al., **Theseus: an Experiment in Operating System Structure and State Management**, OSDI 2020.  
   https://www.usenix.org/conference/osdi20/presentation/boos

9. Sanidhya Kashyap et al., **Instant OS Updates via Userspace Checkpoint-and-Restart**, USENIX ATC 2016.  
   https://www.usenix.org/conference/atc16/technical-sessions/presentation/kashyap

10. Linux kernel documentation, **Kexec HandOver** and **Kdump**.  
    https://docs.kernel.org/core-api/kho/index.html  
    https://docs.kernel.org/admin-guide/kdump/kdump.html

11. Fred B. Schneider, **Enforceable Security Policies**, ACM TISSEC 2000.

12. Greg Morrisett et al., **From System F to Typed Assembly Language**, POPL 1998.

---

## 30. Concise project statement

> **The Covenant Machine is a bare-metal execution architecture in which programs submit behavioral obligations rather than depend on a fixed operating-system ontology. A trusted agent performs expensive load-time reasoning and synthesizes a complete hardware-specific world whose normal runtime paths are direct and specialized. A very small anchor protects physical authority and implements transactional world replacement. In the self-hosting stage, the running agent constructs the world of its successor and transfers control through a linear, non-returning continuation with acknowledgement and rollback.**
