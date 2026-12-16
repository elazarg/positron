import Positron.Transition

/-!
The recoverable constitution's machine-side sovereignty boundary.

This model separates two claims that prose easily conflates:

* accepted world-transition steps cannot transfer or disable the gate's
  protected memory, machine timer, machine trap vector, or operator port; and
* if the platform advances physical time and delivers the reserved machine
  timer interrupt, the gate receives an actuator opportunity within one
  configured watchdog period, independent of the authoritative world.

The second claim is necessarily conditional on the ISA/platform premise.
Lean cannot prove that silicon advances `mtime`, that a firmware layer does not
interpose, or that a broken implementation matches this model.
-/

namespace Positron.Sovereignty

open Positron.Transition

abbrev Micros := Nat

def watchdogMinUs : Micros := 1_000
def watchdogMaxUs : Micros := 10_000_000

inductive Control where
  | actuator
  | world (generation : Generation)
deriving DecidableEq, Repr

/--
Resources that the recoverable gate never delegates. Keeping these as
independent fields makes preservation a fact about `protocolStep`, rather than
something true merely because "sovereign" was represented by one constructor.
-/
structure Reserves where
  gateMemoryProtected : Bool
  machineTimerOwned : Bool
  machineTrapVectorOwned : Bool
  operatorPortOwned : Bool
deriving DecidableEq, Repr

def Reserves.recoverable : Reserves where
  gateMemoryProtected := true
  machineTimerOwned := true
  machineTrapVectorOwned := true
  operatorPortOwned := true

def Reserves.valid (reserves : Reserves) : Bool :=
  reserves.gateMemoryProtected &&
  reserves.machineTimerOwned &&
  reserves.machineTrapVectorOwned &&
  reserves.operatorPortOwned

structure Runtime where
  protocol : Machine
  control : Control
  reserves : Reserves
  periodUs : Micros
  untilWatchdogUs : Micros
deriving DecidableEq, Repr

/--
`untilWatchdogUs` is physical time, not a workload instruction budget. A world
may execute arbitrarily many instructions before it expires.
-/
def Runtime.WellFormed (runtime : Runtime) : Prop :=
  Invariant runtime.protocol ∧
  runtime.reserves.valid = true ∧
  watchdogMinUs ≤ runtime.periodUs ∧
  runtime.periodUs ≤ watchdogMaxUs ∧
  runtime.untilWatchdogUs ≤ runtime.periodUs ∧
  match runtime.control with
  | .actuator => True
  | .world generation => generation = runtime.protocol.authority

def Runtime.boot
    (generation : Generation)
    (periodUs : Micros)
    (capability : Capability := 0) : Runtime where
  protocol := Machine.boot generation capability
  control := .actuator
  reserves := Reserves.recoverable
  periodUs := periodUs
  untilWatchdogUs := periodUs

theorem boot_wellFormed
    {generation : Generation}
    {periodUs : Micros}
    {capability : Capability}
    (minimum : watchdogMinUs ≤ periodUs)
    (maximum : periodUs ≤ watchdogMaxUs) :
    (Runtime.boot generation periodUs capability).WellFormed := by
  simp [Runtime.WellFormed, Runtime.boot, Reserves.valid,
    Reserves.recoverable, boot_invariant, minimum, maximum]

/--
Activation enters the newly authoritative candidate. Other accepted protocol
actions either run in the actuator or return to whichever world is authoritative
after the step (notably the predecessor after timeout rollback).
-/
def controlAfter (before : Control) (action : Action) (after : Machine) : Control :=
  match action with
  | .activate _ _ _ => .world after.authority
  | _ =>
    match before with
    | .actuator => .actuator
    | .world _ => .world after.authority

def protocolStep (runtime : Runtime) (action : Action) : Option Runtime :=
  match step runtime.protocol action with
  | none => none
  | some next =>
    some {
      runtime with
      protocol := next
      control := controlAfter runtime.control action next
    }

/-- World replacement has no operation that can consume a recoverable reserve. -/
theorem protocol_step_keeps_reserves
    {runtime next : Runtime}
    {action : Action}
    (ran : protocolStep runtime action = some next) :
    next.reserves = runtime.reserves ∧
    next.periodUs = runtime.periodUs ∧
    next.untilWatchdogUs = runtime.untilWatchdogUs := by
  simp only [protocolStep] at ran
  split at ran
  · contradiction
  · simp only [Option.some.injEq] at ran
    subst next
    simp

theorem protocol_step_preserves_wellFormed
    {runtime next : Runtime}
    {action : Action}
    (safe : runtime.WellFormed)
    (ran : protocolStep runtime action = some next) :
    next.WellFormed := by
  rcases safe with ⟨protocolSafe, reserves, minimum, maximum, armed, control⟩
  simp only [protocolStep] at ran
  split at ran
  · contradiction
  · rename_i protocolNext protocolRan
    simp only [Option.some.injEq] at ran
    subst next
    refine ⟨step_preserves_invariant protocolSafe protocolRan, ?_⟩
    refine ⟨reserves, minimum, maximum, armed, ?_⟩
    cases action <;> cases runtime.control <;> simp [controlAfter]

/--
The instantaneous state at machine-timer entry. Concrete `trap::watchdog`
services the operator port here before returning to interrupted cargo.
-/
def watchdogEntry (runtime : Runtime) : Runtime :=
  {
    runtime with
    control := .actuator
    untilWatchdogUs := runtime.periodUs
  }

/--
Advance the platform clock. Crossing the armed deadline models delivery of the
reserved M-mode timer interrupt; this delivery is the explicit hardware premise.
-/
def elapse (runtime : Runtime) (elapsedUs : Micros) : Runtime :=
  if runtime.untilWatchdogUs ≤ elapsedUs then
    watchdogEntry runtime
  else
    { runtime with untilWatchdogUs := runtime.untilWatchdogUs - elapsedUs }

theorem watchdog_entry_keeps_protocol_and_reserves (runtime : Runtime) :
    (watchdogEntry runtime).protocol = runtime.protocol ∧
    (watchdogEntry runtime).reserves = runtime.reserves := by
  simp [watchdogEntry]

theorem watchdog_entry_preserves_wellFormed
    {runtime : Runtime}
    (safe : runtime.WellFormed) :
    (watchdogEntry runtime).WellFormed := by
  rcases safe with ⟨protocolSafe, reserves, minimum, maximum, _, _⟩
  exact ⟨protocolSafe, reserves, minimum, maximum, Nat.le_refl _, trivial⟩

theorem elapse_preserves_wellFormed
    {runtime : Runtime}
    {elapsedUs : Micros}
    (safe : runtime.WellFormed) :
    (elapse runtime elapsedUs).WellFormed := by
  simp only [elapse]
  split
  · exact watchdog_entry_preserves_wellFormed safe
  · rcases safe with ⟨protocolSafe, reserves, minimum, maximum, armed, control⟩
    refine ⟨protocolSafe, reserves, minimum, maximum, ?_, ?_⟩
    · exact Nat.le_trans (Nat.sub_le _ _) armed
    · simpa using control

/--
Reachability includes accepted protocol actions and arbitrary advances of
physical time. Workload instructions are stuttering steps in this abstraction:
they cannot mutate M-mode reserves, and their elapsed time is represented by
`time`.
-/
inductive RuntimeReachable : Runtime → Prop where
  | boot
      (generation : Generation)
      (periodUs : Micros)
      (capability : Capability)
      (minimum : watchdogMinUs ≤ periodUs)
      (maximum : periodUs ≤ watchdogMaxUs) :
      RuntimeReachable (Runtime.boot generation periodUs capability)
  | protocol
      {runtime next : Runtime}
      {action : Action}
      (before : RuntimeReachable runtime)
      (ran : protocolStep runtime action = some next) :
      RuntimeReachable next
  | time
      {runtime : Runtime}
      (elapsedUs : Micros)
      (before : RuntimeReachable runtime) :
      RuntimeReachable (elapse runtime elapsedUs)

theorem runtime_reachable_wellFormed
    {runtime : Runtime}
    (reachable : RuntimeReachable runtime) :
    runtime.WellFormed := by
  induction reachable with
  | boot generation periodUs capability minimum maximum =>
      exact boot_wellFormed minimum maximum
  | protocol before ran safe =>
      exact protocol_step_preserves_wellFormed safe ran
  | time elapsedUs before safe =>
      exact elapse_preserves_wellFormed safe

/--
From every well-formed state, advancing physical time by one configured period
causes an actuator opportunity. This is the precise bounded-comeback statement:
it neither assumes a cooperative workload nor claims the gate stays resident
after servicing the port.
-/
theorem actuator_opportunity_within_one_period
    {runtime : Runtime}
    (safe : runtime.WellFormed) :
    (elapse runtime runtime.periodUs).control = .actuator := by
  rcases safe with ⟨_, _, _, _, armed, _⟩
  simp [elapse, armed, watchdogEntry]

/-- The DESIGN.md sovereignty target, scoped to the explicit timer premise. -/
theorem reachable_actuator_opportunity
    {runtime : Runtime}
    (reachable : RuntimeReachable runtime) :
    (elapse runtime runtime.periodUs).control = .actuator :=
  actuator_opportunity_within_one_period (runtime_reachable_wellFormed reachable)

/--
Structural validation exposes the three transition conditions that preserve the
watchdog path: the successor is lower privilege, no hidden direct route crosses,
and the acknowledgement deadline is bounded.
-/
theorem authoritative_candidate_keeps_recovery_path
    {machine : Machine}
    (reachable : Reachable machine) :
    match machine.phase with
    | .provisional _ candidate _
    | .acknowledged _ candidate =>
        candidate.successorLowerPrivilege = true ∧
        candidate.directRoutesAbsent = true ∧
        candidate.deadlineBounded = true
    | _ => True := by
  have safe := reachable_invariant reachable
  cases phase : machine.phase <;>
    simp_all [Invariant, Candidate.valid]

end Positron.Sovereignty
