"""Cross-check the decimal wire format, reference evaluator and real ring-3 returns."""
from concurrent.futures import ThreadPoolExecutor
import os
import random
import shutil
import unittest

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
