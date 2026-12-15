"""A small, portable state-to-action interface for the RV64 user workshop."""
import base64
from dataclasses import dataclass
import re
import struct

from harness.elf import wrap
from .unix.workshop import Failure, MASK, Program


@dataclass(frozen=True)
class Interface:
    name: str
    inputs: tuple[str, ...]
    actions: tuple[str, ...]

    @classmethod
    def parse(cls, text):
        name, fields, choices = text.split(":")
        inputs, actions = tuple(fields.split()), tuple(choices.split())
        if (not 1 <= len(inputs) <= 16 or not 2 <= len(actions) <= 16 or actions[0] != "local"
                or len(set(inputs)) != len(inputs) or len(set(actions)) != len(actions)
                or any(not re.fullmatch("[a-z][a-z_0-9]{0,23}", word)
                       for word in (name, *inputs, *actions))):
            raise ValueError("Invalid decision interface")
        return cls(name, inputs, actions)

    def describe(self):
        return dict(name=self.name, inputs=self.inputs, actions=self.actions)


@dataclass(frozen=True)
class Sample:
    seq: int
    values: tuple[int, ...]
    allowed: int

    def describe(self, interface):
        return dict(seq=self.seq, values=dict(zip(interface.inputs, self.values)),
                    allowed=[v for i, v in enumerate(interface.actions) if self.allowed & (1 << i)])


def compile_rules(interface, rules):
    """Ordered tests [field, relation, constant-or-field, action]. Fall through to local."""
    if not isinstance(rules, list) or not 1 <= len(rules) <= 32:
        raise ValueError("Expected 1 to 32 rules")
    code = []

    def load(reg, field):
        # a0 points at a word count followed by sign-extended input words.
        offset = 8 * (1 + interface.inputs.index(field))
        code.append(offset << 20 | 10 << 15 | 3 << 12 | reg << 7 | 0x03)  # ld

    def select(index):
        code.extend((index << 20 | 0x513, 0x593, 0x613, 0x73))  # li a0,index; clear a1,a2; ecall

    for rule in rules:
        if not isinstance(rule, list) or len(rule) != 4:
            raise ValueError("Expected [field, comparison, operand, action]")
        left, relation, right, action = rule
        load(5, left)
        if type(right) is int and -32768 <= right <= 32767:
            code.append(((right + 2048) & 0xfffff000) | 6 << 7 | 0x37)  # lui
            code.append((right & 4095) << 20 | 6 << 15 | 6 << 7 | 0x13)  # addi
        else:
            load(6, right)
        # Branch over the four-instruction return when the predicate is false.
        if relation not in ("==", "!=", "<", ">=", ">", "<="):
            raise ValueError("Unknown comparison")
        rs1, rs2 = (6, 5) if relation in (">", "<=") else (5, 6)
        inverse = {"==": 1, "!=": 0, "<": 5, ">=": 4, ">": 5, "<=": 4}[relation]
        code.append(rs2 << 20 | rs1 << 15 | inverse << 12 | 10 << 8 | 0x63)
        select(interface.actions.index(action))
    select(0)
    return struct.pack(f"<{len(code)}I", *code)


def build(interface, spec):
    if isinstance(spec, list):
        code = compile_rules(interface, spec)
    elif isinstance(spec, dict) and set(spec) == {"rv64"} and isinstance(spec["rv64"], str):
        code = bytes.fromhex(spec["rv64"])
    else:
        raise ValueError("Expected decision rules or raw RV64 hex")
    if not 2 <= len(code) <= 4096 or len(code) % 2:
        raise ValueError("Expected 2 to 4096 bytes of RV64 code")
    return Program.decode("0", base64.b64encode(wrap(code)))


def evaluate(workshop, program, sample):
    if program is None:
        return 0
    words = [len(sample.values), *(x & MASK for x in sample.values)]
    return check(workshop.run(program, words), sample)


def check(reply, sample):
    if (reply is None or reply.index or reply.data or not 0 <= reply.value < 16
            or not (1 << reply.value) & sample.allowed):
        raise Failure("Decision outside the advertised actions")
    return reply.value


def infer(samples, labels):
    """Fit one separating comparison per action on selected real observations.

    Unlabelled calls are unknown. Prefer a single observed value over a
    range, then a small constant over an incidental location or clock.
    """
    if not isinstance(labels, list) or not 2 <= len(labels) <= len(samples):
        raise ValueError("Label at least two distinct examples from the observation")
    by_seq = {s["seq"]: s for s in samples}
    rows = {}
    for pair in labels:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Expected [sequence, action] pairs")
        seq, action = pair
        if (type(seq) is not int or seq in rows or seq not in by_seq
                or action not in by_seq[seq]["allowed"]):
            raise ValueError("Missing, repeated or illegal example")
        rows[seq] = action
    actions = set(rows.values())
    if "local" not in actions or len(actions) < 2:
        raise ValueError("Include both local behavior and a new action")
    rules = []
    for action in sorted(actions - {"local"}):
        options = []
        for field in samples[0]["values"]:
            yes = {by_seq[k]["values"][field] for k, a in rows.items() if a == action}
            no = {by_seq[k]["values"][field] for k, a in rows.items() if a != action}
            if yes & no:
                continue
            if len(yes) == 1:
                options.append((0, field, "==", min(yes)))
            if max(yes) < min(no):
                options.append((1, field, "<=", max(yes)))
            if min(yes) > max(no):
                options.append((1, field, ">=", min(yes)))
        if not options:
            raise ValueError("No single comparison separates these examples")
        _, field, op, value = min(options, key=lambda v: (v[0], abs(v[3]), v[1]))
        rules.append([field, op, value, action])
    return rules
