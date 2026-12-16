"""Test what the ThinkPad controller accepts and sends to its guest."""

import struct
import unittest
from hashlib import sha256

from harness import ble_monitor_screen as ui
from harness.live.program import terminal
from harness.live.shell import HELP, Workspace, evaluate, polynomial, signed


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.shell = Workspace()

    def test_help_fits_the_display(self):
        for topic, content in HELP.items():
            reply = self.shell.answer(("help " + topic).strip())
            self.assertEqual(reply.packet(), b"\0" + content.encode("ascii") + b"\0")

    def test_rebuild_canonical_rules_and_reuse_slots(self):
        packets = [self.shell.answer(s).payload for s in
                   ("6*7", "f(x)=x*x-2", "upper text", "sum 1 2")]
        table = b"".join(packets).ljust(2048, b"\0")
        successor = Workspace()
        successor.recover_rules(table)
        self.assertEqual(successor.rules, self.shell.rules)
        self.assertEqual(successor.functions, self.shell.functions)
        self.assertEqual(successor.answer("f 5").text, "23")
        self.assertEqual(successor.answer("f(x)=x*x").slot, 2)
        self.assertEqual(successor.answer("len hello").slot, 5)
        before = dict(successor.rules)
        for bad in (table[:-1], bytes(64) + table[64:], table[:64]*2 + table[128:],
                    b"\xff" + table[1:], table[:63] + b"x" + table[64:]):
            with self.assertRaises(ValueError):
                successor.recover_rules(bad)
            self.assertEqual(successor.rules, before)

    def test_wide_replies_use_the_guest_line_width(self):
        value = "abcdefghijklmnopqrstuvwxyz0123456789"
        reply = self.shell.answer("upper " + value)
        self.assertIn(b"\n", reply.packet()[65:])
        self.assertEqual(reply.packet(wide=True)[65:], value.upper().encode() + b"\0")
        self.assertEqual(self.shell.answer("clear").packet(wide=True), b"\0\x0c\0")
        for i in range(25):
            self.shell.answer(f"echo x > file{i:02d}")
        result = self.shell.answer("ls").packet(wide=True)
        self.assertEqual(len(result), 128)
        self.assertTrue(result.endswith(b"...\0"))

    def test_no_host_operations_or_path_traversal(self):
        for line in ("ls /", "rm ../file", "cat /etc/passwd", "echo hi > ../file",
                     "__import__('os')", "calc (1).__class__", "f(x)=open('file')"):
            self.assertFalse(self.shell.answer(line).slot)
        self.assertFalse(self.shell.files)
        self.assertFalse(self.shell.functions)
        for line in ("", "a" * 81, "a\0", "\t", "π"):
            with self.assertRaises(ValueError):
                self.shell.answer(line)

    def test_notes_are_private_to_the_workspace(self):
        self.assertEqual(self.shell.answer("echo hello world > note").text, "Saved note")
        self.assertEqual(self.shell.answer("cat note").text, "hello world")
        self.assertEqual(self.shell.answer("ls").text, "note")
        self.assertEqual(Workspace().answer("ls").text, "(empty)")
        self.assertEqual(self.shell.answer("rm note").text, "Removed note")
        self.assertEqual(self.shell.answer("cat note").text, "No such note")

    def test_rule_redefinition_and_capacity(self):
        for i in range(32):
            reply = self.shell.answer(f"f{i}(x)=x+{i}")
            self.assertEqual(reply.slot, i+1)
            self.assertLessEqual(len(reply.packet()), 128)
        self.assertEqual(self.shell.answer("xtra(x)=x+1").slot, 0)
        self.assertEqual(self.shell.answer("xtra 8").text, "9\nRemote only")
        self.assertEqual(self.shell.answer("f1(x)=x^10").slot, 2)
        self.assertEqual(self.shell.answer("f1 2").text, "1024")
        self.assertEqual(self.shell.answer("f1(x)=x^11").slot, 0)
        self.assertEqual(self.shell.answer("f1 2").text, "1024")
        self.assertEqual(self.shell.answer("echo(x)=2").slot, 0)

    def test_compiler_against_independent_arithmetic(self):
        coeff = polynomial("3*x^3 - 4*x + 7", True)
        for x in [0, 1, 99, 2**31-1, -1, 2**32, 165489831]:
            self.assertEqual(evaluate(coeff, x), signed(3*x**3 - 4*x + 7))
        reply = self.shell.answer("f(x)=3*x^3-4*x+7")
        self.assertEqual(reply.payload[16], 4)
        self.assertEqual(struct.unpack_from("<4i", reply.payload, 17), (3, 0, -4, 7))
        self.assertEqual(self.shell.answer("calc 5//0").text, "Division by zero")
        self.assertEqual(self.shell.answer("4*(3+2)").text, "20")
        self.assertEqual(self.shell.answer("2^10000000").slot, 0)

    def test_known_program_and_control_map_layout(self):
        code, _ = ui.screen(0xA36D8086, 0xA3708086)
        self.assertEqual(sha256(code).hexdigest(),
                         "69379ab52f6eb09d3aad0452d17816dbd33bd1f2ca41fb31a7997ec30a5cf91b")
        app = terminal(0xA36D8086, 0xA3708086)
        self.assertEqual(app.digest.hex(),
                         "0820e69d63a31e97ba7557e2b080802b121c1a82a6e960b2b213ab99dbcab675")
        wide = terminal(0xA36D8086, 0xA3708086, wide=True)
        self.assertLessEqual(len(wide.code), 4096)
        self.assertLessEqual(len(wide.assets) + ui.BASE, 35072)
        self.assertLessEqual(len(app.code), 4096)
        self.assertLessEqual(len(app.assets) + ui.BASE, 35072)
        self.assertEqual(self.shell.answer("exit").packet(), b"\xff")
