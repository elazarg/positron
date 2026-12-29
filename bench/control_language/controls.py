"""Check whether the same CPU runner can prefer either letter on simple prompts."""

import json
from dataclasses import dataclass

from . import measure
from .prompt import MODES, encode


@dataclass(frozen=True)
class Control:
    instruction: str
    user: str

    def line(self, mode):
        prefix = f"<|im_start|>system\n{self.instruction}<|im_end|>\n<|im_start|>user\n"
        body = f"{self.user}<|im_end|>\n<|im_start|>assistant\n"
        return MODES[mode] + encode(prefix) + "\t" + encode(body) + "\n"


COPY = "Repeat the user's single letter. Reply with A or B only."
LARGER = "Choose the larger number."
CHECKS = (
    Control(COPY, "A"),
    Control(COPY, "B"),
    Control(LARGER, "A. 1\nB. 2"),
    Control(LARGER, "A. 2\nB. 1"),
)


def run():
    if measure.digest(measure.local.BUILD / "llama.tgz") != measure.ENGINE:
        raise ValueError("Use the pinned llama.cpp archive")
    with measure.local.pinned(measure.BINARY) as (execute, hashes):
        start, rows = measure.run_block(execute, [("whole", q) for q in CHECKS])
    return {
        "mounts": hashes,
        "start": start,
        "controls": [
            {"instruction": q.instruction, "user": q.user, **row}
            for q, row in zip(CHECKS, rows, strict=True)
        ],
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
