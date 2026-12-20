"""Inputs that made the gate budget under-count, one case per defect."""
import os
import tempfile
import unittest

from tools import kloc


class Controls(unittest.TestCase):
    def test_native_input_inventory(self):
        units = [("startup.S", b"# comment\n#include \"x.h\"\nret"),
                 ("x.h", b"/* comment */\nint x;")]
        self.assertEqual(kloc.native_lines(units), {"startup.S": 2, "x.h": 1})
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            kloc.native_lines(units + [("x.h", b"int other;")])
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            kloc.native_lines([("unknown", b"int x;")])

    def test_plain_code_comments_and_test_modules(self):
        src = ("// a comment\n\nfn a() {}\n/* block\n   comment */\nfn b() {}\n"
               "#[cfg(test)]\nmod t {\n    fn hidden() {}\n}\nfn c() {}\n")
        self.assertEqual(kloc.strip_rust(src), ["fn a() {}", "fn b() {}", "fn c() {}"])

    def test_rust_block_comments_nest_and_c_comments_do_not(self):
        src = "/* a /* b */\nx\n*/\ny\n"
        self.assertEqual(kloc.strip_rust(src), ["y"])
        self.assertEqual(kloc.strip_c(src), ["x", "*/", "y"])

    def test_lifetimes_and_quote_characters_do_not_open_literals(self):
        src = ("fn f<'a>(x: &'a str) -> &'a str { x }\n"
               "const Q: char = '\"';\nconst B: u8 = b'\\'';\n// gone\nfn g() {}\n")
        self.assertEqual(len(kloc.strip_rust(src)), 4)
        self.assertEqual(kloc.strip_c("char q = '\"'; /* gone */\nint x;\n"), ["char q = '\"';", "int x;"])


class TestOnlyItems(unittest.TestCase):
    def test_one_line_attribute_and_item_spends_the_attribute(self):
        for item in ("use x;", "mod tests;", "fn t() {}", "#[allow(dead_code)] const T: u8 = 1;"):
            with self.subTest(item=item):
                src = f"fn first() {{}}\n#[cfg(test)] {item}\nfn ships() {{}}\nfn also() {{}}\n"
                self.assertEqual(kloc.strip_rust(src), ["fn first() {}", "fn ships() {}", "fn also() {}"])

    def test_one_line_attribute_that_opens_a_block_still_hides_it(self):
        src = "#[cfg(test)] mod t {\n    fn hidden() {}\n}\nfn ships() {}\n"
        self.assertEqual(kloc.strip_rust(src), ["fn ships() {}"])

    def test_stacked_attributes_stay_armed_for_the_item(self):
        src = "#[cfg(test)]\n#[allow(dead_code)]\nfn hidden() {\n}\nfn ships() {}\n"
        self.assertEqual(kloc.strip_rust(src), ["fn ships() {}"])

    def test_brace_in_a_literal_inside_a_test_block_does_not_swallow_the_file(self):
        for literal in ('"{"', "'{'", 'r#"{ " {"#', '"\\"{"', 'b"{{"'):
            with self.subTest(literal=literal):
                src = (f"#[cfg(test)]\nmod t {{\n    const OPEN: &[u8] = {literal}.as_bytes();\n}}\n"
                       "fn ships() {}\nfn also() {}\n")
                self.assertEqual(kloc.strip_rust(src), ["fn ships() {}", "fn also() {}"])

    def test_closing_brace_in_a_literal_does_not_end_the_test_block_early(self):
        src = '#[cfg(test)]\nmod t {\n    const CLOSE: &str = "}";\n    fn hidden() {}\n}\nfn ships() {}\n'
        self.assertEqual(kloc.strip_rust(src), ["fn ships() {}"])

    def test_attribute_text_inside_a_string_is_not_an_attribute(self):
        src = 'const HELP: &str = "\n#[cfg(test)]\n";\nfn ships() {}\n'
        self.assertEqual(len(kloc.strip_rust(src)), 4)


class Literals(unittest.TestCase):
    def test_comment_opener_in_a_string_hides_nothing(self):
        for opener in ('"/*"', '"a /* b"', 'r"/*"', 'r#"" /*"#', 'b"/*"', '"\\"/*"'):
            with self.subTest(opener=opener):
                src = f"const GLOB: &str = {opener};\nfn ships() {{}}\nfn also() {{}}\n/* real */\nfn last() {{}}\n"
                self.assertEqual(kloc.strip_rust(src), [f"const GLOB: &str = {opener};", "fn ships() {}",
                                                       "fn also() {}", "fn last() {}"])
        src = 'const char *glob = "/*";\nint ships;\n/* real */\nint last;\n'
        self.assertEqual(kloc.strip_c(src), ['const char *glob = "/*";', "int ships;", "int last;"])

    def test_line_comment_marker_in_a_string_is_kept(self):
        src = 'const URL: &str =\n    "//example.invalid";\nfn ships() {}\n'
        self.assertEqual(len(kloc.strip_rust(src)), 3)

    def test_lines_of_a_multi_line_string_ship(self):
        src = 'global_asm!("\n    // counted: the assembler sees this text\n    wfi\n");\nfn ships() {}\n'
        self.assertEqual(len(kloc.strip_rust(src)), 5)

    def test_unterminated_c_string_ends_at_the_line(self):
        self.assertEqual(kloc.strip_c('#error "oops\n/* gone */\nint ships;\n'), ['#error "oops', "int ships;"])


class Assembly(unittest.TestCase):
    def test_hash_is_a_comment_in_plain_assembly(self):
        src = "csrr t0, mhartid  # a comment\n; whole line\n// also\n# include nothing\nwfi\n"
        self.assertEqual(kloc.strip_asm(src), ["csrr t0, mhartid", "wfi"])

    def test_preprocessor_directives_ship_in_preprocessed_assembly(self):
        src = ('#include "boot.h"\n#define FRAME 64 // bytes\n  # ifdef OPERATOR_LINK\n'
               "# A prose comment. Only #PF has an error word.\n"
               "    sub $FRAME, %rsp  # trailing\n#endif\n")
        self.assertEqual(kloc.strip_asm(src, preprocessed=True),
                         ['#include "boot.h"', "#define FRAME 64", "# ifdef OPERATOR_LINK",
                          "sub $FRAME, %rsp", "#endif"])
        self.assertEqual(kloc.strip_asm(src), ["sub $FRAME, %rsp"])


class Tree(unittest.TestCase):
    def count(self, files):
        with tempfile.TemporaryDirectory() as root:
            for name, text in files.items():
                with open(os.path.join(root, name), "w", encoding="utf-8") as stream:
                    stream.write(text)
            return {os.path.basename(k): v for k, v in kloc.count_tree(root).items()}

    def test_every_shipped_kind_is_visible(self):
        script = "/* layout */\nENTRY(_start)\n\nSECTIONS\n{\n    . = 0x80000000; /* base */\n}\n"
        counts = self.count({"a.rs": "fn a() {}\n", "b.c": "int b;\n", "b.h": "int b;\n",
                             "t.S": "#include \"b.h\"\n# note\nret\n", "u.s": "# note\nret\n",
                             "link.ld": script, "README.md": "# not code\n", "notes.txt": "x\n"})
        self.assertEqual(counts, {"a.rs": 1, "b.c": 1, "b.h": 1, "t.S": 2, "u.s": 1, "link.ld": 5})

    def test_linker_script_comments_are_block_only(self):
        self.assertEqual(kloc.strip_ld("/* a\n b */\nSTACK_SIZE = 4096;   /* bytes */\n\n. = ALIGN(16);\n"),
                         ["STACK_SIZE = 4096;", ". = ALIGN(16);"])
        # Outside a comment `//` is ordinary script text and `/*` in a quoted name is not a comment.
        self.assertEqual(len(kloc.strip_ld('INPUT("a/*.o")\n*(.text //x)\nEND\n')), 3)

    def test_the_gate_linker_script_is_counted(self):
        counts = kloc.count_tree(os.path.join(kloc.REPO, "gate"))
        script = os.path.join("gate", "link.ld")
        if not os.path.exists(os.path.join(kloc.REPO, script)):
            self.skipTest("no gate/link.ld in this tree")
        self.assertGreater(counts.get(script, 0), 0)

    def test_x86_port_does_not_count_the_rv64_gate_or_the_reverse(self):
        rv = kloc.count_tree(os.path.join(kloc.REPO, "gate"))
        x86 = kloc.count_tree(os.path.join(kloc.REPO, "gate", "x86"))
        if not rv or not x86:
            self.skipTest("no gate/ in this tree")
        self.assertFalse(set(rv) & set(x86))


if __name__ == "__main__":
    unittest.main()
