# M0 — Puppet. Exit report.

PLAN.md §2 M0 exit criterion:

> agent pokes+runs `hello` purely through verbs; transcript replays to identical
> UART output; benchmark report committed to `bench/results/`.

**Met.** Reproduce with `./mx demo m0` and `./mx bench judgment --all`.

- environment: QEMU 10.1.0 `-M virt` RISC-V64, 4 harts, 1 GiB; Python 3.13.7, standard library only
- machine-side code: **zero**, as the milestone requires
- artifacts: `m0-exit/transcript.jsonl` (+ blobs), `m0-exit/verdict.json`,
  `judgment-v0-*.json` / `.md`, `notes/m0-puppet/ledger.json`
- suite: 302 tests, green

## What was demonstrated

| | |
|---|---|
| power-on state | 4 harts, boot hart 0, device tree at `0xbfe00000` |
| device tree | peeked out of the machine's own RAM via the reset ROM pointer, parsed by the mind |
| load | `hello.elf` parsed in the mind's head, 2 pokes, no loader on the machine |
| run | hart 0 at `0x80000000` in M-mode; console printed `hello from maxwell workload` |
| refusals | `route` and `tick` refused by the backend and recorded with `ok=false` |
| fault | `crash` faulted; context **frozen, not killed**; `load-access-fault tval=0x0 epc=0x8000004a` |
| repair | diagnosed from the frozen registers, resumed, machine printed `aaaaaaaaaaaaaaaa` |
| replay | 13 operations re-executed against a fresh machine; console output byte-identical |
| abstraction inventory | `{code@0x80000000}` |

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

Replay re-executes every command and, at `strict=False`, tolerates mismatches
only in results the protocol marks as observations
(`schema.RESULT_IS_OBSERVATION`: `peek`, `regs`, `park`). One such mismatch was
tolerated in this run: the `park` snapshot's `pc`.

That needs stating plainly rather than hiding in a tolerance count. Parking a
hart is a mutation and is always re-executed, but the register file it hands back
is *wherever that hart happened to be when the interrupt landed*. A hart spinning
in `wfi; j -4` is at one of two addresses, and the moment the operator chose to
park is on the mind's clock, so `-icount` cannot fix it. DESIGN.md §16 states the
limit: "The transcript replays *operations* exactly; *decisions* may not replay."

So what M0 shows is: the operations replay, the console output is byte-identical,
and the one thing that legitimately varies is named in the protocol rather than
swept up. What it does *not* show is that a nondeterministic mind's session
replays — that remains mitigated, not solved.

Replay also had to learn to **wait** for recorded events rather than skip them.
The operator peeked the faulting instruction *because* a trap had already frozen
the hart; a replay that skips the wait arrives at the next command with the
machine still running and fails for a reason that says nothing about
reproducibility.

## Anti-requirements at M0 (DESIGN.md §9)

Trivially satisfied, and worth recording as the baseline the gate will be
measured against: `gate/` contains no machine-side code at all at M0, so items
1–8 hold by vacancy. Item 9 (no mandatory admission ontology) is a live property
and holds: `hello` and `crash` arrive as a binary and a sentence, with no
manifest, contract or budget required by anything. Assurance manifests exist in
`notes/m0-puppet/ledger.json` because the operator chose to write them, and
`Ledger.audit()` is the test that goes red on a `proved` with no evidence or a
`judgment` with no stated residual risk.

## Open at M0

- The puppet cannot `route` or `tick`, so **sovereignty is not demonstrated at
  this milestone**. There is no machine-side watchdog to demonstrate it with.
  That is M1's job, and `hostile-spin` is built and waiting.
- `-icount` is available in `MachineConfig` but off by default; it was not needed
  for this exit and its value for determinism is untested.
- T2 needs a harder instance before M4 (above).
