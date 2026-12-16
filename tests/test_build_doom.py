"""The IWAD name is operator input. It must reach the Doom build as data, never as C."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import build_doom

ORDINARY = ("freedoom1.wad", "DOOM.WAD")
# A file name cannot contain "/" or NUL. Everything else is possible.
HOSTILE = ('evil".wad', "back\\slash.wad", "trailing\\", 'a"; int injected = 1; char *rest = ".wad',
           '";\n#include <stdlib.h>\nchar *rest = ".wad', "line\nbreak.wad", "tab\there.wad",
           "what??).wad", "café.wad", "%s%n.wad", '\\"')
LITERAL = r'"(?:[^"\\\n?]|\\[0-7]{3}|\\["\\?])*"'


def decode(literal):
    """Read back the subset of C string syntax the generator is allowed to use."""
    out = bytearray()
    for octal, escaped, plain in re.findall(r'\\([0-7]{3})|\\(["\\?])|([^\\])', literal[1:-1]):
        out += bytes([int(octal, 8)]) if octal else (escaped or plain).encode("ascii")
    return bytes(out)


class IwadReference(unittest.TestCase):
    def generate(self, name, size=5):
        """Write the generated pair for a file with this name and return both texts."""
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (work/"in").mkdir()
        (work/"out").mkdir()
        try:
            iwad = work/"in"/name
            iwad.write_bytes(bytes(size))
        except (OSError, ValueError) as exc:
            self.skipTest(f"this filesystem cannot hold the name {name!r}: {exc}")
        with patch.object(build_doom, "DOOM", work/"out"):
            build_doom.write_iwad_reference(iwad, 0x90000000)
        return work/"out", (work/"out/doom_iwad.h").read_text("utf-8"), (work/"out/doom_iwad.c").read_text("utf-8")

    def defined(self, header):
        lines = [line for line in header.split("\n") if "DOOM_FILENAME" in line]
        self.assertEqual(len(lines), 1, header)
        match = re.fullmatch(r"#define DOOM_FILENAME (.*)", lines[0])
        self.assertIsNotNone(match, header)
        return match.group(1)

    def test_ordinary_names_are_written_unchanged(self):
        for name in ORDINARY:
            with self.subTest(name=name):
                _, header, source = self.generate(name, 7)
                self.assertEqual(self.defined(header), f'"{name}"')
                self.assertIn("#define DOOM_SIZE 7\n", header)
                self.assertIn("(const uint8_t*)0x90000000UL;", source)

    def test_hostile_name_stays_inside_one_string_literal(self):
        for name in HOSTILE:
            with self.subTest(name=name):
                _, header, _ = self.generate(name)
                literal = self.defined(header)
                self.assertRegex(literal, f"^{LITERAL}$")
                self.assertEqual(decode(literal), os.fsencode(name))
                # Nothing but the fixed lines of the template may follow or precede it.
                rest = [line for line in header.split("\n") if "DOOM_FILENAME" not in line]
                self.assertEqual(rest, [line for line in self.generate("a.wad")[1].split("\n")
                                        if "DOOM_FILENAME" not in line])

    def test_the_decoder_rejects_what_the_old_generator_wrote(self):
        """Counterexample for the check itself: raw interpolation must not pass."""
        for name in HOSTILE[:4]:
            self.assertNotRegex(f'"{name}"', f"^{LITERAL}$")

    @unittest.skipUnless(shutil.which("cc"), "needs a host C compiler named cc")
    def test_host_compiler_reads_back_the_exact_bytes(self):
        program = ('#include <stdio.h>\n#include "doom_iwad.h"\nint injected;\n'
                   "int main(void) { fwrite(DOOM_FILENAME, 1, sizeof(DOOM_FILENAME)-1, stdout);"
                   " return DOOM_SIZE != 5; }\n")
        for name in ORDINARY + HOSTILE:
            with self.subTest(name=name):
                out, _, _ = self.generate(name)
                (out/"main.c").write_text(program)
                subprocess.run(["cc", "-std=c99", "-Wall", "-Werror", "-trigraphs", "-o", "check",
                                "main.c", "doom_iwad.c"], cwd=out, check=True, capture_output=True)
                result = subprocess.run([str(out/"check")], capture_output=True, check=True)
                self.assertEqual(result.stdout, os.fsencode(name))


if __name__ == "__main__":
    unittest.main()
