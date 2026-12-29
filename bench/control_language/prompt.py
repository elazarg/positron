"""Present exactly the same evidence through three sets of field names."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby, product

from .cases import Decision, Pair, cases

NAMES = ("source", "role", "position")
MODES = {"whole": "F", "split": "S", "reuse": "C"}


def encode(text):
    if any(marker in text for marker in ("\r", "\t", "\0")):
        raise ValueError("Unexpected record delimiter")
    return text.replace("\n", "\r")


@dataclass(frozen=True)
class Question:
    pair: Pair
    decision: Decision
    fields_reversed: bool
    actions_reversed: bool
    names: str

    @property
    def identifier(self):
        return "/".join(
            (
                self.pair.task.name,
                self.pair.name,
                "backward" if self.fields_reversed else "forward",
                "go" if self.decision.proceed else "hold",
                "BA" if self.actions_reversed else "AB",
                self.names,
            )
        )

    def prompt(self):
        task = self.pair.task
        fields = list(zip(task.fields, self.decision.values, strict=True))
        if self.fields_reversed:
            fields.reverse()
        glossary = ", ".join(role for (_, role), _ in fields)
        prefix = (
            "<|im_start|>system\nChoose the next step from the evidence. "
            + task.rule
            + "\nFields in order are "
            + glossary
            + ". Reply with A or B only.<|im_end|>\n<|im_start|>user\n"
        )
        lines = []
        for i, ((source, role), value) in enumerate(fields, start=1):
            key = {"source": source, "role": role, "position": str(i)}[self.names]
            if isinstance(value, bool):
                value = "yes" if value else "no"
            lines.append(f"{key} = {value}")
        a, b = task.actions[:: -1 if self.actions_reversed else 1]
        lines.extend((f"A. {a}", f"B. {b}"))
        return prefix, "\n".join(lines) + "<|im_end|>\n<|im_start|>assistant\n"

    def digest(self):
        return sha256("".join(self.prompt()).encode()).hexdigest()

    def line(self, mode):
        prefix, evidence = self.prompt()
        return MODES[mode] + encode(prefix) + "\t" + encode(evidence) + "\n"

    def proceed(self, scores):
        # An exact tie gives no recommendation to proceed.
        a, b = scores
        return b > a if self.actions_reversed else a > b


def blocks():
    """Warm once per task and field order. Reverse the whole schedule on pass 2."""
    groups = []
    for _, group in groupby(cases(), key=lambda p: p.task):
        pairs = list(group)
        for reverse in (False, True):
            questions = []
            for pair, swap, names in product(pairs, (False, True), NAMES):
                for decision in (pair.positive, pair.negative):
                    questions.append(Question(pair, decision, reverse, swap, names))
            groups.append(questions)
    for direction in (1, -1):
        for group in groups[::direction]:
            yield [
                (mode, question)
                for mode in list(MODES)[::direction]
                for question in group[::direction]
            ]
