"""Offer one additional profile to a running learner. Inference never blocks service."""
import argparse
from collections import deque
import json
from pathlib import Path
import re

from .decision import decide
from harness.worlds.dos.assist import write_atomic
from harness.worlds.optimization import validate

SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"spin_us": {"type": "integer"}, "cache": {"type": "integer"}},
          "required": ["spin_us", "cache"]}
INSTRUCTIONS = """Suggest a new strategy for the observed layer. Minimize median service time
plus average host thread CPU per call, both in nanoseconds, plus a quarter ns per
extra guest poll. Each window has 8 calls. extra_polls is the window total.
Choose a spin_us limit of 0..100 before yielding while waiting on a processor.
For drive, cache=0 means direct indexing. A cache number 1..32 XORs the block
number with itself shifted right by that many bits before indexing 512 slots.
direct and folded use 0 and 9 respectively, both with no host spin. The ready-
variants give the guest up to 15.5M extra idle polls. Your guest uses the short wait.
For decisions, cache=0..128 sets the exact memo table capacity. fresh clears a
2 MiB window per call. resident reuses read-only code. spin adds 25 us of
polling to resident. memo adds 32 cache entries to resident. Your strategy
uses resident code and may combine spin and cache. The learner will test
your suggestion on future calls. Use integers only."""


def observe(folder, layer):
    windows = deque(maxlen=12)
    token = None
    with (folder/"transcript.jsonl").open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n"):
                break
            args = json.loads(line)["args"]
            if args.get("text") in ("rig closed", "Client served"):
                raise ValueError("Session has ended")
            if args.get("text") != "Live optimization" or args["state"]["layer"] != layer:
                continue
            state = args["state"]
            if state.get("token") != token:
                windows.clear()
                token = state.get("token")
            windows.append(state)
    if not windows or not windows[-1].get("accepting") or not re.fullmatch("[0-9a-f]{24}", token or ""):
        raise ValueError("No open proposal slot for this layer")
    fields = ("context", "distinct", "profile", "hits", "median_ns", "max_ns", "cpu_ns", "extra_polls", "costs")
    return token, dict(layer=layer, windows=[{k: w[k] for k in fields} for w in windows])


def submit(folder, layer, token, proposal):
    validate(layer, proposal)
    if observe(folder, layer)[0] != token:
        raise ValueError("Binding changed while thinking")
    write_atomic(folder / (".opt-" + token), json.dumps(proposal).encode(), exclusive=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("layer", choices=["drive", "decisions"])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--offer", type=json.loads, metavar="JSON", help="integer spin_us and cache")
    source.add_argument("--model", help="send up to twelve timing windows to the selected OpenAI model")
    args = parser.parse_args()
    try:
        token, observation = observe(args.session, args.layer)
        proposal = args.offer
        if args.model:
            proposal = decide(observation, args.model, INSTRUCTIONS, SCHEMA)
        elif proposal is None:
            print(json.dumps(observation, indent=2))
            return
        submit(args.session, args.layer, token, proposal)
        print("Queued", proposal, "· inspect later windows for admission and measured results")
    except (ValueError, OSError, KeyError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
