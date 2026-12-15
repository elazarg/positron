"""Generate live RV32/RV64 cache and decision functions from completed traffic."""
import argparse
from hashlib import sha256
import json
import multiprocessing
from pathlib import Path
import random
import socket
from statistics import mean, median
import struct
import tempfile
import time

from bench.optimize import REQUEST, REPLY, RULES, page, require
from harness.worlds.decisions import Interface, Sample
from harness.worlds.dos.machine import BLOCK, SECTOR, machine
from harness.worlds.dos.synthesis import WINDOW, Optimizer, Plan, RecordRule, Records, index, search
from harness.worlds.optimization import DRIVE, DECISIONS, Decisions

INTERFACE = Interface.parse("classify:reading limit:local low high")
LENGTH = WINDOW * 6
FIXED = [d+"/"+r for d in DRIVE for r in DECISIONS]
EXPERIMENTS = ["separate", "placement", "fusion", "joint", "hindsight"]


def traffic(seed):
    rng = random.Random(seed)
    for phase in (0, 1, 0):
        blocks = [sum(((n >> bit) & 1) << (9*bit+phase) for bit in range(3)) for n in range(8)]
        rng.shuffle(blocks)
        for i in range(LENGTH):
            yield blocks[i % len(blocks)], rng.randrange(65536)


def client(channel, folder, seed, passes):
    # This process knows no strategy names and cannot inspect the machine.
    rows = []
    with channel:
        channel.settimeout(5)
        previous = time.monotonic_ns()
        seq = 0
        for _ in range(passes):
            chain = sha256()
            for i, (block, arg) in enumerate(traffic(seed)):
                seq += 1
                message = REQUEST.pack(seq, block, arg)
                start = time.monotonic_ns()
                channel.sendall(message)
                reply = channel.recv(REPLY.size)
                end = time.monotonic_ns()
                ticket, action, data = REPLY.unpack(reply)
                expected = page(block)[:SECTOR]
                reading = int.from_bytes(expected[:2], "little")
                require(ticket == seq and data == expected and
                        action == (1 if reading < arg else 2 if reading > arg else 0), f"Bad reply {seq}")
                chain.update(reply)
                if i % WINDOW == 0:
                    durations, gaps = [], []
                durations.append(end-start)
                gaps.append(end-previous)
                previous = end
                if len(durations) == WINDOW:
                    rows.append([seq, chain.hexdigest(), durations, gaps])
    with (folder/"client.jsonl").open("w") as out:
        for row in rows:
            print(json.dumps(row, separators=(",", ":")), file=out)


class Fixed:
    """Run a previous profile unchanged for the whole pass, without exploring."""

    def __init__(self, disk, mode):
        self.disk = disk
        self.drive, self.rule = mode.split("/")
        self.engine = Decisions(disk.workshop, INTERFACE, RULES, None, fixed=self.rule)

    def read(self, node, fd, offset, arg, allowed):
        spin, shift = DRIVE[self.drive]
        data = self.disk.read(node, fd, offset, SECTOR, shift=shift, spin=spin,
                              ready=self.drive.startswith("ready"))
        reading, = struct.unpack_from("<H", data)
        value = self.engine(Sample(0, (reading-32768, arg-32768), allowed))
        return data, value


def serve(disk, channel, fd, seed, modes, hindsight):
    channel.settimeout(5)
    log = disk.log
    log.note("Synthesis client connected", seed=seed, passes=modes)
    seq = 0
    for mode in modes:
        # New generation makes every pass start with cold tags. No service restart.
        disk.opens += 1
        hits, tickets = disk.counters["hits"], disk.ticket
        log.note("Comparison started", mode=mode, completed=seq)
        if mode in FIXED:
            handler = Fixed(disk, mode)
        else:
            handler = Records(disk, INTERFACE, RULES, {"reading": 0}, "limit",
                              placement=mode in ("placement", "joint"), fusion=mode in ("fusion", "joint"))
            if mode == "hindsight":
                # The only control given the entire trace in advance.
                handler.optimizer.install(Plan(hindsight, True))
        for _ in range(3*LENGTH):
            seq += 1
            ticket, block, arg = REQUEST.unpack(channel.recv(REQUEST.size))
            require(ticket == seq, "Out-of-order client")
            data, value = handler.read(1, fd, block*BLOCK, arg, 7)
            channel.sendall(REPLY.pack(ticket, value, data))
        log.note("Comparison ended", mode=mode, completed=seq, hits=disk.counters["hits"]-hits,
                 tickets=disk.ticket-tickets, fused=getattr(handler, "fused", 0))
        print(f"{mode:25} {seq:6} replies · {disk.counters['hits']-hits:3} drive hits", flush=True)
        disk.sample()
    log.note("Synthesis client served", completed=seq)


def run(folder, seed, compare):
    folder.mkdir(parents=True)
    modes = FIXED + EXPERIMENTS if compare else ["joint"]
    random.Random(seed).shuffle(modes)
    with tempfile.TemporaryFile() as f, machine(folder, evolve=True) as disk:
        # Sparse fixture. Only these sectors are materialized.
        for b in {block for block, _ in traffic(seed)}:
            f.seek(b*BLOCK)
            f.write(page(b)[:SECTOR])
        f.flush()
        hindsight = search([(1, 0, b) for b, _ in traffic(seed)]) if compare else None
        server, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with server, peer:
            p = multiprocessing.get_context("spawn").Process(target=client, args=(peer, folder, seed, len(modes)))
            p.start()
            peer.close()
            try:
                serve(disk, server, f.fileno(), seed, modes, hindsight)
            finally:
                server.close()
                p.join(5)
                if p.is_alive():
                    p.terminate()
                    p.join()
            require(p.exitcode == 0, "Client failed")
    return verify(folder)


class Playback:
    """Recreate learning from summaries. Never execute recorded bytes."""

    def __init__(self, rows):
        self.log = self
        self.events = [r["args"] for r in rows if r["args"].get("text", "").startswith("Kernel ")]
        self.kernel = None

    def request(self, op, payload):
        state = self.events[0]["state"]
        require(state["spec"] == payload.hex(), "Installation disagrees with learned plan")
        self.kernel = object()
        return bytes.fromhex(state["slot"]), bytes.fromhex(state["decision"])

    def note(self, name, **args):
        require(self.events and self.events.pop(0) == dict(text=name, **args), "Kernel history diverged")


def replay(rows, mode, seed, end):
    log = Playback(rows)
    rule = RecordRule(INTERFACE, RULES, {"reading": 0}, "limit")
    optimizer = Optimizer(log, rule, placement=mode in ("placement", "joint"), fusion=mode in ("fusion", "joint"))
    if mode == "hindsight":
        optimizer.install(Plan(search([(1, 0, b) for b, _ in traffic(seed)]), True))
    if mode in FIXED:
        optimizer.active = Plan(1 | 1 << DRIVE[mode.split("/")[0]][1])
    hits = fused = 0
    slots = {}
    for b, _ in traffic(seed):
        position = index(b, optimizer.active.mask)
        hit = slots.get(position) == b
        slots[position] = b
        hits += hit
        fused += optimizer.active.fused
        if mode not in FIXED:
            require(bool(log.events), "Missing timing sample")
            sample = log.events[0]["state"]
            before = log.kernel
            optimizer.observe((1, 0, b), sample["median_ns"], sample["decision_ns"], hit)
            if before is not log.kernel:
                slots.clear()
    require(not log.events and hits == end["hits"] and fused == end["fused"], "Unexplained service totals")


def check_pass(rows, mode, seed, seq, client_rows):
    chain = sha256()
    samples, gaps = [], []
    for i, (block, arg) in enumerate(traffic(seed), 1):
        data = page(block)[:SECTOR]
        value, = struct.unpack_from("<H", data)
        chain.update(REPLY.pack(seq+i, (value < arg) + 2*(value > arg), data))
        if i % WINDOW == 0:
            ticket, digest, ns, intervals = next(client_rows)
            require(ticket == seq+i and digest == chain.hexdigest(), "Client sequence or bytes differ")
            require(len(ns) == len(intervals) == WINDOW and all(type(n) is int and type(gap) is int
                    and 0 < n <= gap for n, gap in zip(ns, intervals)), "Invalid client timing")
            samples.extend(ns)
            gaps.extend(intervals)
    end = rows[-1]["args"]
    require(rows[0]["args"]["mode"] == end["mode"] == mode and rows[0]["args"]["completed"] == seq
            and end["completed"] == seq+len(samples), "Pass boundaries differ")
    kernels = [r["args"]["state"] for r in rows if r["args"].get("text") == "Kernel installed"]
    replay(rows, mode, seed, end)
    require(end["tickets"] == 2*len(samples)-end["hits"]+len(kernels), "Drive ticket mismatch")
    stats = dict(mean_us=round(mean(samples)/1000, 2), median_us=round(median(samples)/1000, 2),
                 p99_us=round(sorted(samples)[int(.99*len(samples))]/1000, 2), max_us=round(max(samples)/1000, 2),
                 max_gap_us=round(max(gaps)/1000, 2), hits=end["hits"], fused=end["fused"], installs=len(kernels))
    return stats


def verify(folder):
    rows = [json.loads(line) for line in (folder/"transcript.jsonl").read_text().splitlines()]
    names = [r["args"].get("text") for r in rows]
    require(names.count("Synthesis client connected") == names.count("Synthesis client served") == 1,
            "Interrupted or incomplete service interval")
    first, last = names.index("Synthesis client connected"), names.index("Synthesis client served")
    require(names[-1] == "rig closed" and first < last and all(r["seq"] == i for i, r in enumerate(rows)),
            "Incomplete machine recording")
    require([r["args"]["hart"] for r in rows[:first] if r["name"] == "run"] == [3, 1] and
            [r["args"]["hart"] for r in rows[last:] if r["name"] == "park"] == [1, 3], "Missing workers")
    for r in rows[first:last]:
        require(r["dir"] != "cmd" and r["name"] not in ("session", "trap") and
                (r["name"] != "tick" or r["args"]["running_mask"] == 10), "Interrupted service")
    config = rows[first]["args"]
    modes = config["passes"]
    require(modes == ["joint"] or sorted(modes) == sorted(FIXED+EXPERIMENTS), "Incomplete controls")
    journal = (folder/"client.jsonl").read_text().splitlines()
    require(len(journal)*WINDOW == len(modes)*3*LENGTH == rows[last]["args"]["completed"], "Missing client rows")
    client_rows = map(json.loads, journal)
    cursor, seq, results = first, 0, {}
    for mode in modes:
        start = names.index("Comparison started", cursor, last)
        cursor = names.index("Comparison ended", start, last)
        results[mode] = check_pass(rows[start:cursor+1], mode, config["seed"], seq, client_rows)
        seq += 3*LENGTH
    print(json.dumps(dict(verified=seq, results=results), indent=2))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path)
    parser.add_argument("--compare", action="store_true", help="also run all fixed profiles and ablations")
    parser.add_argument("--seed", type=int, default=137)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        try:
            verify(args.verify)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            parser.exit(1, f"Verification failed · {exc}\n")
    else:
        run(args.workdir or Path("run")/time.strftime("synthesize-%Y%m%d-%H%M%S"), args.seed, args.compare)


if __name__ == "__main__":
    main()
