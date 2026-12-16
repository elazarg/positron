"""A compact decimal encoding of straight-line functions on one 64-bit value."""
from __future__ import annotations

import re

WORDS = ("x", "dup", "mul", "add", "sub", "xor", "and", "or", "lt", "if", "eq")
LIMIT = 24
MASK = (1 << 64) - 1


def evaluate(source, value):
    """Reference semantics independent of the gate's native code generator."""
    if not isinstance(source, str) or not 1 <= len(source) <= LIMIT * 4:
        raise ValueError("Expected a short program")
    tokens = source.split(" ")
    if len(tokens) > LIMIT:
        raise ValueError(f"Maximum {LIMIT} instructions")
    stack = []
    for t in tokens:
        if re.fullmatch(r"0|[1-9]|[1-7][0-9]", t):
            stack.append(int(t))
        elif t == "x":
            stack.append(value)
        elif t == "dup" and stack:
            stack.append(stack[-1])
        elif t == "if" and len(stack) >= 3:
            no, yes, condition = stack.pop(), stack.pop(), stack.pop()
            stack.append(yes if condition else no)
        elif t in WORDS[2:] and t != "if" and len(stack) >= 2:
            b, a = stack.pop(), stack.pop()
            stack.append({"add": a+b, "sub": a-b, "mul": a*b, "xor": a^b,
                          "and": a&b, "or": a|b, "lt": int(a < b), "eq": int(a == b)}[t] & MASK)
        else:
            raise ValueError("Bad token or insufficient operands in program")
    if len(stack) != 1:
        raise ValueError("Program must leave one result")
    return stack[0]


def encode(source):
    evaluate(source, 0)
    return "".join(f"{80 + WORDS.index(t) if t in WORDS else int(t):02d}" for t in source.split())


def decode(digits):
    if not re.fullmatch(rf"(?:[0-9]{{2}}){{1,{LIMIT}}}", digits):
        raise ValueError("Malformed program")
    tokens = []
    for i in range(0, len(digits), 2):
        n = int(digits[i:i+2])
        if n >= 80 + len(WORDS):
            raise ValueError("Unknown instruction")
        tokens.append(str(n) if n < 80 else WORDS[n-80])
    source = " ".join(tokens)
    evaluate(source, 0)
    return source
