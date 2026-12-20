"""Check the per-hart stack budget of POSITRON's two linked RV64 release images.

This is a build check for the pinned compiler, not a general disassembler.
Review the assumptions in gate/README.md when its code generation changes.
"""

import argparse
import json
import re
import subprocess
from collections import Counter, defaultdict
from functools import cache
from hashlib import sha256
from pathlib import Path

from harness.elf import ElfImage
from harness.protocol.schema import MAX_BODY, SNAPSHOT_LEN

ROOT = Path(__file__).resolve().parents[1]
PARK = "gate::harts::park_loop"
PARKED = "gate::harts::parked"
PANIC = "__rustc::rust_begin_unwind"
SEND = "gate::port::send"
BOUNDS = "core::slice::index::slice_index_fail"
TRAP = "__trap_stub"
# LLVM lowers match arms to local branches through tables of labels. Reject
# any change to the inventory until the new transfers have been reviewed.
TABLES = {
    "gate::csr::read": [5, 11, 5, 27],
    "gate::csr::write_raw": [5, 11, 5, 27],
    "gate::port::service": [7, 5, 8],
    "gate::harts::sysreg": [7],
    "<gate::verbs::Board as gate::shared::Machine>::run": [8, 5],
    "<gate::verbs::Board as gate::shared::Machine>::write": [8, 8],
}
SWITCHES = {name: len(sizes) for name, sizes in TABLES.items()}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def disassemble(path):
    lib = subprocess.check_output(["rustc", "--print", "target-libdir"], text=True)
    tool = Path(lib.strip()).parent / "bin/llvm-objdump"
    return subprocess.check_output(
        [tool, "-d", "--demangle", "--no-show-raw-insn", "--no-print-imm-hex", path],
        text=True,
    )


def functions(text):
    """Keep the PC for branch checks. Local labels belong to their function."""
    code = {}
    name = None
    for line in text.splitlines():
        if label := re.fullmatch(r"[0-9a-f]+ <([^.].*)>:", line):
            name = label[1]
            require(name not in code, f"Ambiguous function {name}")
            code[name] = []
        elif match := re.fullmatch(r"([0-9a-f]+):\s+(.*)", line):
            op = " ".join(match[2].split())
            require(name and "<unknown>" not in op and not op.startswith("."), line)
            code[name].append((int(match[1], 16), op))
        elif name and line.strip() and not re.fullmatch(r"[0-9a-f]+ <\..*>:", line):
            raise ValueError(f"Unrecognised disassembly: {line}")
    require(
        code and next(iter(code)) == "_start" and all(code.values()),
        "Missing function body",
    )
    return code


def local_tables(name, image, code):
    """Read the linked .LJTI labels. Lengths follow the pinned switch lowering."""
    tables = dict(TABLES)
    if name == "gate-beaglev-fire":
        tables["gate::csr::read"] = [5, 11, 5, 8]
    starts = sorted(v for k, v in image.symbols.items() if k.startswith(".LJTI"))
    base, data = image.flat()
    spans = [(owner, n) for owner, lengths in tables.items() for n in lengths]
    end = base
    for pc, (owner, length) in zip(starts, spans, strict=True):
        body = code[owner]
        last = max(addr for addr, op in body if op.startswith("jr ") and "<" not in op)
        frame = next((addr for addr, op in body if op.startswith("addi sp, sp, -")), 0)
        inside = {addr for addr, _ in body if not addr <= frame <= last}
        require(pc >= end and pc % 8 == 0, f"Unexpected switch layout in {owner}")
        end = pc + length * 8
        require(end <= base + len(data), "Truncated switch")
        for i in range(pc - base, end - base, 8):
            target = int.from_bytes(data[i : i + 8], "little")
            require(target in inside, f"Review switch target in {owner}")
    return tables


def reset_stack(code, symbols):
    """Check the value actually loaded for the slot stride and stack top."""
    body = code["_start"]
    (i,) = [i for i, (_, op) in enumerate(body) if op.startswith("auipc sp, ")]
    pc, high = body[i]
    ops = [op for _, op in body[i + 1 : i + 6]]
    require(
        ops[0].startswith("addi sp, sp, ")
        and ops[1].startswith("lui t1, ")
        and ops[2:] == ["mv t1, t1", "mul t1, a0, t1", "sub sp, sp, t1"],
        "Unexpected reset stack calculation",
    )
    top = pc + 4096 * int(high.split(", ")[1]) + int(ops[0].split(", ")[2])
    stride = 4096 * int(ops[1].split(", ")[1])
    require(
        top == symbols["__stack_top"]
        and stride == symbols["STACK_SIZE"]
        and top - symbols["__stack_bottom"] == stride * symbols["MAX_HARTS"],
        "Stack slots disagree with the linker",
    )
    return stride


def panic_diagnostic(code):
    """The panic path itself calls send. Check why it cannot recurse."""
    n = 32 + SNAPSHOT_LEN
    ops = [op for _, op in code[PANIC]]
    (i,) = [i for i, op in enumerate(ops) if op.endswith(f"<{SEND}>")]
    require(
        n <= MAX_BODY == 4096
        and ops[i - 3 : i - 1] == [f"li a3, {n}", "li a2, 0"]
        and ops[i - 1].startswith("auipc ra, "),
        "Changed panic diagnostic length",
    )
    send = code[SEND]
    ops = [op for _, op in send]
    # send branches to its sole slice failure when length >= 4097.
    require(
        ops[5:8] == ["mv s2, a3", "lui a3, 1", "addi a3, a3, 1"]
        and ops[8].startswith(f"bgeu s2, a3, {send[-5][0]:#x} ")
        and ops[-6:-2] == ["ret", "lui a2, 1", "li a0, 0", "mv a1, s2"]
        and ops[-1].endswith(f"<{BOUNDS}>")
        and sum(op.endswith(f"<{BOUNDS}>") for op in ops) == 1,
        "Review diagnostic sender bounds",
    )


def inventory(code):
    """Charge a whole function's frame across every outgoing call, even a tail call."""
    edges = defaultdict(set)
    frames = Counter()
    switches = Counter()
    resets = []
    special = defaultdict(list)
    for name, body in code.items():
        start, end = body[0][0], body[-1][0]
        frame = None
        for i, (pc, op) in enumerate(body):
            if re.match(r"\S+ sp(?:,|$)", op):
                if name == "_start":
                    special[name].append(op.split()[0])
                elif m := re.fullmatch(r"addi sp, sp, (-?\d+)", op):
                    size = -int(m[1])
                    if size > 0:
                        require(
                            frame is None and size % 16 == 0, f"Review frame {name}"
                        )
                        frames[name], frame = size, pc
                elif name == PARK and op == "mv sp, a1":
                    resets.append((name, i))
                elif name in (TRAP, "__trap_return"):
                    special[name].append(op)
                else:
                    raise ValueError(f"Unexpected stack change in {name}: {op}")
            if op.startswith(("jalr ", "jr ")):
                if "<" in op:
                    target = op.split("<", 1)[1][:-1]
                    require(target in code, f"Unresolved transfer in {name}")
                    edges[name].add(target)
                else:
                    require(op.startswith("jr "), f"Unresolved call in {name}")
                    register = op.split()[1]
                    load = i - 1 if not body[i - 1][1].startswith("li ") else i - 2
                    require(
                        load > 0
                        and body[load - 1][1].startswith("add ")
                        and body[load][1].startswith(f"ld {register}, 0("),
                        f"Review indirect jump in {name}",
                    )
                    switches[name] += 1
            elif op.startswith(("j ", "b")):
                match = re.search(r"(0x[0-9a-f]+) <(.+)>$", op)
                require(match, f"Unresolved branch in {name}")
                dest = int(match[1], 16)
                if start <= dest <= end:
                    require(
                        not frame or not dest <= frame <= pc,
                        f"Repeated frame in {name}",
                    )
                elif name == PARK and match[2] == PARKED:
                    require(resets == [(name, i - 1)], "Park retained the old stack")
                    resets.append((name, i))
                else:
                    require(match[2] in code, f"Unresolved target in {name}")
                    edges[name].add(match[2])
            elif op.startswith("jal "):
                raise ValueError(f"Review direct call in {name}")
    require(len(resets) == 2 and switches == SWITCHES, "Review park or jump tables")
    require(
        special
        == {
            "_start": ["auipc", "addi", "sub"],
            TRAP: ["sd sp, 16(t3)", "ld sp, 328(t0)"],
            "__trap_return": ["ld sp, 16(t3)"],
        },
        "Review stack setup and trap entry",
    )
    require(edges[TRAP] == {"trap_rust"}, "Review trap entry")
    return frames, edges


def depths(names, frames, edges):
    active = set()

    @cache
    def longest(name, diagnostic=False):
        key = (name, diagnostic)
        require(key not in active, f"Repeated live frame {name}")
        active.add(key)
        children = [
            longest(child, name == PANIC and child == SEND)
            for child in edges[name]
            if not (diagnostic and child == BOUNDS)
        ]
        depth, path = max(children, default=(0, []))
        active.remove(key)
        return depth + frames[name], [name, *path]

    outer = max(longest(name) for name in names)
    # A synchronous gate-copy fixup can nest on the current M stack.
    # Charge even the full trap path instead of relying on its early return.
    return outer, longest(TRAP)


def budget(size, frames, edges):
    require(
        type(size) is int
        and size > 0
        and frames
        and frames.keys() == edges.keys()
        and all(type(n) is int and n >= 0 and n % 16 == 0 for n in frames.values())
        and all(child in frames for targets in edges.values() for child in targets)
        and {PARK, PARKED, TRAP, PANIC, SEND, BOUNDS} <= frames.keys(),
        "Incomplete frame inventory",
    )
    (ordinary, path1), (nested, path2) = depths(frames, frames, edges)
    require(ordinary + nested < size, f"Need up to {ordinary + nested} bytes in {size}")
    return {
        "outer": {"bytes": ordinary, "path": path1},
        "nested": {"bytes": nested, "path": path2},
        "budget_used": ordinary + nested,
        "remaining": size - ordinary - nested,
    }


def measure(name):
    path = ROOT / "build/gate" / f"{name}.elf"
    image = ElfImage.from_file(path)
    code = functions(disassemble(path))
    size = reset_stack(code, image.symbols)
    panic_diagnostic(code)
    sizes, transfers = inventory(code)
    frames = {n: sizes[n] for n in sorted(code)}
    edges = {n: sorted(transfers[n]) for n in sorted(code)}
    return {
        "elf_sha256": sha256(path.read_bytes()).hexdigest(),
        "per_hart": size,
        "local_table_lengths": local_tables(name, image, code),
        "frames": frames,
        "edges": edges,
        **budget(size, frames, edges),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    results = {name: measure(name) for name in ("gate", "gate-beaglev-fire")}
    for name, row in results.items():
        print(
            f"{name} {row['budget_used']}/{row['per_hart']} bytes, {row['remaining']} spare"
        )
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        with args.record.open("x") as out:
            print(json.dumps(results, indent=2), file=out)


if __name__ == "__main__":
    main()
