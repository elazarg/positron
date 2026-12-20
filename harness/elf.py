"""ELF64 reader — the operator-side loader, because the machine has none.

DESIGN.md §8 step 4 has the operator display the ELF's physical plan, poke and
verify its segments, set entry registers, then `run`. There is no loader on the
machine and there is never going to be a mandatory one — that would be exactly
the kind of resident ontology §9.7 forbids. This module is a transparent
operator composition: `load_plan()` is literally the ordered list of
`poke(addr, data)` calls issued through the ordinary port.

Loading a project build checks the exact bytes against its source-side
manifest. `ElfImage.combined_load_plan` checks an entire set of co-resident
images before the first poke. Separate machines and deliberate later
replacements can use the same address.

Two details decide whether a workload boots or sits silently in a trap loop,
and both are easy to get wrong in a way that only shows up as a dead machine:

* **`p_paddr`, not `p_vaddr`.**  A POSITRON machine has no page tables until an
  operator installs some (DESIGN.md §7), so a `poke` address is a physical
  address.  The ELF field that means "physical" is `p_paddr`; for a plain
  linker script the two coincide, but the moment a workload is linked to run
  at one address and loaded at another they diverge, and using `p_vaddr` would
  scatter the image across the wrong RAM.  `Segment` keeps both so the mind can
  *see* a divergence rather than have it silently resolved.

* **`memsz > filesz` means real zero bytes.**  `.bss` occupies no space in the
  file, and nothing on the machine will clear it: no crt0, no kernel, no
  firmware contract.  RAM after a QEMU reset happens to read as zero, which is
  precisely why a loader that skips `.bss` passes every test until the first
  time a workload runs on a machine that has already been used.  So
  `load_plan()` emits the zeros explicitly, as bytes on the wire.

Deliberately minimal: no relocation, no dynamic linking, no section-based
loading, no interpretation of anything but `PT_LOAD` and the symbol table.  A
workload needing more than this is a workload the operator should look at
twice before running it on the bare machine.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

ELF_MAGIC = b"\x7fELF"

EI_CLASS = 4
EI_DATA = 5
EI_VERSION = 6
ELFCLASS64 = 2
ELFDATA2LSB = 1

ET_REL = 1
ET_EXEC = 2
ET_DYN = 3

EM_RISCV = 243

PT_LOAD = 1

PF_X = 0x1
PF_W = 0x2
PF_R = 0x4

SHT_SYMTAB = 2
SHT_STRTAB = 3

SHN_UNDEF = 0
#: `e_shnum` / `e_shstrndx` / `e_phnum` escape value: the real count lives in
#: section header 0.  Rare, but a real ELF feature; see `_counts`.
XINDEX = 0xFFFF

STT_SECTION = 3
STT_FILE = 4
STB_LOCAL = 0

EHDR = struct.Struct("<16sHHIQQQIHHHHHH")
PHDR = struct.Struct("<IIQQQQQQ")
SHDR = struct.Struct("<IIQQQQIIQQ")
SYM = struct.Struct("<IBBHQQ")

#: Refuse to materialise a flat image larger than this.  A single corrupt
#: `p_paddr` in an otherwise plausible ELF would otherwise ask the mind's own
#: process for gigabytes; the loader should say "this ELF is wrong" instead.
MAX_FLAT_SPAN = 64 * 1024 * 1024
PROJECT = Path(__file__).resolve().parents[1]


class ElfError(Exception):
    """The blob is not an ELF this loader is willing to load.

    Deliberately one exception: the mind does not need to distinguish "bad
    magic" from "truncated section table" programmatically, it needs a sentence
    it can put in a note.
    """


def verify_built_image(path: str | Path, data: bytes | None = None,
                       image: ElfImage | None = None) -> None:
    """Match the bytes being loaded to the named RV64 build's sidecar.

    External files have no project manifest. The packer uses `parse` on
    the new link output before writing its sidecar, so a stale build can
    always be repaired by rebuilding the target.
    """
    artifact = Path(os.path.abspath(path))
    build = PROJECT / "build"
    if artifact.parent.parent != build:
        artifact = artifact.resolve()
    if artifact.parent.parent != build or artifact.suffix not in (".elf", ".bin"):
        return
    kind, name = artifact.parent.name, artifact.stem
    if kind not in ("gate", "workloads", "recipes") or name.endswith((".objcopy", ".hss")):
        return  # e.g. an objcopy comparison file or a board wrapper
    source = PROJECT / kind if kind == "gate" else PROJECT / kind / name
    sidecar = source / f"{name}.json"
    target = "gate --platform beaglev-fire" if name == "gate-beaglev-fire" else name
    repair = f"rebuild with ./positron build {target}"
    try:
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ElfError(f"cannot read {sidecar} for {artifact.name}: {exc}. {repair}") from exc
    if data is None:
        data = artifact.read_bytes()
    expected = {
        "sidecar_version": 1, "machine": "riscv64", "name": name,
        "built_from": source.relative_to(PROJECT).as_posix(),
    }
    flat = data
    if artifact.suffix == ".elf":
        expected["elf_sha256"] = "sha256:" + hashlib.sha256(data).hexdigest()
        image = image or ElfImage.parse(data)
        address, flat = image.flat()
        expected.update(entry=image.entry, load_addr=address)
    expected.update(size=len(flat), sha256="sha256:" + hashlib.sha256(flat).hexdigest())
    for key, value in expected.items():
        actual = metadata.get(key) if isinstance(metadata, dict) else None
        if type(actual) is not type(value) or actual != value:
            raise ElfError(f"{artifact.name} does not match {sidecar} ({key}). {repair}")


def read_image(path: str | Path) -> bytes:
    """Read and check once, including when the caller also needs the bytes."""
    data = Path(path).read_bytes()
    verify_built_image(path, data)
    return data


@dataclass(frozen=True)
class Segment:
    """One `PT_LOAD` program header, with its file bytes attached.

    `data` is exactly `filesz` bytes — what the file holds.  `memsz - filesz`
    is the `.bss` tail that the loader must supply as zeros; `image()` is the
    two concatenated, which is what actually goes on the wire.
    """

    vaddr: int
    paddr: int
    filesz: int
    memsz: int
    flags: int
    data: bytes

    @property
    def zero_len(self) -> int:
        """Bytes of `.bss` this segment obliges the loader to write."""
        return self.memsz - self.filesz

    @property
    def end(self) -> int:
        """One past the last physical byte this segment occupies."""
        return self.paddr + self.memsz

    @property
    def perm(self) -> str:
        """Permission bits as `rwx`, for notes and for later PMP decisions."""
        return ("r" if self.flags & PF_R else "-") + \
               ("w" if self.flags & PF_W else "-") + \
               ("x" if self.flags & PF_X else "-")

    def image(self) -> bytes:
        """File bytes plus the explicit `.bss` zeros — the bytes to poke."""
        return self.data + bytes(self.zero_len)

    def summary(self) -> dict:
        """JSON-safe description, for sidecars and for `notes/`."""
        out = {"paddr": self.paddr, "filesz": self.filesz,
               "memsz": self.memsz, "perm": self.perm}
        if self.vaddr != self.paddr:
            out["vaddr"] = self.vaddr
        return out


@dataclass(frozen=True)
class ElfImage:
    """A parsed workload: where its bytes go, where it starts, what it names.

    `segments` holds only `PT_LOAD` headers with a non-zero `memsz`, in file
    order — nothing else in an ELF affects what lands in RAM.
    """

    entry: int
    machine: int
    segments: tuple[Segment, ...]
    symbols: dict[str, int]

    # -- parsing -----------------------------------------------------------

    @classmethod
    def parse(cls, blob: bytes, *, expect_machine: int | None = EM_RISCV) -> "ElfImage":
        """Parse an ELF64 little-endian executable.

        `expect_machine` defaults to RISC-V because loading an x86 blob onto a
        RISC-V hart is a silent disaster, not an error the hardware reports.
        Pass `None` only when inspecting a foreign ELF on purpose.
        """
        blob = bytes(blob)
        if len(blob) < EHDR.size:
            raise ElfError(f"too short to be an ELF: {len(blob)} bytes")
        if not blob.startswith(ELF_MAGIC):
            raise ElfError(f"bad magic {blob[:4]!r}, expected {ELF_MAGIC!r}")

        ident = blob[:16]
        if ident[EI_CLASS] != ELFCLASS64:
            raise ElfError(f"not ELF64 (EI_CLASS={ident[EI_CLASS]})")
        if ident[EI_DATA] != ELFDATA2LSB:
            raise ElfError(f"not little-endian (EI_DATA={ident[EI_DATA]})")
        if ident[EI_VERSION] != 1:
            raise ElfError(f"bad EI_VERSION {ident[EI_VERSION]}")

        (_ident, e_type, e_machine, e_version, e_entry, e_phoff, e_shoff,
         _e_flags, _e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum,
         _e_shstrndx) = EHDR.unpack_from(blob, 0)

        if e_version != 1:
            raise ElfError(f"bad e_version {e_version}")
        if e_type == ET_REL:
            raise ElfError("relocatable object (ET_REL): link it first, "
                           "this loader does not relocate")
        if e_type not in (ET_EXEC, ET_DYN):
            raise ElfError(f"not an executable image (e_type={e_type})")
        if expect_machine is not None and e_machine != expect_machine:
            raise ElfError(f"e_machine {e_machine} is not the expected "
                           f"{expect_machine} (EM_RISCV={EM_RISCV})")
        if e_shoff and e_shentsize not in (0, SHDR.size):
            raise ElfError(f"e_shentsize {e_shentsize} != {SHDR.size}")

        phnum, shnum = cls._counts(blob, e_phoff, e_phnum, e_shoff, e_shnum)
        segments = cls._segments(blob, e_phoff, phnum, e_phentsize)
        symbols = cls._symbols(blob, e_shoff, shnum, e_shentsize)
        return cls(entry=e_entry, machine=e_machine,
                   segments=tuple(segments), symbols=symbols)

    @classmethod
    def from_file(cls, path: str | Path, *, expect_machine: int | None = EM_RISCV) -> "ElfImage":
        data = Path(path).read_bytes()
        image = cls.parse(data, expect_machine=expect_machine)
        verify_built_image(path, data, image)
        return image

    # -- loading -----------------------------------------------------------

    def load_plan(self, max_chunk: int | None = None) -> list[tuple[int, bytes]]:
        """The pokes, in order: `(physical address, bytes)` per `PT_LOAD`.

        `.bss` is already zero-filled into the byte strings — nothing
        downstream has to remember that memsz and filesz differ.  Pass
        `max_chunk` (e.g. `schema.MAX_PAYLOAD`) to have the plan split into
        pieces a single frame can carry; the split is the mind's business, not
        the gate's (schema.py: "Large transfers are chunked by the mind").
        """
        return self.combined_load_plan(self, max_chunk=max_chunk)

    @staticmethod
    def combined_load_plan(*images: "ElfImage", max_chunk: int | None = None
                           ) -> list[tuple[int, bytes]]:
        """Validate all co-resident physical ranges, including zero-fill tails.

        Materialize every segment before returning any pokes. Only PT_LOAD
        ranges are covered. A separately allocated stack, a relocated copy,
        or shared memory still requires a placement check at the call site.
        """
        segments = [segment for image in images for segment in image.segments]
        ElfImage._check_disjoint(segments)
        # Bound the total *before* materialising anything.  `flat()` has always
        # been bounded by MAX_FLAT_SPAN, but `load_plan()` is the path every
        # caller actually uses, and it was not: a single PT_LOAD declaring
        # p_memsz = 2**38 turned into `bytes(2**38)` and a MemoryError in the
        # harness holding the machine.  Workloads are untrusted (DESIGN.md §12)
        # and may arrive as nothing but "a binary and a sentence of intent"
        # (§5.3), so a hostile header must be a typed refusal, not an OOM — and
        # MemoryError would also escape this module's error contract and reach the
        # operator as a raw traceback.
        total = sum(max(seg.memsz, seg.filesz) for seg in segments)
        if total > MAX_FLAT_SPAN:
            raise ElfError(
                f"load plan spans {total} bytes across {len(segments)} segments, "
                f"over the {MAX_FLAT_SPAN}-byte limit; refusing to materialise it"
            )
        plan = [(seg.paddr, seg.image()) for seg in segments]
        if max_chunk is None:
            return plan
        if max_chunk <= 0:
            raise ValueError(f"max_chunk must be positive, got {max_chunk}")
        out: list[tuple[int, bytes]] = []
        for addr, data in plan:
            for off in range(0, len(data), max_chunk):
                out.append((addr + off, data[off:off + max_chunk]))
        return out

    def flat(self, max_span: int = MAX_FLAT_SPAN) -> tuple[int, bytes]:
        """`(load_addr, contiguous image)` — the blob form of PLAN.md §0.

        Gaps between segments become zeros, so the result can be written with a
        single `poke` sweep or handed to QEMU's raw loader.  Contiguity is a
        convenience for tooling, never a claim about what the workload needs:
        `load_plan()` is the honest form and the one the mind should prefer.
        """
        if not self.segments:
            raise ElfError("no loadable segments")
        lo = min(seg.paddr for seg in self.segments)
        hi = max(seg.end for seg in self.segments)
        span = hi - lo
        if span > max_span:
            raise ElfError(f"image spans {span} bytes from 0x{lo:x}, "
                           f"over the {max_span}-byte sanity limit")
        buf = bytearray(span)
        for seg in self.segments:
            off = seg.paddr - lo
            buf[off:off + seg.filesz] = seg.data
        return lo, bytes(buf)

    # -- inspection --------------------------------------------------------

    @property
    def load_addr(self) -> int:
        """Lowest physical address the image occupies."""
        if not self.segments:
            raise ElfError("no loadable segments")
        return min(seg.paddr for seg in self.segments)

    @property
    def end_addr(self) -> int:
        """One past the highest physical address the image occupies."""
        if not self.segments:
            raise ElfError("no loadable segments")
        return max(seg.end for seg in self.segments)

    @property
    def machine_name(self) -> str:
        return "riscv64" if self.machine == EM_RISCV else f"machine:{self.machine}"

    @property
    def relocated(self) -> bool:
        """True if any segment's load address differs from its link address.

        Worth surfacing: it means the workload was linked expecting a
        translation the machine will not provide unless the operator builds it.
        """
        return any(seg.vaddr != seg.paddr for seg in self.segments)

    @property
    def entry_loaded(self) -> bool:
        """True if `entry` lands inside a segment we are about to write."""
        return any(seg.paddr <= self.entry < seg.end for seg in self.segments)

    def symbol(self, name: str) -> int | None:
        return self.symbols.get(name)

    def summary(self) -> dict:
        """Compact, JSON-safe: what the mind writes into `notes/`."""
        return {
            "entry": self.entry,
            "machine": self.machine_name,
            "load_addr": self.load_addr,
            "end_addr": self.end_addr,
            "file_bytes": sum(seg.filesz for seg in self.segments),
            "mem_bytes": sum(seg.memsz for seg in self.segments),
            "bss_bytes": sum(seg.zero_len for seg in self.segments),
            "entry_loaded": self.entry_loaded,
            "relocated": self.relocated,
            "segments": [seg.summary() for seg in self.segments],
            "nsymbols": len(self.symbols),
        }

    # -- internals ---------------------------------------------------------

    @staticmethod
    def _counts(blob: bytes, phoff: int, phnum: int, shoff: int,
                shnum: int) -> tuple[int, int]:
        """Resolve the `0xffff` escapes for `e_phnum` and `e_shnum`.

        An ELF with more than 65535 of either stows the real counts in section
        header 0 (`sh_info` and `sh_size`).  No workload will ever hit this,
        but a decoder that silently truncates to 65535 is the sort of quiet
        wrongness this project cannot afford.
        """
        if phnum != XINDEX and shnum != 0:
            return phnum, shnum
        if shoff == 0 or shoff + SHDR.size > len(blob):
            if phnum == XINDEX:
                raise ElfError("e_phnum is PN_XNUM but there is no section table")
            return phnum, (0 if shoff == 0 else shnum)
        (_n, _t, _f, _a, _o, sh_size, _lnk, sh_info, _al, _es) = \
            SHDR.unpack_from(blob, shoff)
        if phnum == XINDEX:
            phnum = sh_info
        if shnum == 0:
            shnum = sh_size
        return phnum, shnum

    @staticmethod
    def _segments(blob: bytes, phoff: int, phnum: int,
                  phentsize: int) -> list[Segment]:
        if phnum == 0:
            raise ElfError("no program headers: nothing to load")
        if phentsize != PHDR.size:
            raise ElfError(f"e_phentsize {phentsize} != {PHDR.size}")
        end = phoff + phnum * phentsize
        if phoff <= 0 or end > len(blob):
            raise ElfError(f"program header table [{phoff}, {end}) "
                           f"outside a {len(blob)}-byte file")

        # Validate every header, and the total, before copying a byte. Each
        # header on its own can only name bytes inside the file, but nothing
        # stops many headers naming the *same* bytes, and the table may hold
        # as many entries as the file has room for. Copying as they were read
        # let a few kilobytes of headers ask for file-size times entry-count
        # of memory before any bound was consulted.
        loads: list[tuple[int, int, int, int, int, int]] = []
        file_total = 0
        for i in range(phnum):
            (p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz,
             _p_align) = PHDR.unpack_from(blob, phoff + i * phentsize)
            if p_type != PT_LOAD:
                continue
            if p_memsz == 0:
                # An empty PT_LOAD is legal and means nothing; emitting a
                # zero-byte poke for it would only clutter the transcript.
                continue
            if p_filesz > p_memsz:
                raise ElfError(f"segment {i}: filesz {p_filesz} > memsz {p_memsz}")
            if p_offset + p_filesz > len(blob):
                raise ElfError(f"segment {i}: file bytes "
                               f"[{p_offset}, {p_offset + p_filesz}) "
                               f"outside a {len(blob)}-byte file")
            file_total += p_filesz
            if file_total > MAX_FLAT_SPAN:
                raise ElfError(
                    f"PT_LOAD segments name {file_total} file bytes by segment {i}, "
                    f"over the {MAX_FLAT_SPAN}-byte limit; refusing to copy them")
            loads.append((p_vaddr, p_paddr, p_filesz, p_memsz, p_flags, p_offset))
        segs = [
            Segment(vaddr=vaddr, paddr=paddr, filesz=filesz, memsz=memsz,
                    flags=flags, data=blob[offset:offset + filesz])
            for vaddr, paddr, filesz, memsz, flags, offset in loads
        ]
        if not segs:
            raise ElfError("no PT_LOAD segments: nothing to load")
        ElfImage._check_disjoint(segs)
        return segs

    @staticmethod
    def _check_disjoint(segs: Iterable[Segment]) -> None:
        """Physical ranges must not overlap.

        Overlapping `PT_LOAD`s make the final content of the overlap depend on
        poke order — the loader would be choosing, and a loader that chooses is
        a loader that will eventually choose wrong.  Refuse instead.
        """
        ordered = sorted(segs, key=lambda s: s.paddr)
        for prev, cur in zip(ordered, ordered[1:]):
            if cur.paddr < prev.end:
                raise ElfError(
                    f"segments overlap in physical memory: "
                    f"[0x{prev.paddr:x}, 0x{prev.end:x}) and "
                    f"[0x{cur.paddr:x}, 0x{cur.end:x})")

    @staticmethod
    def _symbols(blob: bytes, shoff: int, shnum: int,
                 shentsize: int) -> dict[str, int]:
        """Names from `.symtab`, addresses from `st_value`.

        Needed so the mind can find `_start` without disassembling, and later a
        reflex's entry point.  Absent (stripped) symbol tables are normal, not
        an error.  Section and file symbols are dropped: they carry addresses
        that mean nothing to a loader and names that would collide.
        """
        if shoff == 0 or shnum == 0:
            return {}
        entsize = shentsize or SHDR.size
        end = shoff + shnum * entsize
        if end > len(blob):
            raise ElfError(f"section header table [{shoff}, {end}) "
                           f"outside a {len(blob)}-byte file")

        out: dict[str, int] = {}
        binding: dict[str, int] = {}
        for i in range(shnum):
            (_name, sh_type, _flags, _addr, sh_offset, sh_size, sh_link,
             _info, _align, sh_entsize) = SHDR.unpack_from(blob, shoff + i * entsize)
            if sh_type != SHT_SYMTAB:
                continue
            if sh_entsize != SYM.size:
                raise ElfError(f".symtab entry size {sh_entsize} != {SYM.size}")
            if sh_size % SYM.size:
                raise ElfError(f".symtab size {sh_size} is not a multiple "
                               f"of {SYM.size}")
            if sh_offset + sh_size > len(blob):
                raise ElfError(".symtab runs past the end of the file")
            if sh_link >= shnum:
                raise ElfError(f".symtab sh_link {sh_link} is not a section")
            (_n2, st_type, _f2, _a2, str_off, str_size, _l2, _i2, _al2,
             _es2) = SHDR.unpack_from(blob, shoff + sh_link * entsize)
            if st_type != SHT_STRTAB:
                raise ElfError(".symtab sh_link does not point at a string table")
            if str_off + str_size > len(blob):
                raise ElfError(".strtab runs past the end of the file")
            strtab = blob[str_off:str_off + str_size]

            for off in range(0, sh_size, SYM.size):
                (st_name, st_info, _st_other, st_shndx, st_value,
                 _st_size) = SYM.unpack_from(blob, sh_offset + off)
                if st_name == 0 or st_shndx == SHN_UNDEF:
                    continue
                sym_type = st_info & 0xF
                if sym_type in (STT_SECTION, STT_FILE):
                    continue
                name = _cstr(strtab, st_name)
                if not name:
                    continue
                bind = st_info >> 4
                # Locals are emitted before globals; when a local and a global
                # share a name, the global is the one the mind means.
                if name in out:
                    promoted = binding[name] == STB_LOCAL and bind != STB_LOCAL
                    if not promoted:
                        continue
                out[name] = st_value
                binding[name] = bind
        return out


def _cstr(buf: bytes, off: int) -> str:
    if off >= len(buf):
        raise ElfError(f"string offset {off} outside a {len(buf)}-byte strtab")
    end = buf.find(b"\0", off)
    if end < 0:
        raise ElfError("unterminated string in strtab")
    return buf[off:end].decode("utf-8", "replace")


def parse(blob: bytes, *, expect_machine: int | None = EM_RISCV) -> ElfImage:
    """Module-level convenience mirroring `ElfImage.parse`."""
    return ElfImage.parse(blob, expect_machine=expect_machine)


def parse_file(path: str, *, expect_machine: int | None = EM_RISCV) -> ElfImage:
    """Module-level convenience mirroring `ElfImage.from_file`."""
    return ElfImage.from_file(path, expect_machine=expect_machine)


def wrap(code):
    """A single position-fixed segment. Only the machine executes these bytes."""
    addr = 0x10000
    header = EHDR.pack(b"\x7fELF\x02\x01\x01", ET_EXEC, EM_RISCV, 1, addr, EHDR.size, 0,
                       0, EHDR.size, PHDR.size, 1, 0, 0, 0)
    segment = PHDR.pack(PT_LOAD, 5, len(header) + PHDR.size, addr, addr, len(code), len(code), 8)
    return header + segment + code
