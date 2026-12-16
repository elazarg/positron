"""Cross-check the decimal wire format, reference evaluator and real ring-3 returns."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
from functools import lru_cache
import mmap
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bench import x86_peer
from harness import x86_boot, x86_lan as lan, x86_operator as op, x86_program as program, x86_relay as relay
from tools import build_x86

START = dict(session="00000000", next=1, last="boot", state="ready", value=43)


class Protocol(unittest.TestCase):
    def test_vectors(self):
        for source, expected in (("x dup mul 1 add", 1850), ("0 1 sub", 2**64-1),
                                 ("x 44 lt 20 7 if", 20), ("x 42 lt 20 7 if", 7),
                                 ("x 43 eq x 1 or 7 if", 43), ("x 6 and 7 xor", 5)):
            self.assertEqual(program.evaluate(source, 43), expected)
            self.assertEqual(program.decode(program.encode(source)), source)
            loaded = op.expected(START, "load "+source)
            self.assertEqual(loaded["value"], 43)
            self.assertEqual(op.expected(loaded, "run")["value"], expected)
        self.assertNotIn("program", START)
        with self.assertRaises(ValueError):
            op.expected(START, "run")
        self.assertEqual(op.code("12345678", 1, "add 8"), "20088383")

    def test_validate(self):
        for text in ["", "x x", "dup", "x if", "1 add", "1 2 if", "x  1 mul", "x\n",
                     "80", "09", "1.0", "-1", "７", "2\t3 add", "loop", "x"+" 1 add"*12]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                op.code(START["session"], 1, "load "+text)
        for body in ("", "80:80", "9", "91", "8080", "8089", "80"+"0183"*12):
            with self.subTest(body=body), self.assertRaises(ValueError):
                program.decode(body)
        with self.assertRaises(ValueError):
            relay.parse(b"@00000000000276000000000000002b\n")
        with self.assertRaises(ValueError):
            relay.parse(b"@00000000000276000000000000002b:99\n")
        self.assertEqual(relay.parse(b"@00000000000276000000000000002b:808182\n"),
                         op.expected(START, "load x dup mul"))

    def test_code_binding(self):
        msg = op.code("12345678", 2, "load x dup mul")
        self.assertTrue(msg.startswith("7003808182"))
        for seq, source in [(3, "x dup mul"), (2, "x dup add")]:
            self.assertNotEqual(msg[-4:], op.code("12345678", seq, "load "+source)[-4:])


# Stack effect of every word. A literal behaves like "x".
EFFECT = {"x": (0, 1), "dup": (1, 2), "if": (3, 1),
          **{word: (2, 1) for word in ("mul", "add", "sub", "xor", "and", "or", "lt", "eq")}}
INPUTS = (0, 1, 2, 7, 8, 43, 79, 80, 999, 2**32-1, 2**32, 2**63-1, 2**63, 2**64-2, 2**64-1)


@lru_cache(maxsize=None)
def finishable(depth, left):
    """Can exactly `left` more words bring a stack of `depth` items to one result?"""
    if not left:
        return depth == 1
    return any(depth >= consume and finishable(depth-consume+produce, left-1)
               for consume, produce in set(EFFECT.values()))


def random_program(rng, length):
    """A valid program of exactly `length` words, chosen among all words that can still finish."""
    tokens, depth = [], 0
    for left in range(length-1, -1, -1):
        words = [word for word, (consume, produce) in EFFECT.items()
                 if depth >= consume and finishable(depth-consume+produce, left)]
        if "x" in words:
            words += ["literal"]*3
        word = rng.choice(words)
        consume, produce = EFFECT["x" if word == "literal" else word]
        depth += produce-consume
        tokens.append(str(rng.randrange(80)) if word == "literal" else word)
    return " ".join(tokens)


def longest_code(length):
    """The valid program of `length` words with the most machine code, by exhaustive search."""
    size = {"7": 2, **{word: len(bytes.fromhex(code)) for word, code in program._NATIVE.items()}}

    @lru_cache(maxsize=None)
    def best(depth, left):
        if not left:
            return (0, ()) if depth == 1 else None
        options = []
        for word in size:
            consume, produce = EFFECT.get(word, (0, 1))
            tail = best(depth-consume+produce, left-1) if depth >= consume else None
            if tail is not None:
                options.append((size[word]+tail[0], (word, *tail[1])))
        return max(options) if options else None

    return " ".join(best(0, length)[1])


class Program(ctypes.Structure):
    _fields_ = [("count", ctypes.c_uint32), ("size", ctypes.c_uint32),
                ("tokens", ctypes.c_uint8 * program.LIMIT),
                ("code", ctypes.c_uint8 * (16*program.LIMIT + 3))]


def host_compiler():
    return next((path for path in map(shutil.which, ("cc", "gcc", "clang")) if path), None)


@unittest.skipUnless(host_compiler(), "No host C compiler (tried cc, gcc and clang). "
                     "gate/x86/program.c was not compiled, so its templates are unchecked here")
class HostCompiled(unittest.TestCase):
    """The gate's own template compiler, built for the host and driven directly.

    The EFI image needs clang and a PE linker. This needs any C compiler, so
    the C table is compared with the Python one wherever the tests run.
    """

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as path:
            lib = Path(path)/"program.so"
            subprocess.run([host_compiler(), "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC",
                            "-O2", "-o", lib, build_x86.SOURCE/"program.c"], check=True)
            cls.lib = ctypes.CDLL(str(lib))
        cls.lib.compile_program.argtypes = [ctypes.POINTER(Program), ctypes.c_char_p, ctypes.c_uint32]
        cls.lib.compile_program.restype = ctypes.c_int
        cls.page = None
        cls.no_execution = None
        if platform.machine() not in ("x86_64", "AMD64"):
            cls.no_execution = f"The host CPU is {platform.machine()}, so the emitted x86-64 code was not executed"
            return
        try:
            cls.page = mmap.mmap(-1, mmap.PAGESIZE, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
        except (OSError, AttributeError, TypeError) as exc:
            cls.no_execution = f"This host refused a writable executable page ({exc}), so the code was not executed"
            return
        cls.addClassCleanup(cls.page.close)
        cls.hold = ctypes.c_char.from_buffer(cls.page)
        cls.addClassCleanup(delattr, cls, "hold")
        cls.call = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_uint64)(ctypes.addressof(cls.hold))
        cls.addClassCleanup(delattr, cls, "call")

    def compile(self, digits, count=None, resident=None):
        """Call the C compiler on decimal digit values, as link.c does."""
        resident = Program() if resident is None else resident
        data = bytes(digits)
        accepted = self.lib.compile_program(ctypes.byref(resident), data, len(data)//2 if count is None else count)
        self.assertIn(accepted, (0, 1))
        return accepted, resident

    def emitted(self, source):
        accepted, resident = self.compile(map(int, program.encode(source)))
        self.assertEqual(accepted, 1, source)
        self.assertEqual(resident.count, len(source.split(" ")))
        self.assertEqual(bytes(resident.tokens[:resident.count]),
                         bytes(int(program.encode(source)[i:i+2]) for i in range(0, 2*resident.count, 2)))
        self.assertLessEqual(resident.size, len(resident.code))
        return bytes(resident.code[:resident.size])

    def run_native(self, code, value):
        """Run reviewed bytes on the host. Only the final trap is replaced, by a return."""
        self.assertEqual(code[-3:], program.RETURN)
        body = b"\x48\x89\xf9" + code[:-2] + b"\xc3"   # mov rcx,rdi; ...; pop rax; ret
        self.page.seek(0)
        self.page.write(body)
        return self.call(value)

    def agree(self, source, inputs=INPUTS):
        """Bytes first. Nothing is executed unless it is exactly what the model predicted."""
        code = self.emitted(source)
        self.assertEqual(code.hex(" "), program.native(source).hex(" "), source)
        for value in () if self.no_execution else inputs:
            self.assertEqual(self.run_native(code, value), program.evaluate(source, value), (source, value))

    def test_emitted_code_was_executed(self):
        """Shows as a skip, with the reason, when the other tests could only compare bytes."""
        if self.no_execution:
            self.skipTest(self.no_execution)
        self.assertEqual(self.run_native(self.emitted("x 1 add"), 41), 42)
        self.assertEqual(self.run_native(self.emitted("x"), 2**64-1), 2**64-1)

    def test_every_template_and_literal(self):
        for word, (consume, _) in EFFECT.items():
            with self.subTest(word=word):
                operands = ["x", "3", "x"][:consume]
                closing = " add" if word == "dup" else ""
                self.agree(" ".join([*operands, word]) + closing)
        for literal in range(80):
            self.assertEqual(self.emitted(str(literal)), bytes([0x6a, literal]) + program.RETURN)
        for source, value, result in (("x 5 lt", 4, 1), ("x 5 lt", 5, 0), ("x 5 eq", 5, 1), ("x 5 eq", 6, 0),
                                      ("x 1 2 if", 0, 2), ("x 1 2 if", 2**63, 1), ("0 x sub", 1, 2**64-1),
                                      ("x x mul", 2**32+1, (2**33+1) % 2**64), ("x 79 sub", 0, 2**64-79)):
            with self.subTest(source=source, value=value):
                self.assertEqual(program.evaluate(source, value), result)
                if not self.no_execution:
                    self.assertEqual(self.run_native(self.emitted(source), value), result)

    def test_random_valid_programs(self):
        rng = random.Random(2026)
        lengths = [n for n in range(1, program.LIMIT+1) if finishable(0, n)]
        self.assertEqual(lengths, [1, *range(3, program.LIMIT+1)])
        for n in range(600):
            source = random_program(rng, program.LIMIT if n % 4 == 0 else rng.choice(lengths))
            with self.subTest(source=source):
                self.agree(source, [*rng.sample(INPUTS, 3), rng.getrandbits(64)])

    def test_size_and_stack_limits(self):
        # Sixteen pushes is the deepest stack that 24 words can still reduce to one result.
        deepest = " ".join(["x", *map(str, range(1, 16)), "add", *["if"]*7])
        at_limit = "x 1 2 if" + " 1 add"*10
        longest = longest_code(program.LIMIT)
        for source in (deepest, at_limit, longest):
            with self.subTest(source=source):
                self.assertEqual(len(source.split(" ")), program.LIMIT)
                self.agree(source)
        self.assertGreater(len(program.native(longest)), len(program.native(deepest)))
        self.assertLessEqual(len(program.native(longest)), len(Program().code))
        # No sequence of 24 words, valid or not, can overrun the code buffer.
        self.assertLessEqual(max(len(bytes.fromhex(code)) for code in program._NATIVE.values())*program.LIMIT
                             + len(program.RETURN), len(Program().code))
        # One word more is refused by both sides, although it would otherwise be valid.
        over = "x" + " 1 add"*12
        self.assertEqual(len(over.split(" ")), program.LIMIT + 1)
        with self.assertRaises(ValueError):
            program.encode(over)
        digits = [8, 0] + [0, 1, 8, 3]*12
        self.assertEqual(self.compile(digits)[0], 0)
        self.assertEqual(self.compile(digits[:-4])[0], 1)

    def test_rejected_programs_leave_the_resident_untouched(self):
        resident = Program()
        self.assertEqual(self.compile(map(int, program.encode("x dup mul 3 add")), resident=resident)[0], 1)
        before = bytes(resident)
        for body in ("8080", "81", "8089", "0183", "010289", "91", "99", "0102", "80018389", "8090",
                     "018081", "80"+"0183"*12, "80"*24, "80"+"81"*23):
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    program.decode(body)
                self.assertEqual(self.compile(map(int, body), resident=resident)[0], 0)
                self.assertEqual(bytes(resident), before)
        # Byte values that are not decimal digits never come from the keyboard or UART reader.
        for digits, count in (([10, 0], 1), ([0, 10], 1), ([255, 255], 1), ([8, 0], 0), ([8, 0]*25, 25)):
            with self.subTest(digits=digits[:4], count=count):
                self.assertEqual(self.compile(digits, count, resident)[0], 0)
                self.assertEqual(bytes(resident), before)
        self.assertEqual(bytes(resident.code[:resident.size]), program.native("x dup mul 3 add"))
        # A later valid program replaces it completely.
        self.assertEqual(self.compile(map(int, program.encode("7")), resident=resident)[0], 1)
        self.assertEqual((resident.count, bytes(resident.code[:resident.size])), (1, program.native("7")))

    def test_random_bodies_are_accepted_by_both_or_neither(self):
        rng = random.Random(7)
        accepted = 0
        for _ in range(4000):
            count = rng.randrange(1, 27)
            # Mostly meaningful codes, so that a useful share of bodies is valid.
            codes = [rng.choice((rng.randrange(80), 80, 81, rng.randrange(82, 91), rng.randrange(100)))
                     for _ in range(count)]
            body = "".join(f"{c:02d}" for c in codes)
            try:
                source = program.decode(body)
            except ValueError:
                source = None
            ok, resident = self.compile(map(int, body))
            self.assertEqual(bool(ok), source is not None, body)
            if source is not None:
                accepted += 1
                self.assertEqual(bytes(resident.code[:resident.size]), program.native(source), source)
        self.assertGreater(accepted, 100)
        self.assertLess(accepted, 3900)

    def test_a_wrong_table_or_a_wrong_result_is_detected(self):
        """The comparison must be able to fail."""
        wrong = dict(program._NATIVE, add=program._NATIVE["sub"])
        with patch.object(program, "_NATIVE", wrong):
            with self.assertRaises(AssertionError):
                self.agree("x 1 add")
            self.agree("x 1 sub")
        if not self.no_execution:
            self.assertNotEqual(self.run_native(self.emitted("x 1 sub"), 5), program.evaluate("x 1 add", 5))


@unittest.skipIf(os.environ.get("POSITRON_NO_QEMU"), "POSITRON_NO_QEMU is set")
@unittest.skipUnless(shutil.which("qemu-system-x86_64") and
                     (x86_boot.OVMF / "OVMF_CODE_4M.fd").is_file() and
                     (build_x86.OUTPUT / "link/manifest.json").is_file(), "Build x86-link and install OVMF")
class Live(unittest.TestCase):
    def test_external_examples_reuse_and_replace(self):
        import threading
        stop = threading.Event()
        key = os.urandom(32)
        with relay.machine(build_x86.verified_image(True), "tcg") as gate, \
                lan.listen("127.0.0.1", 0) as server, ThreadPoolExecutor(1) as pool:
            worker = pool.submit(relay.serve, server, key, gate, None, stop)
            def trial(y, offers):
                result = x86_peer.qualify(*server.getsockname(), key, [(3, y)], offers)
                self.assertNotIn("session", str(result))
                return result["decision"]
            try:
                self.assertEqual(trial(9, ["x", "x dup mul"]), "installed")
                self.assertEqual(trial(9, []), "unchanged")
                saved = gate.state.copy()
                self.assertEqual(trial(6, ["x"]), "declined")
                self.assertEqual(gate.state, saved)
                self.assertEqual(trial(6, ["x 2 mul"]), "replaced")
                with lan.connect(*server.getsockname(), key, 5) as ch:
                    last = op.transact(ch, ch.recv(), "park")
                    self.assertEqual(last["value"], 6)
                    self.assertEqual(last["program"], "x 2 mul")
            finally:
                stop.set()
            worker.result(timeout=5)

    def test_wire_rejection_is_atomic(self):
        with relay.machine(build_x86.verified_image(True), "tcg") as gate:
            def reject(msg):
                gate.port.sendall(b"!" + msg.encode() + b"\n")
                observed = gate.read()
                self.assertEqual(observed, dict(gate.state, state="rejected"))
                gate.state = observed
                gate.confirm()

            def unchecked(body):
                word = 7000 + len(body)//2
                n = int(gate.state["session"], 16) + gate.state["next"]*7919 + word*3571
                for d in body:
                    n = (n*11 + int(d)) % 10000
                return f"{word}{body}{n:04d}"

            reject(op.code(gate.state["session"], 1, "run"))
            first = unchecked("808182")
            gate.submit("load x dup mul")
            reject(first)
            valid = unchecked("800183")
            for msg in [valid[:-1], valid+"0", valid[:4]+"9"+valid[5:], "7"*57, "0" + valid,
                        unchecked(""), unchecked("91"), unchecked("8083"), unchecked("0180"),
                        unchecked("808089"), unchecked("80"+"0183"*12)]:
                reject(msg)
            gate.submit("fault")
            gate.submit("spin")
            gate.submit("run")
            self.assertEqual(gate.state["value"], 1849)
            gate.submit("load x dup sub")
            gate.submit("run")
            self.assertEqual(gate.state["value"], 0)
            gate.submit("park")

    def test_native_differential(self):
        rng = random.Random(67)
        with relay.machine(build_x86.verified_image(True), "tcg") as gate:
            def run(source, answer):
                gate.submit("load "+source)
                gate.confirm()
                gate.submit("run")
                self.assertEqual(gate.state["value"], answer)
            run("0 1 sub", 2**64-1)
            run("x 1 lt 7 8 if", 8)
            run("x 8 eq 7 8 if", 7)
            run("x 0 1 if" + " 1 add"*10, 10)
            operations = ("add", "sub", "mul", "xor", "or", "and", "lt", "eq")
            for n in range(40):
                source = "x " + " ".join(f"{rng.randrange(80)} {rng.choice(operations)}" for _ in range(10))
                run(source, program.evaluate(source, gate.state["value"]))
            gate.submit("park")
