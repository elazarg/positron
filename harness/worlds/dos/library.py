"""Import a user's games without executing, merging or replacing the originals."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile

from .machine import ROOT
from .media import SECTORS, assemble, create, fat

DEFAULT = ROOT / "dos-drive"
LIMIT = SECTORS * 512
MAX_FILES = 20_000
PROGRAMS = {".com", ".exe", ".bat"}
RESERVED = {"CON", "PRN", "AUX", "NUL", "CLOCK$"} | {f"{s}{n}" for n in range(10) for s in ("COM", "LPT")}


def initialize(root):
    for path in (root, root / "INBOX", root / "IMPORTED"):
        if path.is_symlink():
            raise ValueError(f"Expected a directory, found a link at {path}")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)


def component(part):
    if (not part or part.endswith((" ", ".")) or part.split(".")[0].upper() in RESERVED or
            any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in part)):
        raise ValueError(f"Invalid DOS path component {part!r}")
    return part


def add(root, source, existing=()):
    if source.is_symlink():
        raise ValueError("Choose the original game directory or file")
    source = source.resolve(strict=True)
    if root.resolve().is_relative_to(source):
        raise ValueError("Import a game from outside the DOS drive")
    stem = re.sub("[^A-Z0-9]", "", (source.name if source.is_dir() else source.stem).upper())[:8]
    if not stem or stem in RESERVED:
        stem = "GAME"
    existing = {x.upper() for x in existing} | {x.name.upper() for x in root.iterdir()}
    dest = stem
    i = 1
    while dest in existing:
        i += 1
        dest = stem[:8-len(str(i))] + str(i)
    total = 0
    seen = set()
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staging = Path(tmp) / "pack"
        staging.mkdir()

        def put(parts, size, opener):
            nonlocal total
            if not parts or len(parts) > 64:
                raise ValueError("Invalid archive path")
            last = staging
            for part in parts:
                last = last / component(part)
            key = str(last).casefold()
            if key in seen:
                raise ValueError(f"Duplicate DOS name {last.name}")
            seen.add(key)
            total += size
            if total > LIMIT or len(seen) > MAX_FILES:
                raise ValueError("Import exceeds 252 MiB or 20,000 entries")
            if opener is None:
                last.mkdir(parents=True, exist_ok=True)
                return
            last.parent.mkdir(parents=True, exist_ok=True)
            with opener() as src, last.open("xb") as out:
                shutil.copyfileobj(src, out, 65536)
                if out.tell() != size:
                    raise ValueError("Game file changed during import")

        if source.is_dir():
            for path in source.rglob("*"):
                if path.is_symlink() or not (path.is_dir() or path.is_file()):
                    raise ValueError(f"Unsupported file {path.name}")
                put(path.relative_to(source).parts, path.stat().st_size if path.is_file() else 0,
                    (lambda: path.open("rb")) if path.is_file() else None)
        elif source.is_file() and source.suffix.lower() == ".zip":
            with zipfile.ZipFile(source) as archive:
                for entry in archive.infolist():
                    if stat.S_ISLNK(entry.external_attr >> 16):
                        raise ValueError("Archive contains a symbolic link")
                    raw = entry.filename.replace("\\", "/").removesuffix("/")
                    put(raw.split("/"), entry.file_size, None if entry.is_dir() else lambda: archive.open(entry))
        elif source.is_file() and source.suffix.lower() in PROGRAMS:
            put([source.name], source.stat().st_size, lambda: source.open("rb"))
        else:
            raise ValueError("Choose a directory, ZIP archive, EXE, COM or BAT file")
        staging.rename(root / dest)
    return dest


def catalog(image, tools, live=False, discover=False):
    rows = [("PTOOLS", "DRIFT.COM")]
    programs = sorted(x for x in fat(image, "mdir", "-bs", "::/GAMES").splitlines()
                      if x.lower().endswith((b".exe", b".com", b".bat")))
    # COMMAND.COM sees the short alias even when mtools preserved a long name.
    for i in range(0, len(programs), 64):
        paths = fat(image, "mshortname", *programs[i:i+64])
        for line in paths.splitlines():
            if not re.fullmatch(rb"::/GAMES/[A-Za-z0-9_~./-]+", line):
                continue
            path, _, name = line[3:].decode("ascii").rpartition("/")
            if len(path) <= 62 and ".." not in path:
                rows.append((path.replace("/", "\\"), name))
        if len(rows) >= 240:
            rows = rows[:240]
            break
    options = ["-DOPTIMISTIC"] if live else []
    if discover:
        options.append("-DDISCOVER")
    assemble("menu", tools / "MENU.COM", *options)
    data = bytearray((tools / "MENU.COM").read_bytes())
    data.append(len(rows))
    script = ["@echo off", "C:\\PTOOLS\\MENU.COM"]
    script.extend(f"if errorlevel {i} goto P{i}" for i in range(len(rows), 0, -1))
    script.append("goto END")
    for i, (path, program) in enumerate(rows, 1):
        title = "DRIFT   /   Flight demo" if i == 1 else path[6:] + "  /  " + program
        data.extend(f"  {i:3d}   {title[:54]:54s}  ".encode("ascii"))
        command = f"call {program}" if program.lower().endswith(".bat") else program
        script.extend([f":P{i}", "C:", f"cd \\{path}", command, "goto END"])
    script.extend([":END", "C:", "cd \\", ""])
    (tools / "MENU.COM").write_bytes(data)
    (tools / "PLAY.BAT").write_bytes("\r\n".join(script).encode("ascii"))
    return len(rows)


def queue(root, sources):
    with (root / ".queue").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for path in sources:
            if path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Choose a source outside the drive, or use LOAD for files already in INBOX")
            name = add(root / "INBOX", path)
            print(f"Queued {name}", flush=True)


def prepare(root, live=False, discover=False):
    """Build on a copy. A failed import leaves the boot disk and inbox intact."""
    with (root / ".queue").open("a") as lock, tempfile.TemporaryDirectory(dir=root) as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stage = Path(tmp)
        target = root / "C.IMG"
        image = stage / "C.IMG"
        if target.exists():
            if target.is_symlink() or not target.is_file() or target.stat().st_size != SECTORS * 512:
                raise ValueError(f"Expected a POSITRON hard disk at {target}")
            subprocess.run(["cp", "--reflink=auto", "--sparse=always", target, image], check=True)
        else:
            create(image, stage)
        existing = {os.fsdecode(p[3:].rstrip(b"/")) for p in fat(image, "mdir", "-b", "::/GAMES").splitlines()}
        imports = sorted((root / "INBOX").iterdir())
        packs = stage / "packs"
        packs.mkdir()
        for source in imports:
            name = add(packs, source, existing)
            fat(image, "mcopy", "-sn", packs / name, "::/GAMES/")
            print(f"Staged C:\\GAMES\\{name}", flush=True)
        tools = stage / "tools"
        tools.mkdir()
        assemble("drift", tools / "DRIFT.COM")
        assemble("pcinfo", tools / "PCINFO.COM")
        assemble("power", tools / "OFF.COM")
        assemble("power", tools / "LOAD.COM", "-DRELOAD")
        count = catalog(image, tools, live, discover)
        fat(image, "mcopy", "-o", *tools.iterdir(), "::/PTOOLS/")
        image.chmod(0o600)
        with image.open("rb") as f:
            os.fsync(f.fileno())
        os.replace(image, target)
        if imports:
            archive = Path(tempfile.mkdtemp(dir=root / "IMPORTED"))
            for source in imports:
                source.rename(archive / source.name)
        return count
