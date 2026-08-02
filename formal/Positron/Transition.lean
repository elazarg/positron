/-!
The executable reference model for DESIGN.md §10.

This is deliberately smaller than the future Rust implementation, but it keeps
the state that is easiest to get subtly wrong:

* the current transition phase;
* the independently stored authoritative generation;
* whether predecessor storage is still reserved for rollback;
* whether irreversible external-effect authority is installed;
* monotonically allocated generation and capability numbers; and
* the next sequence number for irreversible external commits.

`step` is the specification. An invalid or stale command has no transition.
-/

namespace Positron.Transition

abbrev Generation := Nat
abbrev Capability := Nat
abbrev CommitSeq := Nat

structure Candidate where
  generation : Generation
  /-- The successor RAM cell is disjoint from the protected gate image. -/
  gateUntouched : Bool
  /-- Entry pc, stack, capsule, and descriptor ranges are structurally legal. -/
  entriesLegal : Bool
  /--
  The concrete local gate establishes this with an exact two-child PMP
  partition and disjoint cells for every other running hart.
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

inductive Phase where
  | running (generation : Generation)
  | prepared
      (predecessor : Generation)
      (successor : Generation)
      (capability : Capability)
  | provisional (predecessor : Generation) (candidate : Candidate)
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

def Machine.boot (generation : Generation := 0) : Machine where
  phase := .running generation
  authority := generation
  predecessorReserved := false
  effectsEnabled := true
  nextGeneration := generation + 1
  nextCapability := 0
  nextCommit := 0

inductive Action where
  | prepare
  | activate (capability : Capability) (candidate : Candidate)
  | ack (generation : Generation)
  | finalize (generation : Generation)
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
  | .running predecessor, .prepare =>
    some {
      machine with
      phase := .prepared predecessor machine.nextGeneration machine.nextCapability
      nextGeneration := machine.nextGeneration + 1
      nextCapability := machine.nextCapability + 1
    }
  | .prepared predecessor _ _, .prepare =>
    some {
      machine with
      phase := .prepared predecessor machine.nextGeneration machine.nextCapability
      nextGeneration := machine.nextGeneration + 1
      nextCapability := machine.nextCapability + 1
    }
  | .prepared predecessor successor issued, .activate supplied candidate =>
    if supplied = issued &&
        candidate.generation = successor &&
        candidate.valid then
      some {
        machine with
        phase := .provisional predecessor candidate
        authority := candidate.generation
        predecessorReserved := true
        effectsEnabled := false
      }
    else
      none
  | .provisional predecessor candidate, .ack generation =>
    if generation = candidate.generation then
      some {
        machine with
        phase := .acknowledged predecessor candidate
        effectsEnabled := true
      }
    else
      none
  | .acknowledged _ candidate, .finalize generation =>
    if generation = candidate.generation then
      some {
        machine with
        phase := .running candidate.generation
        predecessorReserved := false
      }
    else
      none
  | .prepared predecessor _ _, .timeout =>
    some { machine with phase := .running predecessor }
  | .provisional predecessor _, .timeout =>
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
  | .prepared predecessor successor capability =>
      machine.authority = predecessor ∧
      machine.predecessorReserved = false ∧
      machine.effectsEnabled = true ∧
      predecessor < successor ∧
      successor < machine.nextGeneration ∧
      capability < machine.nextCapability
  | .provisional predecessor candidate =>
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

theorem boot_invariant (generation : Generation) :
    Invariant (Machine.boot generation) := by
  simp [Invariant, Machine.boot]

theorem step_preserves_invariant
    {machine next : Machine}
    {action : Action}
    (safe : Invariant machine)
    (ran : step machine action = some next) :
    Invariant next := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    cases phase <;> cases action
    all_goals simp only [step] at ran
    all_goals try split at ran
    all_goals simp at ran
    all_goals subst next
    all_goals simp_all [Invariant, Candidate.valid]
    all_goals exact Nat.lt_trans safe.2.2.2.1 safe.2.2.2.2.1

inductive Reachable : Machine → Prop where
  | boot (generation : Generation) : Reachable (Machine.boot generation)
  | next
      {machine next : Machine}
      {action : Action}
      (before : Reachable machine)
      (ran : step machine action = some next) :
      Reachable next

theorem reachable_invariant {machine : Machine} (reachable : Reachable machine) :
    Invariant machine := by
  induction reachable with
  | boot generation => exact boot_invariant generation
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
    | .prepared predecessor _ _ =>
        machine.authority = predecessor ∧
        machine.predecessorReserved = false ∧
        machine.effectsEnabled = true
    | .provisional _ candidate =>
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
    cases phase <;> cases action
    all_goals simp only [step] at ran
    all_goals try split at ran
    all_goals simp at ran
    all_goals subst next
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
    cases phase <;> simp only [step] at ran
    all_goals split at ran
    all_goals simp at ran
    all_goals subst next
    all_goals simp_all

/--
Even the generation named as authoritative during validation cannot commit an
irreversible effect before acknowledgement installs its hardware authority.
-/
theorem provisional_cannot_commit
    {machine : Machine}
    {predecessor actor : Generation}
    {candidate : Candidate}
    (safe : Invariant machine)
    (phase : machine.phase = .provisional predecessor candidate) :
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
    (phase : machine.phase = .provisional predecessor candidate)
    (ran : step machine .timeout = some next) :
    next.phase = .running predecessor ∧
    next.authority = predecessor ∧
    next.nextGeneration = machine.nextGeneration ∧
    next.nextCapability = machine.nextCapability ∧
    next.nextCommit = machine.nextCommit := by
  simp only [step, phase, Option.some.injEq] at ran
  subst next
  simp

end Positron.Transition
