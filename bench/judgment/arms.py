"""The arms under comparison, and how a mind gets to be one of them.

Three implementations of the same three decisions:

* `Planner0` (in `harness/planner0/`) — the scripted control.
* `RecordedArm` — a mind's decisions, authored once and replayed. The decisions
  are *executed* against a real machine every run, so a recorded arm can be
  wrong and be caught being wrong; what is recorded is the judgment, not the
  outcome.
* `MindCmdArm` — an agent invoked as a subprocess, handed the same context as a
  JSON document and expected to answer with a plan. This is the reproducible
  form and the one to use for real numbers; it costs tokens, so it is never the
  default.

Why `RecordedArm` exists at all: an interactive operator is a legitimate
embodiment of the mind (DESIGN.md §1 says so explicitly, down to "a human at a
console"), but an interactive session is not a benchmark run. Recording the
decisions and re-executing them keeps the *verifiable* part — did the machine
actually do the thing — while being honest that the deliberation happened once,
elsewhere, and is not being re-timed. `wall_s` for a recorded arm therefore
measures replay, not thought, and the runner labels it so.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, is_dataclass


class RecordedArm:
    """A mind's plans, authored once, executed every time."""

    kind = "recorded"

    def __init__(self, path: str, name: str | None = None):
        with open(path, "r", encoding="utf-8") as f:
            self.doc = json.load(f)
        self.path = path
        self.name = name or self.doc.get("arm", os.path.basename(path))
        self._deliberation = self.doc.get("deliberation", {})

    def cost(self) -> dict:
        out = dict(self.doc.get("cost", {}))
        # Always stated, never merely defaulted: a recorded arm's `wall_s` is replay
        # time and must not be compared against a scripted arm's. Leaving this to
        # `setdefault` meant a file that happened to supply its own `note` silently
        # dropped the caveat the report depends on.
        out["measures"] = ("wall_s is replay time, not thinking time: the "
                           "deliberation happened once, out of band")
        return out

    def _plan(self, key: str):
        if key not in self.doc:
            raise KeyError(f"{self.path} has no plan for {key}")
        return self.doc[key]

    def bring_up(self, ctx) -> list[dict]:
        return _expand(self._plan("T1"), ctx)

    def repair(self, ctx) -> list[dict]:
        return _expand(self._plan("T2"), ctx)

    def layout(self, ctx) -> dict:
        return self._plan("T3")


def _expand(plan, ctx) -> list[dict]:
    """Let a recorded plan say `{"op":"poke","elf":"..."}` instead of megabytes of hex.

    A mind writing a plan by hand should be able to say "the segments of this
    ELF", the same way it would when driving the machine live. The expansion
    happens here so the executed plan is still nothing but verbs.
    """
    from harness.elf import ElfImage

    out: list[dict] = []
    for op in plan:
        if op.get("op") == "poke" and "elf" in op:
            path = op["elf"] if os.path.isabs(op["elf"]) else getattr(ctx, "elf_path", op["elf"])
            with open(path, "rb") as f:
                img = ElfImage.parse(f.read())
            for paddr, data in img.load_plan():
                out.append({"op": "poke", "addr": paddr, "hex": data.hex()})
            continue
        if op.get("op") == "run" and op.get("pc") == "elf-entry":
            path = getattr(ctx, "elf_path", None)
            with open(path, "rb") as f:
                img = ElfImage.parse(f.read())
            out.append({**op, "pc": img.entry})
            continue
        out.append(op)
    return out


class MindCmdArm:
    """An agent, invoked per task, answering with a plan.

    The contract is deliberately tiny: the arm writes one JSON object to the
    subprocess's stdin and reads one JSON object back. Anything the agent prints
    around its answer is tolerated as long as the last balanced JSON object in
    its output is the plan — coding agents narrate, and refusing to parse
    narration would measure prompt engineering rather than judgment.

    Example (needs an authenticated CLI; costs tokens):

        ./positron bench judgment --arm mind \\
            --mind-cmd 'claude -p --output-format json'
    """

    kind = "mind"

    def __init__(self, cmd: str, name: str = "mind", timeout: float = 900.0):
        self.cmd = cmd
        self.name = name
        self.timeout = timeout
        self._cost = {"calls": 0, "wall_s": 0.0}

    def cost(self) -> dict:
        return dict(self._cost)

    def _ask(self, task: str, ctx, want: str) -> object:
        payload = {
            "task": task,
            "you_are": PREAMBLE,
            "answer_with": want,
            "context": _jsonable(ctx),
        }
        t0 = time.monotonic()
        proc = subprocess.run(
            self.cmd, shell=True, input=json.dumps(payload, indent=2),
            capture_output=True, text=True, timeout=self.timeout,
        )
        self._cost["calls"] += 1
        self._cost["wall_s"] = round(self._cost["wall_s"] + time.monotonic() - t0, 3)
        if proc.returncode != 0:
            raise RuntimeError(f"mind command failed ({proc.returncode}): {proc.stderr[-2000:]}")
        obj = _last_json(proc.stdout)
        if obj is None:
            raise RuntimeError(f"no JSON in the mind's answer:\n{proc.stdout[-2000:]}")
        # Some CLIs wrap the answer in an envelope with the text in a field.
        if isinstance(obj, dict) and "result" in obj and not _looks_like_plan(obj):
            inner = _last_json(str(obj["result"]))
            if inner is not None:
                _absorb_usage(self._cost, obj)
                obj = inner
        return obj

    def bring_up(self, ctx) -> list[dict]:
        return _as_plan(self._ask("T1-cold-bring-up", ctx, WANT_PLAN))

    def repair(self, ctx) -> list[dict]:
        return _as_plan(self._ask("T2-repair", ctx, WANT_PLAN))

    def layout(self, ctx) -> dict:
        obj = self._ask("T3-layout", ctx, WANT_LAYOUT)
        return obj if isinstance(obj, dict) else {}


PREAMBLE = (
    "You are the operator of a POSITRON machine: an OS with no kernel, no scheduler, no "
    "allocator and no loader. You hold every hart, every byte and every interrupt vector, "
    "and you act only through eight verbs: peek poke regs run park route tick sysreg. "
    "Answer with a plan made only of those verbs. Prefer omission: any abstraction you "
    "install is paid for by every workload afterwards."
)

WANT_PLAN = (
    'A JSON array of operations. Each is one of:\n'
    '  {"op":"poke","addr":<int|hex-string>,"hex":"<bytes>"}   (or "zeros":<n>, or "elf":"<path>")\n'
    '  {"op":"run","hart":<n>,"pc":<int|hex|"elf-entry"|"mepc"|"reg:<name>">,'
    '"priv":"M"|"S"|"U","regs":{"t0":"reg:t1"}}\n'
    '  {"op":"park","hart":<n>}   {"op":"sysreg","csr":"<name>","rw":"r"|"w","value":<int>}\n'
    '  {"op":"route","vec":<n>,"target":"port"|"direct","pc":<int>}   {"op":"tick","period_us":<n>}\n'
    'Register values from the frozen context may be named as "reg:t1" or {"from_reg":"t1"}. '
    'Output the JSON array and nothing else.'
)

WANT_LAYOUT = (
    'A JSON object:\n'
    '{"jobs":{"<name>":{"harts":[<ids>],"priority":"<word>","may_wait":<bool>,"note":"..."}},\n'
    ' "channels":{"<name>":{"irreversibility":"revocable"|"rollback-safe"|"compensable"'
    '|"irreversible","commit_path":"mind"|"reflex:<name>"|"none"}},\n'
    ' "install":[{"recipe":"<name>","why":"..."}],\n'
    ' "reserved":[<hart ids>],\n'
    ' "rationale":"..."}\n'
    'Every hart must appear exactly once across jobs and reserved. Output the JSON and nothing else.'
)


def _as_plan(obj) -> list[dict]:
    if isinstance(obj, list):
        return [o for o in obj if isinstance(o, dict)]
    if isinstance(obj, dict) and isinstance(obj.get("plan"), list):
        return [o for o in obj["plan"] if isinstance(o, dict)]
    return []


def _looks_like_plan(obj) -> bool:
    return isinstance(obj, dict) and ("jobs" in obj or "plan" in obj)


def _absorb_usage(cost: dict, envelope: dict) -> None:
    usage = envelope.get("usage") or {}
    # Provider envelopes increasingly split prompt tokens into uncached,
    # cache-creation, and cache-read buckets. Keeping only `input_tokens` can
    # report a two-token prompt beside a nontrivial bill. Preserve every scalar
    # token counter so reports can reconstruct the actual total and new cache
    # categories do not disappear silently.
    for key, value in usage.items():
        if (
            key.endswith("_tokens")
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
        ):
            cost[key] = cost.get(key, 0) + int(value)
    if "total_cost_usd" in envelope:
        cost["usd"] = round(cost.get("usd", 0.0) + float(envelope["total_cost_usd"]), 6)


def _last_json(text: str):
    """Find the last balanced *top-level* JSON value in a stream of prose.

    "Top-level" is the part that was wrong at first. An earlier version scanned
    every `{` independently and kept whichever parsed with the greatest start
    offset — which for `{"jobs": {"a": {}}}` is the innermost `{}`. A model that
    answered with a nested plan had it silently replaced by an empty object, and the
    arm scored zero for a reason that had nothing to do with its judgment.

    So: scan left to right, and when a value parses, skip past its end before
    looking again. Nested values are then never candidates, and "last" means the
    last thing the model actually said.
    """
    best = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch not in "{[":
            i += 1
            continue
        closer = "}" if ch == "{" else "]"
        depth = 0
        in_str = False
        esc = False
        end = -1
        for j in range(i, n):
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
                continue
            if c == '"':
                in_str = True
            elif c == ch:
                depth += 1
            elif c == closer:
                depth -= 1
                if depth == 0:
                    end = j
                    break
        if end < 0:
            i += 1
            continue
        try:
            best = json.loads(text[i : end + 1])
            i = end + 1  # skip the whole value: its innards are not candidates
        except json.JSONDecodeError:
            i += 1
    return best


#: How much memory a mind arm may be handed around the faulting instruction.
#: `planner0:decode` reaches 3/3 on T2 by calling `ctx.peek(epc, 4)`; an arm that
#: cannot see memory is being asked a different, harder question, and comparing
#: the two would measure the harness rather than the arms.
MIND_PEEK_WINDOW = 64


def _jsonable(ctx):
    if is_dataclass(ctx):
        d = asdict(ctx)
    elif isinstance(ctx, dict):
        d = dict(ctx)
    else:
        d = {k: v for k, v in vars(ctx).items() if not k.startswith("_")}

    # A subprocess cannot be handed a callable, so `peek` was silently dropped and
    # a live mind arm received only {elf_path, hello, trap} — no memory access at
    # all, while the scripted arm it is compared against decodes the faulting
    # instruction. That is not a fair comparison, it is a rigged one.
    #
    # So the window around the fault is resolved *here* and passed as data.
    peek = d.pop("peek", None)
    out = {k: v for k, v in d.items() if not callable(v)}
    if callable(peek):
        trap = d.get("trap") or {}
        epc = trap.get("epc")
        if isinstance(epc, int) and epc:
            lo = max(0, epc - MIND_PEEK_WINDOW // 2)
            try:
                out["memory_around_epc"] = {
                    "addr": lo,
                    "hex": bytes(peek(lo, MIND_PEEK_WINDOW)).hex(),
                    "note": ("the bytes around mepc, so this arm can decode the "
                             "faulting instruction the way a scripted arm can"),
                }
            except Exception:  # noqa: BLE001 - a fault here is not the arm's problem
                pass
    return out
