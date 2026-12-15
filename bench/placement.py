"""An MPI collective with locally compiled routing. Launch with mpiexec -n 4."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from bench.optimize import require
from bench.portable import rv32
from harness.worlds.dos.machine import INSTALL, machine
from harness.worlds.dos.synthesis import grow, index


def distribution(keys, size, mask):
    loads = [0]*size
    for key in keys:
        loads[index(key, mask) % size] += 1
    return loads


def balance(keys, size):
    def cost(mask):
        loads = distribution(keys, size, mask)
        return max(loads), sum(n*n for n in loads)
    return grow(cost, (len(keys)+size-1)//size)


def run(folder, comm):
    from mpi4py import MPI
    rank, size = comm.rank, comm.size
    require(size == 4, "Run four MPI processes")
    local = folder/f"node-{rank}"
    local.mkdir(parents=True)
    epoch, active = 0, 1
    history = []
    with machine(local) as disk:
        kernel = disk.request(INSTALL, payload=struct.pack("<I", active))
        for turn, shift in enumerate((9, 9, 9, 12, 12)):
            # Batched unit jobs. No transfer of persistent mutable state.
            keys = [((rank*16+j+1) << shift) for j in range(16)]
            slots = rv32(kernel, [(key, 0, b"") for key in keys])
            buckets = [[] for _ in range(size)]
            for j, (key, (slot, _)) in enumerate(zip(keys, slots)):
                require(slot == index(key, active), "Rank disagrees with installed route")
                buckets[slot % size].append((epoch, rank*16+j, key))
            if turn == 2 and rank == 0:
                buckets[0].append((epoch-1, 0, keys[0]))
            items = [job for batch in comm.alltoall(buckets) for job in batch]
            work = [(ticket, key) for generation, ticket, key in items if generation == epoch]
            stale = comm.allreduce(len(items)-len(work), op=MPI.SUM)
            require(stale == int(turn == 2), "Wrong stale count")
            complete = comm.allgather(work)
            jobs = sorted(job for batch in complete for job in batch)
            require(jobs == [(j, (j+1) << shift) for j in range(64)], "Missing or duplicate job")
            observed = [key for _, key in jobs]
            proposed = balance(observed, size)
            candidate = disk.request(INSTALL, payload=struct.pack("<I", proposed))
            digest = sha256(candidate[0]).hexdigest()
            # Inject one veto before the first transition. The routing function
            # used by this rank is the captured image until all ranks agree.
            votes = comm.allgather((epoch, proposed, digest, not (rank == 2 and turn == 0)))
            approve = all(v == (epoch, proposed, digest, True) for v in votes)
            result = dict(turn=turn, epoch=epoch, mask=active, loads=list(map(len, complete)), stale=stale,
                          proposed=proposed, slot=candidate[0].hex(), digest=digest, approved=approve)
            disk.log.note("Placement vote", source="controller", state=result)
            history.append(result)
            if approve and active != proposed:
                epoch, active, kernel = epoch+1, proposed, candidate
    if rank == 0:
        report = dict(mpi=MPI.Get_library_version().splitlines()[0], records=len(history)*64, history=history)
        (folder/"placement.json").write_text(json.dumps(report, indent=2)+"\n")
        print(json.dumps(report, indent=2))


def verify(folder):
    report = json.loads((folder/"placement.json").read_text())
    history = report["history"]
    require(len(history) == 5 and report["records"] == 320, "Partial run")
    for rank in range(4):
        path = folder/f"node-{rank}"/"transcript.jsonl"
        notes = [r["args"]["state"] for r in map(json.loads, path.read_text().splitlines())
                 if r["args"].get("text") == "Placement vote"]
        require(history == notes, "Ranks disagree")
    epoch, mask = 0, 1
    for turn, shift in enumerate((9, 9, 9, 12, 12)):
        keys = [(j+1) << shift for j in range(64)]
        proposal = balance(keys, 4)
        h = history[turn]
        require(h["turn"] == turn and h["epoch"] == epoch and h["mask"] == mask
                and h["loads"] == distribution(keys, 4, mask) and h["approved"] == (turn != 0)
                and h["stale"] == int(turn == 2) and h["proposed"] == proposal
                and sha256(bytes.fromhex(h["slot"])).hexdigest() == h["digest"], "Bad placement vote")
        if h["approved"] and mask != proposal:
            epoch, mask = epoch + 1, proposal
    print("Verified four placement histories, five batches and one delayed job")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--workdir", type=Path)
    mode.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.verify:
        return verify(args.verify)
    from mpi4py import MPI
    try:
        run(args.workdir, MPI.COMM_WORLD)
    except Exception:
        import traceback
        traceback.print_exc()
        MPI.COMM_WORLD.Abort(1)


if __name__ == "__main__":
    main()
