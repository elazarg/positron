"""Run the fixed public prompts, with no device access and no generated text."""

import json
import subprocess
from pathlib import Path
from time import monotonic_ns

from bench.operator import e3_local as local
from bench.operator.workspace_choices import ENGINE, digest

from .prompt import blocks

HERE = Path(__file__).resolve().parent
BINARY = local.ENGINE.with_name("positron-control-language")
WARMUP = "F<|im_start|>system\rChoose the larger number.<|im_end|>\r<|im_start|>user\r\tA. 2\rB. 1<|im_end|>\r<|im_start|>assistant\r\n"


def decode(line):
    a, b, elapsed, tokens, fixed, reused, peak = line.split()
    return {
        "scores": [float(a), float(b)],
        "us": int(elapsed),
        "tokens": int(tokens),
        "fixed": int(fixed),
        "reused": int(reused),
        "peak_kib": int(peak),
    }


def run_block(execute, block):
    data = WARMUP + "".join(q.line(mode) for mode, q in block)
    start = monotonic_ns()
    try:
        raw = execute([], data=data.encode(), timeout=60 + 8 * len(block))
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(exc.stderr.decode(errors="replace")[-500:]) from exc
    elapsed = (monotonic_ns() - start) // 1000
    ready, warm, *lines = raw.stdout.decode().splitlines()
    state, load, initial = ready.split()
    if state != "ready" or len(lines) != len(block):
        raise ValueError("Incomplete measurements")
    return {
        "load_us": int(load),
        "initial_kib": int(initial),
        "elapsed_us": elapsed,
        "warmup": decode(warm),
    }, [decode(line) for line in lines]


def measure(out):
    if digest(local.BUILD / "llama.tgz") != ENGINE:
        raise ValueError("Use the pinned llama.cpp archive")
    out.mkdir(parents=True)
    with (
        local.pinned(BINARY) as (execute, hashes),
        (out / "answers.jsonl").open("x") as stream,
    ):
        starts = []
        for index, block in enumerate(blocks(), 1):
            print(index, block[0][1].identifier, len(block), flush=True)
            start, rows = run_block(execute, block)
            starts.append(start)
            for (mode, question), row in zip(block, rows, strict=True):
                record = {
                    "case": question.identifier,
                    "mode": mode,
                    "prompt": question.digest(),
                    **row,
                }
                print(
                    json.dumps(record, allow_nan=False, separators=(",", ":")),
                    file=stream,
                )
            stream.flush()
    metadata = {
        "model": local.MODEL,
        "mounts": hashes,
        "threads": 4,
        "archive": ENGINE,
        "source": digest(HERE / "choice.cpp"),
        "blocks": starts,
        "answers": digest(out / "answers.jsonl"),
    }
    (out / "run.json").write_text(json.dumps(metadata, indent=2) + "\n")
