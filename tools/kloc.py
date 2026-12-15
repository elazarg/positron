#!/usr/bin/env python3
"""Gate size budget — the only metric in this project that is allowed to fail a build.

DESIGN.md §2 makes smallness a *binding constraint*, not an aspiration: "the
machine-side trusted base stays small enough to read in a sitting (~2 kloc for
the Stage-I gate)". §13.1 makes gate growth a falsification criterion: if
realistic device and transition support forces policy into the gate, the
architecture is weakened and we are obliged to notice.

So the number is measured, committed, and enforced. When it goes red the answer
is never "raise the budget" — it is either "this belongs in a recipe" or "log a
falsification-#1 data point and say so out loud" (PLAN.md §3 W2).

Count each resident binary independently. The default RV64 gate is Rust and
assembly. Use --root gate/x86 for the standalone x64 EFI probe, including
the loader, C headers, display, assembly and embedded user tests. Exclude
comments, blank lines and Rust test-only code.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Stage I: < 2 kloc.  Stage II adds the transition engine: < 4 kloc total.
#: (DESIGN.md §4, §10.4.)
BUDGETS = {"stage1": 2000, "stage2": 4000}

RUST_EXT = (".rs",)
ASM_EXT = (".s", ".S", ".asm")


def strip_rust(text: str) -> list[str]:
    """Lines of Rust that are actually code: no comments, no blanks, no tests."""
    # Block comments first (Rust nests them; handle the common non-nested case
    # and then a simple depth counter for the rest).
    out: list[str] = []
    depth = 0
    in_test_cfg = False
    test_brace_depth = 0
    test_opened = False
    for raw in text.splitlines():
        line = raw
        # nested /* */ handling
        rebuilt = []
        i = 0
        while i < len(line):
            if depth == 0 and line.startswith("/*", i):
                depth += 1
                i += 2
            elif depth > 0 and line.startswith("/*", i):
                depth += 1
                i += 2
            elif depth > 0 and line.startswith("*/", i):
                depth -= 1
                i += 2
            elif depth == 0:
                rebuilt.append(line[i])
                i += 1
            else:
                i += 1
        line = "".join(rebuilt)
        line = re.sub(r"//.*$", "", line)
        stripped = line.strip()
        if not stripped:
            continue
        # #[cfg(test)] mod ... { ... } does not ship.
        if not in_test_cfg and re.match(r"#\[cfg\(test\)\]", stripped):
            in_test_cfg = True
            test_brace_depth = 0
            test_opened = False
            continue
        if in_test_cfg:
            # Skipping a test block is a four-state problem, and every state has
            # to be spelled out, because a state machine that stays armed
            # swallows the rest of the file and under-counts the one budget that
            # fails the build:
            #
            #   * the attribute line may be followed by `mod t {` (opens here),
            #   * ... or by a one-line `fn t() {}` (opens and closes here),
            #   * ... or by a brace-less item, `mod tests;`, which never opens at
            #     all and spends the attribute on that line,
            #   * and the closing `}` belongs to the block, so the *next* line is
            #     the first that ships.
            test_brace_depth += stripped.count("{") - stripped.count("}")
            if test_opened and test_brace_depth <= 0:
                in_test_cfg = False
            elif test_brace_depth > 0:
                test_opened = True
            elif "{" in stripped:
                in_test_cfg = False  # opened and closed on this one line
            elif not stripped.startswith("#"):
                # No brace anywhere and not another attribute: a brace-less item,
                # complete on this line.  A multi-line brace-less item would leave
                # its continuation counted as shipped — an over-count, which is the
                # safe direction for a budget.
                in_test_cfg = False
            continue
        out.append(stripped)
    return out


def strip_asm(text: str) -> list[str]:
    out = []
    for raw in text.splitlines():
        line = re.sub(r"(#|//|;).*$", "", raw).strip()
        if line:
            out.append(line)
    return out


def count_tree(root: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("target", "build", ".git")]
        if os.path.basename(dirpath) == "gate" and "x86" in dirnames:
            dirnames.remove("x86")  # distinct binary, measured from gate/x86
        for fn in sorted(filenames):
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, REPO)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue
            if fn.endswith(RUST_EXT + (".c", ".h")):
                counts[rel] = len(strip_rust(text))
            elif fn.endswith(ASM_EXT):
                counts[rel] = len(strip_asm(text))
            # Rust files also carry global_asm! blocks; those are already counted
            # as Rust lines, which is the honest reading: they ship.
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.path.join(REPO, "gate"))
    ap.add_argument("--stage", choices=sorted(BUDGETS), default="stage1")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--budget", type=int, default=None)
    args = ap.parse_args(argv)

    budget = args.budget if args.budget is not None else BUDGETS[args.stage]
    counts = count_tree(args.root) if os.path.isdir(args.root) else {}
    total = sum(counts.values())
    ok = total <= budget

    if args.json:
        json.dump({"total": total, "budget": budget, "ok": ok, "files": counts},
                  sys.stdout, indent=2, sort_keys=True)
        print()
    else:
        width = max((len(f) for f in counts), default=20)
        for f in sorted(counts, key=lambda k: -counts[k]):
            print(f"  {f:<{width}}  {counts[f]:5d}")
        print(f"  {'':<{width}}  {'-' * 5}")
        verdict = "OK" if ok else "OVER BUDGET"
        print(f"  {'gate total':<{width}}  {total:5d} / {budget}  {verdict}")
        if not ok:
            print()
            print("  The budget is a design constraint (DESIGN.md §2), and going over it is a")
            print("  falsification-#1 data point (§13.1). Move the excess into a recipe, or")
            print("  record why the gate genuinely needed to grow — do not raise the number.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
