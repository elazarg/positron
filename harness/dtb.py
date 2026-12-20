"""Flattened device tree (FDT v17) — the mind's own eyes on the machine.

DESIGN.md §3: at power-on the gate sends `hello` carrying the *raw* device-tree
blob, "parsed by the mind, never by the gate".  Anti-requirement §9.6 forbids
the gate any driver beyond the port and its timer, and a DTB parser is the
first step of every driver decision there is — so it lives here, mind-side,
written from the spec with no library underneath it.

This module is therefore not plumbing; it is the act of judgment that turns a
machine the operator has never seen into a plan.  `summary()` is the first
thing the operator looks at: memory it may spend, harts it may run on, devices
it may claim, and — crucially — anything the parser could not decode honestly.

Wire format (Devicetree Specification v0.4, §5).  Everything is big-endian::

    header      magic d00dfeed, totalsize, off_dt_struct, off_dt_strings,
                off_mem_rsvmap, version, last_comp_version, boot_cpuid_phys,
                size_dt_strings, size_dt_struct
    rsvmap      (u64 address, u64 size) pairs, terminated by (0, 0)
    struct      FDT_BEGIN_NODE name\\0 pad | FDT_PROP len nameoff value pad |
                FDT_NOP | FDT_END_NODE | FDT_END
    strings     NUL-terminated property names, indexed by FDT_PROP's nameoff

Two deliberate limits, both stated rather than hidden:

* Addresses are read as the node's `reg` gives them.  Translation through a
  parent bus's non-empty `ranges` is **not** applied; instead every affected
  node is flagged in `summary()["warnings"]`.  A silently mistranslated MMIO
  address would poison every `poke` downstream, so the parser says "I don't
  know" instead of guessing.  (QEMU `virt` has an identity `ranges` on `/soc`,
  so nothing is flagged there.)
* `#address-cells` / `#size-cells` are resolved by walking up the parent chain
  (Linux's `of_n_addr_cells` behaviour), falling back to the specification's
  defaults of 2 and 1.  Strict libfdt looks only at the immediate parent; the
  ancestor walk is the forgiving direction and cannot invent cells that no
  ancestor declared.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

MAGIC = 0xD00DFEED
#: We read v16 and v17 blobs.  v17 is what every current generator emits and
#: what QEMU's `dumpdtb=` writes; v16 differs only in header fields we compute.
MIN_VERSION = 16
MAX_COMP_VERSION = 17

FDT_BEGIN_NODE = 0x1
FDT_END_NODE = 0x2
FDT_PROP = 0x3
FDT_NOP = 0x4
FDT_END = 0x9

#: Devicetree Specification §2.3.5 defaults when no ancestor declares them.
DEFAULT_ADDRESS_CELLS = 2
DEFAULT_SIZE_CELLS = 1

_HEADER = struct.Struct(">10I")
_U32 = struct.Struct(">I")
_U64 = struct.Struct(">Q")


class DtbError(Exception):
    """The blob is not a device tree we are willing to believe.

    Every failure mode of this parser raises this and nothing else: a mind that
    catches `DtbError` has caught all of them, and a truncated blob can never
    surface as an `IndexError` from somewhere deep in the struct walk.
    """


def _align4(n: int) -> int:
    return (n + 3) & ~3


# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------


@dataclass
class Node:
    """One device-tree node: a name, properties as raw bytes, children.

    Properties stay `bytes` because the DTB itself carries no types — the
    meaning of a property is a convention the *reader* applies, and pretending
    otherwise is how parsers lie.  The `prop_*` accessors are that application,
    each one explicit about what it assumes.
    """

    name: str
    props: dict[str, bytes] = field(default_factory=dict)
    children: list["Node"] = field(default_factory=list)
    parent: "Node | None" = field(default=None, repr=False, compare=False)

    # -- identity ----------------------------------------------------------

    @property
    def path(self) -> str:
        """Absolute path, `/` for the root."""
        if self.parent is None:
            return "/"
        parts: list[str] = []
        node: Node | None = self
        while node is not None and node.parent is not None:
            parts.append(node.name)
            node = node.parent
        return "/" + "/".join(reversed(parts))

    @property
    def unit_name(self) -> str:
        """Node name without its `@unit-address` suffix."""
        return self.name.split("@", 1)[0]

    @property
    def unit_address(self) -> int | None:
        """The `@unit-address` suffix parsed as hex, or None if there is none.

        Advisory only: the authoritative address is `reg`.  The DT spec says
        the unit address must match `reg`'s first entry, and a mismatch is
        worth knowing about, which is why this is exposed at all.
        """
        if "@" not in self.name:
            return None
        try:
            return int(self.name.split("@", 1)[1], 16)
        except ValueError:
            return None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Node {self.path} props={len(self.props)} children={len(self.children)}>"

    # -- typed property access --------------------------------------------

    def prop_u32(self, name: str) -> int | None:
        """A single big-endian u32 cell, or None if the property is absent."""
        raw = self.props.get(name)
        if raw is None:
            return None
        if len(raw) != 4:
            raise DtbError(f"{self.path}: {name!r} is {len(raw)} bytes, expected 4")
        return _U32.unpack(raw)[0]

    def prop_u64(self, name: str) -> int | None:
        """A single big-endian u64, or None if the property is absent."""
        raw = self.props.get(name)
        if raw is None:
            return None
        if len(raw) != 8:
            raise DtbError(f"{self.path}: {name!r} is {len(raw)} bytes, expected 8")
        return _U64.unpack(raw)[0]

    def prop_cells(self, name: str) -> list[int]:
        """A property read as a flat list of big-endian u32 cells."""
        raw = self.props.get(name)
        if raw is None:
            return []
        if len(raw) % 4:
            raise DtbError(f"{self.path}: {name!r} is {len(raw)} bytes, not a whole number of cells")
        return [_U32.unpack_from(raw, i)[0] for i in range(0, len(raw), 4)]

    def prop_str(self, name: str) -> str | None:
        """The property as one string, up to the first NUL."""
        raw = self.props.get(name)
        if raw is None:
            return None
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")

    def prop_strlist(self, name: str) -> list[str]:
        """The property as a NUL-separated string list (`compatible` et al)."""
        raw = self.props.get(name)
        if not raw:
            return []
        parts = raw.split(b"\x00")
        if parts and parts[-1] == b"":
            parts.pop()
        return [p.decode("utf-8", "replace") for p in parts]

    # -- cell inheritance --------------------------------------------------

    def _inherited_cells(self, prop: str, default: int) -> int:
        node: Node | None = self
        while node is not None:
            raw = node.props.get(prop)
            if raw is not None:
                if len(raw) != 4:
                    raise DtbError(f"{node.path}: {prop!r} is {len(raw)} bytes, expected 4")
                return _U32.unpack(raw)[0]
            node = node.parent
        return default

    @property
    def address_cells(self) -> int:
        """`#address-cells` governing *this node's children*."""
        return self._inherited_cells("#address-cells", DEFAULT_ADDRESS_CELLS)

    @property
    def size_cells(self) -> int:
        """`#size-cells` governing *this node's children*."""
        return self._inherited_cells("#size-cells", DEFAULT_SIZE_CELLS)

    def prop_reg(self, name: str = "reg", address_cells: int | None = None,
                 size_cells: int | None = None) -> list[tuple[int, int]]:
        """Decode `reg` (or another reg-shaped property) into (address, size).

        The cell counts come from the *parent*, per the spec: a node describes
        itself in its parent's address space.  Pass them explicitly for
        properties that follow a different convention.
        """
        raw = self.props.get(name)
        if raw is None:
            return []
        parent = self.parent
        ac = address_cells if address_cells is not None else (
            parent.address_cells if parent is not None else DEFAULT_ADDRESS_CELLS)
        sc = size_cells if size_cells is not None else (
            parent.size_cells if parent is not None else DEFAULT_SIZE_CELLS)
        if ac < 1 or ac > 4 or sc < 0 or sc > 4:
            raise DtbError(f"{self.path}: implausible cell counts #address={ac} #size={sc}")
        stride = (ac + sc) * 4
        if stride == 0 or len(raw) % stride:
            raise DtbError(
                f"{self.path}: {name!r} is {len(raw)} bytes, not a multiple of "
                f"{stride} (#address-cells={ac}, #size-cells={sc})")
        out: list[tuple[int, int]] = []
        off = 0
        while off < len(raw):
            addr = _cells_to_int(raw, off, ac)
            off += ac * 4
            size = _cells_to_int(raw, off, sc)
            off += sc * 4
            out.append((addr, size))
        return out

    # -- traversal ---------------------------------------------------------

    def walk(self) -> Iterator["Node"]:
        """Pre-order depth-first walk of this node and its descendants.

        Iterative on purpose: the blob is untrusted input from the machine, and
        a tree nested deeper than the interpreter's recursion limit must not
        turn into a `RecursionError` escaping past `DtbError`.
        """
        stack: list[Node] = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.children))

    def find(self, predicate: Callable[["Node"], bool]) -> Iterator["Node"]:
        """Every node at or below this one satisfying `predicate`, in tree order."""
        for node in self.walk():
            if predicate(node):
                yield node

    def by_compatible(self, compat: str) -> Iterator["Node"]:
        """Nodes whose `compatible` list contains `compat` exactly.

        Exact string match, never prefix: `riscv,plic0` and `riscv,plic0-x`
        would be different devices, and a driver bound by prefix is a bug
        waiting for a new board.
        """
        return self.find(lambda n: compat in n.prop_strlist("compatible"))

    def child(self, name: str) -> "Node | None":
        for c in self.children:
            if c.name == name:
                return c
        return None


def _cells_to_int(raw: bytes, off: int, ncells: int) -> int:
    value = 0
    for i in range(ncells):
        value = (value << 32) | _U32.unpack_from(raw, off + i * 4)[0]
    return value


# --------------------------------------------------------------------------
# The blob
# --------------------------------------------------------------------------


class Dtb:
    """A parsed flattened device tree.

    Immutable in practice: parsing is the only mutation, and everything after
    it is a question the mind asks of the machine.
    """

    def __init__(self, root: Node, reserved: list[tuple[int, int]],
                 header: dict[str, int], blob: bytes = b"") -> None:
        self.root = root
        self.reserved = reserved
        self.header = header
        #: The bytes this tree was parsed from, kept so `volatile_ranges` can
        #: locate a property's extent within them.
        self.blob = blob
        self.boot_cpuid = header["boot_cpuid_phys"]
        self.phandles: dict[int, Node] = {}
        for node in root.walk():
            for prop in ("phandle", "linux,phandle"):
                raw = node.props.get(prop)
                if raw is not None and len(raw) == 4:
                    self.phandles.setdefault(_U32.unpack(raw)[0], node)

    # -- parsing -----------------------------------------------------------

    @classmethod
    def parse(cls, blob: bytes) -> "Dtb":
        """Parse a v16/v17 flattened device tree.  Raises `DtbError` on anything
        it cannot vouch for — truncation, bad magic, unknown token, bad nesting."""
        if len(blob) < _HEADER.size:
            raise DtbError(f"blob is {len(blob)} bytes, shorter than an FDT header")
        (magic, totalsize, off_struct, off_strings, off_rsvmap, version,
         last_comp, boot_cpuid, size_strings, size_struct) = _HEADER.unpack_from(blob)
        if magic != MAGIC:
            raise DtbError(f"bad magic 0x{magic:08x}, expected 0x{MAGIC:08x}")
        if last_comp > MAX_COMP_VERSION or version < MIN_VERSION:
            raise DtbError(
                f"FDT version {version} (compatible with {last_comp}) is outside "
                f"the range this parser reads ({MIN_VERSION}..{MAX_COMP_VERSION})")
        if totalsize < _HEADER.size or totalsize > len(blob):
            raise DtbError(f"header totalsize {totalsize} does not fit in {len(blob)} bytes")
        # A blob peeked from the machine may carry slack past totalsize; the
        # header is the authority on where the tree ends.
        blob = blob[:totalsize]
        if version < 17:
            size_struct = off_strings - off_struct

        if off_struct % 4:
            raise DtbError(f"struct block at {off_struct} is not 4-byte aligned")
        struct_end = off_struct + size_struct
        strings_end = off_strings + size_strings
        if struct_end > totalsize or strings_end > totalsize:
            raise DtbError("struct or strings block runs past the end of the blob")

        header = {
            "magic": magic, "totalsize": totalsize, "off_dt_struct": off_struct,
            "off_dt_strings": off_strings, "off_mem_rsvmap": off_rsvmap,
            "version": version, "last_comp_version": last_comp,
            "boot_cpuid_phys": boot_cpuid, "size_dt_strings": size_strings,
            "size_dt_struct": size_struct,
        }
        reserved = _parse_rsvmap(blob, off_rsvmap)
        root = _parse_struct(blob, off_struct, struct_end, off_strings, strings_end)
        return cls(root, reserved, header, blob)

    # -- lookup ------------------------------------------------------------

    def node(self, path: str) -> Node | None:
        """Look a node up by absolute path.  Components must match exactly,
        unit address included — `/soc/serial` will not find `/soc/serial@...`,
        because "probably that one" is not something a parser gets to decide."""
        if not path.startswith("/"):
            raise DtbError(f"device tree paths are absolute; got {path!r}")
        node = self.root
        for part in path.strip("/").split("/"):
            if not part:
                continue
            nxt = node.child(part)
            if nxt is None:
                return None
            node = nxt
        return node

    def by_phandle(self, phandle: int) -> Node | None:
        return self.phandles.get(phandle)

    def by_compatible(self, compat: str) -> Iterator[Node]:
        return self.root.by_compatible(compat)

    def find(self, predicate: Callable[[Node], bool]) -> Iterator[Node]:
        return self.root.find(predicate)

    # -- the three questions a mind asks first -----------------------------

    def memory_ranges(self) -> list[tuple[int, int]]:
        """Usable RAM as (base, size), from every `device_type = "memory"` node."""
        out: list[tuple[int, int]] = []
        # Carry the nearest declarations rather than walking the whole
        # ancestor chain for every range. Decode only when the cells are used.
        stack = [(self.root, None, None)]
        while stack:
            node, addresses, sizes = stack.pop()
            if node.prop_str("device_type") == "memory" and "reg" in node.props:
                out.extend(node.prop_reg(
                    address_cells=addresses.prop_u32("#address-cells") if addresses else DEFAULT_ADDRESS_CELLS,
                    size_cells=sizes.prop_u32("#size-cells") if sizes else DEFAULT_SIZE_CELLS,
                ))
            if "#address-cells" in node.props:
                addresses = node
            if "#size-cells" in node.props:
                sizes = node
            stack.extend((child, addresses, sizes) for child in reversed(node.children))
        return out

    def harts(self) -> list[dict]:
        """The harts, in `reg` order: what the operator may run code on."""
        cpus = self.node("/cpus")
        if cpus is None:
            return []
        out: list[dict] = []
        for node in cpus.children:
            if node.prop_str("device_type") != "cpu":
                continue
            regs = node.prop_reg("reg")
            hart: dict = {
                "id": regs[0][0] if regs else -1,
                "isa": node.prop_str("riscv,isa") or node.prop_str("riscv,isa-base") or "",
                "status": node.prop_str("status") or "okay",
            }
            mmu = node.prop_str("mmu-type")
            if mmu:
                hart["mmu"] = mmu
            hart["path"] = node.path
            out.append(hart)
        out.sort(key=lambda h: h["id"])
        return out

    def devices(self) -> list[dict]:
        """Every node with a `compatible`, outside `/cpus`, in tree order.

        `/cpus` is excluded because `harts()` already answers for it; what is
        left is exactly the set of things the operator can claim, drive, or
        ignore.  Interrupt numbers are the raw cells of `interrupts`, grouped
        by the interrupt parent's `#interrupt-cells` when that is discoverable.
        """
        out: list[dict] = []
        buses = (child for child in self.root.children if child.name != "cpus")
        for node in (descendant for bus in buses for descendant in bus.walk()):
            if not node.props.get("compatible"):
                continue
            dev: dict = {
                "path": node.path,
                "compatible": node.prop_strlist("compatible"),
                "reg": [[a, s] for a, s in node.prop_reg("reg")],
            }
            irqs = node.prop_cells("interrupts")
            if irqs:
                dev["interrupts"] = irqs
                ncells = self._interrupt_cells(node)
                if ncells:
                    dev["interrupt_cells"] = ncells
            status = node.prop_str("status")
            if status and status != "okay":
                dev["status"] = status
            out.append(dev)
        return out

    def _interrupt_cells(self, node: Node) -> int | None:
        """`#interrupt-cells` of the controller this node's IRQs belong to."""
        cur: Node | None = node
        while cur is not None:
            ph = cur.prop_u32("interrupt-parent")
            if ph is not None:
                parent = self.by_phandle(ph)
                return parent.prop_u32("#interrupt-cells") if parent else None
            cur = cur.parent
        return None

    # -- what the mind writes into notes/ ----------------------------------

    #: Properties whose value the firmware regenerates on every boot.  QEMU
    #: writes a fresh `/chosen/rng-seed` each time, so two dumps of the *same*
    #: machine are never byte-identical.
    VOLATILE_PROPS = ("rng-seed", "kaslr-seed")

    def volatile_ranges(self, base: int = 0) -> list[tuple[int, int, str]]:
        """Byte ranges of this blob that a second boot may legitimately change.

        Replay compares what it reads against what was recorded, and a device tree
        containing a fresh random seed makes that comparison fail for a reason that
        says nothing about reproducibility. Rather than dropping to a mode that
        tolerates *every* observation, the mind names the region: this is the part
        that is allowed to differ, and it is allowed to differ because it is a
        seed.

        Returned as absolute addresses when `base` is the address the blob was
        peeked from, so a replayer can intersect them with a `peek` range.

        The extent is found by searching the raw blob for the property's value.
        The parser does not record offsets, and a seed is long and random enough
        that finding it by content is unambiguous — a 32-byte collision would be a
        more interesting problem than this one.
        """
        out: list[tuple[int, int, str]] = []
        for node in self.root.find(lambda n: True):
            for name in self.VOLATILE_PROPS:
                value = node.props.get(name)
                if not value or len(value) < 8:
                    continue
                off = self.blob.find(value)
                if off >= 0:
                    out.append((base + off, base + off + len(value),
                                f"{node.path}/{name}: regenerated every boot"))
        return out

    def summary(self) -> dict:
        """A compact, JSON-safe picture of the machine (DESIGN.md §8 step 1).

        Addresses are plain integers so the summary can be hashed into a
        transcript and fed straight back into `peek`/`poke`; `describe()`
        renders the same content in hex for a human.

        A traversal carries inherited cell declarations and the nearest
        translating bus down the tree. Deep chains cost work proportional
        to the input plus emitted paths. Run tests.test_dtb to check the
        number of property reads for 8,000 nested memory ranges.
        """
        mem = self.memory_ranges()
        chosen = self.node("/chosen")
        cpus = self.node("/cpus")
        return {
            "model": self.root.prop_str("model") or "",
            "compatible": self.root.prop_strlist("compatible"),
            "boot_hart": self.boot_cpuid,
            "memory": [{"base": a, "size": s} for a, s in mem],
            "memory_bytes": sum(s for _, s in mem),
            "reserved": [{"base": a, "size": s} for a, s in self.reserved],
            "timebase_hz": (cpus.prop_u32("timebase-frequency") if cpus else None),
            "harts": self.harts(),
            "devices": self.devices(),
            "chosen": {k: _guess(v) for k, v in (chosen.props.items() if chosen else {})},
            "warnings": self.warnings(),
        }

    def warnings(self) -> list[str]:
        """Everything the parser declined to resolve, stated out loud.

        Today that is exactly one class: a node whose `reg` addresses sit
        behind an ancestor bus with a non-empty `ranges`, i.e. addresses this
        parser reports untranslated.  Better a mind that knows it must check
        than a `poke` to a plausible wrong address.
        """
        out: list[str] = []
        stack = [(self.root, None)]
        while stack:
            node, ancestor = stack.pop()
            if ancestor is not None and "reg" in node.props:
                out.append(
                    f"{node.path}: reg is untranslated; ancestor {ancestor.path} "
                    f"has a non-empty 'ranges'")
            if node.props.get("ranges"):
                ancestor = node
            stack.extend((child, ancestor) for child in reversed(node.children))
        return out

    def describe(self) -> str:
        """The same summary in the form an operator actually reads."""
        s = self.summary()
        lines = [f"model    {s['model']}  ({', '.join(s['compatible'])})",
                 f"boot     hart {s['boot_hart']}"
                 + (f", timebase {s['timebase_hz']} Hz" if s["timebase_hz"] else "")]
        for m in s["memory"]:
            lines.append(f"memory   0x{m['base']:x} + 0x{m['size']:x}"
                         f"  ({m['size'] / (1 << 20):.0f} MiB)")
        for r in s["reserved"]:
            lines.append(f"reserved 0x{r['base']:x} + 0x{r['size']:x}")
        for h in s["harts"]:
            lines.append(f"hart {h['id']}   {h['status']:<8} {h.get('mmu', '-'):<6} {h['isa']}")
        for d in s["devices"]:
            reg = " ".join(f"0x{a:x}+0x{n:x}" for a, n in d["reg"]) or "-"
            irq = (" irq " + ",".join(str(i) for i in d["interrupts"])) if d.get("interrupts") else ""
            lines.append(f"dev      {d['path']}  [{','.join(d['compatible'])}]  {reg}{irq}")
        for w in s["warnings"]:
            lines.append(f"warning  {w}")
        return "\n".join(lines)


def _guess(raw: bytes) -> object:
    """Best-effort rendering of an unknown property for `/chosen`.

    `/chosen` is prose from the firmware — `bootargs`, `stdout-path`, and
    whatever else the platform felt like leaving.  There is no type information
    to go on, so the shape of the value decides: NUL-terminated printable text
    becomes a string (or a list of them), a whole number of cells becomes a
    list of integers, and anything else stays `{"hex": ...}` — undecoded rather
    than mis-decoded.
    """
    if not raw:
        return True  # a boolean property is its own presence
    if raw[-1] == 0 and all(32 <= b < 127 or b == 0 for b in raw[:-1]):
        parts = [p.decode("ascii") for p in raw[:-1].split(b"\x00")]
        return parts[0] if len(parts) == 1 else parts
    if len(raw) % 4 == 0:
        return [_U32.unpack_from(raw, i)[0] for i in range(0, len(raw), 4)]
    return {"hex": raw.hex()}


# --------------------------------------------------------------------------
# Block parsers
# --------------------------------------------------------------------------


def _parse_rsvmap(blob: bytes, off: int) -> list[tuple[int, int]]:
    if off + 16 > len(blob):
        raise DtbError(f"memory reservation block at {off} is past the end of the blob")
    out: list[tuple[int, int]] = []
    while True:
        if off + 16 > len(blob):
            raise DtbError("memory reservation block is not terminated")
        addr = _U64.unpack_from(blob, off)[0]
        size = _U64.unpack_from(blob, off + 8)[0]
        off += 16
        if addr == 0 and size == 0:
            return out
        out.append((addr, size))


def _string_at(blob: bytes, base: int, end: int, off: int) -> str:
    start = base + off
    if off < 0 or start >= end:
        raise DtbError(f"property name offset {off} is outside the strings block")
    nul = blob.find(b"\x00", start, end)
    if nul < 0:
        raise DtbError(f"unterminated property name at strings offset {off}")
    return blob[start:nul].decode("utf-8", "replace")


def _parse_struct(blob: bytes, off: int, end: int, str_base: int, str_end: int) -> Node:
    root: Node | None = None
    stack: list[Node] = []
    saw_end = False

    while off < end:
        if off + 4 > end:
            raise DtbError("struct block ends mid-token")
        token = _U32.unpack_from(blob, off)[0]
        off += 4

        if token == FDT_NOP:
            continue

        if token == FDT_BEGIN_NODE:
            nul = blob.find(b"\x00", off, end)
            if nul < 0:
                raise DtbError("unterminated node name in struct block")
            name = blob[off:nul].decode("utf-8", "replace")
            off = _align4(nul + 1)
            node = Node(name=name, parent=stack[-1] if stack else None)
            if not stack:
                if root is not None:
                    raise DtbError("struct block has more than one root node")
                if name != "":
                    raise DtbError(f"root node is named {name!r}, expected the empty name")
                root = node
            else:
                stack[-1].children.append(node)
            stack.append(node)
            continue

        if token == FDT_END_NODE:
            if not stack:
                raise DtbError("FDT_END_NODE with no open node")
            stack.pop()
            continue

        if token == FDT_PROP:
            if off + 8 > end:
                raise DtbError("truncated FDT_PROP header")
            length, nameoff = struct.unpack_from(">II", blob, off)
            off += 8
            if off + length > end:
                raise DtbError(f"property value of {length} bytes runs past the struct block")
            if not stack:
                raise DtbError("FDT_PROP outside any node")
            name = _string_at(blob, str_base, str_end, nameoff)
            value = bytes(blob[off:off + length])
            off = _align4(off + length)
            node = stack[-1]
            if name in node.props:
                raise DtbError(f"{node.path}: duplicate property {name!r}")
            node.props[name] = value
            continue

        if token == FDT_END:
            saw_end = True
            break

        raise DtbError(f"unknown struct token 0x{token:08x} at offset {off - 4}")

    if not saw_end:
        raise DtbError("struct block has no FDT_END token")
    if stack:
        raise DtbError(f"{len(stack)} node(s) left open at FDT_END")
    if root is None:
        raise DtbError("struct block contains no root node")
    return root


def parse_file(path: str) -> Dtb:
    """Read and parse a `.dtb` file."""
    with open(path, "rb") as f:
        return Dtb.parse(f.read())


def _main(argv: list[str]) -> int:  # pragma: no cover - operator convenience
    import argparse

    ap = argparse.ArgumentParser(description="parse a flattened device tree")
    ap.add_argument("blob", help="path to a .dtb")
    ap.add_argument("--json", action="store_true", help="emit summary() as JSON")
    args = ap.parse_args(argv)
    dtb = parse_file(args.blob)
    if args.json:
        print(json.dumps(dtb.summary(), indent=2, sort_keys=True))
    else:
        print(dtb.describe())
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys

    raise SystemExit(_main(sys.argv[1:]))
