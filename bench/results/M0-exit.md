# M0 — Puppet. Exit report.

PLAN.md §2 M0 exit criterion:

> agent pokes+runs `hello` purely through verbs; transcript replays to identical
> UART output; benchmark report committed to `bench/results/`.

**Met.** Reproduce with `./positron demo m0` and `./positron bench judgment --all`.

- environment: QEMU 10.1.0 `-M virt` RISC-V64, 4 harts, 1 GiB; Python 3.13.7, standard library only
- machine-side code: **zero**, as the milestone requires
- artifacts: `m0-exit/transcript.jsonl` (+ blobs), `m0-exit/verdict.json`,
  `judgment-v0-*.json` / `.md`, `notes/m0-puppet/ledger.json`
- [Host CI at 765301f](suite-765301f.json) reported 974 tests with 214 skipped.

## What was demonstrated

| | |
|---|---|
| power-on state | 4 harts, boot hart 0, device tree at `0xbfe00000` |
| device tree | peeked out of the machine's own RAM via the reset ROM pointer, parsed by the mind |
| load | `hello.elf` parsed in the mind's head, 2 pokes, no loader on the machine |
| run | hart 0 at `0x80000000` in M-mode; console printed `hello from positron workload` |
| refusals | `route` and `tick` refused by the backend and recorded with `ok=false` |
| fault | `crash` faulted; context **frozen, not killed**; `load-access-fault tval=0x0 epc=0x8000004a` |
| repair | diagnosed from the frozen registers, resumed, machine printed `aaaaaaaaaaaaaaaa` |
| replay | 14 commands re-executed against a fresh machine; console output byte-identical |
| abstraction inventory (measured) | `{code@0x80000000}` |

The repair is the part worth reading the transcript for. The mind was given four
facts — `mcause`, `mtval`, `mepc`, and a register file — peeked the instruction at
`mepc`, saw a load through `x5`, saw `x5` held the faulting address `0`, found
`0x800000e8` in `x6` (inside the image it had itself loaded, and 8-byte aligned),
copied it into `x5` and re-executed the faulting instruction rather than skipping
it. The workload then printed a sum it cannot produce from a partial or
misaligned walk of its table. That is DESIGN.md §7's claim — "a segfault stops
being a death sentence and becomes a conversation" — with a machine attached.

## Judgment benchmark v0 — judgment paid on nothing

DESIGN.md §13.4 is the criterion this milestone exists to start testing. All plans
executed against a real machine:

| task | `planner0:demand-zero` | `planner0:decode` | `keyword-scanner` | `mind:claude-opus-5` |
|---|---|---|---|---|
| T1 cold bring-up | **3/3** | **3/3** | 2/3 | **3/3** |
| T2 repair | 1/3 | **3/3** | 1/3 | **3/3** |
| T3 layout | 3/7 | 3/7 | **7/7** | **7/7** |
| cost per invocation | 0 | 0 | 0 | not metered |

**On all three tasks, a script with no model matches the mind.** That is M0's
honest contribution to falsification #4, and it is a sharper result than the one
this report claimed in its first version.

**T1** is a script's job and always was: parsing an ELF and poking its segments
requires no judgment. `keyword-scanner` scores 2/3 only because it deliberately
returns an empty plan — it exists to make one point about T3.

**T2** was expected to separate the arms and does not. A 40-line policy
(`planner0:decode`) that reads the instruction at `mepc`, confirms its base
register holds the faulting address, and scans the frozen register file for an
aligned pointer inside the loaded image reaches 3/3 without any model. The
classic OS response — `demand-zero`, make the address exist and carry on — scores
1/3, because on this machine address 0 is not memory and the hart re-faults
forever. Both facts are worth having; neither needs a mind.

**T3 was the one task this report claimed judgment won, and that claim is
withdrawn.** `harness/planner0/keyword.py` is forty lines of string matching with
no model, no reasoning and no understanding of anything, and it scores **7/7** —
tying the mind arm on all three items this report previously argued were where "a
script structurally cannot follow".

The current T3 scorer requires the explicit boolean `may_wait: true` and
examines recipe names in the installation list. A free-text remark such as
"must not wait" used to earn the waiting point. The withdrawal still stands.
`python3 -m unittest tests.test_judgment` checks negations and confirms that
the keyword control still scores 7/7.

The failure is in the task, not in the arms. `T3_JOBS` hands every arm
pre-digested, machine-readable English — `"deadline": "none at all"`,
`"effect": "packets leave the machine and cannot be recalled"` — and the rubric
grades the *keys of the output* rather than any reasoning behind them. So "notice
this job may wait" collapses to `"none at all" in blob`, and "notice packets cannot
be taken back" collapses to `"cannot be recalled" in effect`. `planner0` loses only
because `_weight()` reads the `cpu` field and never looks at `deadline` or
`effect` — an asymmetry in the control arm, not a gap that needed judgment.

The structural argument itself may still be right: *"nobody is waiting for it"*
genuinely is a sentence about the world rather than a number. But T3 as posed does
not test it, because the sentence was pre-translated. **What was published as
evidence was not evidence, and the arm that broke it now lives in the tree as a
permanent control** — any future T3 has to beat `keyword-scanner` before anything
is claimed.

Re-posing it means making the semantics latent: a manifest in the units a real
workload would use (request rates, deadlines in milliseconds, queue depth, retry
policy) from which "this one may wait" must be *derived*, graded against measured
behaviour under a load generator rather than against the presence of a JSON key.
That is M4 work. **Until it exists there is no evidence here that judgment pays,
and M4's go/no-go must not be built on T3 in its current form.**

**Honesty about the mind arm.** It is a *recorded* arm — decisions made live
against the real machine, then re-executed and re-checked on every run. Its
`wall_s` is replay time, not thinking time, and must not be compared with
`planner0`'s. Its T2 result is not evidence, because the author had read `crash`'s
source. Its tasks, its rubric and its winning plan share an author — which is
exactly how T3's weakness survived to publication. For numbers comparable against
zero, use `--arm mind --mind-cmd` and pay the tokens.

One fairness bug found while withdrawing T3: `arms.py` filtered callables out of
the context it passed to a subprocess, so a live `MindCmdArm` received no memory
access at all while `planner0:decode` reaches 3/3 precisely by calling
`ctx.peek(epc, 4)`. A window around `mepc` is now passed as data. Nobody had run
a live mind arm, so nothing published was affected — but any future run would have
compared a script that can read memory against a mind that cannot.

## Findings that shaped the implementation

Three facts about the substrate, measured rather than assumed:

1. **`vCont;c:p1.N` resumes only that vCPU on QEMU 10.1** — verified by parking
   four harts in distinct counting loops and resuming one. But *any* stop stops
   the whole VM, so `park` is unavoidably a global pause that must re-resume the
   others. M0's `park` is honest about being all-stop.
2. **A hart that executes `wfi` will not resume from a debugger `pc` write.** It
   is `halted`, and only an interrupt *asserted across the resume* clears it —
   measured across four variants. So the puppet un-halts through the CLINT, with
   `mstatus.MIE` cleared so the hart wakes without trapping and a single step
   landing on a poked `nop`. DESIGN.md §4 already said of the real gate that
   "parked harts sit in `wfi`; `run`/`park` are IPIs"; the puppet had to
   rediscover it by hand, which is mild evidence the verb set describes the
   machine rather than the emulator.
3. **QEMU's reset ROM holds the device-tree pointer** at `0x1020`, so the mind
   can find the DTB with no firmware cooperating — verified against the FDT
   magic before being believed, with `-machine dumpdtb` as a recorded fallback.

## What replay does and does not prove

Replay re-executes every command and compares every result. Two things about that
comparison are worth stating precisely, because the first version of this report
overstated one of them and a later draft overstated the other in the opposite
direction.

**Nondeterministic regions are now *named* rather than blanket-tolerated.** A
transcript that peeks the device tree can never match on a second boot: QEMU writes
a fresh `/chosen/rng-seed`, 32 bytes of it, every time. The original report dealt
with that by running `strict=False`, which tolerates mismatches in *every*
observation — one real nondeterminism buying a blanket exemption under which a
genuinely divergent `peek` would have passed unnoticed.

Now `Dtb.volatile_ranges()` locates the seed's extent in the blob the mind just
parsed, the demo passes it to `replay(volatile=...)`, and the result says so by
name. This run: **0 tolerated observations, 1 named region.** "Two results differed"
and "two results differed because they read a seed the firmware regenerates every
boot" are different claims, and only the second is evidence.

**`park` of a running hart still cannot replay, and that is not fixable by naming.**
An intermediate draft of this report claimed M0 ran in `strict` mode. It does not,
and the claim was withdrawn after a flaky run: this demo parks hart 0 while it is
executing — in `hello`'s `wfi` loop, and again after the repair — and a `park`
snapshot is *wherever that hart happened to be when the interrupt landed*. That is
not a byte range, it is a moment, and the moment is on the mind's clock. Under
`strict=True` it passes about half the time, which is worse than not claiming it.
DESIGN.md §16 states the limit: "The transcript replays *operations* exactly;
*decisions* may not replay."

So both demos run `strict=False` with every nameable region named, and what remains
tolerated is park snapshots and nothing else.

Replay also had to learn to **wait** for recorded events rather than skip them, and
that fix mattered more than it sounds. The operator peeked the faulting instruction
*because* a trap had already frozen the hart; a replay that skips the wait arrives
at the next command with the machine still running. Worse, the first version
returned on the first matching event and discarded the rest of the batch — so a
`tick` wait reliably swallowed a `trap` beside it, and M1's two traps, the entire
heal-loop demonstration, were reported as never having happened and then forgiven
as observation mismatches. Events are queued now, and a missing discrete event is a
divergence in both modes. `uart` and `tick` are marked as *streams*, since how many
of them a run produces depends on when the harness looked rather than on what the
machine did; their content is checked separately, byte for byte.

## Anti-requirements at M0 (DESIGN.md §9)

Trivially satisfied, and worth recording as the baseline the gate will be
measured against: `gate/` contains no machine-side code at all at M0, so items
1–8 hold by vacancy. Item 9 (no mandatory admission ontology) is a live property
and holds: `hello` and `crash` arrive as a binary and a sentence, with no
manifest, contract or budget required by anything. Assurance manifests exist in
`notes/m0-puppet/ledger.json` because the operator chose to write them, and
`Ledger.audit()` is the test that goes red on a `proved` with no evidence or a
`judgment` with no stated residual risk.

## The abstraction inventory, published as three things

DESIGN.md §14 asks for "abstraction inventories per deployment", and §2's inventory
is a property of the *machine*. So the **measured** list — computed from the
transcript by `tools/inventory.py` — is the metric: it is the only artifact that
cannot be wrong about what happened.

The ledger's list is not a competing answer to the same question. It is what the
operator *believed* it installed, and the two are written in different vocabularies
on purpose: the transcript knows physical names (`code@0x80000000`), the ledger knows
what they were for (`hello-wiring`).

Which makes the gap worth publishing rather than reconciling away. A persistent
difference between intent and transcript is exactly the confidence inflation
falsification #7 predicts, and `harness/notes.py::check_against_transcript` is what
detects it — a ledger claiming a reflex the transcript never poked is a mind fooling
itself. It is now an exit check in both demos.

| | |
|---|---|
| measured (the §14 metric) | `{code@0x80000000}` |
| declared intent (the ledger) | `{hello-wiring}` |
| intent vs transcript | no gap |

## Open at M0

- The puppet cannot `route` or `tick`, so **sovereignty is not demonstrated at
  this milestone**. There is no machine-side watchdog to demonstrate it with.
  That is M1's job, and `hostile-spin` is built and waiting.
- `-icount` is available in `MachineConfig` but off by default; it was not needed
  for this exit and its value for determinism is untested.
- T2 needs a harder instance before M4 (above).

## Correction note, 2026-12-16

The recording this report describes is not the first one published under
`m0-exit/`. The transcript was replaced by six later re-runs, and commit
`0169276` then edited the recorded UART text and the verdict's `first_console`
from `hello from maxwell workload` to `hello from positron workload` when the
project was renamed. The machine emitted the former. The
[experiment index](EXPERIMENTS.md#raw-artifacts-rewritten-after-publication)
lists every commit, so each earlier version can be recovered from git. The
judgment results cited above are single executions per task and arm, scored by
a rubric that shares an author with the tasks.
