/-!
The executable reference model for DESIGN.md §10.

This is deliberately smaller than the future Rust implementation, but it keeps
the state that is easiest to get subtly wrong:

* the current transition phase;
* the independently stored authoritative generation;
* whether predecessor storage is still reserved for rollback;
* whether irreversible external-effect authority is installed;
* monotonically allocated generation and capability numbers;
* the next sequence number for irreversible external commits;
* who may invoke each step: the operator port or one named hart; and
* whether a provisional successor's acknowledgement deadline has passed.

`step` is the specification. An invalid or stale command has no transition.
-/

namespace Positron.Transition

abbrev Generation := Nat
abbrev Capability := Nat
abbrev CommitSeq := Nat

abbrev Hart := Nat

/--
Who is invoking a transition step. The operator port reaches the gate through
its framed verbs; a hart reaches it through the narrow `ecall` apertures
(`PXBECOME`, `PXACKNOW`).

The gate does not bind a hart alone. It binds a hart together with the PMP
world that hart holds: the one it held when `prepare` named it as constructor,
or the one activation installed for it as successor. `hart id` is a call from
that world. `displaced id` is a call from the same hart after its world was
changed; the gate treats it as a context nobody named.
-/
inductive Caller where
  | port
  | hart (id : Hart)
  | displaced (id : Hart)
deriving DecidableEq, Repr

structure Candidate where
  generation : Generation
  /-- The hart the successor is entered on. Only it may acknowledge locally. -/
  hart : Hart
  /--
  The descriptor names an I/O cell. Activation withholds it; only the
  successor's own acknowledgement may install it.
  -/
  ioBearing : Bool
  /-- All descriptor cells are disjoint from the protected gate image. -/
  gateUntouched : Bool
  /-- Entry, stack, capsule and ranges are legal. Gate revision 5 also requires
  RAM for code and shared state and excludes the platform's reserved devices. -/
  entriesLegal : Bool
  /--
  Local activation checks an exact two-child partition. Both revision 5
  paths exclude conflicting live grants. A port replacement can transfer
  its target's exact auxiliary grants. Earlier port recordings assume this.
  -/
  ownershipExclusive : Bool
  pagesMatch : Bool
  /-- The gate will enter only U- or S-mode, never an installable M-mode world. -/
  successorLowerPrivilege : Bool
  /-- Current descriptors carry no interrupt-route continuation. -/
  directRoutesAbsent : Bool
  /-- The acknowledgement timeout lies inside the gate's fixed wire bounds. -/
  deadlineBounded : Bool
deriving DecidableEq, Repr

structure Region where
  start : Nat
  stop : Nat
deriving DecidableEq, Repr

def Region.Disjoint (left right : Region) : Prop :=
  left.stop ≤ right.start ∨ right.stop ≤ left.start

def Region.ExactPartition
    (parent recovery successor : Region) : Prop :=
  (recovery.start = parent.start ∧
      recovery.stop = successor.start ∧
      successor.stop = parent.stop) ∨
  (successor.start = parent.start ∧
      successor.stop = recovery.start ∧
      recovery.stop = parent.stop)

theorem exact_partition_disjoint
    {parent recovery successor : Region}
    (exact : Region.ExactPartition parent recovery successor) :
    Region.Disjoint recovery successor := by
  rcases exact with recoveryFirst | successorFirst
  · exact Or.inl (Nat.le_of_eq recoveryFirst.2.1)
  · exact Or.inr (Nat.le_of_eq successorFirst.2.1)

def Candidate.valid (candidate : Candidate) : Bool :=
  candidate.gateUntouched &&
  candidate.entriesLegal &&
  candidate.ownershipExclusive &&
  candidate.pagesMatch &&
  candidate.successorLowerPrivilege &&
  candidate.directRoutesAbsent &&
  candidate.deadlineBounded

/--
The local-activation rule. The operator port may always activate the identity
it prepared. A hart may activate it only while the prepared phase carries a
live grant naming exactly that hart.
-/
def Caller.mayActivate : Caller → Option Hart → Bool
  | .port, _ => true
  | .hart id, grant => grant = some id
  | .displaced _, _ => false

/--
The acknowledgement rule. The port may acknowledge only a RAM-only candidate:
installing I/O authority on a running remote hart would race its execution.
A hart may acknowledge only the candidate entered on that same hart.
-/
def Caller.mayAck : Caller → Candidate → Bool
  | .port, candidate => !candidate.ioBearing
  | .hart id, candidate => id = candidate.hart
  | .displaced _, _ => false

inductive Phase where
  | running (generation : Generation)
  /--
  `grant` is the constructor hart the operator named in `prepare`, while that
  grant is live. `none` means the identity is usable only by the operator's
  remote `activate`: either no constructor was named or its grant expired.
  -/
  | prepared
      (predecessor : Generation)
      (successor : Generation)
      (capability : Capability)
      (grant : Option Hart)
  /--
  `expired` records that the acknowledgement deadline has passed while the
  rollback has not yet run. Acknowledgement is refused from then on.
  -/
  | provisional
      (predecessor : Generation)
      (candidate : Candidate)
      (expired : Bool)
  | acknowledged (predecessor : Generation) (candidate : Candidate)
deriving DecidableEq, Repr

structure Machine where
  phase : Phase
  /-- Stored independently so transition code must update it correctly. -/
  authority : Generation
  /-- True exactly while rollback still requires the predecessor image. -/
  predecessorReserved : Bool
  /--
  Whether the authoritative world has hardware authority for irreversible
  external effects. Activation withholds it until acknowledgement.
  -/
  effectsEnabled : Bool
  /-- The next generation to allocate; failed generations remain below it. -/
  nextGeneration : Generation
  /-- The next linear capability to allocate; consumed capabilities remain below it. -/
  nextCapability : Capability
  /-- Durable across rollback: already committed effects are never uncommitted. -/
  nextCommit : CommitSeq
deriving DecidableEq, Repr

/--
The boot state. The first capability is a parameter because the model and the
concrete gate number capabilities from different origins: the Rust gate keeps
zero as its "no capability" value and issues from one. Every theorem below
holds for every origin.
-/
def Machine.boot
    (generation : Generation := 0)
    (capability : Capability := 0) : Machine where
  phase := .running generation
  authority := generation
  predecessorReserved := false
  effectsEnabled := true
  nextGeneration := generation + 1
  nextCapability := capability
  nextCommit := 0

inductive Action where
  /--
  `constructor` names the one hart allowed to invoke the local become for the
  identity being prepared. `none` prepares a remote-only identity.
  -/
  | prepare (constructor : Option Hart)
  | activate (caller : Caller) (capability : Capability) (candidate : Candidate)
  | ack (caller : Caller) (generation : Generation)
  | finalize (generation : Generation)
  /-- The lifetime of the prepared constructor grant elapses. -/
  | grantExpire
  /-- The acknowledgement deadline of a provisional successor passes. -/
  | deadline
  /--
  From `prepared`: the prepared identity is abandoned. From `provisional`: the
  rollback that restores the predecessor, enabled only after `deadline`.
  -/
  | timeout
  /--
  A world may commit only while its generation is authoritative and the
  acknowledgement boundary has installed external-effect authority.
  -/
  | commit (actor : Generation)
deriving DecidableEq, Repr

/--
The transition protocol. `none` is a mechanical refusal and leaves the real
machine unchanged.

`prepare` allocates generation and capability numbers immediately. The
constructor can then put that generation in the capsule before `activate`
supplies and seals the descriptor. Consequently neither number can be reused if
validation later fails or a provisional successor times out.
-/
def step (machine : Machine) (action : Action) : Option Machine :=
  match machine.phase, action with
  | .running predecessor, .prepare constructor =>
    some {
      machine with
      phase :=
        .prepared predecessor machine.nextGeneration machine.nextCapability constructor
      nextGeneration := machine.nextGeneration + 1
      nextCapability := machine.nextCapability + 1
    }
  | .prepared predecessor _ _ _, .prepare constructor =>
    some {
      machine with
      phase :=
        .prepared predecessor machine.nextGeneration machine.nextCapability constructor
      nextGeneration := machine.nextGeneration + 1
      nextCapability := machine.nextCapability + 1
    }
  | .prepared predecessor successor issued grant, .activate caller supplied candidate =>
    if caller.mayActivate grant &&
        supplied = issued &&
        candidate.generation = successor &&
        candidate.valid then
      some {
        machine with
        phase := .provisional predecessor candidate false
        authority := candidate.generation
        predecessorReserved := true
        effectsEnabled := false
      }
    else
      none
  | .prepared predecessor successor issued (some _), .grantExpire =>
    some { machine with phase := .prepared predecessor successor issued none }
  | .provisional predecessor candidate false, .ack caller generation =>
    if generation = candidate.generation && caller.mayAck candidate then
      some {
        machine with
        phase := .acknowledged predecessor candidate
        effectsEnabled := true
      }
    else
      none
  | .provisional predecessor candidate false, .deadline =>
    some { machine with phase := .provisional predecessor candidate true }
  | .acknowledged _ candidate, .finalize generation =>
    if generation = candidate.generation then
      some {
        machine with
        phase := .running candidate.generation
        predecessorReserved := false
      }
    else
      none
  | .prepared predecessor _ _ _, .timeout =>
    some { machine with phase := .running predecessor }
  | .provisional predecessor _ true, .timeout =>
      some {
        machine with
        phase := .running predecessor
        authority := predecessor
        predecessorReserved := false
        effectsEnabled := true
      }
  | _, .commit actor =>
    if actor = machine.authority && machine.effectsEnabled then
      some { machine with nextCommit := machine.nextCommit + 1 }
    else
      none
  | _, _ => none

/-- What the machine is after an attempted action: a refusal changes nothing. -/
def apply (machine : Machine) (action : Action) : Machine :=
  (step machine action).getD machine

/--
The representation invariant. In particular, authority is checked against the
phase rather than defined by it.
-/
def Invariant (machine : Machine) : Prop :=
  match machine.phase with
  | .running generation =>
      machine.authority = generation ∧
      machine.predecessorReserved = false ∧
      machine.effectsEnabled = true ∧
      generation < machine.nextGeneration
  | .prepared predecessor successor capability _ =>
      machine.authority = predecessor ∧
      machine.predecessorReserved = false ∧
      machine.effectsEnabled = true ∧
      predecessor < successor ∧
      successor < machine.nextGeneration ∧
      capability < machine.nextCapability
  | .provisional predecessor candidate _ =>
      machine.authority = candidate.generation ∧
      machine.predecessorReserved = true ∧
      machine.effectsEnabled = false ∧
      predecessor < candidate.generation ∧
      candidate.generation < machine.nextGeneration ∧
      candidate.valid = true
  | .acknowledged predecessor candidate =>
      machine.authority = candidate.generation ∧
      machine.predecessorReserved = true ∧
      machine.effectsEnabled = true ∧
      predecessor < candidate.generation ∧
      candidate.generation < machine.nextGeneration ∧
      candidate.valid = true

theorem boot_invariant (generation : Generation) (capability : Capability := 0) :
    Invariant (Machine.boot generation capability) := by
  simp [Invariant, Machine.boot]

theorem step_preserves_invariant
    {machine next : Machine}
    {action : Action}
    (safe : Invariant machine)
    (ran : step machine action = some next) :
    Invariant next := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨_, _, _ | _⟩ | _ <;> cases action
    all_goals simp [step] at ran
    all_goals first | (obtain ⟨_, rfl⟩ := ran) | subst ran
    all_goals simp_all [Invariant, Candidate.valid]
    all_goals exact Nat.lt_trans safe.2.2.2.1 safe.2.2.2.2.1

inductive Reachable : Machine → Prop where
  | boot (generation : Generation) (capability : Capability) :
      Reachable (Machine.boot generation capability)
  | next
      {machine next : Machine}
      {action : Action}
      (before : Reachable machine)
      (ran : step machine action = some next) :
      Reachable next

theorem reachable_invariant {machine : Machine} (reachable : Reachable machine) :
    Invariant machine := by
  induction reachable with
  | boot generation capability => exact boot_invariant generation capability
  | next before ran ih => exact step_preserves_invariant ih ran

/--
The phase-specific transition-safety statement used by the Rust implementation:
exactly the named world is authoritative, and the predecessor is retained
exactly during the interval in which rollback or finalization still needs it.
-/
theorem transition_safety {machine : Machine} (reachable : Reachable machine) :
    match machine.phase with
    | .running generation =>
        machine.authority = generation ∧
        machine.predecessorReserved = false ∧
        machine.effectsEnabled = true
    | .prepared predecessor _ _ _ =>
        machine.authority = predecessor ∧
        machine.predecessorReserved = false ∧
        machine.effectsEnabled = true
    | .provisional _ candidate _ =>
        candidate.valid = true ∧
        machine.authority = candidate.generation ∧
        machine.predecessorReserved = true ∧
        machine.effectsEnabled = false
    | .acknowledged _ candidate =>
        candidate.valid = true ∧
        machine.authority = candidate.generation ∧
        machine.predecessorReserved = true ∧
        machine.effectsEnabled = true := by
  have safe := reachable_invariant reachable
  cases phase : machine.phase <;>
    simp_all [Invariant]

/-- No accepted command rewinds the durable external-effect counter. -/
theorem commit_counter_monotone
    {machine next : Machine}
    {action : Action}
    (ran : step machine action = some next) :
    machine.nextCommit ≤ next.nextCommit := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨_, _, _ | _⟩ | _ <;> cases action
    all_goals simp [step] at ran
    all_goals first | (obtain ⟨_, rfl⟩ := ran) | subst ran
    all_goals simp

/--
A finite accepted execution. Refused actions do not appear because `step`
returns `none`; this is the same convention as `Reachable`.
-/
inductive Steps : Machine → List Action → Machine → Prop where
  | nil (machine : Machine) : Steps machine [] machine
  | cons
      {machine next final : Machine}
      {action : Action}
      {actions : List Action}
      (ran : step machine action = some next)
      (rest : Steps next actions final) :
      Steps machine (action :: actions) final

theorem steps_commit_counter_monotone
    {machine next : Machine}
    {actions : List Action}
    (ran : Steps machine actions next) :
    machine.nextCommit ≤ next.nextCommit := by
  induction ran with
  | nil => exact Nat.le_refl _
  | cons one _ ih =>
      exact Nat.le_trans (commit_counter_monotone one) ih

/-- An accepted commit is authorized and allocates exactly the current floor. -/
theorem accepted_commit_allocates
    {machine next : Machine}
    {actor : Generation}
    (ran : step machine (.commit actor) = some next) :
    actor = machine.authority ∧
    next.nextCommit = machine.nextCommit + 1 := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨_, _, _ | _⟩ | _
    all_goals simp [step] at ran
    all_goals obtain ⟨⟨rfl, _⟩, rfl⟩ := ran
    all_goals simp

/--
Even the generation named as authoritative during validation cannot commit an
irreversible effect before acknowledgement installs its hardware authority.
-/
theorem provisional_cannot_commit
    {machine : Machine}
    {predecessor actor : Generation}
    {candidate : Candidate}
    {expired : Bool}
    (safe : Invariant machine)
    (phase : machine.phase = .provisional predecessor candidate expired) :
    step machine (.commit actor) = none := by
  simp only [Invariant, phase] at safe
  simp [step, phase, safe.2.2]

/-- The sequence visible at one successful external commit transition. -/
def CommitTransition
    (before : Machine)
    (actor : Generation)
    (sequence : CommitSeq)
    (after : Machine) : Prop :=
  sequence = before.nextCommit ∧
  step before (.commit actor) = some after

/--
Any later accepted commit has a strictly greater sequence, even when the
intervening execution contains a provisional timeout and rollback.
-/
theorem committed_sequences_strictly_increase
    {before afterFirst beforeSecond afterSecond : Machine}
    {actorFirst actorSecond : Generation}
    {first second : CommitSeq}
    {between : List Action}
    (committedFirst :
      CommitTransition before actorFirst first afterFirst)
    (ranBetween : Steps afterFirst between beforeSecond)
    (committedSecond :
      CommitTransition beforeSecond actorSecond second afterSecond) :
    first < second := by
  rcases committedFirst with ⟨rfl, firstRan⟩
  rcases committedSecond with ⟨rfl, _⟩
  have allocated := (accepted_commit_allocates firstRan).2
  have monotone := steps_commit_counter_monotone ranBetween
  apply Nat.lt_of_succ_le
  simpa [allocated] using monotone

/--
Rollback restores predecessor authority without rewinding generation,
capability, or external-effect sequence allocation.
-/
theorem rollback_preserves_durable_counters
    {machine next : Machine}
    {predecessor : Generation}
    {candidate : Candidate}
    {expired : Bool}
    (phase : machine.phase = .provisional predecessor candidate expired)
    (ran : step machine .timeout = some next) :
    next.phase = .running predecessor ∧
    next.authority = predecessor ∧
    next.nextGeneration = machine.nextGeneration ∧
    next.nextCapability = machine.nextCapability ∧
    next.nextCommit = machine.nextCommit := by
  cases expired
  · simp [step, phase] at ran
  · simp only [step, phase, Option.some.injEq] at ran
    subst next
    simp

/-! ### Who may invoke a step

The statements below fix the local-transition authority rule: a prepared
identity can be activated by the operator port, or by the one hart named in the
`prepare` that allocated it while that grant is live, and by nobody else.
-/

/-- A refusal leaves the machine exactly as it was. -/
theorem refused_leaves_machine_unchanged
    {machine : Machine}
    {action : Action}
    (refused : step machine action = none) :
    apply machine action = machine := by
  simp [apply, refused]

/--
Every accepted activation presented the capability issued by the current
`prepare`, named its generation, passed structural validation, and came from
the port or from the hart named by the live grant.
-/
theorem accepted_activation_was_authorized
    {machine next : Machine}
    {caller : Caller}
    {supplied : Capability}
    {candidate : Candidate}
    (ran : step machine (.activate caller supplied candidate) = some next) :
    ∃ predecessor grant,
      machine.phase =
        .prepared predecessor candidate.generation supplied grant ∧
      caller.mayActivate grant = true ∧
      candidate.valid = true ∧
      next.phase = .provisional predecessor candidate false := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨predecessor, _, _, grant⟩ | ⟨_, _, _ | _⟩ | _
    all_goals simp [step] at ran
    obtain ⟨⟨⟨⟨allowed, rfl⟩, rfl⟩, valid⟩, rfl⟩ := ran
    exact ⟨predecessor, grant, rfl, allowed, valid, rfl⟩

/--
A local become by any hart other than the one named in `prepare` is refused,
and the machine is unchanged. `grant = none` covers both a remote-only
identity and a grant whose lifetime has elapsed.
-/
theorem unnamed_hart_cannot_activate
    {machine : Machine}
    {predecessor successor : Generation}
    {capability supplied : Capability}
    {grant : Option Hart}
    {hart : Hart}
    {candidate : Candidate}
    (phase : machine.phase = .prepared predecessor successor capability grant)
    (other : grant ≠ some hart) :
    step machine (.activate (.hart hart) supplied candidate) = none ∧
    apply machine (.activate (.hart hart) supplied candidate) = machine := by
  have refused :
      step machine (.activate (.hart hart) supplied candidate) = none := by
    simp [step, phase, Caller.mayActivate, other]
  exact ⟨refused, refused_leaves_machine_unchanged refused⟩

/--
A grant names a hart in the PMP world it held when it was named. The same hart
calling from a changed world is refused in every state, whoever the grant
names, and the machine is unchanged.
-/
theorem displaced_hart_cannot_activate
    (machine : Machine)
    (hart : Hart)
    (supplied : Capability)
    (candidate : Candidate) :
    step machine (.activate (.displaced hart) supplied candidate) = none ∧
    apply machine (.activate (.displaced hart) supplied candidate) = machine := by
  have refused :
      step machine (.activate (.displaced hart) supplied candidate) = none := by
    cases machine with
    | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
      rcases phase with _ | ⟨_, _, _, _⟩ | ⟨_, _, _ | _⟩ | _ <;>
        simp [step, Caller.mayActivate]
  exact ⟨refused, refused_leaves_machine_unchanged refused⟩

/-- With no constructor named, only the operator's remote `activate` remains. -/
theorem remote_only_identity_refuses_every_hart
    {machine : Machine}
    {predecessor successor : Generation}
    {capability : Capability}
    (phase : machine.phase = .prepared predecessor successor capability none)
    (hart : Hart)
    (supplied : Capability)
    (candidate : Candidate) :
    step machine (.activate (.hart hart) supplied candidate) = none :=
  (unnamed_hart_cannot_activate phase (by simp)).1

/-- Once the grant lifetime elapses, no hart can use the prepared identity. -/
theorem expired_grant_refuses_every_hart
    {machine next : Machine}
    (ran : step machine .grantExpire = some next)
    (hart : Hart)
    (supplied : Capability)
    (candidate : Candidate) :
    step next (.activate (.hart hart) supplied candidate) = none := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨_, _, _ | _⟩ | _
    all_goals simp [step] at ran
    subst ran
    simp [step, Caller.mayActivate]

/--
Grant expiry removes only the grant. The operator can still activate the same
identity remotely, so expiry never strands a prepared machine.
-/
theorem grant_expiry_keeps_identity
    {machine next : Machine}
    (ran : step machine .grantExpire = some next) :
    ∃ predecessor successor capability hart,
      machine.phase = .prepared predecessor successor capability (some hart) ∧
      next = { machine with
        phase := .prepared predecessor successor capability none } := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨predecessor, successor, capability, _ | hart⟩ |
      ⟨_, _, _ | _⟩ | _
    all_goals simp [step] at ran
    subst ran
    exact ⟨predecessor, successor, capability, hart, rfl, rfl⟩

/--
A grant belongs to the `prepare` that issued it. Preparing again replaces the
identity and its grant together, so a grant from an abandoned identity
authorizes nothing.
-/
theorem prepare_binds_grant_to_fresh_identity
    {machine next : Machine}
    {constructor : Option Hart}
    (ran : step machine (.prepare constructor) = some next) :
    ∃ predecessor,
      next.phase =
        .prepared predecessor machine.nextGeneration machine.nextCapability
          constructor := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with predecessor | ⟨predecessor, _, _, _⟩ | ⟨_, _, _ | _⟩ | _
    all_goals simp [step] at ran
    all_goals subst ran
    all_goals exact ⟨predecessor, rfl⟩

/-! ### Who may acknowledge, and when -/

/-- After the deadline has passed, no caller can acknowledge. -/
theorem late_ack_refused
    {machine : Machine}
    {predecessor : Generation}
    {candidate : Candidate}
    (phase : machine.phase = .provisional predecessor candidate true)
    (caller : Caller)
    (generation : Generation) :
    step machine (.ack caller generation) = none := by
  simp [step, phase]

/-- The port cannot acknowledge a candidate whose descriptor carries I/O. -/
theorem port_cannot_ack_io_bearing
    {machine : Machine}
    {predecessor : Generation}
    {candidate : Candidate}
    {expired : Bool}
    (phase : machine.phase = .provisional predecessor candidate expired)
    (io : candidate.ioBearing = true)
    (generation : Generation) :
    step machine (.ack .port generation) = none := by
  cases expired <;> simp [step, phase, Caller.mayAck, io]

/-- Only the hart the successor was entered on can acknowledge locally. -/
theorem other_hart_cannot_ack
    {machine : Machine}
    {predecessor : Generation}
    {candidate : Candidate}
    {expired : Bool}
    {hart : Hart}
    (phase : machine.phase = .provisional predecessor candidate expired)
    (other : hart ≠ candidate.hart)
    (generation : Generation) :
    step machine (.ack (.hart hart) generation) = none := by
  cases expired <;> simp [step, phase, Caller.mayAck, other]

/-- A successor whose PMP world is not the one activation installed cannot acknowledge. -/
theorem displaced_hart_cannot_ack
    (machine : Machine)
    (hart : Hart)
    (generation : Generation) :
    step machine (.ack (.displaced hart) generation) = none := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _⟩ | ⟨_, _, _ | _⟩ | _ <;>
      simp [step, Caller.mayAck]

/-- A provisional successor is never rolled back before its deadline. -/
theorem no_rollback_before_deadline
    {machine : Machine}
    {predecessor : Generation}
    {candidate : Candidate}
    (phase : machine.phase = .provisional predecessor candidate false) :
    step machine .timeout = none := by
  simp [step, phase]

/--
Passing the deadline changes nothing but the flag: the successor stays
authoritative, the predecessor stays reserved, and effects stay withheld until
the rollback itself runs.
-/
theorem deadline_only_marks_expiry
    {machine next : Machine}
    (ran : step machine .deadline = some next) :
    ∃ predecessor candidate,
      machine.phase = .provisional predecessor candidate false ∧
      next = { machine with phase := .provisional predecessor candidate true } := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨predecessor, candidate, _ | _⟩ | _
    all_goals simp [step] at ran
    subst ran
    exact ⟨predecessor, candidate, rfl, rfl⟩

end Positron.Transition
