"""One boot, one connection. Compare two passes over the same changing payload."""
import argparse
from functools import lru_cache
import hashlib
import json
import multiprocessing
from pathlib import Path
import socket
from statistics import mean, median
import struct
import tempfile
import time

from harness.worlds.decisions import Interface, Sample, build, evaluate
from harness.worlds.dos.machine import BLOCK, machine
from harness.worlds.optimization import Bandit, Decisions, WINDOW, validate

SECTOR = 512
REQUEST = struct.Struct("<IIH")
REPLY = struct.Struct("<IB512s")
SCHEMA = Interface.parse("classify:reading limit clock:local low high")
RULES = [["reading", "<", "limit", "low"], ["reading", ">", "limit", "high"]]
STAGES = ("repeating", "streaming", "return")
LENGTH = 256


@lru_cache(maxsize=16)
def page(block):
    return hashlib.shake_256(struct.pack("<I", block)).digest(BLOCK)


def requests():
    # Both passes use identical blocks and thresholds. The clock keeps moving.
    for i in range(6 * LENGTH):
        offset = i % LENGTH
        if i // LENGTH % 3 == 1:
            block, limit = (offset % 8) * 513, offset * 233 % 65536
        else:
            block, limit = (offset % 2) * 512, 32000
        yield i+1, block, limit


def client(channel, folder, live):
    responses = []
    with channel:
        channel.settimeout(5)
        origin = time.monotonic_ns()
        for seq, block, limit in requests():
            payload = REQUEST.pack(seq, block, limit)
            start = time.monotonic_ns()
            channel.sendall(payload)
            ticket, action, data = REPLY.unpack(channel.recv(REPLY.size))
            end = time.monotonic_ns()
            if ticket != seq or data != page(block)[:SECTOR]:
                raise ValueError(f"Bad sector or sequence at {seq}")
            reading = int.from_bytes(data[:2], "little")
            if action != (1 if reading < limit else 2 if reading > limit else 0):
                raise ValueError(f"Bad classification at {seq}")
            responses.append([ticket, end-origin, end-start, action, hashlib.sha256(data).hexdigest()])
            if live:
                time.sleep(.01)
    with (folder/"responses.jsonl").open("w") as out:
        for row in responses:
            print(json.dumps(row, separators=(",", ":")), file=out)


def serve(disk, channel, fd):
    program = build(SCHEMA, RULES)
    engine = None
    channel.settimeout(5)
    disk.log.note("Client connected", calls=6*LENGTH)
    for index in range(6 * LENGTH):
        seq, block, limit = REQUEST.unpack(channel.recv(REQUEST.size))
        if index == 3 * LENGTH:
            # Spend the setup cost inside this client's first optimized request.
            disk.optimize()
            engine = Decisions(disk.workshop, SCHEMA, RULES, disk.report, disk.directory)
            disk.log.note("Learning enabled", completed=index)
        data = disk.read(1, fd, block * BLOCK, SECTOR)
        value, = struct.unpack_from("<H", data)
        sample = Sample(seq, (value - 32768, limit - 32768, seq), 7)
        action = engine(sample) if engine else evaluate(disk.workshop, program, sample)
        if seq % 64 == 0:
            disk.sample()
            if engine:
                print(f"{seq:4} · {disk.learner.active:7} · {engine.learner.active:8} · "
                      f"{disk.learner.hits} drive hits · {engine.learner.hits} reused decisions", flush=True)
        channel.sendall(REPLY.pack(seq, action, data))
    disk.log.note("Client served", completed=seq, native=engine.native, reused=engine.learner.hits)


def run(folder, live):
    folder.mkdir(parents=True)
    print(f"Session {folder} · measuring the fixed implementation", flush=True)
    with tempfile.TemporaryFile() as backing, machine(folder, evolve=True) as disk:
        for block in {block for _, block, _ in requests()}:
            backing.seek(block * BLOCK)
            backing.write(page(block))
        backing.flush()
        server, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with server, peer:
            process = multiprocessing.get_context("spawn").Process(target=client, args=(peer, folder, live))
            process.start()
            peer.close()
            try:
                serve(disk, server, backing.fileno())
            finally:
                server.close()
                process.join(5)
                if process.is_alive():
                    process.terminate()
                    process.join()
            if process.exitcode:
                raise ValueError("Client failed")
    return verify(folder)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def replay(layer, reports):
    learner = Bandit(layer, None)
    trials = [s for s in reports if s["layer"] == layer]
    require(len(trials)*WINDOW == 3*LENGTH, "Incomplete trials")
    for i, state in enumerate(trials, 1):
        require(state["calls"] == i*WINDOW and state["token"] == trials[0]["token"], "Broken trial chain")
        if state.get("admission") == "accepted":
            learner.add(validate(layer, {k: state[k] for k in ("spin_us", "cache")}))
        expected = 8 if LENGTH < i*WINDOW <= 2*LENGTH else 2
        require(state["distinct"] == expected and 0 <= state["hits"] <= WINDOW
                and 0 < state["median_ns"] <= state["max_ns"] and state["cpu_ns"] >= 0
                and 0 <= state["extra_polls"] <= WINDOW * 15_500_000, "Invalid observations")
        trial = learner.choose(expected, state["median_ns"], state["cpu_ns"], state["extra_polls"])
        require(all(state.get(k) == v for k, v in trial.items()), "Learning decision diverged")


def verify(folder):
    rows = [json.loads(s) for s in (folder/"transcript.jsonl").read_text().splitlines()]
    require(all(r["seq"] == i for i, r in enumerate(rows)), "Non-contiguous transcript")
    require(rows[0]["name"] == "session" and rows[-1]["args"].get("text") == "rig closed", "Incomplete run")
    events = [r["args"].get("text") for r in rows]
    start, learn, end = [events.index(t) for t in ("Client connected", "Learning enabled", "Client served")]
    require(start < learn < end and rows[learn]["args"]["completed"] == LENGTH*3, "Bad service interval")
    require([r["args"]["hart"] for r in rows[:start] if r["name"] == "run"] == [3, 1]
            and [r["args"]["hart"] for r in rows[end:] if r["name"] == "park"] == [1, 3],
            "Missing workers")
    for r in rows[start:end+1]:
        require(r["dir"] != "cmd" and r["name"] not in ("session", "trap"), "Interruption during service")
        if r["name"] == "tick":
            require(r["args"]["running_mask"] == 10, "Worker stopped")
    records = [json.loads(s) for s in (folder/"responses.jsonl").read_text().splitlines()]
    require(len(records) == rows[end]["args"]["completed"] == 6*LENGTH, "Incomplete responses")
    gaps = []
    prev = 0
    for (seq, block, limit), (ticket, done, duration, action, digest) in zip(requests(), records):
        data = page(block)[:SECTOR]
        value = int.from_bytes(data[:2], "little")
        expected = 1 if value < limit else 2 if value > limit else 0
        require(seq == ticket and digest == hashlib.sha256(data).hexdigest() and action == expected,
                f"Wrong sector, order or action at {seq}")
        require(0 < duration <= done - prev, f"Invalid timing at {seq}")
        gaps.append(done - prev)
        prev = done
    reports = [r["args"]["state"] for r in rows[learn:end] if r["args"].get("text") == "Live optimization"]
    require(len(reports) == 6*LENGTH//WINDOW, "Missing learning windows")
    for layer in ("drive", "decisions"):
        replay(layer, reports)
    samples = [r["args"] for r in rows[start:end] if r["args"].get("text") == "DOS drive sample"]
    served = rows[end]["args"]
    require([s["read"] for s in samples] == [i*SECTOR for i in range(64, len(records)+1, 64)],
            "Missing drive samples")

    def hits(layer):
        return sum(s["hits"] for s in reports if s["layer"] == layer)

    require(samples[-1]["read"] == len(records)*SECTOR and
            samples[-1]["hits"] - samples[len(samples)//2-1]["hits"] == hits("drive"), "Drive totals differ")
    require(hits("decisions") == served["reused"] == 3*LENGTH - served["native"], "Decision totals differ")
    result = {}
    for i, name in enumerate((*STAGES, "all")):
        start = 0 if name == "all" else i * LENGTH
        length = 3*LENGTH if name == "all" else LENGTH
        parts = {}
        for offset, mode in enumerate(("fixed", "adaptive")):
            a = start + offset*3*LENGTH
            ns = sorted(r[2] for r in records[a:a+length])
            parts[mode] = dict(mean_us=round(mean(ns)/1000, 1), median_us=round(median(ns)/1000, 1),
                               p99_us=round(ns[int(.99*length)]/1000, 1), max_us=round(max(ns)/1000, 1),
                               max_gap_us=round(max(gaps[a:a+length])/1000, 1))
        result[name] = parts
    result.update(verified=len(records), longest_gap_us=round(max(gaps)/1000, 1),
                  extra_polls=sum(s["extra_polls"] for s in reports),
                  native=served["native"], reused=served["reused"], drive_hits=hits("drive"))
    print(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, help="fresh recording directory")
    parser.add_argument("--live", action="store_true", help="pace the client by 10 ms per response for the dashboard")
    parser.add_argument("--verify", type=Path, help="check an existing recording offline")
    args = parser.parse_args()
    if args.verify:
        verify(args.verify)
    else:
        run(args.workdir or Path("run")/time.strftime("optimize-%Y%m%d-%H%M%S"), args.live)


if __name__ == "__main__":
    main()
