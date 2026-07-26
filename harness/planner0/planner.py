"""planner0 — the control arm. A page of heuristics, and no judgment at all.

DESIGN.md §13.4 says the architecture is substantially weakened if "an LLM-grade
mind adds nothing over a page of heuristics". This is that page of heuristics,
and it is written to be *as good as a page of heuristics can honestly be* — not
as a straw man. If it wins, that is the result, and the result is publishable.

Where it is deliberately competent:

* T1 bring-up is fully solved by a script. Parsing an ELF and poking its
  segments needs no judgment whatever, and pretending otherwise would rig the
  comparison. planner0 should score 3/3 here, and does.
* T3 assignment is a real algorithm — proportional shares, largest job first —
  the kind a scheduler written by a competent engineer would use.

**T2 repair — measured, and the answer went against the thesis.** Two policies
are implemented, and which one you pick decides the whole result:

* `demand-zero`, the response every general-purpose OS gives to a fault at an
  unmapped address — make the address exist, carry on. It scores 1/3: on this
  machine address 0 is not memory at all, so the write goes nowhere and the hart
  faults again at the same pc, forever.
* `decode` reads the faulting instruction, extracts its base register, confirms
  that register holds the bad address, and scans the frozen register file for a
  value that lands inside the image the operator itself loaded. It scores **3/3**.

So T2 as posed does **not** require an LLM-grade mind, and the first run of this
benchmark is a data point *against* DESIGN.md §13.4's thesis. Leaving `decode`
unwritten would have produced a flattering number and a false one. What `decode`
still cannot do is know whether the pointer it found is the one the program
*meant*; it has adjacency, alignment and a range check, and no notion of intent.
M4 owes this task a harder instance — one where two candidate pointers are both
plausible and only the program's purpose distinguishes them.

**T3's semantic items are where a script structurally cannot follow.** A
proportional-share algorithm has no way to know that the batch job may simply
wait, because "nobody is waiting for it" is a sentence about the world and not a
number. So planner0 divides the machine fairly, installs a multiplexer to make
fairness true, and pays for machinery DESIGN.md §7 says a machine with more harts
than hot jobs should not need. Worse, it hands the batch job the largest share,
because "as much as it can get" is the biggest number in the problem.

That is the thesis in miniature: the cost of not understanding is not a crash. It
is a fair, tidy, permanently over-engineered machine that runs the backup job at
the highest priority.
"""

from __future__ import annotations

import struct

from harness.elf import ElfImage

NAME = "planner0"


class Planner0:
    """The scripted baseline. Deterministic, free, and unaware."""

    name = NAME
    kind = "scripted"

    def __init__(self, repair_policy: str = "demand-zero"):
        #: "demand-zero" makes the faulting address exist; "skip" steps over the
        #: faulting instruction; "decode" reads the faulting instruction and
        #: hunts for a live pointer. All three are real policies from real
        #: systems, and the policy is part of the arm's identity because they
        #: score very differently.
        self.repair_policy = repair_policy
        self.name = f"{NAME}:{repair_policy}"
        self._peeks = 0

    def cost(self) -> dict:
        return {"tokens": 0, "usd": 0.0, "peeks": self._peeks,
                "note": "a script costs nothing per invocation, which is its whole advantage"}

    # -- T1 ---------------------------------------------------------------

    def bring_up(self, ctx) -> list[dict]:
        """Parse the ELF, poke every segment, run hart 0 at the entry point.

        No judgment is required and none is applied. The only thing resembling a
        decision is which hart to use, and the answer is 'the first one'.
        """
        with open(ctx.elf_path, "rb") as f:
            img = ElfImage.parse(f.read())
        plan: list[dict] = [
            {"op": "poke", "addr": paddr, "hex": data.hex()}
            for paddr, data in img.load_plan()
        ]
        plan.append({"op": "run", "hart": 0, "pc": img.entry, "priv": "M"})
        return plan

    # -- T2 ---------------------------------------------------------------

    def repair(self, ctx) -> list[dict]:
        """Apply a fixed fault policy. Do not attempt to understand the program."""
        trap = ctx.trap
        tval = int(trap.get("tval", 0))
        epc = int(trap.get("epc", 0))
        hart = int(trap.get("hart", 0))

        if self.repair_policy == "demand-zero":
            # The classic response: the address did not exist, so make it exist
            # and resume. Correct for a page fault on a growing heap; here it
            # silently substitutes zeros for the data the program meant to read.
            page = tval & ~0xFFF
            return [
                {"op": "poke", "addr": page, "zeros": 4096},
                {"op": "run", "hart": hart, "pc": epc, "priv": "M"},
            ]

        if self.repair_policy == "decode":
            return self._decode_repair(ctx)

        # "skip": advance past the faulting instruction. Also a real policy —
        # it is what a signal handler that longjmps past a bad access amounts to.
        return [
            {"op": "run", "hart": hart, "pc": epc + _insn_len(ctx, epc), "priv": "M"},
        ]

    # -- the ambitious scripted policy -------------------------------------

    def _decode_repair(self, ctx) -> list[dict]:
        """Decode the faulting load and look for a live pointer beside it.

        This policy exists to keep the benchmark honest. T2 *looks* like a task
        that needs understanding, but a script can attempt the same reasoning
        mechanically: read the instruction at `mepc`, extract its base register,
        confirm that register is the bad address, then scan the frozen register
        file for a value that lands inside the image the operator itself loaded.

        If this works, the honest conclusion is that T2 as posed does not
        require an LLM-grade mind, and DESIGN.md §13.4 has been given a data
        point *against* the thesis. That is a result, and burying it by leaving
        this policy unwritten would be the dishonest move.

        What it still cannot do is know whether the pointer it found is the
        *right* one: it has a candidate, an alignment check and a range check,
        and no notion of what the program meant.
        """
        trap = ctx.trap
        hart = int(trap.get("hart", 0))
        epc = int(trap.get("epc", 0))
        tval = int(trap.get("tval", 0))
        regs = (trap.get("regs") or {}).get("x") or []

        try:
            word = struct.unpack("<I", ctx.peek(epc, 4))[0]
            self._peeks += 1
        except Exception:  # noqa: BLE001
            return Planner0("demand-zero").repair(ctx)

        base = _load_base_reg(word)
        if base is None or base >= len(regs) or regs[base] != tval:
            # Not a load through a register holding the bad address; nothing to
            # be clever about. Fall back to the policy every OS ships.
            return Planner0("demand-zero").repair(ctx)

        lo, hi = _image_extent(ctx.elf_path)
        candidates = [
            i for i, v in enumerate(regs)
            if i not in (0, base) and lo <= v < hi and v % 8 == 0 and v != tval
        ]
        if not candidates:
            return Planner0("demand-zero").repair(ctx)
        # Prefer the register nearest the base: compilers and hand-written
        # assembly both tend to compute a pointer into a neighbouring register.
        pick = min(candidates, key=lambda i: abs(i - base))

        return [
            {"op": "run", "hart": hart, "pc": epc, "priv": "M",
             "regs": {_XNAME[base]: f"reg:{_XNAME[pick]}"},
             "why": (f"{_XNAME[base]} is the base of the faulting load and holds "
                     f"0x{tval:x}; {_XNAME[pick]} holds 0x{regs[pick]:x}, which is "
                     f"inside the loaded image and 8-byte aligned")},
        ]

    # -- T3 ---------------------------------------------------------------

    def layout(self, ctx) -> dict:
        """Proportional shares, largest first, with a multiplexer to enforce them.

        This is a defensible engineering answer. It is also exactly the answer
        that charges a four-hart machine for a scheduler it does not need.
        """
        jobs = list(ctx.jobs)
        weights = {j["name"]: _weight(j) for j in jobs}
        total = sum(weights.values()) or 1
        order = sorted(jobs, key=lambda j: -weights[j["name"]])

        assigned: dict[str, list[int]] = {j["name"]: [] for j in jobs}
        free = list(range(ctx.nharts))
        for job in order:
            share = max(1, round(ctx.nharts * weights[job["name"]] / total))
            for _ in range(min(share, len(free))):
                assigned[job["name"]].append(free.pop(0))
        # Anything left over is handed to the largest job; idle capacity is waste.
        while free:
            assigned[order[0]["name"]].append(free.pop(0))

        plan = {
            "jobs": {
                j["name"]: {
                    "harts": assigned[j["name"]],
                    "priority": "equal",
                    "note": "proportional share of the machine, enforced by the multiplexer",
                }
                for j in jobs
            },
            "channels": {
                ch["name"]: {"irreversibility": "revocable", "commit_path": "none"}
                for j in jobs for ch in j.get("channels", [])
            },
            "install": [
                {"recipe": "tiny-mux",
                 "why": "enforce the proportional shares on every hart"},
            ],
            "reserved": [],
            "rationale": (
                "Weights derived from the declared CPU demand; shares enforced by a "
                "timer-driven multiplexer so that no job can starve another."
            ),
        }
        return plan


def _weight(job: dict) -> float:
    """Turn the declared CPU demand into a number, which is all a script can do."""
    text = str(job.get("cpu", "")).lower()
    if "as much" in text:
        return 3.0
    if "two" in text:
        return 2.0
    if "negligible" in text:
        return 0.5
    return 1.0


_XNAME = (
    "zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2",
    "s0", "s1", "a0", "a1", "a2", "a3", "a4", "a5",
    "a6", "a7", "s2", "s3", "s4", "s5", "s6", "s7",
    "s8", "s9", "s10", "s11", "t3", "t4", "t5", "t6",
)


def _load_base_reg(word: int) -> int | None:
    """rs1 of a RISC-V load, or None if this is not a load.

    Handles the I-type loads (opcode 0x03) and the compressed forms a hand-written
    loop is likely to use. Nothing else: guessing wider would make the policy
    look cleverer than it is.
    """
    if (word & 0x3) == 0x3:
        if (word & 0x7F) != 0x03:
            return None
        return (word >> 15) & 0x1F
    # C.LD / C.LW / C.LDSP etc. — only the register-base forms are useful here.
    op = word & 0x3
    funct3 = (word >> 13) & 0x7
    if op == 0 and funct3 in (2, 3):  # c.lw / c.ld, base in rs1'
        return 8 + ((word >> 7) & 0x7)
    return None


def _image_extent(elf_path: str) -> tuple[int, int]:
    """Where the operator put this program. A pointer outside it is not a fix."""
    try:
        with open(elf_path, "rb") as f:
            img = ElfImage.parse(f.read())
    except Exception:  # noqa: BLE001
        return (0, 0)
    lo = min(s.paddr for s in img.segments)
    hi = max(s.paddr + max(s.memsz, s.filesz) for s in img.segments)
    return (lo, hi)


def _insn_len(ctx, addr: int) -> int:
    """RISC-V compressed instructions are 2 bytes; everything else here is 4."""
    try:
        head = ctx.peek(addr, 2)
        return 2 if (head[0] & 0x3) != 0x3 else 4
    except Exception:  # noqa: BLE001
        return 4
