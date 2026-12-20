import Positron.Transition

/-!
Trace conformance: replay what a real gate did through `Transition.step`.

A trace is a plain-text file, one event per line. Each event is either an
attempted action together with the gate's answer, or something the gate did on
its own (a deadline rollback), or a read-only observation of gate state. The
checker replays the events through the model and stops at the first event where
the two disagree. `formal/README.md` gives the format and the list of known
differences between the model and `gate/src/transition.rs`.

Three things in this file are deliberately outside the proved model and are
kept visibly separate from it:

* `portRefusal` predicts the *reason* a port verb is refused, following the
  order of checks in `transition.rs`. `step` only says whether it is refused.
  `portRefusal_isNone_iff_accepted` proves the two never differ on that.
* `localReasons` does the same for a hart that calls through `ecall` and is
  frozen with the refusal's number. It needs `GateGrant`, a copy of the grant
  as `transition.rs` holds it: the gate keeps a grant, and remembers that it
  expired, for longer than the model does. `localReasons_nil_iff_accepted`
  proves this table cannot differ from `step` on acceptance either.
* `mutate` events stand for ordinary mutating verbs (`poke`, `run`, ...), which
  the gate refuses outside `RUNNING` and `PREPARED`. They are not actions of
  `step`; the checker treats them as observations of the phase.

The model state the checker carries is a `Tracked` value, which holds a proof
that the state is `Reachable`. The safety theorems in `Transition.lean`
therefore apply to every state a successful replay passes through.
-/

namespace Positron.Conformance

open Positron.Transition

/-- `State::new` in `gate/src/transition.rs`: generation 0, first capability 1. -/
def gateBoot : Machine := Machine.boot 0 1

theorem gateBoot_reachable : Reachable gateBoot := Reachable.boot 0 1

/-- A model state together with the evidence that the model can reach it. -/
structure Tracked where
  machine : Machine
  reachable : Reachable machine

def Tracked.boot : Tracked := ⟨gateBoot, gateBoot_reachable⟩

/-- Every state a replay holds satisfies the transition-safety invariant. -/
theorem Tracked.invariant (tracked : Tracked) : Invariant tracked.machine :=
  reachable_invariant tracked.reachable

/-! ### Phase codes and refusal reasons, as the port reports them -/

inductive PhaseTag where
  | running
  | prepared
  | provisional
  | acknowledged
deriving DecidableEq, Repr

/-- `RUNNING`..`ACKNOWLEDGED` in `transition.rs`; the detail of a `BAD_STATE` NAK. -/
def PhaseTag.code : PhaseTag → Nat
  | .running => 0
  | .prepared => 1
  | .provisional => 2
  | .acknowledged => 3

def PhaseTag.name : PhaseTag → String
  | .running => "running"
  | .prepared => "prepared"
  | .provisional => "provisional"
  | .acknowledged => "acknowledged"

def phaseTag : Phase → PhaseTag
  | .running _ => .running
  | .prepared _ _ _ _ => .prepared
  | .provisional _ _ _ => .provisional
  | .acknowledged _ _ => .acknowledged

inductive Reason where
  | badState
  | stale
  | badArgs
  | hashMismatch
  /-- A local become from a context the grant does not name. Never a port reply. -/
  | unauthorized
  /-- Lock contention or a hart that did not answer. Not a protocol outcome. -/
  | busy
  /-- A fault while reading the staged bytes. Not a protocol outcome. -/
  | accessFault
deriving DecidableEq, Repr

def Reason.name : Reason → String
  | .badState => "bad_state"
  | .stale => "stale"
  | .badArgs => "bad_args"
  | .hashMismatch => "hash_mismatch"
  | .unauthorized => "unauthorized"
  | .busy => "busy"
  | .accessFault => "access_fault"

/-- Refusals whose cause lies outside the protocol state the model describes. -/
def Reason.environmental : Reason → Bool
  | .busy | .accessFault => true
  | _ => false

structure Refusal where
  reason : Reason
  /-- The NAK detail word, where `transition.rs` fixes its meaning. -/
  detail : Option Nat
deriving DecidableEq, Repr

/--
The refusal `transition.rs` gives a port verb, in the order it checks. `none`
means the verb is accepted. Local (`ecall`) callers receive no NAK, so this is
defined for the port only; every other action yields `none`.
-/
def portRefusal (machine : Machine) : Action → Option Refusal
  | .prepare _ =>
    match machine.phase with
    | .running _ => none
    | .prepared _ _ _ _ => none
    | phase => some ⟨.badState, some (phaseTag phase).code⟩
  | .activate .port supplied candidate =>
    match machine.phase with
    | .prepared _ successor issued _ =>
      if supplied ≠ issued then
        some ⟨.stale, some supplied⟩
      else if candidate.generation ≠ successor then
        some ⟨.stale, some candidate.generation⟩
      else if !(candidate.gateUntouched &&
          candidate.entriesLegal &&
          candidate.ownershipExclusive &&
          candidate.successorLowerPrivilege &&
          candidate.directRoutesAbsent &&
          candidate.deadlineBounded) then
        some ⟨.badArgs, none⟩
      else if !candidate.pagesMatch then
        some ⟨.hashMismatch, none⟩
      else
        none
    | phase => some ⟨.badState, some (phaseTag phase).code⟩
  | .ack .port generation =>
    match machine.phase with
    | .provisional _ candidate expired =>
      if generation ≠ candidate.generation then
        some ⟨.stale, some generation⟩
      else if expired then
        some ⟨.badState, some PhaseTag.provisional.code⟩
      else if candidate.ioBearing then
        some ⟨.badArgs, none⟩
      else
        none
    | phase => some ⟨.badState, some (phaseTag phase).code⟩
  | .finalize generation =>
    match machine.phase with
    | .acknowledged _ candidate =>
      if generation ≠ candidate.generation then
        some ⟨.stale, some generation⟩
      else
        none
    | phase => some ⟨.badState, some (phaseTag phase).code⟩
  | _ => none

/-- The four framed transition verbs, as the operator port issues them. -/
def isPortVerb : Action → Bool
  | .prepare _ => true
  | .activate .port _ _ => true
  | .ack .port _ => true
  | .finalize _ => true
  | _ => false

/--
The reason table and the model agree on acceptance: a port verb has a predicted
refusal exactly when `step` refuses it. The reason table therefore cannot make
the checker accept a step the model forbids, or the reverse.
-/
theorem portRefusal_isNone_iff_accepted
    (machine : Machine)
    (action : Action)
    (verb : isPortVerb action = true) :
    (portRefusal machine action).isNone = (step machine action).isSome := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨_, candidate, _ | _⟩ | _ <;>
      rcases action with _ | ⟨_ | _, _, candidate⟩ | ⟨_ | _, _⟩ | _ | _ | _ | _ | _ <;>
      simp [isPortVerb] at verb <;>
      simp [portRefusal, step, phaseTag, Caller.mayActivate, Caller.mayAck,
        Candidate.valid] <;>
      (repeat' split) <;>
      simp_all

/-! ### Local callers

A hart that calls `PXBECOME` or `PXACKNOW` and is refused freezes with the
refusal's number in `tval`. There is no detail word.
-/

/--
The `grant` field of `State` in `transition.rs`, as far as a refusal reason
depends on it. The gate keeps the grant from `prepare` until `finalize`, a
rollback or the next `prepare`, and an expired grant still names its hart. The
model keeps a grant only while the phase is `prepared` and forgets an expired
one. No accepted step depends on the extra memory: it only decides whether a
refused hart is told UNAUTHORIZED, STALE or BAD_STATE.
-/
structure GateGrant where
  hart : Hart
  expired : Bool
deriving DecidableEq, Repr

/-- The hart a grant still authorizes. -/
def liveHart : Option GateGrant → Option Hart
  | some grant => if grant.expired then none else some grant.hart
  | none => none

/-- The model's grant and the gate's grant name the same live hart. -/
def coherent (machine : Machine) (grant : Option GateGrant) : Bool :=
  match machine.phase with
  | .prepared _ _ _ live => live = liveHart grant
  | _ => true

def holdsGrant (grant : Option GateGrant) : Caller → Bool
  | .hart id =>
    match grant with
    | some held => held.hart = id
    | none => false
  | _ => false

/-- Every structural fact except the page hash, which is checked after capture. -/
def structurallySound (candidate : Candidate) : Bool :=
  candidate.gateUntouched &&
  candidate.entriesLegal &&
  candidate.ownershipExclusive &&
  candidate.successorLowerPrivilege &&
  candidate.directRoutesAbsent &&
  candidate.deadlineBounded

/--
The reasons `transition.rs` can freeze a local caller with, in the order
`activate_local` and `ack_local` check. `some []` means the call is accepted;
`none` means the action is not a local call.

`activate_local` checks the grant first, then the descriptor the caller staged
and its ownership (BAD_ARGS), then the phase and the capability. A trace cannot
say which of those structural checks a false fact belongs to, so when a
structural fact is false and the call is also out of phase or stale, either
reason is a faithful answer and both are listed.
-/
def localReasons (machine : Machine) (grant : Option GateGrant) :
    Action → Option (List Reason)
  | .activate .port _ _ => none
  | .activate caller supplied candidate =>
    some (
      if !holdsGrant grant caller then [.unauthorized]
      else if (liveHart grant).isNone then [.stale]
      else
        let also := if structurallySound candidate then [] else [.badArgs]
        match machine.phase with
        | .prepared _ successor issued _ =>
          if supplied ≠ issued || candidate.generation ≠ successor then .stale :: also
          else if !structurallySound candidate then [.badArgs]
          else if !candidate.pagesMatch then [.hashMismatch]
          else []
        | _ => .badState :: also)
  | .ack .port _ => none
  | .ack caller generation =>
    some (
      match machine.phase with
      | .provisional _ candidate expired =>
        if generation ≠ candidate.generation then [.stale]
        else if expired then [.badState]
        else if !caller.mayAck candidate then [.badArgs]
        else []
      | _ => [.badState])
  | _ => none

/--
The local reason table and the model agree on acceptance, as long as the two
copies of the grant name the same live hart. The checker tests that condition
at every step, so this table cannot make it accept a local call the model
forbids, or the reverse.
-/
theorem localReasons_nil_iff_accepted
    (machine : Machine)
    (grant : Option GateGrant)
    (action : Action)
    (reasons : List Reason)
    (agree : coherent machine grant = true)
    (table : localReasons machine grant action = some reasons) :
    reasons.isEmpty = (step machine action).isSome := by
  cases machine with
  | mk phase authority reserved effects nextGeneration nextCapability nextCommit =>
    rcases grant with _ | ⟨named, _ | _⟩ <;>
      rcases phase with _ | ⟨_, _, _, _ | _⟩ | ⟨_, candidate, _ | _⟩ | _ <;>
      rcases action with _ | ⟨_ | _ | _, _, candidate⟩ | ⟨_ | _ | _, _⟩ | _ | _ | _ | _ | _ <;>
      simp [localReasons] at table <;>
      subst table <;>
      simp_all [coherent, liveHart, holdsGrant, step, structurallySound,
        Caller.mayActivate, Caller.mayAck, Candidate.valid] <;>
      (repeat' split) <;>
      simp_all

/-! ### Events -/

inductive Spontaneous where
  /-- The acknowledgement deadline passed; the rollback has not run yet. -/
  | deadline
  /-- The prepared constructor grant's lifetime elapsed. -/
  | grantExpire
  /-- The rollback of a provisional successor. -/
  | timeout
  /--
  The gate dropped the prepared identity because an activation failed after
  the predecessor had been captured (`restore_predecessor` in `transition.rs`).
  -/
  | abandon
deriving DecidableEq, Repr

inductive Body where
  /-- The gate started from `State::new`. -/
  | boot
  /-- An operator or workload attempted `action`; the event carries the answer. -/
  | attempt (action : Action)
  /-- The gate changed state without a command. -/
  | spontaneous (which : Spontaneous)
  /-- An ordinary mutating verb, which reveals the phase. -/
  | mutate
  /-- A read-only observation of gate state. -/
  | observe
deriving Repr

structure Outcome where
  accepted : Bool
  reason : Option Reason
  detail : Option Nat
deriving Repr

structure Event where
  line : Nat
  text : String
  kind : String
  body : Body
  outcome : Option Outcome
  issuedGeneration : Option Nat
  issuedCapability : Option Nat
  phase : Option PhaseTag
  authority : Option Nat
  effects : Option Bool
  reserved : Option Bool
  /-- The event is not on the wire; the projection deduced it. -/
  inferred : Bool
  /-- Activation facts given in the event. -/
  facts : Nat
  /-- How many of those were taken from the gate's own answer. -/
  attested : Nat
  /-- Activation facts supplied by an assumption, excluded from computed. -/
  assumedFacts : Nat
  /-- Fields supplied by an assumption rather than by the recording. -/
  assumed : Nat
  /-- How many identical consecutive commands this `mutate` event stands for. -/
  count : Nat
  /--
  For `prepare`: the nomination passes the gate's own argument checks (the
  hart exists, is confined to a cell, and the lifetime is at least 1 ms).
  -/
  admissible : Bool
deriving Repr

inductive Failure where
  /-- The file is not a well-formed trace. Exit status 2. -/
  | malformed (message : String)
  /-- Model and gate differ. Exit status 1. -/
  | disagree (line : Nat) (message : String)
  /--
  The gate refused for a reason outside the protocol model, so the state after
  the event is not determined by the trace. Exit status 3.
  -/
  | inconclusive (line : Nat) (message : String)

/-! ### Parsing -/

abbrev Fields := List (String × String)

def lookup (fields : Fields) (key : String) : Option String :=
  (fields.find? (·.1 == key)).map (·.2)

def stripComment (line : String) : String :=
  match line.splitOn "#" with
  | head :: _ => head
  | [] => ""

def tokens (line : String) : List String :=
  let spaced := line.map fun c => if c == '\t' || c == '\r' then ' ' else c
  (spaced.splitOn " ").filter (· ≠ "")

def parseFields (line : Nat) : List String → Except Failure Fields
  | [] => pure []
  | token :: rest => do
    let parsed ← parseFields line rest
    match token.splitOn "=" with
    | [key, value] =>
      if key = "" || value = "" then
        throw (.malformed s!"line {line}: empty key or value in `{token}`")
      else if (lookup parsed key).isSome then
        throw (.malformed s!"line {line}: field `{key}` given twice")
      else
        pure ((key, value) :: parsed)
    | _ => throw (.malformed s!"line {line}: `{token}` is not key=value")

def needNat (line : Nat) (fields : Fields) (key : String) : Except Failure Nat :=
  match lookup fields key with
  | none => throw (.malformed s!"line {line}: missing field `{key}`")
  | some value =>
    match value.toNat? with
    | some n => pure n
    | none => throw (.malformed s!"line {line}: `{key}={value}` is not a number")

def optNat (line : Nat) (fields : Fields) (key : String) :
    Except Failure (Option Nat) :=
  match lookup fields key with
  | none => pure none
  | some _ => do
    let n ← needNat line fields key
    pure (some n)

def parseBool (line : Nat) (key value : String) : Except Failure Bool :=
  if value = "1" then pure true
  else if value = "0" then pure false
  else throw (.malformed s!"line {line}: `{key}={value}` must be 0 or 1")

def needBool (line : Nat) (fields : Fields) (key : String) : Except Failure Bool :=
  match lookup fields key with
  | none => throw (.malformed s!"line {line}: missing field `{key}`")
  | some value => parseBool line key value

def optBool (line : Nat) (fields : Fields) (key : String) :
    Except Failure (Option Bool) :=
  match lookup fields key with
  | none => pure none
  | some value => do
    let flag ← parseBool line key value
    pure (some flag)

def parsePhase (line : Nat) (value : String) : Except Failure PhaseTag :=
  if value = "running" then pure .running
  else if value = "prepared" then pure .prepared
  else if value = "provisional" then pure .provisional
  else if value = "acknowledged" then pure .acknowledged
  else throw (.malformed s!"line {line}: unknown phase `{value}`")

def parseReason (line : Nat) (value : String) : Except Failure Reason :=
  if value = "bad_state" then pure .badState
  else if value = "stale" then pure .stale
  else if value = "bad_args" then pure .badArgs
  else if value = "hash_mismatch" then pure .hashMismatch
  else if value = "unauthorized" then pure .unauthorized
  else if value = "busy" then pure .busy
  else if value = "access_fault" then pure .accessFault
  else throw (.malformed s!"line {line}: unknown refusal reason `{value}`")

def parseCaller (line : Nat) (fields : Fields) : Except Failure Caller :=
  match lookup fields "caller" with
  | none => throw (.malformed s!"line {line}: missing field `caller`")
  | some value =>
    if value = "port" then pure .port
    else
      match value.splitOn ":" with
      | ["hart", id] =>
        match id.toNat? with
        | some n => pure (.hart n)
        | none => throw (.malformed s!"line {line}: bad hart in `caller={value}`")
      | ["hart", id, "displaced"] =>
        match id.toNat? with
        | some n => pure (.displaced n)
        | none => throw (.malformed s!"line {line}: bad hart in `caller={value}`")
      | _ =>
        throw (.malformed
          s!"line {line}: `caller={value}` must be port, hart:N or hart:N:displaced")

def parseConstructor (line : Nat) (fields : Fields) : Except Failure (Option Hart) :=
  match lookup fields "constructor" with
  | none => throw (.malformed s!"line {line}: missing field `constructor`")
  | some value =>
    if value = "none" then pure none
    else
      match value.toNat? with
      | some n => pure (some n)
      | none =>
        throw (.malformed s!"line {line}: `constructor={value}` must be none or a hart")

/-- The seven structural facts of `Candidate.valid`, by their trace names. -/
def factKeys : List String :=
  ["gate_untouched", "entries_legal", "ownership_exclusive", "pages_match",
   "lower_privilege", "routes_absent", "deadline_bounded"]

def commonKeys : List String :=
  ["phase", "authority", "effects", "reserved", "src", "seq", "via", "assumed"]

def outcomeKeys : List String := ["gate", "reason", "detail"]

def allowedKeys (kind : String) : Option (List String) :=
  if kind = "boot" then some commonKeys
  else if kind = "prepare" then
    some (["constructor", "admissible", "attested", "issued_generation",
      "issued_capability"] ++ outcomeKeys ++ commonKeys)
  else if kind = "activate" then
    some (["caller", "capability", "generation", "hart", "io", "attested"] ++
      factKeys ++ outcomeKeys ++ commonKeys)
  else if kind = "ack" then some (["caller", "generation"] ++ outcomeKeys ++ commonKeys)
  else if kind = "finalize" then some (["generation"] ++ outcomeKeys ++ commonKeys)
  else if kind = "commit" then some (["actor"] ++ outcomeKeys ++ commonKeys)
  else if kind = "mutate" then some (["count"] ++ outcomeKeys ++ commonKeys)
  else if kind = "deadline" || kind = "grant_expire" || kind = "timeout" ||
      kind = "abandon" || kind = "observe" then
    some commonKeys
  else none

def parseOutcome (line : Nat) (fields : Fields) : Except Failure Outcome := do
  let reason ← match lookup fields "reason" with
    | none => pure none
    | some value => do
      let reason ← parseReason line value
      pure (some reason)
  let detail ← optNat line fields "detail"
  match lookup fields "gate" with
  | some "ok" =>
    if reason.isSome || detail.isSome then
      throw (.malformed s!"line {line}: an accepted event carries no reason or detail")
    else
      pure { accepted := true, reason := none, detail := none }
  | some "refused" => pure { accepted := false, reason, detail }
  | some other => throw (.malformed s!"line {line}: `gate={other}` must be ok or refused")
  | none => throw (.malformed s!"line {line}: missing field `gate`")

/-- Names in a comma-separated list field, each required to be one of `known`. -/
def nameList (line : Nat) (fields : Fields) (key : String) (known : List String) :
    Except Failure (List String) :=
  match lookup fields key with
  | none => pure []
  | some value => do
    let names := value.splitOn ","
    if names.eraseDups.length != names.length then
      throw (.malformed s!"line {line}: duplicate field in `{key}`")
    for name in names do
      if !known.contains name then
        throw (.malformed s!"line {line}: `{key}` names unknown field `{name}`")
    pure names

def parseEvent (line : Nat) (text : String) : Except Failure (Option Event) := do
  match tokens (stripComment text) with
  | [] => pure none
  | kind :: rest =>
    let fields ← parseFields line rest
    let allowed ← match allowedKeys kind with
      | some keys => pure keys
      | none => throw (.malformed s!"line {line}: unknown event `{kind}`")
    for (key, _) in fields do
      if !allowed.contains key then
        throw (.malformed s!"line {line}: `{kind}` does not take field `{key}`")
    let inferred ← match lookup fields "src" with
      | some "observed" => pure false
      | some "inferred" => pure true
      | some other =>
        throw (.malformed s!"line {line}: `src={other}` must be observed or inferred")
      | none => throw (.malformed s!"line {line}: missing field `src`")
    let phase ← match lookup fields "phase" with
      | none => pure none
      | some value => do
        let tag ← parsePhase line value
        pure (some tag)
    let authority ← optNat line fields "authority"
    let effects ← optBool line fields "effects"
    let reserved ← optBool line fields "reserved"
    let assumed ← nameList line fields "assumed" (fields.map (·.1))
    let base : Event := {
      line, text, kind
      body := .observe
      outcome := none
      issuedGeneration := none
      issuedCapability := none
      phase, authority, effects, reserved, inferred
      facts := 0
      attested := 0
      assumedFacts := 0
      assumed := assumed.length
      count := 1
      admissible := true
    }
    if kind = "boot" then
      pure (some { base with body := .boot })
    else if kind = "observe" then
      pure (some base)
    else if kind = "deadline" then
      pure (some { base with body := .spontaneous .deadline })
    else if kind = "grant_expire" then
      pure (some { base with body := .spontaneous .grantExpire })
    else if kind = "timeout" then
      pure (some { base with body := .spontaneous .timeout })
    else if kind = "abandon" then
      pure (some { base with body := .spontaneous .abandon })
    else
      let outcome ← parseOutcome line fields
      if kind = "mutate" then
        let count ← optNat line fields "count"
        pure (some { base with
          body := .mutate, outcome := some outcome, count := count.getD 1 })
      else if kind = "prepare" then
        let constructor ← parseConstructor line fields
        let issuedGeneration ← optNat line fields "issued_generation"
        let issuedCapability ← optNat line fields "issued_capability"
        let admissible ← optBool line fields "admissible"
        let _ ← nameList line fields "attested" ["admissible"]
        if outcome.accepted && (issuedGeneration.isNone || issuedCapability.isNone) then
          throw (.malformed
            s!"line {line}: an accepted prepare must state the numbers it issued")
        else if !outcome.accepted && (issuedGeneration.isSome || issuedCapability.isSome) then
          throw (.malformed s!"line {line}: a refused prepare issues no numbers")
        else
          pure (some { base with
            body := .attempt (.prepare constructor)
            outcome := some outcome
            issuedGeneration, issuedCapability
            admissible := admissible.getD true })
      else if kind = "activate" then
        let caller ← parseCaller line fields
        let capability ← needNat line fields "capability"
        let generation ← needNat line fields "generation"
        let hart ← needNat line fields "hart"
        let io ← needBool line fields "io"
        let gateUntouched ← needBool line fields "gate_untouched"
        let entriesLegal ← needBool line fields "entries_legal"
        let ownershipExclusive ← needBool line fields "ownership_exclusive"
        let pagesMatch ← needBool line fields "pages_match"
        let successorLowerPrivilege ← needBool line fields "lower_privilege"
        let directRoutesAbsent ← needBool line fields "routes_absent"
        let deadlineBounded ← needBool line fields "deadline_bounded"
        let attested ← nameList line fields "attested" ("world" :: factKeys)
        if attested.any (assumed.contains ·) then
          throw (.malformed s!"line {line}: a field is both assumed and gate-attested")
        let candidate : Candidate := {
          generation, hart
          ioBearing := io
          gateUntouched, entriesLegal, ownershipExclusive, pagesMatch
          successorLowerPrivilege, directRoutesAbsent, deadlineBounded
        }
        pure (some { base with
          body := .attempt (.activate caller capability candidate)
          outcome := some outcome
          facts := factKeys.length
          attested := (attested.filter (factKeys.contains ·)).length
          assumedFacts := (assumed.filter (factKeys.contains ·)).length })
      else if kind = "ack" then
        let caller ← parseCaller line fields
        let generation ← needNat line fields "generation"
        pure (some { base with
          body := .attempt (.ack caller generation), outcome := some outcome })
      else if kind = "finalize" then
        let generation ← needNat line fields "generation"
        pure (some { base with
          body := .attempt (.finalize generation), outcome := some outcome })
      else
        let actor ← needNat line fields "actor"
        pure (some { base with
          body := .attempt (.commit actor), outcome := some outcome })

/-- The first significant line names the format, so an old checker fails loudly. -/
def formatHeader : String := "positron-trace 1"

def parseLines : Nat → Bool → List String → Except Failure (List Event)
  | _, seenHeader, [] =>
    if seenHeader then pure []
    else throw (.malformed s!"empty trace: expected `{formatHeader}`")
  | line, seenHeader, text :: rest =>
    if !seenHeader then
      match tokens (stripComment text) with
      | [] => parseLines (line + 1) false rest
      | ["positron-trace", "1"] => parseLines (line + 1) true rest
      | _ => throw (.malformed s!"line {line}: expected `{formatHeader}` first")
    else do
      let event ← parseEvent line text
      let events ← parseLines (line + 1) true rest
      match event with
      | some event => pure (event :: events)
      | none => pure events

def parseTrace (content : String) : Except Failure (List Event) :=
  parseLines 1 false (content.splitOn "\n")

/-! ### Replay -/

/--
What the checker carries between events: the model state with its proof of
reachability, and the gate's own copy of the grant (see `GateGrant`).
-/
structure Held where
  tracked : Tracked
  grant : Option GateGrant

def Held.boot : Held := ⟨Tracked.boot, none⟩

def Held.machine (held : Held) : Machine := held.tracked.machine

/-- The gate's grant after an accepted action. -/
def grantAfter (grant : Option GateGrant) : Action → Option GateGrant
  | .prepare constructor => constructor.map fun hart => ⟨hart, false⟩
  | .finalize _ => none
  | _ => grant

structure KindCount where
  kind : String
  observed : Nat
  inferred : Nat

structure Stats where
  events : Nat := 0
  observed : Nat := 0
  inferred : Nat := 0
  kinds : List KindCount := []
  outcomes : Nat := 0
  issued : Nat := 0
  phases : Nat := 0
  authorities : Nat := 0
  effects : Nat := 0
  reserves : Nat := 0
  reasons : Nat := 0
  details : Nat := 0
  /-- Refusals for `busy` or `access_fault` that the model also refuses. -/
  environmental : Nat := 0
  factsComputed : Nat := 0
  factsAttested : Nat := 0
  factsAssumed : Nat := 0
  assumed : Nat := 0

def bumpKind (kinds : List KindCount) (kind : String) (inferred : Bool) :
    List KindCount :=
  match kinds with
  | [] =>
    [{ kind, observed := if inferred then 0 else 1, inferred := if inferred then 1 else 0 }]
  | entry :: rest =>
    if entry.kind = kind then
      (if inferred then { entry with inferred := entry.inferred + 1 }
        else { entry with observed := entry.observed + 1 }) :: rest
    else
      entry :: bumpKind rest kind inferred

def describeGrant : Option GateGrant → String
  | none => "none"
  | some grant => s!"hart:{grant.hart}{if grant.expired then "(expired)" else ""}"

def describe (machine : Machine) : String :=
  let expired := match machine.phase with
    | .provisional _ _ true => " deadline_passed=1"
    | _ => ""
  let grant := match machine.phase with
    | .prepared _ _ _ (some hart) => s!" grant=hart:{hart}"
    | .prepared _ _ _ none => " grant=none"
    | _ => ""
  s!"phase={(phaseTag machine.phase).name}{expired}{grant} " ++
  s!"authority={machine.authority} " ++
  s!"effects={if machine.effectsEnabled then 1 else 0} " ++
  s!"reserved={if machine.predecessorReserved then 1 else 0} " ++
  s!"next_generation={machine.nextGeneration} " ++
  s!"next_capability={machine.nextCapability} " ++
  s!"next_commit={machine.nextCommit}"

def describeRefusal (refusal : Option Refusal) : String :=
  match refusal with
  | none => "accept"
  | some refusal =>
    match refusal.detail with
    | some detail => s!"refuse with {refusal.reason.name} detail {detail}"
    | none => s!"refuse with {refusal.reason.name}"

def gateReason (outcome : Outcome) : String :=
  match outcome.reason with
  | some reason => reason.name
  | none => "no reason given"

/-- Compare the state the event says the gate was in with the model's. -/
def checkObserved (event : Event) (machine : Machine) (stats : Stats) :
    Except Failure Stats := do
  let mut stats := stats
  if let some phase := event.phase then
    if phase ≠ phaseTag machine.phase then
      throw (.disagree event.line
        s!"gate phase is {phase.name}; model phase is {(phaseTag machine.phase).name}")
    stats := { stats with phases := stats.phases + 1 }
  if let some authority := event.authority then
    if authority ≠ machine.authority then
      throw (.disagree event.line
        s!"gate authority is generation {authority}; model authority is generation {machine.authority}")
    stats := { stats with authorities := stats.authorities + 1 }
  if let some effects := event.effects then
    if effects ≠ machine.effectsEnabled then
      throw (.disagree event.line
        s!"gate external-effect authority is {if effects then 1 else 0}; model has {if machine.effectsEnabled then 1 else 0}")
    stats := { stats with effects := stats.effects + 1 }
  if let some reserved := event.reserved then
    if reserved ≠ machine.predecessorReserved then
      throw (.disagree event.line
        s!"gate predecessor reservation is {if reserved then 1 else 0}; model has {if machine.predecessorReserved then 1 else 0}")
    stats := { stats with reserves := stats.reserves + 1 }
  pure stats

/-- Compare a recorded refusal reason with the one the reason tables predict. -/
def checkReason (event : Event) (machine : Machine) (grant : Option GateGrant)
    (action : Action) (outcome : Outcome) (stats : Stats) : Except Failure Stats := do
  match outcome.reason with
  | none => pure stats
  | some reason =>
    if reason.environmental then
      pure { stats with environmental := stats.environmental + 1 }
    else
      match localReasons machine grant action with
      | some expected =>
        if outcome.detail.isSome then
          throw (.malformed
            s!"line {event.line}: a frozen local caller reports a reason and no detail")
        if expected.isEmpty then
          throw (.malformed
            s!"line {event.line}: checker fault: the local reason table accepts a call the model refuses")
        if !expected.contains reason then
          throw (.disagree event.line
            s!"gate froze the caller with {reason.name}; the model state calls for {" or ".intercalate (expected.map Reason.name)}")
        pure { stats with reasons := stats.reasons + 1 }
      | none =>
        if !isPortVerb action then
          throw (.malformed
            s!"line {event.line}: this action is never answered with a refusal reason")
        else
          match portRefusal machine action with
          | none => pure stats
          | some expected =>
            if expected.reason ≠ reason then
              throw (.disagree event.line
                s!"gate refused with {reason.name}; the model state calls for {expected.reason.name}")
            let mut stats := { stats with reasons := stats.reasons + 1 }
            if let (some want, some got) := (expected.detail, outcome.detail) then
              if want ≠ got then
                throw (.disagree event.line
                  s!"gate refused with {reason.name} detail {got}; the model state calls for detail {want}")
              stats := { stats with details := stats.details + 1 }
            pure stats

/--
Verbs whose environmental refusal (`busy`: the transition lock was held, or a
hart did not answer) leaves the phase alone, by reading `transition.rs`:
`prepare`, `ack` and `finalize` return it before they change the phase.
`activate` is different. It can fail with `busy` before the capture, after the
capture has been undone, or with the undo itself incomplete, so the phase after
a `busy` activation is not determined by the reply.
-/
def retryable : Action → Bool
  | .prepare _ => true
  | .ack .port _ => true
  | .finalize _ => true
  | _ => false

def spontaneousAction : Spontaneous → Action
  | .deadline => .deadline
  | .grantExpire => .grantExpire
  | .timeout => .timeout
  | .abandon => .timeout

/-- The two copies of the grant must name the same live hart after every event. -/
def settle (event : Event) (held : Held) (stats : Stats) :
    Except Failure (Held × Stats) :=
  if coherent held.machine held.grant then pure (held, stats)
  else
    throw (.malformed
      s!"line {event.line}: checker fault: model grant and gate grant diverged")

/--
A `prepare` whose nomination the gate's argument checks reject: an absent or
unconfined hart, or a lifetime under 1 ms. The model's harts are abstract, so
it has no such nomination and is not stepped. `transition.rs` checks the phase
first, so the expected answer is BAD_STATE outside RUNNING and PREPARED and
BAD_ARGS inside them.
-/
def checkInadmissible (event : Event) (held : Held) (outcome : Outcome)
    (stats : Stats) : Except Failure (Held × Stats) := do
  let tag := phaseTag held.machine.phase
  let expected : Reason :=
    if tag = .running || tag = .prepared then .badArgs else .badState
  if outcome.accepted then
    throw (.disagree event.line
      "gate accepted a constructor nomination that fails its own argument checks")
  let mut stats := { stats with outcomes := stats.outcomes + 1 }
  match outcome.reason with
  | none => pure ()
  | some reason =>
    if reason.environmental then
      stats := { stats with environmental := stats.environmental + 1 }
    else if reason ≠ expected then
      throw (.disagree event.line
        s!"gate refused the nomination with {reason.name}; the model state calls for {expected.name}")
    else
      stats := { stats with reasons := stats.reasons + 1 }
  stats ← checkObserved event held.machine stats
  pure (held, stats)

/-- Replay one event. `none` is the state before the first `boot`. -/
def checkEvent (state : Option Held) (stats : Stats) (event : Event) :
    Except Failure (Held × Stats) := do
  let stats := { stats with
    events := stats.events + 1
    observed := stats.observed + (if event.inferred then 0 else 1)
    inferred := stats.inferred + (if event.inferred then 1 else 0)
    kinds := bumpKind stats.kinds event.kind event.inferred
    factsAttested := stats.factsAttested + event.attested
    factsAssumed := stats.factsAssumed + event.assumedFacts
    factsComputed := stats.factsComputed + (event.facts - event.attested - event.assumedFacts)
    assumed := stats.assumed + event.assumed
  }
  match event.body, state with
  | .boot, _ =>
    let stats ← checkObserved event Held.boot.machine stats
    pure (Held.boot, stats)
  | _, none =>
    throw (.malformed s!"line {event.line}: the first event must be `boot`")
  | .observe, some held =>
    let stats ← checkObserved event held.machine stats
    pure (held, stats)
  | .mutate, some held =>
    let outcome ← match event.outcome with
      | some outcome => pure outcome
      | none => throw (.malformed s!"line {event.line}: missing field `gate`")
    let tag := phaseTag held.machine.phase
    let open_ := tag = .running || tag = .prepared
    let mut stats := stats
    if outcome.accepted then
      if !open_ then
        throw (.disagree event.line
          s!"gate accepted an ordinary mutation; the model phase {tag.name} fences them")
    else
      match outcome.reason with
      | some .badState =>
        if open_ then
          throw (.disagree event.line
            s!"gate refused an ordinary mutation with bad_state; the model phase {tag.name} permits them")
        if let some detail := outcome.detail then
          if detail ≠ tag.code then
            throw (.disagree event.line
              s!"gate reported phase code {detail}; the model phase is {tag.name} (code {tag.code})")
          stats := { stats with details := stats.details + 1 }
        stats := { stats with reasons := stats.reasons + 1 }
      | _ =>
        throw (.malformed
          s!"line {event.line}: a refused `mutate` must carry reason=bad_state")
    stats := { stats with outcomes := stats.outcomes + event.count }
    stats ← checkObserved event held.machine stats
    pure (held, stats)
  | .spontaneous .grantExpire, some held =>
    -- The gate compares a clock; the trace says when the lifetime ran out.
    match held.grant with
    | none =>
      throw (.disagree event.line
        "trace reports `grant_expire`; the gate holds no grant here")
    | some grant =>
      if grant.expired then
        throw (.disagree event.line
          "trace reports `grant_expire`; the grant had already expired")
      let expired : Option GateGrant := some { grant with expired := true }
      match ran : step held.machine .grantExpire with
      | some next =>
        let stats ← checkObserved event next stats
        settle event ⟨⟨next, Reachable.next held.tracked.reachable ran⟩, expired⟩ stats
      | none =>
        -- Past `prepared` the model has already dropped the grant. Only the
        -- gate's copy changes, and with it the reason a later refusal carries.
        let stats ← checkObserved event held.machine stats
        settle event { held with grant := expired } stats
  | .spontaneous which, some held =>
    let tag := phaseTag held.machine.phase
    if which = .timeout && tag ≠ .provisional then
      throw (.disagree event.line
        s!"trace reports a deadline rollback; the model phase is {tag.name}, and the gate rolls back only a provisional successor")
    if which = .abandon && tag ≠ .prepared then
      throw (.disagree event.line
        s!"trace reports an abandoned prepared identity; the model phase is {tag.name}")
    match ran : step held.machine (spontaneousAction which) with
    | none =>
      throw (.disagree event.line
        s!"trace reports `{event.kind}`; the model has no such step here")
    | some next =>
      let stats ← checkObserved event next stats
      -- A rollback and an abandoned identity both clear the gate's grant.
      let grant := if which = .deadline then held.grant else none
      settle event ⟨⟨next, Reachable.next held.tracked.reachable ran⟩, grant⟩ stats
  | .attempt action, some held =>
    let outcome ← match event.outcome with
      | some outcome => pure outcome
      | none => throw (.malformed s!"line {event.line}: missing field `gate`")
    if !event.admissible then
      checkInadmissible event held outcome stats
    else
    match ran : step held.machine action with
    | some next =>
      if outcome.accepted then
        let mut stats := { stats with outcomes := stats.outcomes + 1 }
        if let some generation := event.issuedGeneration then
          if generation ≠ held.machine.nextGeneration then
            throw (.disagree event.line
              s!"gate issued generation {generation}; the model issues {held.machine.nextGeneration}")
          stats := { stats with issued := stats.issued + 1 }
        if let some capability := event.issuedCapability then
          if capability ≠ held.machine.nextCapability then
            throw (.disagree event.line
              s!"gate issued capability {capability}; the model issues {held.machine.nextCapability}")
          stats := { stats with issued := stats.issued + 1 }
        stats ← checkObserved event next stats
        settle event
          ⟨⟨next, Reachable.next held.tracked.reachable ran⟩, grantAfter held.grant action⟩
          stats
      else if (outcome.reason.map Reason.environmental).getD false then
        if retryable action then
          -- `transition.rs` answers these verbs BUSY only before it changes
          -- the phase. The model state stands; later events test that.
          let stats := { stats with environmental := stats.environmental + 1 }
          let stats ← checkObserved event held.machine stats
          pure (held, stats)
        else
          throw (.inconclusive event.line
            s!"gate refused with {gateReason outcome}, which is outside the protocol model; the state after this event is not determined")
      else
        throw (.disagree event.line
          s!"gate refused ({gateReason outcome}); the model accepts")
    | none =>
      if outcome.accepted then
        let why := if isPortVerb action then
            s!" (it would {describeRefusal (portRefusal held.machine action)})"
          else
            match localReasons held.machine held.grant action with
            | some expected =>
              s!" (it would freeze the caller with {" or ".intercalate (expected.map Reason.name)})"
            | none => ""
        throw (.disagree event.line s!"gate accepted; the model refuses{why}")
      else
        let stats := { stats with outcomes := stats.outcomes + 1 }
        let stats ← checkReason event held.machine held.grant action outcome stats
        let stats ← checkObserved event held.machine stats
        pure (held, stats)

structure Report where
  final : Option Held
  stats : Stats

/-- Replay events in order, remembering the last state that agreed. -/
def replay : Option Held → Stats → List Event →
    Except (Failure × Option Held × Option Event) Report
  | state, stats, [] => pure { final := state, stats }
  | state, stats, event :: rest =>
    match checkEvent state stats event with
    | .error failure => throw (failure, state, some event)
    | .ok (next, stats) => replay (some next) stats rest

def renderKinds (kinds : List KindCount) : String :=
  " ".intercalate (kinds.map fun entry =>
    if entry.inferred = 0 then s!"{entry.kind}={entry.observed}"
    else if entry.observed = 0 then s!"{entry.kind}={entry.inferred}(inferred)"
    else s!"{entry.kind}={entry.observed + entry.inferred}({entry.inferred}-inferred)")

def renderSummary (path : String) (report : Report) : String :=
  let stats := report.stats
  let final := match report.final with
    | some held => s!"{describe held.machine} gate_grant={describeGrant held.grant}"
    | none => "no events"
  s!"AGREE {path}\n" ++
  s!"  events: total={stats.events} observed={stats.observed} inferred={stats.inferred}\n" ++
  s!"  kinds: {renderKinds stats.kinds}\n" ++
  s!"  compared: outcomes={stats.outcomes} issued_numbers={stats.issued} " ++
  s!"phases={stats.phases} authorities={stats.authorities} effects={stats.effects} " ++
  s!"reserves={stats.reserves} refusal_reasons={stats.reasons} " ++
  s!"refusal_details={stats.details}\n" ++
  s!"  not compared: environmental_refusals={stats.environmental}\n" ++
  s!"  activation facts: computed={stats.factsComputed} " ++
  s!"gate_attested={stats.factsAttested} assumed_facts={stats.factsAssumed} " ++
  s!"assumed_fields={stats.assumed}\n" ++
  s!"  final model state: {final}"

def renderFailure (path : String) (failure : Failure) (state : Option Held)
    (event : Option Event) : String × UInt32 :=
  let context :=
    (match event with
      | some event => s!"\n  event: {event.text}"
      | none => "") ++
    (match state with
      | some held =>
        s!"\n  model before: {describe held.machine} gate_grant={describeGrant held.grant}"
      | none => "")
  match failure with
  | .malformed message => (s!"MALFORMED {path}: {message}", 2)
  | .disagree line message =>
    (s!"DISAGREE {path}:{line}: {message}{context}", 1)
  | .inconclusive line message =>
    (s!"INCONCLUSIVE {path}:{line}: {message}{context}", 3)

/-- Check one trace. Returns the text to print and the exit status. -/
def checkTrace (path content : String) : String × UInt32 :=
  match parseTrace content with
  | .error failure => renderFailure path failure none none
  | .ok events =>
    match replay none {} events with
    | .ok report => (renderSummary path report, 0)
    | .error (failure, state, event) => renderFailure path failure state event

end Positron.Conformance
