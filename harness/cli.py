"""`positron` — the operator's console.

DESIGN.md §1 says the mind may be "a single model, a society of specialized
agents, or (as the degenerate case that proves the interface honest) a human at
a console". This is that console. If a person can bring a machine up through
these commands, the port protocol is honest; if it needs a model to be usable,
something has leaked into the interface that should not be there.

The shell exposes the primitive verbs and a small set of transparent operator
compositions. `load` and `exec` parse an ELF on the operator side, print the
physical plan, expand it into ordinary `poke`/`peek`/`run` calls, and leave those
calls in the transcript. Convenience belongs above the port; hiding authority
changes below it would be the first millimetre of an operating system.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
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
from harness.elf import ElfImage  # noqa: E402
from harness.protocol import schema  # noqa: E402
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
        with contextlib.ExitStack() as startup:
            self.raw = open_rig(backend, workdir=self.workdir, **over)
            startup.callback(self.raw.close)
            self.transcript = Transcript(self.path, meta={
                "backend": self.raw.name, "capabilities": sorted(self.raw.capabilities)})
            startup.callback(self.transcript.close)
            self.rig: Rig = TranscribingRig(self.raw, self.transcript)
            self.lease = _lease_for(self.raw, self.rig, self.transcript)
            startup.pop_all()

    def close(self) -> None:
        try:
            # Before the rig: the lease's closing note carries the keepalive
            # totals, and it has to reach the transcript while one is open.
            self.lease.close()
        finally:
            try:
                self.rig.close()
            finally:
                self.transcript.close()

    def __enter__(self) -> "Session":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _lease_for(raw: Rig, rig: Rig, transcript):
    """The operator lease an interactive session holds while it waits.

    `positron shell` and `positron mcp` block on their input, and a person or a
    model thinks for longer than the gate's unreachable-operator window. The
    rule, the counting and the transcript notes are `IdleLease`'s; this only
    supplies what it cannot know: how to drain the port through the transcriber
    while nobody is polling, so a long wait neither loses a trap nor grows a
    queue of heartbeats without bound.

    The drain is not housekeeping. In the QEMU workshop an unread port is worse
    than a silent operator: the emulated UART behind the serial socket backs up
    after about a kilobyte, the gate's heartbeat blocks in UART transmit, and
    the gate stops deciding anything, the backstop included. Measured on the
    live gate with nobody reading: 11 to 13 heartbeats arrived in 8 s at the
    default 100 ms period where 80 were due, and 25 in 5 s at 20 ms where 250
    were due. An idle shell that renewed without reading would hold a lease on
    a machine that had stopped.
    """
    from harness.rig.gateport import IdleLease

    requeue = getattr(raw, "requeue_events", None)
    drain = None
    if requeue is not None:
        def drain() -> None:
            # Through `rig`, so every event still reaches the transcript once.
            # Heartbeats are liveness, already recorded; anything else goes back
            # for the operator, who has not seen it yet.
            requeue([event for event in rig.poll_events(0.0) if event.name != "tick"])
    return IdleLease(raw, transcript, drain=drain)


@contextlib.contextmanager
def _waiting(lease):
    """Hold `lease` across a wait, when the session has one."""
    if lease is None:
        yield
        return
    with lease.idle():
        yield


def _lines_under_lease(lines: Iterable[str], lease) -> Iterable[str]:
    """Yield `lines`, holding the lease only while waiting for the next one."""
    source = iter(lines)
    while True:
        with _waiting(lease):
            try:
                line = next(source)
            except StopIteration:
                return
        yield line


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


def cmd_link(args) -> int:
    if args.which == "serve":
        from harness.x86_relay import main
        return main(args.rest) or 0
    from harness.x86_operator import main
    return main([args.which, *args.rest]) or 0


def cmd_dashboard(args) -> int:
    from harness.dashboard.server import serve
    return serve(args)


def cmd_doctor(args) -> int:
    from tools import doctor  # type: ignore

    return doctor.main(["--json"] if args.json else [])


def cmd_test(args) -> int:
    env = dict(os.environ)
    if not args.serial:
        # Three phases: emulator-free modules on every core, emulator classes
        # a few at a time, and the classes that measure host time alone.
        argv = [sys.executable, "-m", "tools.partest"]
        argv += ["--no-qemu"] if args.no_qemu else []
        argv += ["-j", str(args.jobs)] if args.jobs else []
        argv += ["--live-jobs", str(args.live_jobs)] if args.live_jobs else []
        argv += ["--slowest", str(args.slowest)] if args.slowest else []
        argv += ["--keep", args.keep] if args.keep else []
    else:
        if args.no_qemu:
            env["POSITRON_NO_QEMU"] = "1"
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
        # A script or a `-c` list is not somebody thinking: there is no wait
        # between its lines to hold a lease across, and renewing in the gaps
        # would make the transcript's notes depend on thread scheduling.
        if args.script:
            with open(args.script, "r", encoding="utf-8") as f:
                return repl.run(f, wait_under_lease=False)
        if args.command:
            return repl.run(iter(args.command), wait_under_lease=False)
        if sys.stdin.isatty():
            print(BANNER.format(backend=s.raw.name, transcript=s.path))
            print(s.lease.line())
            print()
        return repl.run(_prompt_lines() if sys.stdin.isatty() else sys.stdin)
    return 0


def cmd_mcp(args) -> int:
    from harness.mcp.server import PortServer

    with Session(args.backend, workdir=args.workdir, **_over(args)) as s:
        s.rig.hello()
        PortServer(s.rig, lease=s.lease).serve()
    return 0


def cmd_replay(args) -> int:
    from harness.rig.factory import open_rig
    from harness.transcript.replay import run_cli

    def opener():
        return None if args.rig == "none" else open_rig(args.rig, workdir=args.workdir)

    return run_cli(args.transcript, opener, strict=not args.loose,
                   window=getattr(args, "window", None), blobs=getattr(args, "blobs", None),
                   allow_gaps=getattr(args, "allow_gaps", False))


def cmd_diff(args) -> int:
    # 0 the same, 1 different, 2 not established (a transcript is damaged or
    # unreadable, or a stream exists on one side only). A diff that always
    # exits 0 cannot be used in a script.
    from harness.transcript.differ import run

    return run(args.a, args.b)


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


def cmd_world(args) -> int:
    if args.which == "portable":
        from harness.worlds.portable import main as portable_main

        return portable_main(args.rest)
    if args.which == "native":
        from harness.worlds.native.__main__ import main as native_main

        return native_main(args.rest)
    if args.which == "tab":
        from harness.worlds.tab import main as tab_main

        return tab_main(args.rest)
    mod = {
        "interactive": "harness.worlds.interactive",
        "doom": "harness.worlds.doom",
        "servo": "harness.worlds.servo",
        "unix": "harness.worlds.unix",
        "dos": "harness.worlds.dos",
        "records": "harness.worlds.records",
    }.get(args.which)
    if mod is None:
        print(f"no such world: {args.which}", file=sys.stderr)
        return 2
    return subprocess.call([sys.executable, "-m", mod] + list(args.rest), cwd=REPO)


def cmd_bench(args) -> int:
    module = {
        "judgment": "bench.judgment.run",
        "local-agent": "bench.operator.local_agent",
        "operator-e0": "bench.operator_e0",
        "operator-e3": "bench.operator_e3",
        "operator-e4": "bench.operator_e4",
        "transition": "bench.m5_transition",
        "control-loop": "bench.control_loop",
        "control-handoff": "bench.control_handoff",
        "adaptive-servo": "bench.adaptive_servo",
        "exchange": "bench.exchange",
        "in-play": "bench.operator.in_play",
        "discover": "bench.operator.discover",
        "optimize": "bench.optimize",
        "synthesize": "bench.synthesize",
        "oversight": "bench.oversight",
        "records": "bench.records",
        "rehearse": "bench.operator.rehearse",
        "reflex-lab": "bench.reflex_lab",
        "readback": "bench.readback",
        "keep-radio": "bench.keep_radio",
        "portable": "bench.portable",
        "portable-boot": "bench.portable_boot",
        "federate": "bench.federate",
        "metal-preflight": "bench.m6_preflight",
        "x86-boot": "harness.x86_boot",
        "x86-link": "bench.x86_link",
        "x86-ble": "bench.x86_ble",
        "x86-touch": "bench.x86_touch",
        "x86-world": "bench.x86_world",
        "metal-iopmp": "bench.m6_iopmp_roundtrip",
        "specialization": "bench.specialization.run",
    }.get(args.which)
    if module is None:
        print(f"no such benchmark: {args.which}", file=sys.stderr)
        return 2
    try:
        return subprocess.call(
            [sys.executable, "-m", module] + list(args.rest), cwd=REPO
        )
    except KeyboardInterrupt:
        if args.which != "exchange":
            raise
        return 130


# --------------------------------------------------------------------------
# the verb REPL
# --------------------------------------------------------------------------

BANNER = """POSITRON shell — you are the operator of this machine.

backend: {backend}
transcript: {transcript}

Machine verbs: peek poke regs run park route tick sysreg prepare activate ack finalize
Operator compositions: inspect load exec launch build symbols loaded watch
Also: hello, events [timeout], serial, dtb, describe, lease, reset, help, quit

Compositions are expanded into the primitive transcript. There is still no
loader, process model, or command interpreter resident on the machine.
"""

HELP = """peek  <addr> <len>              read physical memory / MMIO
poke  <addr> <hex|@file>        write physical memory / MMIO
regs  <hart>                    register file of a parked/frozen hart
run   <hart> <pc> [priv=S] [a0=..] [sp=..]   unpark a hart into that state
park  <hart>                    force a hart back and show its state
route <vec> port|<pc> [priv]    bind a trap/IRQ vector
tick  <period_us>               adjust the sovereignty watchdog
sysreg <name|num> [value]       privileged register access
prepare [hart [lifetime_us]]    allocate successor identity; hart may become locally
activate <cap> <json|@file>     enter a v1 descriptor provisionally
ack <generation>                end the rollback window
finalize <generation>           release the predecessor

inspect <elf|name>              show the physical ELF load plan; change nothing
load <elf|name> [noverify]      poke every PT_LOAD byte and read it back
exec <elf|name> [hart=N] [entry=addr|symbol] [priv=S] [reg=value...]
                                load, verify, then enter real code on a parked hart
launch <package> [exec options] build a repository cargo, then exec it
build <package...>              compile operator cargo without touching the machine
symbols <elf|name> [prefix]     list addresses exported by an image
loaded                          images installed during this shell session
watch [hart=N] [timeout=10]     wait for a trap while heartbeats continue

hello                           the machine as it was at power-on
events [timeout]                drain machine -> mind events
serial                          everything the machine has printed
dtb [path]                      the parsed device tree (the mind's own parser)
describe                        what this backend can and cannot do
lease                           who is keeping the machine from parking, and the count
reset                           power-cycle back to hello
"""


def _prompt_lines() -> Iterable[str]:
    while True:
        try:
            yield input("positron> ")
        except (EOFError, KeyboardInterrupt):
            print()
            return


class Repl:
    def __init__(self, session: Session):
        self.s = session
        self.rig = session.rig
        self.lease = getattr(session, "lease", None)
        self.loaded: dict[str, dict[str, Any]] = {}

    def run(self, lines: Iterable[str], *, wait_under_lease: bool = True) -> int:
        rc = 0
        # The wait for the next line is where a human thinks. The lease is held
        # across exactly that, and released before the line is acted on.
        for line in _lines_under_lease(lines, self.lease if wait_under_lease else None):
            alert = self.lease.take_alert() if self.lease is not None else None
            if alert:
                print(alert)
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
                print(exc.report())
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

    def do_run(self, *args: str) -> str:
        hart: str | None = None
        pc: str | None = None
        priv = Priv.S
        regs: dict[str, int] = {}
        for item in args:
            key, separator, value = item.partition("=")
            if not separator:
                if hart is None:
                    hart = item
                elif pc is None:
                    pc = item
                else:
                    raise ValueError(f"unexpected positional run operand: {item}")
            elif key == "hart":
                if hart is not None:
                    raise ValueError("run hart specified more than once")
                hart = value
            elif key == "pc":
                if pc is not None:
                    raise ValueError("run pc specified more than once")
                pc = value
            elif key == "priv":
                try:
                    priv = Priv[value.upper()]
                except KeyError:
                    priv = Priv(_i(value))
            else:
                regs[key] = _i(value)
        if hart is None or pc is None:
            raise ValueError("run requires HART and PC (positionally or as hart=/pc=)")
        hart_id, entry = _i(hart), _i(pc)
        self.rig.run(hart_id, entry, regs, priv)
        return f"hart {hart_id} running at 0x{entry:x} in {priv.name}-mode"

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

    def do_prepare(self, constructor: str | None = None,
                   lifetime_us: str | None = None) -> str:
        if constructor is None:
            identity = self.rig.prepare()
        else:
            identity = self.rig.prepare(
                _i(constructor), _i(lifetime_us) if lifetime_us else schema.GRANT_DEFAULT_US)
        return json.dumps(identity.to_json(), sort_keys=True)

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

    # -- transparent operator compositions ---------------------------------

    def _image_path(self, name: str) -> str:
        direct = os.path.abspath(os.path.expanduser(name))
        if os.path.isfile(direct):
            return direct
        stem = name[:-4] if name.endswith(".elf") else name
        for kind in ("workloads", "recipes"):
            candidate = os.path.join(REPO, "build", kind, f"{stem}.elf")
            if os.path.isfile(candidate):
                return candidate
        raise FileNotFoundError(
            f"no ELF {name!r}; use a path or run 'build {stem}' for repository cargo"
        )

    def _image(self, name: str) -> tuple[str, ElfImage]:
        path = self._image_path(name)
        image = ElfImage.from_file(path)
        if not image.entry_loaded:
            raise ValueError(f"entry 0x{image.entry:x} is outside every PT_LOAD segment")
        return path, image

    def _check_gate_overlap(self, image: ElfImage) -> None:
        hello = self.rig.hello()
        gate_end = hello.gate_start + hello.gate_len
        for segment in image.segments:
            if segment.paddr < gate_end and segment.end > hello.gate_start:
                raise ValueError(
                    f"segment 0x{segment.paddr:x}..0x{segment.end:x} overlaps "
                    f"the gate 0x{hello.gate_start:x}..0x{gate_end:x}"
                )

    def _install(self, name: str, *, verify: bool = True) -> tuple[str, ElfImage, dict]:
        path, image = self._image(name)
        self._check_gate_overlap(image)
        plan = image.load_plan()
        installed = hashlib.sha256()
        for addr, data in plan:
            installed.update(addr.to_bytes(8, "little"))
            installed.update(len(data).to_bytes(8, "little"))
            installed.update(data)
        record = {
            "path": path,
            "entry": image.entry,
            "start": image.load_addr,
            "end": image.end_addr,
            "bytes": sum(segment.memsz for segment in image.segments),
            "segments": len(image.segments),
            "writes": 0,
            "reads": 0,
            "verified": False,
            "status": "partial",
            "load_digest": installed.hexdigest(),
        }
        # Publish the conservative state before the first mutation. If a poke,
        # read-back, or transport fails, `loaded` must show the uncertain partial
        # installation rather than making it disappear from the operator's notes.
        self.loaded[path] = record
        for addr, data in plan:
            self.rig.poke_chunked(addr, data)
            record["writes"] += 1
            if verify:
                observed = self.rig.peek_chunked(addr, len(data))
                record["reads"] += 1
                if observed != data:
                    mismatch = next(
                        (i for i, (want, got) in enumerate(zip(data, observed)) if want != got),
                        min(len(data), len(observed)),
                    )
                    raise RuntimeError(
                        f"verification failed at 0x{addr + mismatch:x} "
                        f"while installing {os.path.basename(path)}"
                    )
        record["verified"] = verify
        record["status"] = "installed"
        return path, image, record

    @staticmethod
    def _image_summary(path: str, image: ElfImage) -> str:
        lines = [
            f"{path}",
            f"  machine  {image.machine_name}",
            f"  entry    0x{image.entry:x}",
            f"  range    0x{image.load_addr:x}..0x{image.end_addr:x}",
            f"  bytes    file={sum(s.filesz for s in image.segments)} "
            f"memory={sum(s.memsz for s in image.segments)} "
            f"bss={sum(s.zero_len for s in image.segments)}",
        ]
        for index, segment in enumerate(image.segments):
            lines.append(
                f"  segment {index}: 0x{segment.paddr:x}..0x{segment.end:x} "
                f"{segment.perm} ({segment.filesz}+{segment.zero_len} bytes)"
            )
        if image.relocated:
            lines.append("  warning  virtual and physical addresses differ; no translation is installed")
        return "\n".join(lines)

    def do_inspect(self, name: str) -> str:
        path, image = self._image(name)
        return self._image_summary(path, image)

    def do_load(self, name: str, mode: str = "verify") -> str:
        if mode not in ("verify", "noverify"):
            raise ValueError("load mode must be 'verify' or 'noverify'")
        path, image, record = self._install(name, verify=mode == "verify")
        return (
            self._image_summary(path, image)
            + f"\n  installed {record['bytes']} bytes in {record['writes']} segment writes; "
            + ("read-back verified" if record["verified"] else "NOT verified")
        )

    def do_exec(self, name: str, *options: str) -> str:
        hello = self.rig.hello()
        hart = next(
            (candidate for candidate in range(hello.nharts) if candidate != hello.boot_hart),
            hello.boot_hart,
        )
        priv = Priv.S
        entry_text: str | None = None
        verify = True
        regs: dict[str, int] = {}
        for option in options:
            key, sep, value = option.partition("=")
            if not sep:
                hart = _i(option)
            elif key == "hart":
                hart = _i(value)
            elif key == "priv":
                priv = Priv[value.upper()]
            elif key == "entry":
                entry_text = value
            elif key == "verify":
                verify = value.lower() not in ("0", "false", "no")
            else:
                regs[key] = _i(value)

        # Refuse replacement by accident. `park N` makes destructive intent
        # visible and leaves the displaced context in the transcript.
        self.rig.regs(hart)
        path, image, record = self._install(name, verify=verify)
        if entry_text is None:
            entry = image.entry
        else:
            symbol = image.symbol(entry_text)
            entry = symbol if symbol is not None else _i(entry_text)
        if not any(segment.paddr <= entry < segment.end for segment in image.segments):
            raise ValueError(f"entry 0x{entry:x} is outside the installed image")
        self.rig.run(hart, entry, regs, priv)
        return (
            self._image_summary(path, image)
            + f"\n  installed {record['bytes']} bytes "
            f"({'verified' if verify else 'unverified'})\n"
            f"hart {hart} entered 0x{entry:x} in {priv.name}-mode"
            + (f" with {', '.join(f'{k}=0x{v:x}' for k, v in regs.items())}" if regs else "")
        )

    def do_build(self, *targets: str) -> str:
        if not targets:
            raise ValueError("build needs at least one package name")
        # A build says nothing to the gate for longer than its backstop window.
        # It is a declared wait, so the session keeps its lease across it.
        with _waiting(self.lease):
            proc = subprocess.run(
                [sys.executable, os.path.join(REPO, "tools", "build.py"), *targets],
                cwd=REPO,
                capture_output=True,
                text=True,
            )
        text = "\n".join(part.strip() for part in (proc.stdout, proc.stderr) if part.strip())
        if proc.returncode != 0:
            raise RuntimeError(text or f"build failed with status {proc.returncode}")
        return text

    def do_launch(self, package: str, *options: str) -> str:
        self.do_build(package)
        return self.do_exec(package, *options)

    def do_symbols(self, name: str, prefix: str = "") -> str:
        path, image = self._image(name)
        matches = sorted((symbol, value) for symbol, value in image.symbols.items()
                         if symbol.startswith(prefix))
        if not matches:
            return f"{path}: no symbols beginning {prefix!r}"
        return "\n".join(f"0x{value:016x}  {symbol}" for symbol, value in matches)

    def do_loaded(self) -> str:
        if not self.loaded:
            return "no images loaded in this session"
        return "\n".join(
            f"0x{record['start']:x}..0x{record['end']:x} "
            f"{record['status']} "
            f"{'verified' if record['verified'] else 'unverified'} "
            f"{record['writes']}/{record['segments']} segments "
            f"sha256:{record['load_digest'][:12]}  {path}"
            for path, record in self.loaded.items()
        )

    def do_watch(self, *options: str) -> str:
        hart: int | None = None
        timeout = 10.0
        for option in options:
            key, sep, value = option.partition("=")
            if sep and key == "hart":
                hart = _i(value)
            elif sep and key == "timeout":
                timeout = float(value)
            elif not sep:
                timeout = float(option)
            else:
                raise ValueError(f"unknown watch option {option!r}")
        deadline = time.monotonic() + timeout
        observed: list[Event] = []
        while time.monotonic() < deadline:
            for event in self.rig.poll_events(min(0.2, deadline - time.monotonic())):
                if event.name == "tick":
                    continue
                observed.append(event)
                if event.name == "trap" and (
                    hart is None or event.fields.get("hart") == hart
                ):
                    return "\n".join(fmt_event(item) for item in observed)
        if observed:
            return "\n".join(fmt_event(item) for item in observed) + "\n(no matching trap)"
        return "no trap"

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

    def do_lease(self, detail: str = "") -> str:
        if self.lease is None:
            return "lease: this session holds none"
        if detail == "rule":
            return self.lease.rule()
        if detail == "json":
            return json.dumps(self.lease.status(), indent=2, sort_keys=True)
        return self.lease.line()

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
    p = argparse.ArgumentParser(prog="positron", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    def machine_opts(sp, *, default_backend: str = "puppet"):
        sp.add_argument("--backend", default=default_backend,
                        help="puppet | gate | serial:path=/dev/tty...,baud=115200")
        sp.add_argument("--kernel", default=None, help="ELF to load at reset")
        sp.add_argument("--harts", type=int, default=None)
        sp.add_argument("--workdir", default=None)
        return sp

    sp = sub.add_parser("link", help="run an x86 relay, connect an operator or compute a keyboard code")
    sp.add_argument("which", choices=["serve", "connect", "code"])
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_link)

    sp = sub.add_parser("dashboard", help="inspect live machines and recordings in a browser")
    sp.add_argument("--port", type=int, default=8787)
    sp.add_argument("--open", action="store_true", help="open the local URL in your browser")
    sp.add_argument("--read-only", action="store_true", help="disable launching and operating demos")
    sp.set_defaults(func=cmd_dashboard)

    sp = sub.add_parser("doctor", help="check the prerequisites for build and test")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("test", help="run the test suite")
    sp.add_argument("pattern", nargs="?")
    sp.add_argument("-v", "--verbose", action="store_true")
    sp.add_argument("--no-qemu", action="store_true", help="skip tests that need QEMU")
    sp.add_argument("--serial", action="store_true",
                    help="one process, one test at a time, as `unittest discover`")
    sp.add_argument("-j", "--jobs", type=int, default=0,
                    help="processes for emulator-free tests (default: one per core)")
    sp.add_argument("--live-jobs", type=int, default=0,
                    help="emulator test classes at a time (default: a quarter of the cores)")
    sp.add_argument("--slowest", type=int, default=0, help="list this many of the slowest tests")
    sp.add_argument("--keep", help="keep each test process's log in this directory")
    sp.set_defaults(func=cmd_test)

    sp = sub.add_parser("build", help="build a gate, workspace, recipes or workloads")
    sp.add_argument("targets", nargs="*")
    sp.add_argument(
        "--platform",
        default="qemu-virt",
        choices=["qemu-virt", "beaglev-fire", "portable", "x86-uefi", "x86-link", "x86-ble", "x86-touch"],
        help="hardware or workspace profile",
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

    sp = machine_opts(
        sub.add_parser("shell", help="interactive POSITRON operator shell"),
        default_backend="gate",
    )
    sp.add_argument("--script", default=None, help="run shell commands from a file")
    sp.add_argument("-c", "--command", action="append", default=[])
    sp.set_defaults(func=cmd_console)

    sp = machine_opts(sub.add_parser("mcp", help="serve the verb set to an agent over MCP"))
    sp.set_defaults(func=cmd_mcp)

    sp = sub.add_parser("replay", help="re-execute a transcript and compare")
    sp.add_argument("transcript")
    sp.add_argument("--rig", default="puppet", help="'none' validates structure only")
    sp.add_argument("--workdir", default=None)
    sp.add_argument("--window", type=float, metavar="SECONDS",
                    help="watch for unrecorded discrete events after the last command")
    sp.add_argument("--allow-gaps", action="store_true",
                    help="accept explicit gap markers, but still report other damage")
    sp.add_argument("--blobs", help="blob store (default <transcript>.blobs)")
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

    sp = sub.add_parser("world", help="install and enter a named starting world")
    sp.add_argument("which", choices=["interactive", "doom", "servo", "unix", "dos", "records", "native", "tab", "portable"])
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_world)

    sp = sub.add_parser("bench", help="benchmarks")
    sp.add_argument(
        "which",
        choices=[
            "judgment",
            "local-agent",
            "transition",
            "control-loop",
            "control-handoff",
            "adaptive-servo",
            "exchange",
            "in-play",
            "discover",
            "optimize",
            "synthesize",
            "oversight",
            "records",
            "rehearse",
            "reflex-lab",
            "readback",
            "keep-radio",
            "portable",
            "portable-boot",
            "federate",
            "metal-preflight",
            "x86-boot",
            "x86-link",
            "x86-ble",
            "x86-touch",
            "x86-world",
            "metal-iopmp",
            "operator-e0",
            "operator-e3",
            "operator-e4",
            "specialization",
        ],
    )
    sp.add_argument("rest", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_bench)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
