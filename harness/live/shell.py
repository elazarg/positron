"""One volatile workspace. No host commands, filesystem paths or Python evaluation."""

import ast
import re
import struct
import textwrap
from dataclasses import dataclass

MASK = 0xFFFFFFFF
NAME = r"[a-z][a-z0-9_]{0,13}"
TEXT = {"echo": (1, str), "len": (2, len), "upper": (3, str.upper),
        "lower": (4, str.lower), "rev": (5, lambda text: text[::-1])}
HELP = {
    "": "6*7   sum 2 3 5\nf(x)=x*x+1\nf 9    upper hey\nhelp files   where\nhelp math    exit",
    "math": "2+3*4    (8-3)^2\nsum 3 5 8\nf(x)=3*x+1\nf 7   or   f(7)\n32 bit signed",
    "files": "echo hi > note\ncat note\nls     rm note\nRAM on ThinkPad\nhelp text",
    "text": "echo hello\nlen hello\nupper hello\nlower HELLO\nrev hello",
    "where": "T ThinkPad\nP Predator\nTab recalls input\nEsc leaves shell\nBLE is plain text",
}
RESERVED = set(TEXT) | {"sum", "help", "exit", "quit", "where", "ls", "cat", "pwd", "rm",
                        "hw", "clear", "status", "whoami", "uname", "calc", "local"}


def signed(n):
    return ((n + 2**31) & MASK) - 2**31


def multiply(a, b):
    if len(a) + len(b) > 12:
        raise ValueError("Degree limit 10")
    out = [0] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            out[i+j] = signed(out[i+j] + x*y)
    return out


def polynomial(expression, allow_x=False):
    """Lower a restricted expression to coefficients, low degree first."""
    try:
        root = ast.parse(expression.strip().replace("^", "**"), mode="eval")
    except (SyntaxError, ValueError):
        raise ValueError("Try help math") from None

    def lower(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return [signed(node.value)]
        if allow_x and isinstance(node, ast.Name) and node.id == "x":
            return [0, 1]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return multiply([-1 if isinstance(node.op, ast.USub) else 1], lower(node.operand))
        if isinstance(node, ast.BinOp):
            a, b = lower(node.left), lower(node.right)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                result = a + [0] * max(0, len(b)-len(a))
                for i, y in enumerate(b):
                    result[i] = signed(result[i] + (y if isinstance(node.op, ast.Add) else -y))
                return result
            if isinstance(node.op, ast.Mult):
                return multiply(a, b)
            if isinstance(node.op, ast.Pow) and len(b) == 1 and 0 <= b[0] <= 10:
                result = [1]
                for _ in range(b[0]):
                    result = multiply(result, a)
                return result
            if isinstance(node.op, (ast.FloorDiv, ast.Mod)) and len(a) == len(b) == 1:
                if not b[0]:
                    raise ValueError("Division by zero")
                return [signed(a[0] % b[0] if isinstance(node.op, ast.Mod) else a[0] // b[0])]
        raise ValueError("Try help math")

    return lower(root.body)


def evaluate(coefficients, x):
    result = 0
    for coefficient in reversed(coefficients):
        result = signed(result * x + coefficient)
    return result


def rule(mode, name="", coefficients=()):
    if not (1 <= mode <= 8 and (mode == 8 and not name or re.fullmatch(NAME, name))):
        raise ValueError("Invalid rule")
    if len(coefficients) > 11 or (mode == 7) != bool(coefficients):
        raise ValueError("Invalid polynomial")
    packed = struct.pack("<B15sB", mode, name.encode("ascii"), len(coefficients))
    packed += b"".join(struct.pack("<i", c) for c in reversed(coefficients))
    return packed.ljust(64, b"\0")


@dataclass(frozen=True)
class Reply:
    text: str
    slot: int = 0
    payload: bytes = b""

    def packet(self, *, wide=False):
        if self.slot == 255:
            return b"\xff"
        if not 0 <= self.slot <= 32 or len(self.payload) != (64 if self.slot else 0):
            raise ValueError("Invalid reply")
        if wide and self.text == "\n" * 4 and not self.slot:
            return b"\0\x0c\0"
        # Only the old pad needs hard line breaks at 19 columns.
        # The wide renderer wraps at the target's actual right edge.
        lines = []
        for i, part in enumerate(self.text.split("\n")):
            if wide:
                lines.append(part)
                continue
            width = 16 if i == 0 else 18
            lines.extend(textwrap.wrap(part, width, replace_whitespace=False, drop_whitespace=False)
                         or [""])
        if len(lines) > 5:
            lines = lines[:4] + ["..."]
        body = "\n".join(lines).encode("ascii")
        limit = 62 if self.slot else 126
        if len(body) > limit:
            body = body[:limit-3] + b"..."
        return bytes([self.slot]) + self.payload + body + bytes(1)


class Workspace:
    def __init__(self, hardware="Bluetooth VM"):
        self.hardware = hardware
        self.rules = {}
        self.functions = {}
        self.files = {}

    def recover_rules(self, table):
        """Rebuild the installed table only. Never interpret slots as input lines."""
        if len(table) != 32 * 64:
            raise ValueError("Expected the entire rule table")
        rules, functions = {}, {}
        modes = {mode: verb for verb, (mode, _) in TEXT.items()}
        modes.update({6: "sum", 8: ""})
        for offset in range(0, len(table), 64):
            slot = table[offset:offset + 64]
            if not any(slot):
                continue
            mode, raw, count = struct.unpack_from("<B15sB", slot)
            name = raw.split(b"\0", 1)[0].decode("ascii")
            key = name if mode != 8 else "a+b"
            if (offset != 64 * len(rules) or key in rules or count > 11
                    or (mode == 7 and name in RESERVED)
                    or (mode != 7 and name != modes.get(mode))):
                raise ValueError("Unexpected installed rule")
            coefficients = list(reversed(struct.unpack_from(f"<{count}i", slot, 17)))
            if slot != rule(mode, name, coefficients):
                raise ValueError("Noncanonical installed rule")
            if mode == 7:
                functions[key] = coefficients
            rules[key] = len(rules) + 1
        self.rules, self.functions = rules, functions

    def teach(self, text, key, payload):
        if key not in self.rules and len(self.rules) >= 32:
            return Reply(text + "\nRemote only")
        slot = self.rules.setdefault(key, len(self.rules) + 1)
        return Reply(text, slot, payload)

    def answer(self, line):
        if not 1 <= len(line) <= 80 or not all(" " <= c <= "~" for c in line):
            raise ValueError("Invalid input line")
        try:
            return self._answer(line)
        except ValueError as exc:
            return Reply(str(exc))

    def _answer(self, line):
        stripped = line.strip()
        if stripped in ("exit", "quit"):
            return Reply("", 255)
        if stripped in ("help", "?", "hello", "hi", ""):
            return Reply(HELP[""])
        if stripped in ("where", "status"):
            return Reply(f"T ThinkPad\nP Predator\n{len(self.rules)} local rules\n{len(self.files)} session files\nhelp where")
        if stripped == "local":
            return Reply(" ".join(self.rules) or "No rules yet")
        if stripped == "hw":
            return Reply(self.hardware)
        if stripped in ("uname", "uname -a"):
            return Reply("POSITRON x86 BLE")
        if stripped == "whoami":
            return Reply("local user")
        if stripped == "pwd":
            return Reply("/session")
        if stripped == "ls":
            return Reply(" ".join(sorted(self.files)) or "(empty)")
        if stripped == "clear":
            return Reply("\n" * 4)
        verb, _, rest = line.partition(" ")
        if verb == "help":
            return Reply(HELP.get(rest.strip(), HELP[""]))
        if verb in ("cat", "rm"):
            name = rest.strip()
            if name not in self.files:
                return Reply("No such note")
            if verb == "cat":
                return Reply(self.files[name])
            del self.files[name]
            return Reply("Removed " + name)
        save = re.fullmatch(r"echo (.*?)\s*>\s*([A-Za-z0-9_.-]{1,14})", line)
        if save:
            value, name = save.groups()
            if name not in self.files and len(self.files) == 64:
                return Reply("Session full")
            self.files[name] = value
            return Reply("Saved " + name)
        if "|" in line or ">" in line:
            return Reply("Try help files")
        definition = re.fullmatch(rf"({NAME})\(x\)\s*=\s*(.+)", stripped)
        if definition:
            name, expression = definition.groups()
            if name in RESERVED:
                return Reply("Name in use")
            if name not in self.functions and len(self.functions) >= 64:
                return Reply("Session full")
            coeff = polynomial(expression, True)
            self.functions[name] = coeff
            return self.teach(f"Defined {name}\nTry {name} 7", name, rule(7, name, coeff))
        if verb in TEXT and rest:
            mode, fn = TEXT[verb]
            result = str(fn(rest))
            if len(result) > 48:
                return Reply(result)
            return self.teach(result, verb, rule(mode, verb))
        if verb == "sum" and re.fullmatch(r"-?[0-9]+( +-?[0-9]+)*", rest):
            return self.teach(str(signed(sum(map(int, rest.split())))), verb, rule(6, verb))
        call = re.fullmatch(rf"({NAME})(?: +(-?[0-9]+)|\((-?[0-9]+)\))", stripped)
        if call and call[1] in self.functions:
            name = call[1]
            coeff = self.functions[name]
            result = str(evaluate(coeff, int(call[2] or call[3])))
            return self.teach(result, name, rule(7, name, coeff))
        if verb == "calc":
            stripped = rest.strip()
        binary = re.fullmatch(r"([0-9]+)([+*-])([0-9]+)", line)
        if binary:
            a, operation, b = binary.groups()
            x, y = int(a), int(b)
            return self.teach(str(signed({"+": x+y, "-": x-y, "*": x*y}[operation])),
                              "a+b", rule(8))
        if stripped and stripped[0] in "0123456789(+-":
            return Reply(str(polynomial(stripped)[0]))
        return Reply("Unknown input\nTry help or\nf(x)=2*x")
