"""Time the RV64 read-effect planner from entry to its ready breakpoint."""

import argparse
import json
from hashlib import sha256
from itertools import product
from pathlib import Path
from time import perf_counter_ns

from harness.elf import ElfImage
from harness.rig.gateport import GatePortConfig, GatePortRig

from . import effects, guest

REFERENCE = guest.ROOT / "bench/results/reflex-lab/effects-9432cafd/run.json"


def measure(previous):
    old = ElfImage.from_file(previous)
    _, data = old.flat()
    recorded = json.loads(REFERENCE.read_bytes())
    guest.require(
        {"bytes": len(data), "sha256": sha256(data).hexdigest()} == recorded["checker"],
        "Rebuild the original planner with the pinned toolchain",
    )
    images = {"original": old, "compact": guest.build_checker("effects")}
    boots = []
    # Six pairs. Reverse both the boot order and the task order in every
    # other pair. Include the first call, including any QEMU translation.
    for pair in range(6):
        tasks = list(product((0, 1), repeat=2))
        order = list(images)
        if pair % 2:
            order.reverse()
            tasks.reverse()
        for name in order:
            with GatePortRig(GatePortConfig(kernel=str(guest.GATE))) as port:
                guest.prepare(port)
                image = images[name]
                checker = guest.load_checker(port, image)
                runs = []
                for slack, feedback in tasks:
                    start = perf_counter_ns()
                    effects.Resident(port, image, a0=slack, a1=feedback)
                    elapsed = perf_counter_ns() - start
                    runs.append({"slack": slack, "feedback": feedback, "ns": elapsed})
                boots.append(
                    {
                        "pair": pair,
                        "planner": name,
                        "checker": checker,
                        "runs": runs,
                        "stack_changed_bytes_from_top": guest.stack_depth(port),
                    }
                )
    return boots


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "previous", type=Path, help="Locally built reference effects ELF"
    )
    print(json.dumps(measure(parser.parse_args().previous), indent=2))
