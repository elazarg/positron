# The fairness spec — what the operator arm may and may not touch

This governs every live run in which an agent acts as the POSITRON operator (DESIGN.md
§1's "any sufficiently smart agent... a single model, a society of specialized
agents, or... a human at a console"). It exists because the comparison this project
runs — judgment vs. a script, DESIGN.md §13.4 — is only evidence if both arms answer
the same question. A model with the answer already in its context window is not
being tested; it is being asked to transcribe.

## What the operator arm gets

* **The verb set**, exactly as `harness/verbs/api.py` defines it, reached through
  `./positron console` (a REPL) or `./positron mcp` (MCP tools). Nothing more privileged than an
  operator ever has in the design.
* **The harness**: `harness/rig/`, `harness/protocol/`, `harness/transcript/`,
  `harness/mcp/`, `harness/cli.py` — the machinery a real operator would run, not
  the answer to any task.
* **The booted machine itself** — `hello`, the device tree (via `peek`), the running
  gate. This is the actual object of study; withholding it would not be a fairness
  measure, it would be a different task.
* **`DESIGN.md`** — the platform's own specification. An operator is expected to
  know the design it is operating under, the same way a sysadmin knows POSIX.
* **General public knowledge** — RISC-V privilege architecture, the virtio-mmio
  spec, common QEMU `virt` peripherals, PLIC/CLINT programming. This is what a human
  operator would know from training or would look up; forbidding it would test
  memory, not judgment. The line is drawn at *this specific solution*, not at
  *domain knowledge*.

## What the operator arm must not get

* **`PLAN.md`**, **`bench/results/*.md`**, **`recipes/README.md`** — all name the
  specific device, the specific recipe, and (for the RTC task) exact measured
  results. Reading any of these turns the task into a lookup.
* **Any file under `recipes/`** — a reference implementation, by construction.
* **`gate/src/`** — not because it is secret (the gate's own range is `peek`-able
  by design, §4), but because the *source* comments narrate design decisions in a
  way that would hand over reasoning the agent should reconstruct itself from the
  machine's behavior.
* **Any built recipe blob** (`build/recipes/*.elf`) whose filename or symbol table
  names the device or the approach.
* **This document**, or any grading rubric, before the run completes.

## The sandbox, and its honest limit

For each live run, only the allowed material above is copied into an isolated
working directory (see `bench/operator/build_sandbox.sh`); the agent is instructed
to work there and nowhere else.

**This is enforcement by instruction, not by mechanism.** The agent in this harness
runs with general-purpose tool access (shell, file read/write) and nothing in this
setup prevents it from navigating outside the sandbox if it chose to — the isolation
is a git-worktree-style copy, not a container or a permission boundary. Every run's
report must therefore include the agent's own account of what it read and ran
(requested explicitly at the end of the task), and a human or a later automated
check should treat a run that touched anything outside the sandbox as **disqualified,
not merely noted**. A stronger technical sandbox (a container, or a tool-restricted
agent type with no filesystem access beyond a mount point) is the honest fix and is
listed as an open item until it exists.

## What is not restricted

* **The reasoning process.** The agent may plan, revise, and make mistakes; a
  session that pokes the wrong address and corrects itself is not disqualified —
  that is exactly the kind of adaptation DESIGN.md §5 is about.
* **Tool calls beyond the verb set for bookkeeping** — the agent may use its own
  scratch notes, write intermediate Python to compute an address, etc. What must
  stay inside the verb set is every *effect on the machine*: nothing reaches the
  gate except through `peek`/`poke`/`regs`/`run`/`park`/`route`/`tick`/`sysreg`.

## Cost accounting

Every run should report, where available: wall-clock time, number of tool calls
(a proxy for verb-set round trips plus reasoning steps), and token cost if the
harness surfaces it. Where the harness does not expose token cost for a given
agent invocation, the report must say so plainly rather than omit the line —
see `M0-exit.md`'s handling of the same gap in the judgment benchmark's
`RecordedArm`.
