"""`mx` — the operator's console.

DESIGN.md §1 says the mind may be "a single model, a society of specialized
agents, or (as the degenerate case that proves the interface honest) a human at
a console". This is that console. If a person can bring a machine up through
these commands, the port protocol is honest; if it needs a model to be usable,
something has leaked into the interface that should not be there.

The verb REPL exposes the Stage-I eight plus Stage-II's four transition verbs,
and nothing that composes them. There is
deliberately no `load` command: parsing an ELF and poking its segments is the
mind's work (DESIGN.md §8 step 4), and a console that did it for you would be
the first millimetre of an operating system.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from typing import Any, Iterable, Sequence

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from harness import ingest  # noqa: E402
from harness.become import WorldDescriptor  # noqa: E402
from harness.protocol.schema import Priv  # noqa: E402
from harness.verbs.api import Event, Rig, RigClosed, RouteTarget, VerbError  # noqa: E402


# --------------------------------------------------------------------------
# a session: a machine, and the transcript of everything done to it
# --------------------------------------------------------------------------


class Session:
    def __init__(self, backend: str = "puppet", transcript: str | None = None,
                 workdir: str | None = None, **over):
        from harness.rig.factory import open_rig
        from harness.transcript.writer import Transcript
        from harness.verbs.transcribe import TranscribingRig

        self.workdir = workdir or os.path.join(REPO, "run", time.strftime("%Y%m%d-%H%M%S"))
        os.makedirs(self.workdir, exist_ok=True)
        self.path = transcript or os.path.join(self.workdir, "transcript.jsonl")
        raw = open_rig(backend, workdir=self.workdir, **over)
        self.transcript = Transcript(self.path, meta={"backend": raw.name,
                                                      "capabilities": sorted(raw.capabilities)})
        self.rig: Rig = TranscribingRig(raw, self.transcript)
        self.raw = raw

    def close(self) -> None:
        try:
            self.rig.close()
        finally:
            self.transcript.close()

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def cmd_test(args) -> int:
    env = dict(os.environ)
    if args.no_qemu:
        env["MAXWELL_NO_QEMU"] = "1"
    argv = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."]
    if args.pattern:
        argv += ["-k", args.pattern]
    if args.verbose:
        argv += ["-v"]
    return subprocess.call(argv, cwd=REPO, env=env)


def cmd_build(args) -> int:
    argv = [
        sys.executable,
        os.path.join(REPO, "tools", "build.py"),
        "--platform",
        args.platform,
    ] + list(args.targets)
    return subprocess.call(argv, cwd=REPO)


def cmd_kloc(args) -> int:
    from tools import kloc  # type: ignore

    return kloc.main(["--stage", args.stage] + (["--json"] if args.json else []))


def cmd_hello(args) -> int:
    with Session(args.backend, workdir=args.workdir, **_over(args)) as s:
        h = s.rig.hello()
        print(f"backend      {h.backend}")
        print(f"harts        {h.nharts} (boot hart {h.boot_hart})")
        print(f"gate range   0x{h.gate_start:x} + 0x{h.gate_len:x}")
        print(f"device tree  0x{h.dtb_addr:x} ({h.dtb_len or 'length unknown to the gate'})")
        print(f"watchdog     {h.tick_us or 'none'} us")
        print(f"verbs        {', '.join(sorted(s.raw.capabilities))}")
        if getattr(s.raw, "describe", None):
            print()
            print(s.raw.describe())
        dtb = getattr(s.raw, "dtb", None)
        if dtb is not None and args.dtb:
            print()
            print(json.dumps(dtb.summary(), indent=2))
        print()
        print(f"transcript   {s.path}")
    return 0


def cmd_console(args) -> int:
    with Session(args.backend, workdir=args.workdir, **_over(args)) as s:
        s.rig.hello()
        repl = Repl(s)
        if args.script:
            with open(args.script, "r", encoding="utf-8") as f:
                return repl.run(f)
        if args.command:
            return repl.run(iter(args.command))
        if sys.stdin.isatty():
            print(BANNER.format(backend=s.raw.name, transcript=s.path))
        return repl.run(_prompt_lines() if sys.stdin.isatty() else sys.stdin)
    return 0


def cmd_mcp(args) -> int:
    from harness.mcp.server import PortServer

    with Session(args.backend, workdir=args.workdir, **_over(args)) as s:
        s.rig.hello()
        PortServer(s.rig).serve()
    return 0


def cmd_replay(args) -> int:
    from harness.rig.factory import open_rig
    from harness.transcript.replay import replay

    rig = None
    try:
        if args.rig != "none":
            rig = open_rig(args.rig, workdir=args.workdir)
        result = replay(args.transcript, rig, strict=not args.loose)
    finally:
        if rig is not None:
            rig.close()
    print(result.detail)
    print(f"{'OK' if result.ok else 'DIVERGED'}: {result.compared} operations compared")
    return 0 if result.ok else 1


def cmd_diff(args) -> int:
    from harness.transcript.differ import diff

    lines = diff(args.a, args.b)
    for line in lines:
        print(line)
    return 0


def cmd_notes(args) -> int:
    from harness.notes import Ledger, check_against_transcript
    from harness.transcript.record import read_jsonl

    led = Ledger.load(args.ledger)
    problems = led.audit()
    if args.transcript:
        problems += check_against_transcript(led, read_jsonl(args.transcript))
    print(f"machine      {led.machine}")
    print(f"resources    {len(led.resources)} declared, "
          f"{sum(1 for r in led.resources.values() if r.owner)} owned")
    print(f"channels     {', '.join(f'{c.name}({c.irreversibility.value})' for c in led.channels.values()) or 'none'}")
    print(f"obligations  {len(led.obligations)}")
    print(f"inventory    {{{', '.join(led.inventory())}}}")
    print()
    if problems:
        print(f"{len(problems)} problem(s):")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("notes are consistent")
    return 0


def cmd_inventory(args) -> int:
    from tools.inventory import inventory_from_transcript  # type: ignore

    inv = inventory_from_transcript(args.transcript)
    if getattr(args, "brief", False):
        print("{" + ", ".join(inv["inventory"]) + "}")
    else:
        print(json.dumps(inv, indent=2, sort_keys=True))
    return 0


def cmd_demo(args) -> int:
    mod = {"m0": "bench.demo_m0", "m1": "bench.demo_m1"}.get(args.which)
    if mod is None:
        print(f"no such demo: {args.which}", file=sys.stderr)
        return 2
    return subprocess.call([sys.executable, "-m", mod] + list(args.rest), cwd=REPO)


def cmd_bench(args) -> int:
    module = {
        "judgment": "bench.judgment.run",
        "transition": "bench.m5_transition",
        "metal-preflight": "bench.m6_preflight",
        "metal-iopmp": "bench.m6_iopmp_roundtrip",
    }.get(args.which)
    if module is None:
        print(f"no such benchmark: {args.which}", file=sys.stderr)
        return 2
    return subprocess.call(
        [sys.executable, "-m", module] + list(args.rest), cwd=REPO
    )


# --------------------------------------------------------------------------
# the verb REPL
# --------------------------------------------------------------------------

BANNER = """maxwell console — you are the operator of this machine.

backend: {backend}
transcript: {transcript}

The twelve verbs: peek poke regs run park route tick sysreg prepare activate ack finalize
Also: hello, events [timeout], serial, dtb, describe, reset, help, quit

Nothing here composes verbs for you. Loading a program means peeking its ELF
yourself and poking the segments — there is no loader, and that is the point.
"""

HELP = """peek  <addr> <len>              read physical memory / MMIO
poke  <addr> <hex|@file>        write physical memory / MMIO
regs  <hart>                    register file of a parked/frozen hart
run   <hart> <pc> [priv=S] [a0=..] [sp=..]   unpark a hart into that state
park  <hart>                    force a hart back and show its state
route <vec> port|<pc> [priv]    bind a trap/IRQ vector
tick  <period_us>               adjust the sovereignty watchdog
sysreg <name|num> [value]       privileged register access
prepare                         allocate successor generation + capability
activate <cap> <json|@file>     enter a v1 descriptor provisionally
ack <generation>                end the rollback window
finalize <generation>           release the predecessor

hello                           the machine as it was at power-on
events [timeout]                drain machine -> mind events
serial                          everything the machine has printed
dtb [path]                      the parsed device tree (the mind's own parser)
describe                        what this backend can and cannot do
reset                           power-cycle back to hello
"""


def _prompt_lines() -> Iterable[str]:
    while True:
        try:
            yield input("mx> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return


class Repl:
    def __init__(self, session: Session):
        self.s = session
        self.rig = session.rig

    def run(self, lines: Iterable[str]) -> int:
        rc = 0
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line in ("quit", "exit", "q"):
                break
            try:
                out = self.dispatch(shlex.split(line))
                if out:
                    print(out)
            except VerbError as exc:
                print(f"REFUSED ({exc.reason.name.lower()}): {exc}")
                rc = 1
            except Exception as exc:  # noqa: BLE001
                print(f"{type(exc).__name__}: {exc}")
                rc = 1
        return rc

    def dispatch(self, argv: Sequence[str]) -> str:
        if not argv:
            return ""
        verb, rest = argv[0], argv[1:]
        fn = getattr(self, f"do_{verb}", None)
        if fn is None:
            return f"unknown: {verb} (try 'help')"
        return fn(*rest)

    # -- the verbs ---------------------------------------------------------

    def do_peek(self, addr: str, length: str = "16") -> str:
        at = _i(addr)
        data = self.rig.peek_chunked(at, _i(length))
        # Through the envelope, exactly as the MCP path does.  A human reading a
        # console is no less a target than a model reading a tool result: the bytes
        # may have been written by a workload that would like to be the operator.
        return ingest.SESSION.hexdump(
            data, ingest.Provenance("peek", at, len(data)), base=at)

    def do_poke(self, addr: str, data: str) -> str:
        raw = _payload(data)
        self.rig.poke_chunked(_i(addr), raw)
        return f"poked {len(raw)} bytes at 0x{_i(addr):x}"

    def do_regs(self, hart: str = "0") -> str:
        return fmt_snapshot(self.rig.regs(_i(hart)))

    def do_run(self, hart: str, pc: str, *kv: str) -> str:
        priv = Priv.S
        regs: dict[str, int] = {}
        for item in kv:
            k, _, v = item.partition("=")
            if k == "priv":
                priv = Priv[v.upper()]
            else:
                regs[k] = _i(v)
        self.rig.run(_i(hart), _i(pc), regs, priv)
        return f"hart {hart} running at 0x{_i(pc):x} in {priv.name}-mode"

    def do_park(self, hart: str = "0") -> str:
        return fmt_snapshot(self.rig.park(_i(hart)))

    def do_route(self, vec: str, target: str, priv: str = "S") -> str:
        t = RouteTarget.port() if target == "port" else RouteTarget.direct(_i(target),
                                                                          Priv[priv.upper()])
        self.rig.route(_i(vec), t)
        return f"vector {vec} -> {t.to_json()}"

    def do_tick(self, period_us: str) -> str:
        return f"watchdog period is now {self.rig.tick(_i(period_us))} us"

    def do_sysreg(self, csr: str, value: str | None = None) -> str:
        name: Any = _i(csr) if csr.lstrip("-").isdigit() or csr.startswith("0x") else csr
        got = self.rig.sysreg(name, "w" if value else "r", _i(value) if value else None)
        return f"{csr} = 0x{got:x}"

    def do_prepare(self) -> str:
        return json.dumps(self.rig.prepare().to_json(), sort_keys=True)

    def do_activate(self, capability: str, descriptor: str) -> str:
        if descriptor.startswith("@"):
            with open(descriptor[1:], "r", encoding="utf-8") as handle:
                text = handle.read()
        else:
            text = descriptor
        world = WorldDescriptor.from_json(json.loads(text))
        self.rig.activate(_i(capability), world)
        return f"generation {world.generation} is provisional on hart {world.hart}"

    def do_ack(self, generation: str) -> str:
        value = _i(generation)
        self.rig.ack(value)
        return f"generation {value} acknowledged"

    def do_finalize(self, generation: str) -> str:
        value = _i(generation)
        self.rig.finalize(value)
        return f"generation {value} finalized"

    # -- observation -------------------------------------------------------

    def do_hello(self) -> str:
        h = self.rig.hello()
        return json.dumps(h.to_json(), indent=2)

    def do_events(self, timeout: str = "1.0") -> str:
        evs = self.rig.poll_events(float(timeout))
        return "\n".join(fmt_event(e) for e in evs) if evs else "no events"

    def do_serial(self) -> str:
        try:
            m = getattr(self.s.raw, "machine", None)
        except RigClosed:
            m = None
        if m is None:
            return "(this backend has no serial log)"
        return ingest.SESSION.text(
            m.serial_text(), ingest.Provenance("serial", detail="console log"))

    def do_dtb(self, path: str | None = None) -> str:
        dtb = getattr(self.s.raw, "dtb", None)
        if dtb is None:
            return "(no parsed device tree on this backend)"
        # The device tree came off the machine, so it is data like any other.  On a
        # real board its strings are whatever firmware chose to put there.
        if path:
            node = dtb.node(path)
            body = json.dumps(_node_json(node), indent=2) if node else f"no node {path}"
        else:
            body = json.dumps(dtb.summary(), indent=2)
        return ingest.SESSION.text(
            body, ingest.Provenance("device-tree", detail=path or "summary"))

    def do_describe(self) -> str:
        d = getattr(self.s.raw, "describe", None)
        return d() if d else f"{self.s.raw.name}: {', '.join(sorted(self.s.raw.capabilities))}"

    def do_reset(self) -> str:
        self.rig.reset()
        return "machine reset"

    def do_help(self) -> str:
        return HELP


# --------------------------------------------------------------------------
# formatting helpers
# --------------------------------------------------------------------------


def _i(text: str | int) -> int:
    if isinstance(text, int):
        return text
    return int(str(text).replace("_", ""), 0)


def _payload(text: str) -> bytes:
    if text.startswith("@"):
        with open(text[1:], "rb") as f:
            return f.read()
    clean = "".join(text.split()).removeprefix("0x")
    return bytes.fromhex(clean)


def hexdump(data: bytes, base: int = 0, width: int = 16) -> str:
    lines = []
    for off in range(0, len(data), width):
        chunk = data[off : off + width]
        h = " ".join(f"{b:02x}" for b in chunk)
        a = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{base + off:016x}  {h:<{width * 3 - 1}}  |{a}|")
    return "\n".join(lines) or "(empty)"


def fmt_snapshot(snap) -> str:
    from harness.protocol.schema import XREGS

    out = [f"pc   0x{snap.pc:016x}    priv {snap.priv}"]
    row = []
    for i, name in enumerate(XREGS):
        row.append(f"{name:<4} 0x{snap.x[i]:016x}")
        if len(row) == 3:
            out.append("  ".join(row))
            row = []
    if row:
        out.append("  ".join(row))
    if snap.csrs:
        out.append("  ".join(f"{k}=0x{v:x}" for k, v in snap.csrs.items()))
    return "\n".join(out)


def fmt_event(ev: Event) -> str:
    if ev.name == "trap":
        f = ev.fields
        head = (f"TRAP hart {f.get('hart')}  cause=0x{f.get('cause', 0):x}"
                f" ({f.get('cause_name', '?')})  tval=0x{f.get('tval', 0):x}"
                f"  epc=0x{f.get('epc', 0):x}")
        snap = f.get("snapshot")
        return head + ("\n" + fmt_snapshot(snap) if snap is not None else "")
    if ev.name in ("uart", "console", "serial"):
        return ingest.SESSION.text(
            ev.fields.get("text", ""), ingest.Provenance("serial", detail=ev.name))
    body = ", ".join(f"{k}={v}" for k, v in ev.fields.items() if k != "snapshot")
    return f"{ev.name}: {body}" if body else ev.name


def _node_json(node) -> dict:
    return {
        "path": node.path,
        "props": {k: (v.decode("utf-8", "replace").rstrip("\x00") if _is_text(v) else v.hex())
                  for k, v in node.props.items()},
        "children": [c.name for c in node.children],
    }


def _is_text(v: bytes) -> bool:
    return bool(v) and v.endswith(b"\x00") and all(32 <= b < 127 or b == 0 for b in v)


def _over(args) -> dict:
    over: dict[str, Any] = {}
    if getattr(args, "kernel", None):
        over["kernel"] = args.kernel
    if getattr(args, "harts", None):
        over["harts"] = args.harts
    return over


# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mx", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    def machine_opts(sp):
        sp.add_argument("--backend", default="puppet",
                        help="puppet | gate | serial:path=/dev/tty...,baud=115200")
        sp.add_argument("--kernel", default=None, help="ELF to load at reset")
        sp.add_argument("--harts", type=int, default=None)
        sp.add_argument("--workdir", default=None)
        return sp

    sp = sub.add_parser("test", help="run the test suite")
    sp.add_argument("pattern", nargs="?")
    sp.add_argument("-v", "--verbose", action="store_true")
    sp.add_argument("--no-qemu", action="store_true", help="skip tests that need QEMU")
    sp.set_defaults(func=cmd_test)

    sp = sub.add_parser("build", help="build gate, recipes and workloads")
    sp.add_argument("targets", nargs="*")
    sp.add_argument(
        "--platform",
        default="qemu-virt",
        choices=["qemu-virt", "beaglev-fire"],
        help="gate hardware profile",
    )
    sp.set_defaults(func=cmd_build)

    sp = sub.add_parser("kloc", help="gate size budget")
    sp.add_argument("--stage", default="stage1", choices=["stage1", "stage2"])
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_kloc)

    sp = machine_opts(sub.add_parser("hello", help="power on and report the machine"))
    sp.add_argument("--dtb", action="store_true", help="also print the device tree summary")
    sp.set_defaults(func=cmd_hello)

    sp = machine_opts(sub.add_parser("console", help="drive the machine by hand"))
    sp.add_argument("--script", default=None, help="run verbs from a file")
    sp.add_argument("-c", "--command", action="append", default=[])
    sp.set_defaults(func=cmd_console)

    sp = machine_opts(sub.add_parser("mcp", help="serve the verb set to an agent over MCP"))
    sp.set_defaults(func=cmd_mcp)

    sp = sub.add_parser("replay", help="re-execute a transcript and compare")
    sp.add_argument("transcript")
    sp.add_argument("--rig", default="puppet", help="'none' validates structure only")
    sp.add_argument("--workdir", default=None)
    sp.add_argument("--loose", action="store_true",
                    help="tolerate observation mismatches, never mutation mismatches")
    sp.set_defaults(func=cmd_replay)

    sp = sub.add_parser("diff", help="diff two transcripts")
    sp.add_argument("a")
    sp.add_argument("b")
    sp.set_defaults(func=cmd_diff)

    sp = sub.add_parser("notes", help="audit the operator's ledger")
    sp.add_argument("ledger")
    sp.add_argument("--transcript", default=None)
    sp.set_defaults(func=cmd_notes)

    sp = sub.add_parser("inventory", help="abstraction inventory of a deployment")
    sp.add_argument("transcript")
    sp.add_argument("--brief", action="store_true", help="just the inventory set")
    sp.set_defaults(func=cmd_inventory)

    sp = sub.add_parser("demo", help="milestone demonstrations")
    sp.add_argument("which", choices=["m0", "m1"])
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("bench", help="benchmarks")
    sp.add_argument(
        "which",
        choices=["judgment", "transition", "metal-preflight", "metal-iopmp"],
    )
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_bench)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
