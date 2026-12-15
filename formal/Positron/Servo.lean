import Std.Tactic

/-! Selection at one RTC tick. The credibility predicate abstracts the plant
residual and progress checks. It can be arbitrarily wrong without invalidating
the freshness, magnitude, expiry and four-tick admission properties below. -/
namespace Positron.Servo

structure Reply where
  ticket : Nat
  action : Int
  version : Nat

structure Input where
  ticket : Nat
  permitThrough : Nat
  fixed : Reply
  learner : Reply
  credible : Bool
  withinDeadline : Bool

structure Shadow where
  version : Nat
  streak : Nat

inductive Owner | neutral | fixed | learner deriving DecidableEq, Repr

def Valid (t : Nat) (r : Reply) : Prop :=
  r.ticket = t ∧ -24 ≤ r.action ∧ r.action ≤ 24

instance (t : Nat) (r : Reply) : Decidable (Valid t r) := by
  unfold Valid
  infer_instance

def advance (s : Shadow) (i : Input) : Shadow :=
  ⟨i.learner.version,
   if i.ticket ≤ i.permitThrough ∧ i.withinDeadline = true ∧ Valid i.ticket i.learner ∧ i.credible = true
   then (if i.learner.version = s.version then s.streak else 0) + 1
   else 0⟩

def select (s : Shadow) (i : Input) : Owner × Int :=
  if (advance s i).streak ≥ 4 then (.learner, i.learner.action)
  else if i.ticket ≤ i.permitThrough ∧ i.withinDeadline = true ∧ Valid i.ticket i.fixed then (.fixed, i.fixed.action)
  else (.neutral, 0)

theorem learner_evidence {s : Shadow} {i : Input} (h : (advance s i).streak ≥ 4) :
    i.ticket ≤ i.permitThrough ∧ i.withinDeadline = true ∧ Valid i.ticket i.learner ∧ i.credible = true := by
  by_cases ok : i.ticket ≤ i.permitThrough ∧ i.withinDeadline = true ∧ Valid i.ticket i.learner ∧ i.credible = true
  · exact ok
  · simp [advance, ok] at h

theorem bounded (s : Shadow) (i : Input) :
    -24 ≤ (select s i).2 ∧ (select s i).2 ≤ 24 := by
  unfold select
  split
  next h => exact (learner_evidence h).2.2.1.2
  split
  next h => exact h.2.2.2
  decide

theorem expired (s : Shadow) (i : Input) (h : i.permitThrough < i.ticket) :
    select s i = (.neutral, 0) ∧ (advance s i).streak = 0 := by
  simp [select, advance, Nat.not_le_of_lt h]

theorem late (s : Shadow) (i : Input) (h : i.withinDeadline = false) :
    select s i = (.neutral, 0) ∧ (advance s i).streak = 0 := by
  simp [select, advance, h]

theorem stale_cannot_own (s : Shadow) (i : Input) (stale : i.learner.ticket ≠ i.ticket) :
    (select s i).1 ≠ .learner := by
  have invalid : ¬ Valid i.ticket i.learner := fun h => stale h.1
  simp [select, advance, invalid]
  split <;> simp

theorem immediate_fallback (s : Shadow) (i : Input)
    (lease : i.ticket ≤ i.permitThrough) (onTime : i.withinDeadline = true)
    (backup : Valid i.ticket i.fixed) (lost : ¬ Valid i.ticket i.learner) :
    select s i = (.fixed, i.fixed.action) := by
  simp [select, advance, lease, onTime, backup, lost]

theorem both_invalid (s : Shadow) (i : Input)
    (fixed : ¬ Valid i.ticket i.fixed) (learner : ¬ Valid i.ticket i.learner) :
    select s i = (.neutral, 0) := by
  simp [select, advance, fixed, learner]

theorem progress_bound (s : Shadow) (i : Input) : (advance s i).streak ≤ s.streak + 1 := by
  unfold advance
  split <;> simp_all
  split <;> omega

/-- Even if every subsequent reply passes, a changed revision cannot own
any of its first three ticks, regardless of the old revision's history. -/
theorem qualification_window (s : Shadow) (a b c : Input) (changed : a.learner.version ≠ s.version) :
    (advance s a).streak < 4 ∧
    (advance (advance s a) b).streak < 4 ∧
    (advance (advance (advance s a) b) c).streak < 4 := by
  have first : (advance s a).streak ≤ 1 := by
    simp [advance, changed]
    split <;> decide
  have second := progress_bound (advance s a) b
  have third := progress_bound (advance (advance s a) b) c
  omega

end Positron.Servo
