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


# One fixed x86-64 sequence per word, written from the instruction set
# reference. RCX holds VALUE on entry. The operand stack is the machine stack.
_NATIVE = {
    "x":   "51",                                    # push rcx
    "dup": "58 50 50",                              # pop rax; push rax; push rax
    "mul": "5a 58 48 0f af c2 50",                  # pop rdx; pop rax; imul rax,rdx; push rax
    "add": "5a 58 48 01 d0 50",                     # ... add rax,rdx
    "sub": "5a 58 48 29 d0 50",                     # ... sub rax,rdx
    "xor": "5a 58 48 31 d0 50",                     # ... xor rax,rdx
    "and": "5a 58 48 21 d0 50",                     # ... and rax,rdx
    "or":  "5a 58 48 09 d0 50",                     # ... or rax,rdx
    "lt":  "5a 58 48 39 d0 0f 92 c0 0f b6 c0 50",   # ... cmp rax,rdx; setb al; movzx eax,al
    "if":  "5a 58 41 58 4d 85 c0 48 0f 44 c2 50",   # pop rdx; pop rax; pop r8; test r8,r8; cmovz rax,rdx
    "eq":  "5a 58 48 39 d0 0f 94 c0 0f b6 c0 50",   # ... cmp rax,rdx; sete al; movzx eax,al
}
RETURN = bytes.fromhex("58 cd 80")                  # pop rax; int 0x80


def native(source):
    """Predict the exact bytes the gate installs for a valid program.

    This table is kept apart from the C one in gate/x86/program.c so a host
    test can compare the two and run the result against `evaluate`.
    """
    evaluate(source, 0)
    code = bytearray()
    for t in source.split(" "):
        code += bytes.fromhex(_NATIVE[t]) if t in _NATIVE else bytes([0x6a, int(t)])  # push imm8
    return bytes(code) + RETURN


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
