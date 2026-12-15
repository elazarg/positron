"""Operate a bare-address streaming exchange over the ordinary POSITRON port."""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import secrets
import struct
import sys
import time
from pathlib import Path

from bench.control_loop import GATE, ROOT, read, words
from harness.elf import ElfImage
from harness.protocol.schema import Priv

IMAGE = ROOT / "build/workloads/exchange.elf"
SEARCH = ROOT / "build/recipes/exchange-planner.elf"
LANES = ROOT / "build/recipes/exchange-lanes.elf"
PRODUCER, CONSUMER, PLANNER = 0x80400000, 0x80410000, 0x80420000
MAIL = CONSUMER + 0x4000
STREAM, FRAME, RESERVE = 0x80800000, 0x80804000, 0x80900000
TILES, TILE_BYTES, SLOTS, MAX = 32, 512, 2, 8
SIZE = TILES * TILE_BYTES
MASK = (1 << 64) - 1
HEADER = ("ready", "done", "verified", "error", "limit", "count", "seed",
          "certified", "producer_satp", "consumer_satp")
STATS = ("full", "inplace", "saves", "peak", "admitted", "refused")
META = len(HEADER) * 8 + MAX * TILES * 2
PROGRESS = PLANNER + 0x4000
SHADOW = 0x80a00000


def layouts(seed):
    """Make different access graphs. Discard the original numbering before boot."""
    rng = random.Random(seed)
    n = TILES
    graphs = [
        [(i, i) for i in range(n)],
        [(i, (i + 1) % n) for i in range(n)],
        [(i, j) for i, j in enumerate(rng.sample(range(n), n))],
    ]
    for graph in [
        [((i - 1) % n, (i + 1) % n) for i in range(n)],
        [(min(i * 2 + 1, n - 1), min(i * 2 + 2, n - 1)) for i in range(n)],
        [(i ^ 1, i ^ 2) for i in range(n)],
    ]:
        names = rng.sample(range(n), n)
        scrambled = [None] * n
        for i, (left, right) in enumerate(graph):
            scrambled[names[i]] = (names[left], names[right])
        graphs.append(scrambled)
    return graphs


def tangled(seed):
    """Two independently shuffled readers per input, with no locality promised."""
    rng = random.Random(seed)
    return [list(zip(rng.sample(range(TILES), TILES), rng.sample(range(TILES), TILES)))
            for _ in range(4)]


def obstruction(graph, max_states=100000):
    """Exhaustively enumerate feasible prefixes until no extension fits.

    At any cut each overwritten tile that has a future reader needs one slot.
    The set of completed outputs determines this frontier, independent of order.
    Return prefix counts when blocked. A search cutoff proves nothing.
    """
    readers = [0] * TILES
    for d, pair in enumerate(graph):
        for i in pair:
            readers[i] |= 1 << d
    seen = {0}
    counts = [1]
    for _ in graph:
        new = set()
        for done in seen:
            for d in range(TILES):
                if done >> d & 1:
                    continue
                after = done | (1 << d)
                if sum(bool(readers[i] & ~after) for i in range(TILES)
                       if after >> i & 1) <= SLOTS:
                    new.add(after)
                    if len(new) > max_states:
                        return None
        counts.append(len(new))
        if not new:
            return counts
        seen = new
    return None


def encode(graphs):
    if not isinstance(graphs, (tuple, list)) or not 1 <= len(graphs) <= MAX:
        raise ValueError("expected 1 to 8 layouts")
    raw = bytearray()
    for graph in graphs:
        if not isinstance(graph, (tuple, list)) or len(graph) != TILES:
            raise ValueError("each layout needs 32 pairs")
        for pair in graph:
            if (not isinstance(pair, (tuple, list)) or len(pair) != 2
                    or any(type(i) is not int or not 0 <= i < TILES for i in pair)):
                raise ValueError("expected two tile indices in 0..31")
            raw.extend(pair)
    return bytes(raw)


def cost(graph, order):
    """Independent certificate check using half-open lifetimes of overwritten inputs."""
    if any(type(d) is not int for d in order) or sorted(order) != list(range(TILES)):
        raise ValueError("not a permutation")
    last = {src: t for t, d in enumerate(order) for src in graph[d]}
    ranges = [(t, last[d]) for t, d in enumerate(order) if last.get(d, -1) > t]
    peak = max(sum(a <= i < b for a, b in ranges) for i in range(TILES))
    return len(ranges), peak


def expected(seed, graphs, ticket):
    key = (ticket * 0x9e3779b97f4a7c15 & MASK) ^ seed

    def value(tile, j):
        x = key ^ ((tile * 64 + j) * 0xd6e8feb86659fd93 & MASK)
        return ((x << 23 | x >> 41) + (x >> 7)) & MASK

    graph = graphs[(ticket - 1) % len(graphs)]
    result = bytearray()
    for dst, (left, right) in enumerate(graph):
        for lane in range(64):
            a, b = value(left, lane), value(right, lane)
            result.extend(words(((a << 11 | a >> 53) ^ (b + dst)) & MASK))
    return bytes(result)


def reference(frame, graph):
    raw = struct.unpack("<2048Q", frame)
    out = []
    for d, (x, y) in enumerate(graph):
        for j in range(64):
            a = raw[64*x + j]
            out.append(((a << 11 | a >> 53) ^ (raw[64*y + j] + d)) & MASK)
    return words(*out)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decode(body):
    row = dict(zip(HEADER, struct.unpack_from("<10Q", body)))
    row["layouts"] = []
    for i in range(row["count"]):
        offset = META + 80 * i
        stats = dict(zip(STATS, struct.unpack_from("<6Q", body, offset)))
        stats["order"] = list(body[offset + 48:offset + 80])
        row["layouts"].append(stats)
    return row


def summary(row):
    modes = ["in-place" if row["certified"] >> i & 1 else "snapshot" for i in range(row["count"])]
    if "replacement_frames" in row:
        return dict(verified=row["verified"], error=row["error"], mode="replacement",
                    replacement_frames=row["replacement_frames"])
    return dict(verified=row["verified"], error=row["error"], modes=modes,
                **{key: [s[key] for s in row["layouts"]] for key in STATS})


def planner_image(path):
    image = ElfImage.parse(Path(path).read_bytes())
    if (image.relocated or not all(PLANNER <= s.paddr < s.end <= PLANNER + 0xc000
                                   for s in image.segments)
            or image.entry % 2 or not any(s.paddr <= image.entry < s.paddr + s.filesz
                                           and "x" in s.perm for s in image.segments)):
        raise ValueError("link planner at 0x80420000 with executable entry and 16 KiB stack space")
    return image


class Exchange:
    def __init__(self, rig, seed, graphs):
        self.rig, self.seed, self.graphs = rig, seed, graphs
        self.layout_bytes = encode(graphs)
        self.image = ElfImage.from_file(str(IMAGE))
        base, self.code = self.image.flat()
        if base != PRODUCER or len(self.code) > 0x4000:
            raise ValueError("exchange code overlaps mailbox")
        self.reclaimed = False
        self.revision = 0
        self.progress = PROGRESS
        self.cutover = None
        self.all_planned = (1 << len(graphs)) - 1

    def grant(self, hart, name, setting):
        if self.rig.sysreg(name, "w", setting, hart=hart) != setting:
            raise RuntimeError("incorrect PMP readback")

    def pc(self, base, name):
        return self.image.symbols[name] + base - PRODUCER

    def launch(self, hart, base, name):
        self.rig.run(hart, self.pc(base, name),
                     {"a0": STREAM, "a1": FRAME, "sp": base + 65536}, Priv.S)

    def boot(self, *, limit=0, strict=False, cache=None, planner=None, direct=False):
        # An order is only a hint. Independently check the entire catalog
        # before provisioning a machine that cannot use a snapshot.
        if direct and (strict or cache is not None or planner is not None):
            raise ValueError("direct launch requires the third hart")
        if cache is not None:
            if planner is not None:
                raise ValueError("cache and planner cannot both own the mailbox")
            if len(cache) != len(self.graphs) or any(
                    cost(g, o)[1] > SLOTS for g, o in zip(self.graphs, cache)):
                raise ValueError("cache exceeds scratch budget")
        self.hello = self.rig.hello()
        for hart, base in enumerate((PRODUCER, CONSUMER, PLANNER), start=1):
            self.grant(hart, "pmpcell", base | 16)
            if self.rig.sysreg("satp", hart=hart):
                raise RuntimeError("expected bare addressing")
            if hart == 1 or (hart == 2 and not direct):
                self.rig.poke_chunked(base, self.code)
                if not strict or hart == 1:
                    self.grant(hart, "pmpshared", STREAM | 15)
        if cache is None and not direct:
            self.grant(2, "pmpio", RESERVE | 14)
        header = words(0, 0, 0, 0, limit, len(self.graphs), self.seed, 0, MASK, MASK)
        self.rig.poke(STREAM, (header + self.layout_bytes).ljust(META + 80 * MAX, b"\0"))
        if direct:
            # Only locally built code can run from a prior experiment. This
            # fresh hart starts in U mode with no translation or reserve.
            image = planner_image(LANES)
            if image.end_addr > PLANNER + 3072:
                raise ValueError("consumer exceeds code budget")
            self.grant(3, "pmpcell", PLANNER | 13)
            self.grant(3, "pmpshared", STREAM | 12)
            self.grant(3, "pmpio", FRAME | 14)
            for address, data in image.load_plan():
                self.rig.poke_chunked(address, data)
            self.rig.poke(STREAM + 72, words(self.rig.sysreg("satp", hart=3)))
            self.rig.run(3, image.entry, {"a0": STREAM, "a1": FRAME,
                         "sp": PLANNER + 8192}, Priv.U)
            self.cutover = 0
            self.launch(1, PRODUCER, "_produce")
            return
        self.rig.poke(MAIL, self.layout_bytes.ljust(1024 + MAX * 40, b"\0"))
        if cache is not None:
            self.submit(cache)
        if planner is not None:
            self.install(planner)
        if not strict:
            self.launch(2, CONSUMER, "_consume")
        self.launch(1, PRODUCER, "_produce")

    def status(self):
        row = decode(self.rig.peek(STREAM, META + 80 * len(self.graphs)))
        if row["error"]:
            raise RuntimeError(f"stream mismatch on ticket {row['error']}")
        if self.cutover is not None:
            row["replacement_frames"] = row["verified"] - self.cutover
        return row

    def wait(self, condition, timeout=4):
        deadline = time.monotonic() + timeout
        while True:
            row = self.status()
            if condition(row):
                return row
            if time.monotonic() >= deadline:
                raise TimeoutError(summary(row))
            time.sleep(.01)

    def submit(self, orders):
        if self.reclaimed:
            raise ValueError("The planner has retired.")
        if len(orders) != len(self.graphs) or any(len(order) != TILES for order in orders):
            raise ValueError("expected one 32-byte proposal per layout")
        self.revision += 1
        for i, order in enumerate(orders):
            address = MAIL + 1024 + 40 * i
            self.rig.poke(address + 8, bytes(order))
            self.rig.poke(address, words(self.revision))

    def install(self, path):
        if self.reclaimed:
            raise ValueError("The planner has retired.")
        image = planner_image(path)
        self.rig.park(3)
        self.rig.sysreg("satp", "w", 0, hart=3)
        self.grant(3, "pmpshared", MAIL | 12)
        self.rig.poke(MAIL, self.layout_bytes)
        for address, data in image.load_plan():
            self.rig.poke_chunked(address, data)
            if self.rig.peek_chunked(address, len(data)) != data:
                raise RuntimeError("planner readback mismatch")
        self.revision += 1
        self.rig.run(3, image.entry, {"a0": MAIL, "a1": len(self.graphs),
                     "a2": self.revision, "sp": PLANNER + 65536}, Priv.S)
        return digest(Path(path).read_bytes())

    def probe(self, hart, pc, addr):
        """Try the stale store. Restore the interrupted PC and argument registers separately."""
        self.rig.run(hart, pc, {"a0": addr, "a1": MASK}, Priv.S)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            for event in self.rig.poll_events(.05):
                if event.name == "trap" and event.fields["hart"] == hart:
                    t = event.fields
                    if (t["cause"], t["tval"], t["epc"]) != (7, addr, pc):
                        raise RuntimeError(f"wrong probe trap {t}")
                    return {k: t[k] for k in ("hart", "cause", "epc", "tval")}
        raise TimeoutError("no store fault from revoked owner")

    def resume(self, hart, state):
        self.rig.run(hart, state.pc, {"a0": state.x[10], "a1": state.x[11]}, Priv.S)

    def reclaim(self):
        if self.reclaimed:
            raise ValueError("The second job already owns the spare buffer.")
        if self.status()["certified"] != self.all_planned:
            raise ValueError("Some layouts still need the spare buffer.")
        self.rig.park(3)
        self.rig.sysreg("satp", "w", 0, hart=3)
        self.grant(3, "pmpshared", 0)
        self.rig.poke_chunked(PLANNER, self.code)
        self.rig.poke(PROGRESS, words(0))
        state = self.rig.park(2)
        self.grant(2, "pmpio", 0)
        self.grant(3, "pmpio", RESERVE | 14)
        self.rig.run(3, self.pc(PLANNER, "_tenant"),
                     {"a0": PROGRESS, "sp": PLANNER + 65536}, Priv.S)
        fault = self.probe(2, self.pc(CONSUMER, "_probe"), RESERVE)
        self.resume(2, state)
        self.reclaimed = True
        return fault

    def drain(self, advance=256):
        # Ensure the request arrived before the last new frame began.
        for _ in range(6):
            stop = self.status()["ready"] + advance
            self.rig.poke(STREAM + 32, words(stop))
            if read(self.rig, STREAM, 1)[0] < stop:
                break
            advance *= 4
        else:
            raise RuntimeError("could not establish a future frame boundary")
        row = self.wait(lambda r: r["verified"] == r["ready"] == r["done"] == stop)
        self.producer_state = self.rig.park(1)
        return row

    def replace(self, path):
        """Shadow a new trusted endpoint while the incumbent continues serving."""
        if self.reclaimed:
            raise ValueError("The second job already owns the third CPU.")
        image = planner_image(path)
        if image.end_addr > PLANNER + 3072:
            raise ValueError("consumer must leave at least 1 KiB of stack in its 4 KiB cell")
        before = self.status()["verified"]
        self.rig.park(3)
        self.grant(3, "pmpshared", 0)
        self.grant(3, "pmpcell", PLANNER | 13)
        self.grant(3, "pmpshared", SHADOW | 12)
        self.grant(3, "pmpio", (SHADOW + SIZE) | 14)
        raw = bytearray(8192)
        for address, data in image.load_plan():
            raw[address - PLANNER:address - PLANNER + len(data)] = data
        self.rig.poke_chunked(PLANNER, bytes(raw))
        if self.rig.peek_chunked(PLANNER, len(raw)) != raw:
            raise RuntimeError("consumer readback failed")
        self.rig.sysreg("satp", "w", 0, hart=3)
        if self.rig.sysreg("satp", hart=3):
            raise RuntimeError("unexpected translation on consumer hart")

        def run(base):
            self.rig.run(3, image.entry, {"a0": base, "a1": base + SIZE,
                         "sp": PLANNER + 8192}, Priv.U)

        header = words(0, 0, 0, 0, 0, len(self.graphs), self.seed, 0, 0, 0)
        control = (header + self.layout_bytes).ljust(4096, b"\0")
        samples = []
        try:
            self.rig.poke_chunked(SHADOW, control)
            run(SHADOW)
            rng = random.Random(self.seed ^ MASK)
            for i, graph in enumerate(self.graphs, 1):
                frame = rng.randbytes(SIZE)
                self.rig.poke_chunked(SHADOW + SIZE, frame)
                self.rig.poke(SHADOW, words(i))
                deadline = time.monotonic() + .75
                while read(self.rig, SHADOW + 8, 1)[0] != i:
                    if time.monotonic() >= deadline:
                        raise ValueError("shadow consumer failed to complete a frame")
                    time.sleep(.01)
                answer = self.rig.peek_chunked(SHADOW + SIZE, SIZE)
                if answer != reference(frame, graph):
                    raise ValueError(f"shadow mismatch on layout {i - 1}")
                if self.rig.peek_chunked(SHADOW, 4096) != words(i, i) + control[16:]:
                    raise ValueError("shadow consumer modified control state")
                samples.append(digest(answer))
        finally:
            self.rig.park(3)
            self.grant(3, "pmpio", 0)
            self.grant(3, "pmpshared", 0)
            self.grant(3, "pmpcell", PLANNER | 16)
        # Discard the candidate's shadow state. A passing test is evidence,
        # not a general safety proof. Only trusted code can be promoted here.
        self.grant(3, "pmpcell", PLANNER | 13)
        self.rig.poke_chunked(PLANNER, bytes(raw))
        shadow_end = self.status()["verified"]
        cut = self.drain()
        self.entry = image.entry
        self.cutover = cut["verified"]
        self.rig.park(2)
        self.grant(2, "pmpshared", 0)
        self.grant(3, "pmpshared", STREAM | 12)
        self.grant(3, "pmpio", FRAME | 14)
        fault = self.probe(2, self.pc(CONSUMER, "_probe"), FRAME)
        self.progress = CONSUMER + 0x6000
        self.rig.poke(self.progress, words(0))
        self.rig.run(2, self.pc(CONSUMER, "_tenant"),
                     {"a0": self.progress, "sp": CONSUMER + 65536}, Priv.S)
        run(STREAM)
        self.rig.poke(STREAM + 32, words(0))
        self.rig.run(1, self.producer_state.pc, {}, Priv.S)
        self.reclaimed = True
        self.wait(lambda r: r["verified"] >= self.cutover + 32)
        return dict(shadow_window=[before, shadow_end], cutover=self.cutover,
                    shadow_sha256=samples, fault=fault, consumer_sha256=digest(Path(path).read_bytes()))

    def tune(self, duration=.15):
        """Change only sp between samples. Leave the best placement running."""
        from statistics import median

        if self.cutover is None:
            raise ValueError("Only the replacement worker supports tuning.")
        samples = []

        def switch(offset):
            self.drain(64)
            self.rig.park(3)
            self.rig.run(3, self.entry, {"a0": STREAM, "a1": FRAME,
                         "sp": PLANNER + offset}, Priv.U)
            self.rig.poke(STREAM + 32, words(0))
            self.rig.run(1, self.producer_state.pc, {}, Priv.S)

        for offset in (4096, 8192, 8192, 4096, 4096, 8192):
            switch(offset)
            start = self.status()["verified"]
            t0 = time.monotonic()
            time.sleep(duration)
            end = self.status()["verified"]
            seconds = time.monotonic() - t0
            samples.append(dict(stack=offset, start=start, end=end, seconds=seconds,
                                fps=(end - start) / seconds))
        rates = {k: median(r["fps"] for r in samples if r["stack"] == k)
                 for k in (4096, 8192)}
        chosen = max(rates, key=rates.get)
        switch(chosen)
        return dict(samples=samples, medians=rates, selected=chosen)

    def finish(self):
        row = self.drain()
        self.rig.park(2)
        self.rig.park(3)
        return self.check_frame(row)

    def check_frame(self, row):
        frame = self.rig.peek_chunked(FRAME, SIZE)
        if expected(self.seed, self.graphs, row["verified"]) != frame:
            raise RuntimeError("independent frame mismatch")
        if row["producer_satp"] or row["consumer_satp"]:
            raise RuntimeError("address translation was enabled")
        original = row["verified"] if self.cutover is None else self.cutover
        if sum(s["full"] + s["inplace"] for s in row["layouts"]) != original:
            raise RuntimeError("frame accounting mismatch")
        for k, (graph, stats) in enumerate(zip(self.graphs, row["layouts"])):
            if row["certified"] >> k & 1:
                _, peak = cost(graph, stats["order"])
                if peak > SLOTS or peak != stats["peak"]:
                    raise RuntimeError("incorrect scratch allocation")
        return dict(row, sha256=digest(frame))


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def allocate(base):
    """Claim a fresh sibling even if the last run was interrupted or still active."""
    for n in range(1, 1000000):
        path = base if n == 1 else base.with_name(f"{base.name}-{n}")
        try:
            path.mkdir(mode=0o700, parents=True)
            return path
        except FileExistsError:
            if not base.name:
                raise ValueError("choose a named work directory")
    raise ValueError(f"too many runs named {base}")


def begin(base, seed, graphs):
    encode(graphs)
    manifest = dict(seed=seed, layouts=graphs, gate=digest(GATE.read_bytes()),
                    workload=digest(IMAGE.read_bytes()))
    directory = allocate(base)
    save(directory / "input.json", manifest)
    return directory


def main():
    from bench.exchange_console import GOAL, explain, live, say, send
    from bench.exchange_trials import automatic, controls, reuse

    parser = argparse.ArgumentParser(prog="./positron bench exchange",
                                     description="Give away a 16 KiB buffer while a stream keeps running.")
    parser.add_argument("--workdir", type=Path, default=Path("run/exchange"),
                        help="output directory (existing runs are preserved with numbered siblings)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="run the interactive experiment")
    mode.add_argument("--controls", action="store_true", help="run ownership and unattended checks")
    mode.add_argument("--explain", type=Path, metavar="RUN", help="read a previous result without booting")
    mode.add_argument("--send", nargs="+", metavar="ARG", help="send RUN COMMAND to a live console")
    mode.add_argument("--reuse", type=Path, metavar="PRIOR_RUN",
                      help="launch a fixed batch from a previous live or automatic run")
    parser.add_argument("--json", action="store_true", help="emit the machine-readable batch summary")
    parser.add_argument("--seed", type=lambda s: int(s, 0))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--layouts", type=Path)
    group.add_argument("--tangled", action="store_true", help="shuffle dependencies to challenge the planner")
    args = parser.parse_args()
    if args.json and (args.live or args.explain or args.send):
        parser.error("--json is available for batch runs")
    if args.send:
        send(Path(args.send[0]), args.send[1:])
        return
    if args.explain:
        explain(args.explain)
        return
    seed = secrets.randbits(64) if args.seed is None else args.seed
    if not 0 <= seed <= MASK:
        parser.error("seed must be an unsigned 64-bit number")
    if args.controls:
        if args.layouts or args.tangled:
            parser.error("--controls generates its own catalog")
        directory = allocate(args.workdir)
    else:
        if args.layouts:
            graphs = json.loads(args.layouts.read_text())
        elif args.tangled:
            graphs = tangled(seed)
        elif args.reuse:
            graphs = json.loads((args.reuse / "input.json").read_text())["layouts"]
        else:
            graphs = layouts(seed)
        directory = begin(args.workdir, seed, graphs)
    print(f"Saving this run in {directory}", file=sys.stderr if args.json else sys.stdout, flush=True)
    if args.controls:
        results = controls(directory, seed)
        if not args.json:
            for name, count in results.items():
                print(f"{name} verified {count:,} frames.")
    elif args.live:
        live(directory, seed, graphs, begin)
        return
    elif args.reuse:
        report = reuse(directory, args.reuse, seed, graphs)
        results = summary(report["final"])
        if not args.json:
            print("Started from the saved solution with no spare buffer or live AI.")
            say("final", report["final"])
    else:
        if not args.json:
            print(GOAL)
            print("Running the local controller automatically. No AI is connected.", flush=True)
        report = automatic(directory, seed, graphs, say if not args.json else lambda *_: None)
        results = report["summary"]
        if not args.json:
            say("final", report["final"])
            print("Try it yourself with ./positron bench exchange --live" +
                  (" --tangled" if args.tangled else ""))
    if args.json:
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Previous recordings are preserved.", file=sys.stderr)
        raise SystemExit(130)
    except (ValueError, OSError, RuntimeError) as error:
        raise SystemExit(f"Exchange stopped. {error}") from None
