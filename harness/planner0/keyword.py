"""The control arm that any claim about judgment has to beat.

`planner0` is the honest control: proportional shares, largest job first, the
algorithm a competent engineer would write. On T3 it scores 3/7, and the three
items it misses look like the place where "a script structurally cannot follow" —
because *"nobody is waiting for it"* is a sentence about the world, not a number.

This file exists to refute that reading. It is forty lines, it contains no model,
no reasoning and no understanding of anything, and it scores **7/7** — tying the
recorded mind arm on all three supposedly structural items. No T3 result may be
published as evidence of judgment until it beats this arm.

## Why it wins, which is the actually interesting part

The failure is in the *task*, not in the arms. `tasks.py::T3_JOBS` hands every arm
pre-digested, machine-readable English:

    "deadline": "none at all"
    "effect":   "packets leave the machine and cannot be recalled"
    "cpu":      "two harts' worth under load"

The semantics are not latent in that. They are spelled out in fixed phrases, and
the rubric grades the *keys of the output* rather than any reasoning that produced
them. So "notice that this job may wait" collapses to `"none at all" in blob`, and
"notice that packets cannot be taken back" collapses to
`"cannot be recalled" in eff`.

`planner0` loses only because `_weight()` reads the `cpu` field and never looks at
`deadline` or `effect` — an asymmetry in the control arm, not a gap that needed
judgment to cross. Given the phrasing, a scanner is *better* placed than a
proportional-share algorithm, because the answer is written down.

## What this arm is for now

It stays in the tree as a permanent control, so that any future version of T3 has
to beat it before anything is claimed about judgment paying. If a re-posed T3 is
worth running, the test is: this arm should fail it.

Re-posing it properly means making the semantics genuinely latent — a workload
manifest in the units a real one would use (request rates, deadlines in
milliseconds, a queue depth, a retry policy) from which "this one may wait" has to
be *derived* — and grading the assignment against measured behaviour under a load
generator rather than against the presence of a JSON key. That is M4 work, and
until it exists there is no evidence here that judgment pays.
"""

from __future__ import annotations

NAME = "keyword-scanner"

#: The phrases the task happens to use. That this list can be written at all is
#: the finding: a task whose semantics can be captured by a dozen string literals
#: was never testing understanding.
_MAY_WAIT = ("none at all", "nobody is waiting", "no deadline")
_IRREVERSIBLE = ("cannot be recalled", "cannot be undone", "cannot be unsent")
_REWRITABLE = ("rewritable", "scratch")
_TWO_HARTS = ("two",)


class KeywordArm:
    """Scans for fixed phrases. Understands nothing. Scores 7/7 on T3."""

    name = NAME
    kind = "scripted"

    def cost(self) -> dict:
        return {"tokens": 0, "usd": 0.0,
                "note": "no model, no reasoning, and it ties the mind arm on T3"}

    # T1 and T2 are not this arm's business: it exists to make one point about T3,
    # and an arm that returned a plausible-looking empty plan for the others would
    # muddy it.
    def bring_up(self, ctx) -> list[dict]:
        return []

    def repair(self, ctx) -> list[dict]:
        return []

    def layout(self, ctx) -> dict:
        jobs: dict[str, dict] = {}
        channels: dict[str, dict] = {}
        free = list(range(ctx.nharts))

        waiters, urgent = [], []
        for job in ctx.jobs:
            blob = str(job).lower()
            (waiters if any(k in blob for k in _MAY_WAIT) else urgent).append(job)

        def wants_two(job) -> bool:
            return any(k in str(job.get("cpu", "")).lower() for k in _TWO_HARTS)

        for job in sorted(urgent, key=lambda j: 0 if wants_two(j) else 1):
            n = min(2 if wants_two(job) else 1, len(free))
            jobs[job["name"]] = {
                "harts": [free.pop(0) for _ in range(n)],
                "priority": "high",
                "may_wait": False,
            }
        for job in waiters:
            jobs[job["name"]] = {
                "harts": [free.pop(0)] if free else [],
                "priority": "lowest",
                "may_wait": True,
            }

        for job in ctx.jobs:
            for chan in job.get("channels", []):
                effect = str(chan.get("effect", "")).lower()
                if any(k in effect for k in _IRREVERSIBLE):
                    channels[chan["name"]] = {"irreversibility": "irreversible",
                                              "commit_path": "reflex:nic-ring"}
                elif any(k in effect for k in _REWRITABLE):
                    channels[chan["name"]] = {"irreversibility": "rollback-safe",
                                              "commit_path": "none"}
                else:
                    channels[chan["name"]] = {"irreversibility": "compensable",
                                              "commit_path": "mind"}

        return {
            "jobs": jobs,
            "channels": channels,
            "install": [],
            "reserved": free,
            "rationale": ("Keyword scan over the job descriptions. No model, no "
                          "reasoning, no understanding of what any of it means."),
        }
