"""Tests for `harness.dtb` — the mind's device-tree parser.

Two layers, on purpose:

* **Reality.**  `tests/data/qemu-virt-4hart-1g.dtb` is a real blob dumped from
  `qemu-system-riscv64 -M virt -smp 4 -m 1024`.  The assertions against it are
  written from the machine we actually target (DESIGN.md §8's machine), so a
  parser that drifts from QEMU fails here, not three milestones downstream.
* **Structure.**  A tiny FDT *writer* lives in this file so the token walk can
  be exercised on shapes QEMU never emits — NOP padding, empty properties, v16
  headers, and every malformation the parser is supposed to refuse.  Writing
  the format twice, independently, is the cheapest check that we read it right.

The QEMU-dependent test re-dumps a blob at a different size and checks the same
facts hold; it skips cleanly under `POSITRON_NO_QEMU=1`, so the suite runs on a
machine with no emulator at all.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import struct
import subprocess
import tempfile
import unittest

from harness.dtb import (
    DEFAULT_ADDRESS_CELLS,
    DEFAULT_SIZE_CELLS,
    Dtb,
    DtbError,
    Node,
    parse_file,
)

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "data", "qemu-virt-4hart-1g.dtb")

RAM_BASE = 0x8000_0000
RAM_SIZE = 1 << 30
UART_BASE = 0x1000_0000
UART_IRQ = 10
CLINT_BASE = 0x0200_0000
PLIC_BASE = 0x0C00_0000
VIRTIO_BASE = 0x1000_1000

QEMU = shutil.which("qemu-system-riscv64")
NO_QEMU = bool(os.environ.get("POSITRON_NO_QEMU")) or QEMU is None


# --------------------------------------------------------------------------
# A minimal FDT writer, used only by the tests
# --------------------------------------------------------------------------

FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


class Build:
    """Node description for `build_fdt`: name, props, children."""

    def __init__(self, name: str, props: dict[str, bytes] | None = None,
                 children: "list[Build] | None" = None):
        self.name = name
        self.props = props or {}
        self.children = children or []


def _pad4(buf: bytearray) -> None:
    while len(buf) % 4:
        buf.append(0)


def build_fdt(root: Build, *, version: int = 17, reservations: tuple = (),
              nops: bool = False, boot_cpuid: int = 0) -> bytes:
    """Serialise a `Build` tree into a flattened device tree blob."""
    strings = bytearray()
    offsets: dict[str, int] = {}

    def stroff(name: str) -> int:
        if name not in offsets:
            offsets[name] = len(strings)
            strings.extend(name.encode() + b"\x00")
        return offsets[name]

    body = bytearray()

    def nop() -> None:
        if nops:
            body.extend(struct.pack(">I", FDT_NOP))

    def emit(node: Build) -> None:
        nop()
        body.extend(struct.pack(">I", FDT_BEGIN_NODE))
        body.extend(node.name.encode() + b"\x00")
        _pad4(body)
        for name, value in node.props.items():
            nop()
            body.extend(struct.pack(">III", FDT_PROP, len(value), stroff(name)))
            body.extend(value)
            _pad4(body)
        for child in node.children:
            emit(child)
        nop()
        body.extend(struct.pack(">I", FDT_END_NODE))

    emit(root)
    body.extend(struct.pack(">I", FDT_END))

    rsv = bytearray()
    for addr, size in reservations:
        rsv.extend(struct.pack(">QQ", addr, size))
    rsv.extend(struct.pack(">QQ", 0, 0))

    off_rsvmap = 40
    off_struct = off_rsvmap + len(rsv)
    off_strings = off_struct + len(body)
    total = off_strings + len(strings)
    header = struct.pack(
        ">10I", 0xD00DFEED, total, off_struct, off_strings, off_rsvmap,
        version, 16, boot_cpuid, len(strings), len(body))
    return bytes(header + rsv + body + strings)


def u32(*values: int) -> bytes:
    return struct.pack(">" + "I" * len(values), *values)


def u64(*values: int) -> bytes:
    return struct.pack(">" + "Q" * len(values), *values)


def s(text: str) -> bytes:
    return text.encode() + b"\x00"


# --------------------------------------------------------------------------
# The golden blob: assertions against the machine we actually target
# --------------------------------------------------------------------------


class TestGoldenBlob(unittest.TestCase):
    """Everything here is checked against a real `-M virt -smp 4 -m 1024` dump."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.dtb = parse_file(GOLDEN)

    def test_header(self) -> None:
        h = self.dtb.header
        self.assertEqual(h["magic"], 0xD00DFEED)
        self.assertEqual(h["version"], 17)
        self.assertEqual(h["last_comp_version"], 16)
        self.assertEqual(h["totalsize"], os.path.getsize(GOLDEN))
        self.assertEqual(self.dtb.boot_cpuid, 0)

    def test_root(self) -> None:
        self.assertEqual(self.dtb.root.path, "/")
        self.assertEqual(self.dtb.root.name, "")
        self.assertEqual(self.dtb.root.prop_str("model"), "riscv-virtio,qemu")
        self.assertEqual(self.dtb.root.prop_strlist("compatible"), ["riscv-virtio"])
        # The virt machine reserves nothing; with -bios none all of RAM is ours.
        self.assertEqual(self.dtb.reserved, [])

    def test_one_gib_of_ram_at_80000000(self) -> None:
        self.assertEqual(self.dtb.memory_ranges(), [(RAM_BASE, RAM_SIZE)])

    def test_four_harts(self) -> None:
        harts = self.dtb.harts()
        self.assertEqual(len(harts), 4)
        self.assertEqual([h["id"] for h in harts], [0, 1, 2, 3])
        for h in harts:
            self.assertEqual(h["status"], "okay")
            self.assertTrue(h["isa"].startswith("rv64ima"), h["isa"])
            self.assertEqual(h["mmu"], "riscv,sv57")
        # /cpus declares #address-cells=1, #size-cells=0; if the parser ignored
        # that inheritance the hart ids would come out as garbage.
        cpus = self.dtb.node("/cpus")
        self.assertEqual(cpus.address_cells, 1)
        self.assertEqual(cpus.size_cells, 0)
        self.assertEqual(cpus.child("cpu@2").prop_reg("reg"), [(2, 0)])

    def test_ns16550a_uart(self) -> None:
        uarts = list(self.dtb.by_compatible("ns16550a"))
        self.assertEqual(len(uarts), 1)
        uart = uarts[0]
        self.assertEqual(uart.path, "/soc/serial@10000000")
        self.assertEqual(uart.prop_reg("reg"), [(UART_BASE, 0x100)])
        self.assertEqual(uart.prop_cells("interrupts"), [UART_IRQ])
        self.assertEqual(uart.unit_address, UART_BASE)
        # The port transport at M1 is this device (DESIGN.md §4).
        self.assertEqual(self.dtb.node("/chosen").prop_str("stdout-path"), uart.path)

    def test_clint(self) -> None:
        clints = list(self.dtb.by_compatible("riscv,clint0"))
        self.assertEqual(len(clints), 1)
        self.assertEqual(clints[0].prop_reg("reg"), [(CLINT_BASE, 0x10000)])
        self.assertIn("sifive,clint0", clints[0].prop_strlist("compatible"))

    def test_plic(self) -> None:
        plics = list(self.dtb.by_compatible("riscv,plic0"))
        self.assertEqual(len(plics), 1)
        plic = plics[0]
        self.assertEqual(plic.prop_reg("reg")[0][0], PLIC_BASE)
        self.assertEqual(plic.prop_u32("#interrupt-cells"), 1)
        # 4 harts x (M-mode, S-mode) contexts wired into the PLIC.
        self.assertEqual(len(plic.prop_cells("interrupts-extended")), 4 * 2 * 2)

    def test_virtio_mmio(self) -> None:
        nodes = list(self.dtb.by_compatible("virtio,mmio"))
        self.assertGreaterEqual(len(nodes), 8)
        bases = sorted(n.prop_reg("reg")[0][0] for n in nodes)
        self.assertEqual(bases[0], VIRTIO_BASE)
        for i, base in enumerate(bases):
            self.assertEqual(base, VIRTIO_BASE + i * 0x1000)
        for n in nodes:
            self.assertEqual(n.prop_reg("reg")[0][1], 0x1000)
        irqs = sorted(n.prop_cells("interrupts")[0] for n in nodes)
        self.assertEqual(irqs, list(range(1, len(nodes) + 1)))

    def test_interrupt_parent_resolves_to_the_plic(self) -> None:
        uart = next(self.dtb.by_compatible("ns16550a"))
        plic = next(self.dtb.by_compatible("riscv,plic0"))
        self.assertIs(self.dtb.by_phandle(uart.prop_u32("interrupt-parent")), plic)

    def test_node_lookup(self) -> None:
        self.assertIs(self.dtb.node("/"), self.dtb.root)
        self.assertEqual(self.dtb.node("/soc").name, "soc")
        self.assertEqual(self.dtb.node("/soc/serial@10000000").unit_name, "serial")
        self.assertIsNone(self.dtb.node("/soc/nonexistent"))
        # No fuzzy matching: a path without the unit address is a different path.
        self.assertIsNone(self.dtb.node("/soc/serial"))
        with self.assertRaises(DtbError):
            self.dtb.node("soc")

    def test_devices_list(self) -> None:
        devs = self.dtb.devices()
        paths = [d["path"] for d in devs]
        self.assertIn("/soc/serial@10000000", paths)
        self.assertIn("/soc/clint@2000000", paths)
        self.assertIn("/soc/plic@c000000", paths)
        # harts() answers for /cpus, so devices() must not repeat them.
        self.assertFalse([p for p in paths if p.startswith("/cpus")])
        uart = next(d for d in devs if d["path"] == "/soc/serial@10000000")
        self.assertEqual(uart["compatible"], ["ns16550a"])
        self.assertEqual(uart["reg"], [[UART_BASE, 0x100]])
        self.assertEqual(uart["interrupts"], [UART_IRQ])
        self.assertEqual(uart["interrupt_cells"], 1)

    def test_summary_is_json_safe_and_complete(self) -> None:
        s = self.dtb.summary()
        text = json.dumps(s, sort_keys=True)  # must not raise
        self.assertIn("ns16550a", text)
        self.assertEqual(s["memory"], [{"base": RAM_BASE, "size": RAM_SIZE}])
        self.assertEqual(s["memory_bytes"], RAM_SIZE)
        self.assertEqual(s["boot_hart"], 0)
        self.assertEqual(s["timebase_hz"], 10_000_000)
        self.assertEqual(len(s["harts"]), 4)
        self.assertGreaterEqual(len(s["devices"]), 20)
        # QEMU virt's only non-empty `ranges` (the platform bus) has no
        # children, so nothing on this machine is reported untranslated.
        self.assertEqual(s["warnings"], [])

    def test_describe_is_readable(self) -> None:
        text = self.dtb.describe()
        self.assertIn("riscv-virtio,qemu", text)
        self.assertIn("0x80000000", text)
        self.assertIn(f"0x{UART_BASE:x}", text)
        self.assertIn("hart 3", text)


# --------------------------------------------------------------------------
# Property accessors
# --------------------------------------------------------------------------


class TestProperties(unittest.TestCase):

    def setUp(self) -> None:
        self.dtb = Dtb.parse(build_fdt(Build("", {
            "#address-cells": u32(2),
            "#size-cells": u32(2),
        }, [
            Build("thing@1000", {
                "compatible": s("acme,thing") + s("acme,thing-v1"),
                "reg": u64(0x1000, 0x40),
                "empty": b"",
                "one": u32(7),
                "wide": u64(0xDEADBEEFCAFE),
                "cells": u32(1, 2, 3),
                "text": s("hello"),
            }),
        ])))
        self.thing = self.dtb.node("/thing@1000")

    def test_absent_properties_are_none(self) -> None:
        self.assertIsNone(self.thing.prop_u32("nope"))
        self.assertIsNone(self.thing.prop_u64("nope"))
        self.assertIsNone(self.thing.prop_str("nope"))
        self.assertEqual(self.thing.prop_strlist("nope"), [])
        self.assertEqual(self.thing.prop_cells("nope"), [])
        self.assertEqual(self.thing.prop_reg("nope"), [])

    def test_typed_reads(self) -> None:
        self.assertEqual(self.thing.prop_u32("one"), 7)
        self.assertEqual(self.thing.prop_u64("wide"), 0xDEADBEEFCAFE)
        self.assertEqual(self.thing.prop_cells("cells"), [1, 2, 3])
        self.assertEqual(self.thing.prop_str("text"), "hello")
        self.assertEqual(self.thing.prop_strlist("compatible"),
                         ["acme,thing", "acme,thing-v1"])
        self.assertEqual(self.thing.props["empty"], b"")

    def test_wrong_width_is_refused_not_guessed(self) -> None:
        with self.assertRaises(DtbError):
            self.thing.prop_u32("wide")
        with self.assertRaises(DtbError):
            self.thing.prop_u64("one")
        with self.assertRaises(DtbError):
            self.thing.prop_cells("text")  # 6 bytes: not whole cells

    def test_reg_uses_parent_cell_counts(self) -> None:
        self.assertEqual(self.thing.prop_reg("reg"), [(0x1000, 0x40)])
        # An explicit override wins over inheritance: the same 16 bytes read as
        # one 4-cell address and no size.
        self.assertEqual(self.thing.prop_reg("reg", address_cells=4, size_cells=0),
                         [((0x1000 << 64) | 0x40, 0)])

    def test_reg_length_mismatch_raises(self) -> None:
        bad = Dtb.parse(build_fdt(Build("", {"#address-cells": u32(2), "#size-cells": u32(2)},
                                        [Build("x", {"reg": u32(1, 2, 3)})])))
        with self.assertRaises(DtbError):
            bad.node("/x").prop_reg("reg")

    def test_cell_defaults_when_nobody_declares(self) -> None:
        bare = Dtb.parse(build_fdt(Build("", {}, [Build("x", {})])))
        self.assertEqual(bare.root.address_cells, DEFAULT_ADDRESS_CELLS)
        self.assertEqual(bare.root.size_cells, DEFAULT_SIZE_CELLS)

    def test_cells_inherited_from_a_grandparent(self) -> None:
        tree = Dtb.parse(build_fdt(Build("", {"#address-cells": u32(1), "#size-cells": u32(1)}, [
            Build("bus", {}, [Build("dev@20", {"reg": u32(0x20, 4)})]),
        ])))
        self.assertEqual(tree.node("/bus/dev@20").prop_reg("reg"), [(0x20, 4)])

    def test_paths_and_unit_addresses(self) -> None:
        self.assertEqual(self.thing.path, "/thing@1000")
        self.assertEqual(self.thing.unit_name, "thing")
        self.assertEqual(self.thing.unit_address, 0x1000)
        self.assertIsNone(self.dtb.root.unit_address)

    def test_find_and_by_compatible(self) -> None:
        self.assertEqual([n.path for n in self.dtb.by_compatible("acme,thing")],
                         ["/thing@1000"])
        # Exact match only: no prefix binding.
        self.assertEqual(list(self.dtb.by_compatible("acme")), [])
        self.assertEqual([n.name for n in self.dtb.find(lambda n: "reg" in n.props)],
                         ["thing@1000"])


# --------------------------------------------------------------------------
# Structural shapes and refusals
# --------------------------------------------------------------------------


class TestStructure(unittest.TestCase):

    def test_nop_padding_everywhere(self) -> None:
        tree = Build("", {"model": s("nop-city")},
                     [Build("a", {"x": u32(1)}, [Build("b", {})])])
        plain = Dtb.parse(build_fdt(tree))
        padded = Dtb.parse(build_fdt(tree, nops=True))
        self.assertEqual(padded.root.prop_str("model"), "nop-city")
        self.assertEqual([n.path for n in padded.root.walk()],
                         [n.path for n in plain.root.walk()])

    def test_version_16_blob(self) -> None:
        # v16 has no size_dt_struct; the parser derives it from off_dt_strings.
        blob = build_fdt(Build("", {"model": s("old")}), version=16)
        patched = bytearray(blob)
        struct.pack_into(">I", patched, 36, 0)  # clobber size_dt_struct
        dtb = Dtb.parse(bytes(patched))
        self.assertEqual(dtb.root.prop_str("model"), "old")

    def test_memory_reservations(self) -> None:
        blob = build_fdt(Build(""), reservations=((0x8000_0000, 0x1000), (0x9000_0000, 0x20)))
        self.assertEqual(Dtb.parse(blob).reserved,
                         [(0x8000_0000, 0x1000), (0x9000_0000, 0x20)])

    def test_trailing_slack_is_ignored(self) -> None:
        # A blob peeked from the machine is read with slack; totalsize rules.
        blob = build_fdt(Build("", {"model": s("slack")}))
        dtb = Dtb.parse(blob + b"\xff" * 512)
        self.assertEqual(dtb.root.prop_str("model"), "slack")

    def test_boot_cpuid_is_carried(self) -> None:
        self.assertEqual(Dtb.parse(build_fdt(Build(""), boot_cpuid=3)).boot_cpuid, 3)

    def test_untranslated_reg_is_warned_about(self) -> None:
        tree = Build("", {"#address-cells": u32(1), "#size-cells": u32(1)}, [
            Build("bus@4000000", {"ranges": u32(0, 0x400_0000, 0x200_0000)},
                  [Build("dev@10", {"reg": u32(0x10, 4)})]),
            Build("plain@20", {"reg": u32(0x20, 4)}),
        ])
        warnings = Dtb.parse(build_fdt(tree)).warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("/bus@4000000/dev@10", warnings[0])
        self.assertIn("ranges", warnings[0])

    def test_deeply_nested_tree_does_not_blow_the_stack(self) -> None:
        # A ~14 KiB blob can nest deeper than sys.getrecursionlimit(); the blob
        # is untrusted input from the machine, so the walk must stay iterative
        # and the failure mode must never be RecursionError.
        depth = 4000
        body = bytearray(struct.pack(">I", FDT_BEGIN_NODE) + b"\x00\x00\x00\x00")
        for _ in range(depth):
            body.extend(struct.pack(">I", FDT_BEGIN_NODE) + b"n\x00\x00\x00")
        body.extend(struct.pack(">I", FDT_END_NODE) * (depth + 1))
        body.extend(struct.pack(">I", FDT_END))
        rsv = struct.pack(">QQ", 0, 0)
        off_struct = 40 + len(rsv)
        off_strings = off_struct + len(body)
        blob = struct.pack(">10I", 0xD00DFEED, off_strings, off_struct, off_strings,
                           40, 17, 16, 0, 0, len(body)) + rsv + bytes(body)
        dtb = Dtb.parse(blob)
        self.assertEqual(len(list(dtb.root.walk())), depth + 1)
        self.assertEqual(dtb.summary()["devices"], [])

    def test_summary_resolves_nested_bus_properties_once_per_level(self):
        # Count property reads instead of measuring host load or clock speed.
        class Counting(dict):
            reads = 0

            def get(self, name, default=None):
                Counting.reads += 1
                return super().get(name, default)

        depth = 8000
        root = current = Node("", Counting({"#address-cells": u32(1), "#size-cells": u32(1)}))
        for index in range(depth):
            node = Node("memory", Counting(device_type=b"memory\0", reg=u32(index, 1)), parent=current)
            current.children.append(node)
            current = node
        result = Dtb(root, [], {"boot_cpuid_phys": 0}).summary()
        self.assertEqual(result["memory_bytes"], depth)
        self.assertEqual(result["memory"][-1], {"base": depth-1, "size": 1})
        self.assertEqual(result["warnings"], [])
        self.assertLess(Counting.reads, 16 * depth)

    def test_nearest_translation_is_reported_without_affecting_siblings(self):
        leaf = Build("leaf", {"reg": u32(0, 1)})
        nested = Build("inner", {"ranges": u32(4), "reg": u32(0, 1)}, [leaf])
        outer = Build("outer", {"ranges": u32(8)}, [nested])
        warnings = Dtb.parse(build_fdt(Build("", {}, [outer, leaf]))).warnings()
        self.assertEqual(len(warnings), 2)
        self.assertIn("ancestor /outer has", warnings[0])
        self.assertIn("ancestor /outer/inner has", warnings[1])

    def test_empty_ranges_is_identity_and_silent(self) -> None:
        tree = Build("", {"#address-cells": u32(1), "#size-cells": u32(1)},
                     [Build("soc", {"ranges": b""}, [Build("dev@10", {"reg": u32(0x10, 4)})])])
        self.assertEqual(Dtb.parse(build_fdt(tree)).warnings(), [])


class TestRefusals(unittest.TestCase):
    """Every malformation must arrive as `DtbError`, never as a stray exception."""

    def blob(self) -> bytearray:
        return bytearray(build_fdt(Build("", {"model": s("m")}, [Build("a", {"x": u32(1)})])))

    def assert_refused(self, blob: bytes, why: str) -> None:
        with self.assertRaises(DtbError, msg=why):
            Dtb.parse(bytes(blob))

    def test_too_short(self) -> None:
        self.assert_refused(b"", "empty")
        self.assert_refused(b"\xd0\x0d\xfe\xed", "header truncated")

    def test_bad_magic(self) -> None:
        b = self.blob()
        struct.pack_into(">I", b, 0, 0x12345678)
        self.assert_refused(b, "magic")

    def test_unsupported_version(self) -> None:
        b = self.blob()
        struct.pack_into(">I", b, 20, 15)  # version
        self.assert_refused(b, "too old")
        b = self.blob()
        struct.pack_into(">I", b, 24, 18)  # last_comp_version
        self.assert_refused(b, "from the future")

    def test_totalsize_beyond_blob(self) -> None:
        b = self.blob()
        struct.pack_into(">I", b, 4, len(b) + 4096)
        self.assert_refused(b, "totalsize")

    def test_blocks_outside_the_blob(self) -> None:
        b = self.blob()
        struct.pack_into(">I", b, 8, len(b) - 4)  # off_dt_struct
        self.assert_refused(b, "struct block past the end")
        b = self.blob()
        struct.pack_into(">I", b, 8, 41)  # misaligned off_dt_struct
        self.assert_refused(b, "misaligned struct block")

    def test_truncated_struct_block(self) -> None:
        b = self.blob()
        header = struct.unpack_from(">10I", b)
        struct.pack_into(">I", b, 36, header[9] - 8)  # size_dt_struct
        self.assert_refused(b, "no FDT_END")

    def test_unknown_token(self) -> None:
        b = self.blob()
        off = struct.unpack_from(">I", b, 8)[0]
        struct.pack_into(">I", b, off, 0x99)
        self.assert_refused(b, "unknown token")

    def test_duplicate_property(self) -> None:
        blob = build_fdt(Build("", {}, [Build("a", {"x": u32(1)})]))
        # Splice a second copy of the same FDT_PROP record in.
        off = struct.unpack_from(">I", blob, 8)[0]
        size = struct.unpack_from(">I", blob, 36)[0]
        body = blob[off:off + size]
        idx = body.find(struct.pack(">II", FDT_PROP, 4))
        self.assertGreater(idx, 0)
        record = body[idx:idx + 16]
        patched = bytearray(blob[:off + idx] + record + blob[off + idx:])
        struct.pack_into(">I", patched, 4, len(patched))
        struct.pack_into(">I", patched, 12, struct.unpack_from(">I", patched, 12)[0] + 16)
        struct.pack_into(">I", patched, 36, size + 16)
        self.assert_refused(patched, "duplicate property")

    def test_unbalanced_end_node(self) -> None:
        b = self.blob()
        off = struct.unpack_from(">I", b, 8)[0]
        struct.pack_into(">I", b, off, FDT_END_NODE)  # END_NODE with nothing open
        self.assert_refused(b, "unbalanced")

    def test_property_name_offset_out_of_range(self) -> None:
        b = self.blob()
        off = struct.unpack_from(">I", b, 8)[0]
        size = struct.unpack_from(">I", b, 36)[0]
        idx = bytes(b[off:off + size]).find(struct.pack(">I", FDT_PROP))
        struct.pack_into(">I", b, off + idx + 8, 0xFFFF)
        self.assert_refused(b, "nameoff")

    def test_reservation_block_not_terminated(self) -> None:
        blob = bytearray(build_fdt(Build("")))
        struct.pack_into(">I", blob, 16, len(blob) - 8)  # off_mem_rsvmap near the end
        self.assert_refused(blob, "rsvmap")

    def test_fuzz_never_raises_anything_else(self) -> None:
        """10k mutations of a real blob: parse either works or says DtbError."""
        with open(GOLDEN, "rb") as f:
            original = f.read()
        rng = random.Random(0xD00DFEED)
        for _ in range(10_000):
            b = bytearray(original)
            for _ in range(rng.randint(1, 6)):
                b[rng.randrange(len(b))] = rng.randrange(256)
            try:
                dtb = Dtb.parse(bytes(b))
                dtb.summary()
                dtb.describe()
            except DtbError:
                pass
            except Exception as exc:  # pragma: no cover - the thing we forbid
                self.fail(f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# Against a live QEMU
# --------------------------------------------------------------------------


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU set or qemu-system-riscv64 not found")
class TestAgainstLiveQemu(unittest.TestCase):
    """The golden blob is a snapshot; this proves it still describes reality."""

    @staticmethod
    def dump(harts: int, mb: int) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "machine.dtb")
            subprocess.run(
                [QEMU, "-M", f"virt,dumpdtb={path}", "-smp", str(harts),
                 "-m", str(mb), "-display", "none", "-bios", "none"],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=60)
            with open(path, "rb") as f:
                return f.read()

    def test_fresh_dump_matches_the_golden_facts(self) -> None:
        live = Dtb.parse(self.dump(4, 1024))
        gold = parse_file(GOLDEN)
        self.assertEqual(live.memory_ranges(), gold.memory_ranges())
        self.assertEqual([h["id"] for h in live.harts()], [h["id"] for h in gold.harts()])
        # /chosen carries a fresh rng-seed on every dump, so compare devices
        # rather than bytes; the devices are the part the mind acts on.
        self.assertEqual(live.devices(), gold.devices())

    def test_a_different_machine_parses_too(self) -> None:
        small = Dtb.parse(self.dump(2, 512))
        self.assertEqual(len(small.harts()), 2)
        self.assertEqual(small.memory_ranges(), [(RAM_BASE, 512 << 20)])
        uart = next(small.by_compatible("ns16550a"))
        self.assertEqual(uart.prop_reg("reg"), [(UART_BASE, 0x100)])
        self.assertEqual(uart.prop_cells("interrupts"), [UART_IRQ])
        self.assertEqual(small.summary()["warnings"], [])


if __name__ == "__main__":
    unittest.main()


class TestVolatileRanges(unittest.TestCase):
    """Which bytes of a device tree a second boot may legitimately change.

    QEMU writes a fresh `/chosen/rng-seed` on every boot, so two dumps of the same
    machine are never byte-identical. Naming the region is what lets a replay stay
    *strict* about everything else instead of dropping to a mode that tolerates
    every observation.
    """

    def setUp(self):
        with open(GOLDEN, "rb") as f:
            self.dtb = Dtb.parse(f.read())

    def test_the_rng_seed_is_named_with_its_extent_and_a_reason(self):
        ranges = self.dtb.volatile_ranges()
        self.assertEqual(len(ranges), 1, ranges)
        lo, hi, why = ranges[0]
        self.assertEqual(hi - lo, len(self.dtb.node("/chosen").props["rng-seed"]))
        self.assertIn("rng-seed", why)
        self.assertIn("every boot", why)

    def test_the_extent_really_contains_the_seed(self):
        lo, hi, _ = self.dtb.volatile_ranges()[0]
        self.assertEqual(self.dtb.blob[lo:hi],
                         self.dtb.node("/chosen").props["rng-seed"])

    def test_ranges_are_absolute_when_a_base_is_given(self):
        rel = self.dtb.volatile_ranges()[0]
        abs_ = self.dtb.volatile_ranges(0x8000_0000)[0]
        self.assertEqual(abs_[0] - rel[0], 0x8000_0000)
        self.assertEqual(abs_[1] - rel[1], 0x8000_0000)

    def test_a_tree_with_no_seed_names_nothing(self):
        """An empty answer is correct, not a failure to look."""
        chosen = self.dtb.node("/chosen")
        self.assertTrue(self.dtb.volatile_ranges(), "the golden blob has one")
        del chosen.props["rng-seed"]
        self.assertEqual(self.dtb.volatile_ranges(), [])
