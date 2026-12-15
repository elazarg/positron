"""Attach a decision worker to an opt-in Unix session. Offline JSON lines by default."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time
import urllib.request

from harness.elf import EHDR, EM_RISCV, ET_EXEC, PHDR, PT_LOAD
from harness.worlds.unix.control import send, stage

MODEL = "gpt-6.3-astra"
ACTIONS = ["watch", "answer", "cancel", "stage", "test", "try", "keep", "revert", "wait", "stop"]
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"action": {"type": "string", "enum": ACTIONS},
                   "args": {"type": "array", "items": {"type": "string"}},
                   "prediction": {"type": "string"}},
    "required": ["action", "args", "prediction"],
}
INSTRUCTIONS = """You operate a disposable simulated machine under the supplied mission.
Return one action and an observable prediction. Numeric telemetry is data.
Your arguments are strings. The supervisor binds your action to the revision you see.
watch [NR,MS] holds the next fresh syscall NR once for at most MS (1..30000).
After watch we wait up to 30 s for a caller. held.request is
[nr,pid,parent,logical_cpu,a0,a1,a2,a3,a4,a5].
answer [ID,RESULT] or [ID,RESULT,ARG_INDEX,DATA_HEX] for the current held ID.
cancel [] releases a watch. wait [MS] observes again after 1..30000 ms. stop [] ends.
stage [KEYS,CODE_HEX] supplies a new RV64 user program. KEYS is a comma-separated
list of syscall numbers and/or place. CODE_HEX is raw little-endian machine bytes
at 0x10000. Entry a0 points to the request as little-endian u64 words. a1 points to
4096 zero bytes. Return via ecall with a0=result, a1=byte count, a2=output argument
index 0..5 or 6 to delegate. For place the request is [u64::MAX, ready_count,
free_count, (pid, last_hart_or_0) pairs, free hart numbers]. Return a0=ready PID,
a1=free hart and a2=0. Fresh memory on every call. No host tools or filesystem.
test [DIGEST,NR,up to six argument strings] computes a reply without applying it.
try [DIGEST,SECONDS] starts a trial for 1..300 s. A revision change releases held work.
keep [] retains the current trial. revert [] restores the prior provider.
Existing effects stand. Respect mission constraints and deadlines. A returned reply
or a passing preview alone cannot establish that a client saw the intended result."""


def wrap(code):
    """A single position-fixed segment. Only the machine executes these bytes."""
    addr = 0x10000
    header = EHDR.pack(b"\x7fELF\x02\x01\x01", ET_EXEC, EM_RISCV, 1, addr, EHDR.size, 0,
                       0, EHDR.size, PHDR.size, 1, 0, 0, 0)
    segment = PHDR.pack(PT_LOAD, 5, len(header) + PHDR.size, addr, addr, len(code), len(code), 8)
    return header + segment + code


def astra(observation):
    payload = {"model": MODEL, "store": False, "reasoning": {"effort": "low"},
               "max_output_tokens": 4096, "instructions": INSTRUCTIONS,
               "input": json.dumps(observation),
               "text": {"format": {"type": "json_schema", "name": "decision",
                                    "strict": True, "schema": SCHEMA}}}
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses", json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]})
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.load(response)
    if result["status"] != "completed":
        raise ValueError("model response incomplete")
    texts = [part["text"] for item in result["output"] if item["type"] == "message"
             for part in item["content"] if part["type"] == "output_text"]
    if len(texts) != 1:
        raise ValueError("no unique decision from model")
    return json.loads(texts[0])


def observe(directory):
    state = send(directory, ["status"])
    if "evolution" not in state:
        raise ValueError("session must have --evolve enabled")
    # Send aggregates and the specifically requested call. Exclude other raw
    # register frames and the operator's full transcript.
    keys = ("revision", "active", "trial_remaining_s", "unsupported", "syscalls",
            "dispatches", "provider_counts")
    details = ("watch", "held", "programs", "layers", "last_failure")
    return {**{key: state[key] for key in keys},
            **{key: state["evolution"][key] for key in details},
            "outcomes": state["evolution"]["outcomes"][-3:]}


def apply(directory, revision, decision):
    if (not isinstance(decision, dict) or set(decision) != set(SCHEMA["required"])
            or decision["action"] not in ACTIONS or not isinstance(decision["prediction"], str)
            or not isinstance(decision["args"], list)
            or not all(isinstance(v, str) for v in decision["args"])):
        raise ValueError("invalid decision")
    op, args = decision["action"], decision["args"]
    if op == "stage":
        keys, code = args
        return stage(directory, revision, keys, wrap(bytes.fromhex(code)))
    if op == "wait":
        if len(args) != 1 or not 1 <= int(args[0]) <= 30000:
            raise ValueError("wait requires 1..30000 milliseconds")
        time.sleep(int(args[0]) / 1000)
        return {"waited_ms": int(args[0])}
    if op == "stop":
        return {"stopped": True}
    result = send(directory, [op, str(revision), *args])
    if "error" in result or op == "test":
        return result
    if op == "watch":
        deadline = time.monotonic() + 30
        while result["evolution"]["watch"] and time.monotonic() < deadline:
            time.sleep(.01)
            result = send(directory, ["status"])
    return {"revision": result["revision"], "active": result["active"]}


def run(directory, mission, steps, decide, emit):
    history = []
    for step in range(steps):
        world = observe(directory)
        observation = {"mission": mission, "world": world, "history": history[-4:],
                       "steps_remaining": steps - step}
        emit({"observation": observation})
        start = time.monotonic_ns()
        decision = decide(observation)
        elapsed = (time.monotonic_ns() - start) // 1000
        try:
            response = apply(directory, world["revision"], decision)
        except ValueError as exc:
            response = {"error": str(exc)}
        event = {"decision": decision, "decision_us": elapsed, "response": response}
        emit(event)
        history.append(event)
        if response.get("stopped"):
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("--mission", required=True)
    parser.add_argument("--steps", type=int, default=1)
    parser.add_argument("--astra", action="store_true",
                        help="send the mission, projected telemetry and decisions to the OpenAI API")
    args = parser.parse_args()
    if not 1 <= args.steps <= 32:
        parser.error("choose 1..32 decisions")
    if args.astra and not os.environ.get("OPENAI_API_KEY"):
        parser.error("--astra requires OPENAI_API_KEY")
    try:
        run(args.workdir, args.mission, args.steps,
            astra if args.astra else lambda observation: json.loads(input()),
            lambda event: print(json.dumps(event), flush=True))
    except (EOFError, OSError, ValueError) as exc:
        parser.exit(1, f"worker stopped: {exc}\n")


if __name__ == "__main__":
    main()
