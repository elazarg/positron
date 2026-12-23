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

Count each resident binary independently. The default RV64 gate is Rust,
assembly and its linker script. Use --root gate/x86 for per-image EFI totals,
including the loader, C headers, display, assembly and embedded user tests.
Exclude comments, blank lines and Rust test-only code. Files of any other
kind are not counted.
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

# The x86-touch build is the first x86 transition experiment. Only the
# release verifier, RAM bank switch and signed removable release reader
# receive the Stage II allowance. Count the radio and runtime in full.
TRANSITION = ("touch/transition.h", "touch/drive.c", "touch/release.h", "touch/verify.h")

RUST_EXT = (".rs",)
C_EXT = (".c", ".h")
ASM_EXT = (".s", ".S", ".asm")
#: Linker scripts decide where the gate sits and how much it reserves. They
#: ship with the binary's layout even though no instruction comes from them.
LD_EXT = (".ld", ".lds")

_RAW = re.compile(r'[bc]?r(#*)"')
_CHAR = re.compile(r"'(?:\\.[^']*|[^'\\])'")
_ATTRIBUTE = re.compile(r"#\[cfg\(test\)\]")
_DIRECTIVE = re.compile(r"#\s*(?:include|define|undef|if|ifdef|ifndef|elif|else|endif|"
                        r"error|warning|pragma|line)\b")


def _lex(text: str, *, rust: bool, line_comments: bool = True):
    """Yield (code, bare) for each source line that has any code on it.

    `code` is the line without comments. `bare` also drops the contents of
    string and character literals, so braces and attributes are only ever
    looked for in code. A literal is skipped as one unit, which is what keeps a
    quoted comment opener or brace from changing what the following lines mean.

    Rust nests block comments, has raw strings and lets a string run across
    lines. C does none of those. An unterminated C string ends with its line,
    so one stray quote cannot hide the comments after it.
    """
    depth = 0      # block comment nesting
    closer = ""    # non-empty inside a string: the text that ends it
    for line in text.splitlines():
        code: list[str] = []
        bare: list[str] = []
        i, n = 0, len(line)
        while i < n:
            if depth:
                if line.startswith("*/", i):
                    depth -= 1
                    i += 2
                elif rust and line.startswith("/*", i):
                    depth += 1
                    i += 2
                else:
                    i += 1
            elif closer:
                if closer == '"' and line[i] == "\\":
                    code.append(line[i:i+2])
                    i += 2
                elif line.startswith(closer, i):
                    code.append(closer)
                    bare.append('"')
                    i += len(closer)
                    closer = ""
                else:
                    code.append(line[i])
                    i += 1
            elif line_comments and line.startswith("//", i):
                break
            elif line.startswith("/*", i):
                depth = 1
                i += 2
            elif line[i] == '"':
                closer = '"'
                code.append('"')
                bare.append('"')
                i += 1
            elif line[i] == "'":
                literal = _CHAR.match(line, i)
                if literal:                      # otherwise a lifetime or a label
                    code.append(literal.group())
                    bare.append("''")
                    i = literal.end()
                else:
                    code.append("'")
                    bare.append("'")
                    i += 1
            else:
                raw = None
                if rust and line[i] in "bcr" and not (i and (line[i-1].isalnum() or line[i-1] == "_")):
                    raw = _RAW.match(line, i)
                if raw:
                    closer = '"' + raw.group(1)
                    code.append(raw.group())
                    bare.append('"')
                    i = raw.end()
                else:
                    code.append(line[i])
                    bare.append(line[i])
                    i += 1
        if closer and not rust and not line.endswith("\\"):
            closer = ""
        stripped = "".join(code).strip()
        if stripped:
            # A line made only of string contents still ships.
            yield stripped, "".join(bare).strip() or '"'


def _item(bare: str) -> str:
    """What follows any leading attributes. Empty when the line holds only attributes."""
    while bare.startswith("#"):
        level = 0
        for i, ch in enumerate(bare):
            level += (ch == "[") - (ch == "]")
            if ch == "]" and level == 0:
                bare = bare[i+1:].lstrip()
                break
        else:
            return ""  # the attribute continues on another line
    return bare


def strip_rust(text: str) -> list[str]:
    """Lines of Rust that are actually code: no comments, no blanks, no tests."""
    out: list[str] = []
    in_test_cfg = False
    test_brace_depth = 0
    test_opened = False
    for stripped, bare in _lex(text, rust=True):
        # #[cfg(test)] mod ... { ... } does not ship.
        if not in_test_cfg:
            attribute = _ATTRIBUTE.match(bare)
            if not attribute:
                out.append(stripped)
                continue
            in_test_cfg = True
            test_brace_depth = 0
            test_opened = False
            # The item may follow on the same line: `#[cfg(test)] use x;`.
            # Leaving it unread would spend the attribute on the next line,
            # which ships.
            bare = bare[attribute.end():].lstrip()
        # Skipping a test block is a four-state problem, and every state has
        # to be spelled out, because a state machine that stays armed
        # swallows the rest of the file and under-counts the one budget that
        # fails the build:
        #
        #   * the attribute may be followed by `mod t {` (opens here),
        #   * ... or by a one-line `fn t() {}` (opens and closes here),
        #   * ... or by a brace-less item, `mod tests;`, which never opens at
        #     all and spends the attribute on that line,
        #   * and the closing `}` belongs to the block, so the *next* line is
        #     the first that ships.
        #
        # Braces are counted in `bare`, so one inside a string or character
        # literal neither opens nor closes the block.
        if not test_opened:
            bare = _item(bare)
            if not bare:
                continue  # only attributes so far; the item is still to come
        test_brace_depth += bare.count("{") - bare.count("}")
        if test_opened and test_brace_depth <= 0:
            in_test_cfg = False
        elif test_brace_depth > 0:
            test_opened = True
        else:
            # Opened and closed on this one line, or a brace-less item that is
            # complete on this line. A multi-line brace-less item would leave
            # its continuation counted as shipped — an over-count, which is the
            # safe direction for a budget.
            in_test_cfg = False
    return out


def strip_c(text: str) -> list[str]:
    """Lines of C that are code. Preprocessor lines count; comments and blanks do not."""
    return [code for code, _ in _lex(text, rust=False)]


def strip_ld(text: str) -> list[str]:
    """Lines of a GNU linker script. Only /* */ is a comment there."""
    return [code for code, _ in _lex(text, rust=False, line_comments=False)]


def strip_asm(text: str, preprocessed: bool = False) -> list[str]:
    """Lines of assembly. In a preprocessed `.S` file a directive is not a comment."""
    out = []
    for raw in text.splitlines():
        if preprocessed and _DIRECTIVE.match(raw.lstrip()):
            line = re.sub(r"//.*$", "", raw).strip()
        else:
            line = re.sub(r"(#|//|;).*$", "", raw).strip()
        if line:
            out.append(line)
    return out


def native_lines(units) -> dict[str, int]:
    """Count a named collection of C and assembly inputs, including archived bytes."""
    counts = {}
    for name, data in sorted(units):
        if name in counts:
            raise ValueError(f"Duplicate native source {name}")
        if name.endswith(C_EXT):
            counts[name] = len(strip_c(data.decode()))
        elif name.endswith(ASM_EXT):
            counts[name] = len(strip_asm(data.decode(), preprocessed=name.endswith(".S")))
        else:
            raise ValueError(f"Unexpected native source {name}")
    return counts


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
            if fn.endswith(RUST_EXT):
                counts[rel] = len(strip_rust(text))
            elif fn.endswith(C_EXT):
                counts[rel] = len(strip_c(text))
            elif fn.endswith(ASM_EXT):
                counts[rel] = len(strip_asm(text, preprocessed=fn.endswith(".S")))
            elif fn.endswith(LD_EXT):
                counts[rel] = len(strip_ld(text))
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
    images = {}
    station = None
    combined = 0
    if os.path.realpath(args.root) == os.path.join(REPO, "gate", "x86"):
        # Different binaries share sources. Account for all reachable
        # translation units and included headers in each binary separately.
        if not __package__:
            sys.path.insert(0, REPO)
        from bench.hid import acpi, pad, route
        from tools import build_x86, portable
        from tools.boot_cycle import build as boot_cycle

        images["I2C touchpad VM"] = max(pad.size(pad.sources(name)) for name in pad.PROFILES)
        images["I2C pointer driver"] = pad.size(route.sources())
        images["I2C platform VM"] = max(pad.size(route.sources(name)) for name in pad.PROFILES)
        images["ACPI touchpad VM"] = max(pad.size(acpi.sources(key)) for key in acpi.MODELS)
        package = portable.footprint(portable.inputs())
        images["portable"] = package["workspace"]
        images["portable USB mouse"] = package["mouse"]
        images["portable kit (distinct)"] = package["distinct"]
        images["optional native dashboard launcher"] = boot_cycle.driver_lines()
        for name, files in (("x86-uefi", build_x86.sources()),
                            ("x86-display", build_x86.sources(display=True)),
                            ("x86-link", build_x86.sources(link=True)),
                            ("x86-ble", build_x86.sources(ble=True)),
                            ("x86-touch", build_x86.sources(touch=True))):
            images[name] = sum(counts[os.path.normpath(os.path.join("gate", "x86", f))] for f in files
                               if f not in TRANSITION)
        combined = images["x86-touch"] + sum(counts[os.path.normpath(f"gate/x86/{f}")] for f in TRANSITION)
        images["x86-touch base"] = images.pop("x86-touch")
        if args.stage == "stage2":
            from tools import touch_desktop, touch_observer, touch_startup

            station = touch_startup.line_inventory()
            images["x86-dashboard boot"] = station["total"]
            images["x86-desktop boot"] = touch_desktop.line_count()["total"]
            images["x86-laptop boot"] = touch_desktop.line_count(
                managed=True, with_portable=True
            )["total"]
            images["x86-touch + transition"] = combined
            runtime = set(touch_observer.observer_sources()) | set(touch_desktop.EXTRA)
            images["x86-touch + observer"] = combined + sum(
                counts[os.path.normpath(f"gate/x86/{f}")]
                for f in runtime.difference(build_x86.sources(touch=True))
            )
            # Charge the complete hand-encoded mouse source, including its
            # comments and relative-branch writer, to this separate release.
            with open(os.path.join(REPO, "tools", "mouse_bytes.py"), encoding="utf-8") as mouse:
                images["x86-touch + mouse"] = images["x86-touch + observer"] + sum(1 for _ in mouse)
    total = max(images.values()) if images else sum(counts.values())
    ok = total <= budget and combined <= BUDGETS["stage2"]

    if args.json:
        report = {"total": total, "budget": budget, "ok": ok, "files": counts}
        if images:
            report["images"] = images
            report["transition_total"] = combined
        if station:
            report["dashboard_sources"] = station
        json.dump(report,
                  sys.stdout, indent=2, sort_keys=True)
        print()
    else:
        width = max((len(f) for f in counts), default=20)
        for f in sorted(counts, key=lambda k: -counts[k]):
            print(f"  {f:<{width}}  {counts[f]:5d}")
        print(f"  {'':<{width}}  {'-' * 5}")
        verdict = "OK" if ok else "OVER BUDGET"
        for name, lines in images.items():
            print(f"  {name:<{width}}  {lines:5d}")
        if combined and args.stage != "stage2":
            print(f"  {'x86-touch with transition':<{width}}  {combined:5d} / {BUDGETS['stage2']}")
        label = "largest in stage" if images else "gate total"
        print(f"  {label:<{width}}  {total:5d} / {budget}  {verdict}")
        if not ok:
            print()
            print("  The budget is a design constraint (DESIGN.md §2), and going over it is a")
            print("  falsification-#1 data point (§13.1). Move the excess into a recipe, or")
            print("  record why the gate genuinely needed to grow — do not raise the number.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
