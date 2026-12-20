"""Tests for harness/elf.py and tools/blobpack.py.

Three layers, on purpose:

* synthetic ELFs built byte by byte here, because the edge cases that matter
  (`p_paddr != p_vaddr`, overlapping segments, a `.symtab` whose local and
  global entries collide) do not occur in a well-behaved linker's output and
  would otherwise never be exercised;
* `tests/data/elffix.elf`, a real linked RISC-V binary, because a parser that
  only ever sees its own fixtures is a parser that agrees with itself;
* QEMU, because the only claim that finally matters is that the machine runs
  what `load_plan()` says to write.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from harness.elf import (
    EHDR,
    ELFCLASS64,
    ELFDATA2LSB,
    EM_RISCV,
    ET_EXEC,
    ET_REL,
    PF_R,
    PF_W,
    PF_X,
    PHDR,
    PT_LOAD,
    SHDR,
    SHT_STRTAB,
    SHT_SYMTAB,
    STT_FILE,
    STT_SECTION,
    SYM,
    ElfError,
    ElfImage,
    read_image,
    verify_built_image,
)
from tools import blobpack

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "data", "elffix.elf")

#: What tests/data/elffix.elf prints when its .data survived the trip and its
#: .bss really was zeroed.
FIXTURE_LINE = b"elf fixture data=ok bss=ok"
FIXTURE_LOAD = 0x8000_0000

NO_QEMU = os.environ.get("POSITRON_NO_QEMU")


# --------------------------------------------------------------------------
# A byte-level ELF builder, so the edge cases can be built rather than found
# --------------------------------------------------------------------------


def make_elf(segments, *, entry: int = FIXTURE_LOAD, machine: int = EM_RISCV,
             etype: int = ET_EXEC, elfclass: int = ELFCLASS64,
             endian: int = ELFDATA2LSB, phentsize: int = PHDR.size,
             symbols=(), shentsize: int = SHDR.size,
             phnum: int | None = None) -> bytes:
    """Assemble a minimal ELF64.

    `segments` is a list of dicts with keys `paddr`, `data`, and optionally
    `vaddr`, `memsz`, `flags`, `ptype`.  `symbols` is a list of
    `(name, value, shndx, info)`; when non-empty a `.strtab`/`.symtab` pair is
    appended and a section header table describes them.
    """
    body = bytearray()
    phdrs = bytearray()
    seg_off_base = EHDR.size + len(segments) * phentsize

    for seg in segments:
        data = seg.get("data", b"")
        off = seg_off_base + len(body)
        body += data
        phdrs += PHDR.pack(
            seg.get("ptype", PT_LOAD),
            seg.get("flags", PF_R | PF_W | PF_X),
            off if data else 0,
            seg.get("vaddr", seg["paddr"]),
            seg["paddr"],
            seg.get("filesz", len(data)),
            seg.get("memsz", len(data)),
            seg.get("align", 8),
        )

    shoff = 0
    shnum = 0
    if symbols:
        strtab = bytearray(b"\0")
        offsets = {}
        for name, _v, _s, _i in symbols:
            offsets.setdefault(name, len(strtab))
            if offsets[name] == len(strtab):
                strtab += name.encode() + b"\0"
        symtab = bytearray(SYM.pack(0, 0, 0, 0, 0, 0))  # index 0 is reserved
        for name, value, shndx, info in symbols:
            symtab += SYM.pack(offsets[name], info, 0, shndx, value, 0)

        str_off = seg_off_base + len(body)
        body += strtab
        sym_off = seg_off_base + len(body)
        body += symtab
        shoff = seg_off_base + len(body)
        shnum = 3
        shdrs = SHDR.pack(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        shdrs += SHDR.pack(0, SHT_STRTAB, 0, 0, str_off, len(strtab), 0, 0, 1, 0)
        shdrs += SHDR.pack(0, SHT_SYMTAB, 0, 0, sym_off, len(symtab), 1, 1, 8,
                           SYM.size)
        body += shdrs

    ident = bytearray(16)
    ident[0:4] = b"\x7fELF"
    ident[4] = elfclass
    ident[5] = endian
    ident[6] = 1
    ehdr = EHDR.pack(bytes(ident), etype, machine, 1, entry,
                     EHDR.size if segments else 0, shoff, 0, EHDR.size,
                     phentsize, len(segments) if phnum is None else phnum,
                     shentsize, shnum, 0)
    return bytes(ehdr) + bytes(phdrs) + bytes(body)


class TestValidation(unittest.TestCase):
    """Everything the parser refuses, and why the refusal is the right answer."""

    def test_rejects_short_blob(self):
        with self.assertRaises(ElfError):
            ElfImage.parse(b"\x7fELF")

    def test_rejects_bad_magic(self):
        blob = bytearray(make_elf([{"paddr": FIXTURE_LOAD, "data": b"\x01" * 8}]))
        blob[0:4] = b"MZ\x90\x00"
        with self.assertRaises(ElfError):
            ElfImage.parse(bytes(blob))

    def test_rejects_elf32(self):
        with self.assertRaises(ElfError):
            ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x"}],
                                    elfclass=1))

    def test_rejects_big_endian(self):
        with self.assertRaises(ElfError):
            ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x"}],
                                    endian=2))

    def test_rejects_wrong_machine(self):
        blob = make_elf([{"paddr": FIXTURE_LOAD, "data": b"x"}], machine=62)
        with self.assertRaises(ElfError):
            ElfImage.parse(blob)
        # ...but an explicit request to look at a foreign ELF is honoured.
        self.assertEqual(ElfImage.parse(blob, expect_machine=None).machine, 62)

    def test_rejects_relocatable(self):
        with self.assertRaises(ElfError) as ctx:
            ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x"}],
                                    etype=ET_REL))
        self.assertIn("relocat", str(ctx.exception))

    def test_rejects_no_load_segments(self):
        with self.assertRaises(ElfError):
            ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x",
                                      "ptype": 4}]))

    def test_rejects_filesz_over_memsz(self):
        with self.assertRaises(ElfError):
            ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x" * 16,
                                      "memsz": 4}]))

    def test_rejects_segment_past_end_of_file(self):
        blob = bytearray(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x" * 16}]))
        # inflate p_filesz beyond the file
        off = EHDR.size
        fields = list(PHDR.unpack_from(blob, off))
        fields[5] = 1 << 20
        fields[6] = 1 << 20
        PHDR.pack_into(blob, off, *fields)
        with self.assertRaises(ElfError):
            ElfImage.parse(bytes(blob))

    def test_rejects_overlapping_segments(self):
        with self.assertRaises(ElfError) as ctx:
            ElfImage.parse(make_elf([
                {"paddr": FIXTURE_LOAD, "data": b"a" * 32},
                {"paddr": FIXTURE_LOAD + 16, "data": b"b" * 32},
            ]))
        self.assertIn("overlap", str(ctx.exception))

    def test_rejects_bad_phentsize(self):
        with self.assertRaises(ElfError):
            ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x"}],
                                    phentsize=32))

    def test_rejects_truncated_program_header_table(self):
        blob = make_elf([{"paddr": FIXTURE_LOAD, "data": b"x" * 8}], phnum=9)
        with self.assertRaises(ElfError):
            ElfImage.parse(blob)


class TestBuiltImages(unittest.TestCase):
    """A disposable project with production-shaped ELF, flat and manifest paths."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        project = mock.patch("harness.elf.PROJECT", self.root)
        project.start()
        self.addCleanup(project.stop)

    def package(self, kind="workloads", name="sample"):
        origin = kind if kind == "gate" else f"{kind}/{name}"
        image = self.root / "build" / kind / f"{name}.elf"
        sidecar = self.root / origin / f"{name}.json"
        image.parent.mkdir(parents=True, exist_ok=True)
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(make_elf([{"paddr": FIXTURE_LOAD, "data": b"ab", "memsz": 8}]))
        blobpack.pack(str(image), bin_path=str(image.with_suffix(".bin")),
                      sidecar_path=str(sidecar), name=name, built_from=origin)
        return image, sidecar

    def test_a_valid_but_stale_elf_is_refused_even_through_a_link(self):
        for kind, name in (("gate", "gate"), ("gate", "gate-beaglev-fire"),
                           ("recipes", "driver"), ("workloads", "app")):
            with self.subTest(target=name):
                image, _ = self.package(kind, name)
                self.assertEqual(ElfImage.from_file(image).entry, FIXTURE_LOAD)
                image.write_bytes(image.read_bytes() + b"unpacked metadata")
                alias = self.root / f"link-{name}.elf"
                alias.symlink_to(image)
                for path in (image, alias):
                    with self.assertRaisesRegex(ElfError, "elf_sha256"):
                        ElfImage.from_file(path)
                copy = self.root / f"external-{name}.elf"
                copy.write_bytes(image.read_bytes())
                self.assertEqual(ElfImage.from_file(copy).entry, FIXTURE_LOAD)

    def test_wrong_load_address_or_hash_and_missing_manifest_stop_loading(self):
        image, sidecar = self.package()
        manifest = json.loads(sidecar.read_text())
        for key, wrong in (("load_addr", 0), ("entry", 7), ("sha256", "wrong"),
                           ("name", "other"), ("sidecar_version", True)):
            with self.subTest(field=key):
                sidecar.write_text(json.dumps({**manifest, key: wrong}))
                with self.assertRaisesRegex(ElfError, key):
                    ElfImage.from_file(image)
        sidecar.write_text("{")
        with self.assertRaisesRegex(ElfError, "cannot read"):
            ElfImage.from_file(image)
        sidecar.unlink()
        with self.assertRaisesRegex(ElfError, "cannot read"):
            ElfImage.from_file(image)

    def test_flat_load_checks_the_flat_hash(self):
        image, _ = self.package()
        flat = image.with_suffix(".bin")
        self.assertEqual(read_image(flat), b"ab" + bytes(6))
        flat.write_bytes(b"ac" + bytes(6))
        with self.assertRaisesRegex(ElfError, "sha256"):
            verify_built_image(flat)

    def test_wrong_kernel_is_refused_before_qemu_or_its_workdir(self):
        from harness.rig.machine import Machine, MachineConfig, MachineError

        gate, _ = self.package("gate", "gate")
        gate.write_bytes(gate.read_bytes() + b"old")
        work = self.root / "qemu"
        machine = Machine(MachineConfig(kernel=str(gate)), str(work))
        with mock.patch.object(machine, "_spawn") as spawn:
            with self.assertRaisesRegex(MachineError, "elf_sha256"):
                machine.start()
            spawn.assert_not_called()
        self.assertFalse(work.exists())


class TestLoadPlan(unittest.TestCase):
    """The part that decides whether a workload boots."""

    def test_composition_rejects_overlap_before_the_first_poke_including_bss(self):
        from bench import m2_service

        app = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x", "memsz": 64}]))
        for offset in (0, 63):
            with self.subTest(offset=offset):
                other = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD + offset, "data": b"y"}]))
                rig = mock.Mock()
                with self.assertRaisesRegex(ElfError, "overlap"):
                    m2_service._load(rig, app, other)
                rig.poke_chunked.assert_not_called()

    def test_composition_preserves_adjacent_segments_and_command_order(self):
        first = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x", "memsz": 4}]))
        second = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD + 4, "data": b"yz"}]))
        self.assertEqual(ElfImage.combined_load_plan(second, first, max_chunk=2),
                         second.load_plan(2) + first.load_plan(2))

    def test_bss_becomes_explicit_zero_bytes(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": b"\xde\xad\xbe\xef", "memsz": 68},
        ]))
        plan = img.load_plan()
        self.assertEqual(len(plan), 1)
        addr, data = plan[0]
        self.assertEqual(addr, FIXTURE_LOAD)
        self.assertEqual(len(data), 68)
        self.assertEqual(data, b"\xde\xad\xbe\xef" + bytes(64))

    def test_pure_bss_segment_is_all_zeros(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": b"\x11" * 4},
            {"paddr": FIXTURE_LOAD + 0x1000, "data": b"", "memsz": 512},
        ]))
        self.assertEqual(img.load_plan()[1], (FIXTURE_LOAD + 0x1000, bytes(512)))

    def test_uses_paddr_not_vaddr(self):
        img = ElfImage.parse(make_elf([
            {"paddr": 0x8010_0000, "vaddr": 0xFFFF_FFC0_0000_0000,
             "data": b"code"},
        ]))
        self.assertEqual(img.load_plan(), [(0x8010_0000, b"code")])
        self.assertEqual(img.flat()[0], 0x8010_0000)
        self.assertTrue(img.relocated)
        self.assertEqual(img.segments[0].vaddr, 0xFFFF_FFC0_0000_0000)

    def test_empty_load_segment_is_skipped(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": b"real"},
            {"paddr": FIXTURE_LOAD + 0x2000, "data": b"", "memsz": 0},
        ]))
        self.assertEqual(len(img.segments), 1)

    def test_chunking_splits_and_keeps_addresses(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": bytes(range(256)), "memsz": 300},
        ]))
        plan = img.load_plan(max_chunk=100)
        self.assertEqual([(a, len(d)) for a, d in plan],
                         [(FIXTURE_LOAD, 100), (FIXTURE_LOAD + 100, 100),
                          (FIXTURE_LOAD + 200, 100)])
        joined = b"".join(d for _a, d in plan)
        self.assertEqual(joined, img.load_plan()[0][1])

    def test_chunking_rejects_nonsense(self):
        img = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x"}]))
        with self.assertRaises(ValueError):
            img.load_plan(max_chunk=0)

    def test_flat_fills_gaps_with_zeros(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": b"\xaa" * 4},
            {"paddr": FIXTURE_LOAD + 16, "data": b"\xbb" * 4, "memsz": 8},
        ]))
        lo, flat = img.flat()
        self.assertEqual(lo, FIXTURE_LOAD)
        self.assertEqual(flat, b"\xaa" * 4 + bytes(12) + b"\xbb" * 4 + bytes(4))
        self.assertEqual(len(flat), img.end_addr - img.load_addr)

    def test_file_bytes_are_bounded_in_total_before_any_are_copied(self):
        # Program headers may alias the same file bytes. Each one is inside the
        # file, so each passes its own check, and seventy of them asked the
        # parser for seventy copies of a megabyte before anything looked at
        # the total.
        import tracemalloc

        from harness.elf import MAX_FLAT_SPAN

        size = 1 << 20
        base = 0x8000_0000
        aliases = MAX_FLAT_SPAN // size + 6

        def image(count: int) -> bytes:
            return make_elf(
                [{"paddr": base, "data": b"\xa5" * size}]
                + [{"paddr": base + (i + 1) * size, "filesz": size, "memsz": size}
                   for i in range(count)])

        hostile = image(aliases)
        tracemalloc.start()
        try:
            with self.assertRaisesRegex(ElfError, "file bytes"):
                ElfImage.parse(hostile)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 4 * size, "the refusal came after the copies")
        # The control: aliasing itself is legal, and a few megabytes still parse.
        self.assertEqual(len(ElfImage.parse(image(3)).segments), 4)

    def test_flat_refuses_an_absurd_span(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": b"x"},
            {"paddr": FIXTURE_LOAD + (1 << 40), "data": b"y"},
        ]))
        with self.assertRaises(ElfError):
            img.flat()
        # the plan itself is still fine: two pokes, far apart, no allocation
        self.assertEqual(len(img.load_plan()), 2)

    def test_entry_outside_the_image_is_visible(self):
        img = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
                                      entry=0x9000_0000))
        self.assertFalse(img.entry_loaded)

    def test_permissions_are_decoded(self):
        img = ElfImage.parse(make_elf([
            {"paddr": FIXTURE_LOAD, "data": b"x", "flags": PF_R | PF_X},
            {"paddr": FIXTURE_LOAD + 8, "data": b"y", "flags": PF_R | PF_W},
        ]))
        self.assertEqual([s.perm for s in img.segments], ["r-x", "rw-"])


class TestSymbols(unittest.TestCase):
    def test_reads_names_and_values(self):
        img = ElfImage.parse(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[("_start", FIXTURE_LOAD, 1, 0x12)]))
        self.assertEqual(img.symbol("_start"), FIXTURE_LOAD)

    def test_skips_undefined_section_and_file_symbols(self):
        img = ElfImage.parse(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[
                ("printf", 0, 0, 0x10),                  # SHN_UNDEF
                ("crate.rs", 0, 0xFFF1, STT_FILE),       # STT_FILE
                (".text", FIXTURE_LOAD, 1, STT_SECTION),  # STT_SECTION
                ("_start", FIXTURE_LOAD, 1, 0x12),
            ]))
        self.assertEqual(img.symbols, {"_start": FIXTURE_LOAD})

    def test_global_definition_wins_over_local(self):
        # locals come first in a real .symtab; the global is the one a mind means
        img = ElfImage.parse(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[("entry", 0x1111, 1, 0x02),   # STB_LOCAL  STT_FUNC
                     ("entry", 0x2222, 1, 0x12)]))  # STB_GLOBAL STT_FUNC
        self.assertEqual(img.symbol("entry"), 0x2222)

    def test_first_global_wins_over_a_later_one(self):
        img = ElfImage.parse(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[("entry", 0x2222, 1, 0x12),
                     ("entry", 0x3333, 1, 0x12)]))
        self.assertEqual(img.symbol("entry"), 0x2222)

    def test_stripped_binary_has_no_symbols(self):
        img = ElfImage.parse(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x" * 8}]))
        self.assertEqual(img.symbols, {})
        self.assertIsNone(img.symbol("_start"))

    def test_shnum_escape_hatch(self):
        """`e_shnum == 0` means "the real count is in section header 0"."""
        blob = bytearray(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[("_start", FIXTURE_LOAD, 1, 0x12)]))
        shoff = EHDR.unpack_from(blob, 0)[6]
        fields = list(EHDR.unpack_from(blob, 0))
        fields[12] = 0                       # e_shnum
        EHDR.pack_into(blob, 0, *fields)
        zero = list(SHDR.unpack_from(blob, shoff))
        zero[5] = 3                          # sh_size == the real section count
        SHDR.pack_into(blob, shoff, *zero)
        self.assertEqual(ElfImage.parse(bytes(blob)).symbol("_start"),
                         FIXTURE_LOAD)

    def test_phnum_escape_hatch(self):
        """`e_phnum == PN_XNUM` means "the real count is in section header 0"."""
        blob = bytearray(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[("_start", FIXTURE_LOAD, 1, 0x12)]))
        shoff = EHDR.unpack_from(blob, 0)[6]
        fields = list(EHDR.unpack_from(blob, 0))
        fields[10] = 0xFFFF                  # e_phnum
        EHDR.pack_into(blob, 0, *fields)
        zero = list(SHDR.unpack_from(blob, shoff))
        zero[7] = 1                          # sh_info == the real phnum
        SHDR.pack_into(blob, shoff, *zero)
        img = ElfImage.parse(bytes(blob))
        self.assertEqual(img.load_plan(), [(FIXTURE_LOAD, b"x" * 8)])

    def test_phnum_escape_hatch_without_sections_is_refused(self):
        blob = bytearray(make_elf([{"paddr": FIXTURE_LOAD, "data": b"x" * 8}]))
        fields = list(EHDR.unpack_from(blob, 0))
        fields[10] = 0xFFFF
        EHDR.pack_into(blob, 0, *fields)
        with self.assertRaises(ElfError):
            ElfImage.parse(bytes(blob))

    def test_corrupt_symtab_is_refused(self):
        blob = bytearray(make_elf(
            [{"paddr": FIXTURE_LOAD, "data": b"x" * 8}],
            symbols=[("_start", FIXTURE_LOAD, 1, 0x12)]))
        # point .symtab's sh_link at a non-existent section
        shoff = EHDR.unpack_from(blob, 0)[6]
        fields = list(SHDR.unpack_from(blob, shoff + 2 * SHDR.size))
        fields[6] = 9
        SHDR.pack_into(blob, shoff + 2 * SHDR.size, *fields)
        with self.assertRaises(ElfError):
            ElfImage.parse(bytes(blob))


class TestFixture(unittest.TestCase):
    """Against a real linked binary — see tests/data/README.md."""

    @classmethod
    def setUpClass(cls):
        cls.img = ElfImage.from_file(FIXTURE)

    def test_header(self):
        self.assertEqual(self.img.machine, EM_RISCV)
        self.assertEqual(self.img.machine_name, "riscv64")
        self.assertEqual(self.img.entry, FIXTURE_LOAD)
        self.assertEqual(self.img.load_addr, FIXTURE_LOAD)
        self.assertTrue(self.img.entry_loaded)
        self.assertFalse(self.img.relocated)

    def test_two_segments_one_with_bss(self):
        segs = self.img.segments
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0].perm, "r-x")
        self.assertEqual(segs[0].zero_len, 0)
        self.assertEqual(segs[1].perm, "rw-")
        self.assertGreater(segs[1].memsz, segs[1].filesz)
        self.assertEqual(segs[1].zero_len, 512)

    def test_load_plan_writes_the_bss(self):
        plan = self.img.load_plan()
        self.assertEqual(len(plan), 2)
        (_a0, d0), (a1, d1) = plan
        self.assertEqual(len(d0), self.img.segments[0].memsz)
        self.assertEqual(a1, self.img.segments[1].paddr)
        self.assertEqual(len(d1), self.img.segments[1].memsz)
        self.assertEqual(d1[-512:], bytes(512))
        # the .data word is the magic the workload checks at runtime
        self.assertEqual(d1[:8], struct.pack("<Q", 0x0123_4567_89AB_CDEF))

    def test_flat_matches_the_plan(self):
        lo, flat = self.img.flat()
        self.assertEqual(lo, FIXTURE_LOAD)
        for addr, data in self.img.load_plan():
            off = addr - lo
            self.assertEqual(flat[off:off + len(data)], data)
        self.assertEqual(len(flat), self.img.end_addr - lo)

    def test_symbols(self):
        self.assertEqual(self.img.symbol("_start"), FIXTURE_LOAD)
        self.assertIsNotNone(self.img.symbol("rust_main"))
        self.assertGreater(self.img.symbol("_stack_top"), self.img.end_addr)

    def test_summary_is_json_safe(self):
        json.dumps(self.img.summary())
        self.assertEqual(self.img.summary()["bss_bytes"], 512)


# --------------------------------------------------------------------------
# blobpack
# --------------------------------------------------------------------------


class TestBlobpack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_manifest_fields(self):
        m = blobpack.pack(FIXTURE, name="elffix", notes="fixture",
                          args={"a0": 0x8000_0000})
        self.assertEqual(m["name"], "elffix")
        self.assertEqual(m["machine"], "riscv64")
        self.assertEqual(m["load_addr"], FIXTURE_LOAD)
        self.assertEqual(m["entry"], FIXTURE_LOAD)
        self.assertEqual(m["priv"], "M")
        self.assertEqual(m["args"], {"a0": 0x8000_0000})
        self.assertEqual(m["bss_bytes"], 512)
        self.assertEqual(m["notes"], "fixture")
        self.assertEqual(len(m["segments"]), 2)
        self.assertEqual(sum(s["len"] for s in m["segments"]), 780)
        self.assertIn("_start", m["symbols"])
        self.assertTrue(m["sha256"].startswith("sha256:"))
        self.assertTrue(m["built_from"].endswith("tests/data/elffix.elf"))
        json.dumps(m)

    def test_size_and_hash_describe_the_blob(self):
        img = ElfImage.from_file(FIXTURE)
        _lo, flat = img.flat()
        m = blobpack.pack(FIXTURE)
        self.assertEqual(m["size"], len(flat))
        self.assertEqual(m["sha256"],
                         "sha256:" + hashlib.sha256(flat).hexdigest())

    def test_symbol_noise_is_filtered_but_available(self):
        m = blobpack.pack(FIXTURE)
        self.assertFalse([s for s in m["symbols"] if s.startswith((".L", "$"))])
        loud = blobpack.pack(FIXTURE, all_symbols=True)
        self.assertTrue([s for s in loud["symbols"] if s.startswith((".L", "$"))])

    def test_writes_blob_and_sidecar(self):
        binp = os.path.join(self.tmp.name, "sub", "elffix.bin")
        sidep = os.path.join(self.tmp.name, "sub", "elffix.json")
        m = blobpack.pack(FIXTURE, bin_path=binp, sidecar_path=sidep,
                          name="elffix", built_from="tests/data")
        with open(binp, "rb") as f:
            blob = f.read()
        self.assertEqual(len(blob), m["size"])
        self.assertEqual(ElfImage.from_file(FIXTURE).flat()[1], blob)
        with open(sidep, "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f), m)

    def test_arg_spec_parsing(self):
        self.assertEqual(blobpack.parse_args_spec(["a0=0x80100000", "a1=3"]),
                         {"a0": 0x8010_0000, "a1": 3})
        for bad in (["a0"], ["x9=1"], ["a0=nope"]):
            with self.assertRaises(blobpack.PackError):
                blobpack.parse_args_spec(bad)

    def test_bad_priv_is_refused(self):
        img = ElfImage.from_file(FIXTURE)
        with self.assertRaises(blobpack.PackError):
            blobpack.sidecar(img, b"", name="x", priv="H")

    def test_cli_round_trip(self):
        binp = os.path.join(self.tmp.name, "hello.bin")
        sidep = os.path.join(self.tmp.name, "hello.json")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            rc = blobpack.main([FIXTURE, "-o", binp, "--sidecar", sidep,
                                "--name", "hello", "--priv", "S",
                                "--arg", "a0=0x1000_0000", "--notes", "cli test"])
        self.assertEqual(rc, 0)
        self.assertIn("hello", said.getvalue())
        with open(sidep, "r", encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(m["name"], "hello")
        self.assertEqual(m["priv"], "S")
        self.assertEqual(m["args"], {"a0": 0x1000_0000})
        self.assertEqual(os.path.getsize(binp), m["size"])

    def test_cli_reports_a_bad_elf(self):
        junk = os.path.join(self.tmp.name, "junk.elf")
        with open(junk, "wb") as f:
            f.write(b"not an elf at all")
        with contextlib.redirect_stderr(io.StringIO()) as complaint:
            self.assertEqual(blobpack.main([junk]), 2)
        self.assertIn("blobpack:", complaint.getvalue())

    def test_cli_as_a_subprocess(self):
        root = os.path.dirname(HERE)
        out = subprocess.run(
            ["python3", os.path.join(root, "tools", "blobpack.py"), FIXTURE,
             "--json"],
            capture_output=True, text=True, timeout=60, check=True)
        self.assertEqual(json.loads(out.stdout)["entry"], FIXTURE_LOAD)


# --------------------------------------------------------------------------
# The claim that actually matters: the machine runs what the plan says
# --------------------------------------------------------------------------


def run_qemu(extra: list[str], workdir: str, expect: bytes = FIXTURE_LINE,
             timeout: float = 12.0) -> bytes:
    """Boot QEMU with `extra`, return the serial log once `expect` appears.

    Never `-nographic` with a pipe: the serial output goes to a file and is
    polled, which is also the only way to read it while the machine still runs.
    The machine is always terminated, hard if it will not go quietly — a test
    run must not leave a QEMU behind.
    """
    serial = os.path.join(workdir, "serial.log")
    errlog = os.path.join(workdir, "qemu.err")
    open(serial, "wb").close()
    with open(errlog, "wb") as err:
        proc = subprocess.Popen(
            ["qemu-system-riscv64", "-M", "virt", "-m", "128M", "-smp", "4",
             "-display", "none", "-serial", "file:" + serial,
             "-bios", "none"] + extra,
            stdout=subprocess.DEVNULL, stderr=err)
    try:
        deadline = time.time() + timeout
        out = b""
        while True:
            with open(serial, "rb") as f:
                out = f.read()
            if expect in out:
                return out
            if proc.poll() is not None or time.time() >= deadline:
                return out
            time.sleep(0.05)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class TestAgainstQemu(unittest.TestCase):
    """QEMU has its own ELF loader; ours must agree with it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_fixture_boots_from_the_elf(self):
        out = run_qemu(["-kernel", FIXTURE], self.tmp.name)
        self.assertIn(FIXTURE_LINE, out, f"serial was {out!r}")

    def _boot_blob(self, blob: bytes, addr: int, expect: bytes,
                   timeout: float = 12.0) -> bytes:
        path = os.path.join(self.tmp.name, "image.bin")
        with open(path, "wb") as f:
            f.write(blob)
        return run_qemu(["-device", f"loader,file={path},addr=0x{addr:x}"],
                        self.tmp.name, expect=expect, timeout=timeout)

    def test_flat_image_boots_identically(self):
        """The blob `flat()` produces is what QEMU's own loader would produce.

        Loaded raw at `load_addr` with no `-kernel` at all, so the only thing
        placing bytes in RAM is our own arithmetic.  If the `.bss` zeros or the
        inter-segment gap were wrong the fixture would print BAD.
        """
        img = ElfImage.from_file(FIXTURE)
        lo, flat = img.flat()
        out = self._boot_blob(flat, lo, FIXTURE_LINE)
        self.assertIn(FIXTURE_LINE, out, f"serial was {out!r}")

    def test_a_short_image_is_detectably_wrong(self):
        """Negative control: the fixture notices a loader that dropped a segment.

        Without it, `test_flat_image_boots_identically` proves only that QEMU
        boots *something*.  Truncating the image to the first segment drops
        `.data`, and the workload says so.
        """
        img = ElfImage.from_file(FIXTURE)
        lo, flat = img.flat()
        out = self._boot_blob(flat[:img.segments[0].memsz], lo,
                              b"data=BAD", timeout=6.0)
        self.assertIn(b"data=BAD", out, f"serial was {out!r}")


if __name__ == "__main__":
    unittest.main()
