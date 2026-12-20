import Positron.Transition

/-!
The recoverable constitution's machine-side sovereignty boundary.

This model separates two claims that prose easily conflates:

* given the physical meaning assigned to the candidate checks, accepted
  activations preserve the modeled reserves, including PLIC configuration,
* if the platform advances physical time and delivers the reserved machine
  timer interrupt, the gate receives an actuator opportunity within one
  configured watchdog period, independent of the authoritative world.

Both claims have explicit premises. The model abstracts the hardware effects of
a grant. It does not check a PMP encoding or the implementation of any device.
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
Resources the recoverable gate must keep. The PLIC reserve covers
configuration and M contexts. S claim and completion are delegable.
-/
structure Reserves where
  gateMemoryProtected : Bool
  machineTimerOwned : Bool
  machineTrapVectorOwned : Bool
  operatorPortOwned : Bool
  machinePlicOwned : Bool
deriving DecidableEq, Repr

def Reserves.recoverable : Reserves where
  gateMemoryProtected := true
  machineTimerOwned := true
  machineTrapVectorOwned := true
  operatorPortOwned := true
  machinePlicOwned := true

def Reserves.valid (reserves : Reserves) : Bool :=
  reserves.gateMemoryProtected &&
  reserves.machineTimerOwned &&
  reserves.machineTrapVectorOwned &&
  reserves.operatorPortOwned &&
  reserves.machinePlicOwned

/--
Platform premise for a handoff. A grant that can name a reserved device
loses the device guarantee. A higher-privilege successor loses protection
of M-mode state. A route carried over without validation loses the PLIC
guarantee. The effects of other protocol operations on hardware are
abstracted as identity. These are assumptions about installation, separate
from the protocol's decision to accept a request.
-/
def afterGrant (r : Reserves) (action : Action) : Reserves :=
  match action with
  | .activate _ _ c =>
    let lower := c.successorLowerPrivilege
    let devices := lower && c.entriesLegal
    { gateMemoryProtected := r.gateMemoryProtected && lower && c.gateUntouched
      machineTimerOwned := r.machineTimerOwned && devices
      machineTrapVectorOwned := r.machineTrapVectorOwned && lower
      operatorPortOwned := r.operatorPortOwned && devices
      machinePlicOwned := r.machinePlicOwned && devices && c.directRoutesAbsent }
  | _ => r

theorem accepted_grant_keeps_reserves
    {before after : Machine} {a : Action} (r : Reserves)
    (ran : step before a = some after) : afterGrant r a = r := by
  cases a <;> try rfl
  obtain ⟨_, _, _, _, valid, _⟩ := accepted_activation_was_authorized ran
  simp only [Candidate.valid, Bool.and_eq_true] at valid
  obtain ⟨⟨⟨⟨⟨⟨image, entries⟩, _⟩, _⟩, lower⟩, routes⟩, _⟩ := valid
  simp [afterGrant, image, entries, lower, routes]

theorem unvalidated_route_loses_plic_guarantee
    (r : Reserves) (caller : Caller) (cap : Capability) (c : Candidate)
    (hidden : c.directRoutesAbsent = false) :
    (afterGrant r (.activate caller cap c)).machinePlicOwned = false := by
  simp [afterGrant, hidden]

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
      reserves := afterGrant runtime.reserves action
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
  · rename_i _ protocolRan
    simp only [Option.some.injEq] at ran
    subst next
    exact ⟨accepted_grant_keeps_reserves _ protocolRan, rfl, rfl⟩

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
    refine ⟨?_, minimum, maximum, armed, ?_⟩
    · simpa only [accepted_grant_keeps_reserves _ protocolRan] using reserves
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
Advance the platform clock. Delivery is an independent input. A missed
interrupt can leave a zero timer and the world still in control.
-/
def elapse (runtime : Runtime) (elapsedUs : Micros) (delivered : Bool) : Runtime :=
  if runtime.untilWatchdogUs ≤ elapsedUs ∧ delivered = true ∧ runtime.reserves.valid = true then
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
    {delivered : Bool}
    (safe : runtime.WellFormed) :
    (elapse runtime elapsedUs delivered).WellFormed := by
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
      (delivered : Bool)
      (before : RuntimeReachable runtime) :
      RuntimeReachable (elapse runtime elapsedUs delivered)

theorem runtime_reachable_wellFormed
    {runtime : Runtime}
    (reachable : RuntimeReachable runtime) :
    runtime.WellFormed := by
  induction reachable with
  | boot generation periodUs capability minimum maximum =>
      exact boot_wellFormed minimum maximum
  | protocol before ran safe =>
      exact protocol_step_preserves_wellFormed safe ran
  | time elapsedUs delivered before safe =>
      exact elapse_preserves_wellFormed safe

/--
From every well-formed state, advancing physical time by one configured period
causes an actuator opportunity. This is the precise bounded-comeback statement:
it neither assumes a cooperative workload nor claims the gate stays resident
after servicing the port.
-/
theorem actuator_opportunity_within_one_period
    {runtime : Runtime}
    {delivered : Bool}
    (safe : runtime.WellFormed) (timer : delivered = true) :
    (elapse runtime runtime.periodUs delivered).control = .actuator := by
  rcases safe with ⟨_, reserves, _, _, armed, _⟩
  simp [elapse, armed, timer, reserves, watchdogEntry]

theorem missed_timer_keeps_current_control (runtime : Runtime) (elapsed : Micros) :
    (elapse runtime elapsed false).control = runtime.control := by
  simp [elapse]

/--
A finite sequence of clock advances with timely interrupt delivery,
interleaved with any accepted protocol actions. Every clock step ends in
world code. A step that gave the actuator a turn would end this interval.
-/
inductive WithoutTimerEntry : Runtime → Micros → Runtime → Prop where
  | start (runtime : Runtime) : WithoutTimerEntry runtime 0 runtime
  | protocol {initial before after : Runtime} {elapsed : Micros} {a : Action}
      (prior : WithoutTimerEntry initial elapsed before)
      (ran : protocolStep before a = some after) :
      WithoutTimerEntry initial elapsed after
  | time {initial before : Runtime} {elapsed dt : Micros}
      (prior : WithoutTimerEntry initial elapsed before)
      (world : (elapse before dt true).control ≠ .actuator) :
      WithoutTimerEntry initial (elapsed + dt) (elapse before dt true)

/-- Repeated handoffs cannot reset the countdown and postpone recovery.
    This includes arbitrary subdivisions of the elapsed time. -/
theorem no_timer_entry_less_than_one_period
    {initial last : Runtime} {elapsed : Micros}
    (safe : initial.WellFormed)
    (run : WithoutTimerEntry initial elapsed last) :
    last.WellFormed ∧
    elapsed + last.untilWatchdogUs = initial.untilWatchdogUs ∧
    elapsed < initial.periodUs := by
  induction run with
  | start =>
    exact ⟨safe, by simp, Nat.lt_of_lt_of_le (by decide : 0 < watchdogMinUs) safe.2.2.1⟩
  | protocol _ ran ih =>
    obtain ⟨beforeSafe, remaining, bound⟩ := ih
    obtain ⟨_, _, same⟩ := protocol_step_keeps_reserves ran
    exact ⟨protocol_step_preserves_wellFormed beforeSafe ran, by rw [same, remaining], bound⟩
  | @time before elapsed dt _ world ih =>
    obtain ⟨beforeSafe, remaining, _⟩ := ih
    have stillArmed : dt < before.untilWatchdogUs := by
      apply Nat.lt_of_not_ge
      intro due
      exact world (by simp [elapse, due, beforeSafe.2.1, watchdogEntry])
    have armed := safe.2.2.2.2.1
    have bound := Nat.add_lt_add_left stillArmed elapsed
    rw [remaining] at bound
    refine ⟨elapse_preserves_wellFormed beforeSafe, ?_, Nat.lt_of_lt_of_le bound armed⟩
    simp only [elapse, Nat.not_le.mpr stillArmed, false_and, if_false]
    rw [Nat.add_assoc, Nat.add_sub_of_le (Nat.le_of_lt stillArmed), remaining]

/-- The DESIGN.md sovereignty target, scoped to the explicit timer premise. -/
theorem reachable_actuator_opportunity
    {runtime : Runtime}
    {delivered : Bool}
    (reachable : RuntimeReachable runtime) (timer : delivered = true) :
    (elapse runtime runtime.periodUs delivered).control = .actuator :=
  actuator_opportunity_within_one_period (runtime_reachable_wellFormed reachable) timer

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
