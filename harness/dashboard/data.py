"""Decode the append-only port log without issuing any guest command."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import struct
import time

from bench.exchange import MAX, META, PROGRESS, STREAM, CONSUMER, decode
from harness.dtb import Dtb, DtbError
from harness.protocol.schema import vec_describe
from harness.transcript.record import outcome

ROOT = Path(__file__).resolve().parents[2]
FEATURED = {
    "bench/results/continuity/every": "Operator replacement · All replies",
    "bench/results/continuity/unchanged": "Diagnostics · No change needed",
    "bench/results/continuity/sample": "Operator replacement · Sampled replies",
    "bench/results/continuity/game/regression": "Rehearsal · Fault observed",
    "bench/results/continuity/game/corrected": "Rehearsal · Descent observed",
    "bench/results/synthesis/137": "Live synthesis · 21 strategies",
    "bench/results/synthesis/portable": "Portable decisions · RV32 and RV64",
    "bench/results/dos-optimize": "Live optimization · Continuous",
    "bench/results/dos-optimize-paced": "Live optimization · External advisor",
    "bench/results/dos-discovery": "MS-DOS · Control discovery",
    "bench/results/dos-external": "MS-DOS · External operator",
    "bench/results/dos-evolve": "MS-DOS · Live decisions",
    "bench/results/dos-repair": "MS-DOS · Sentry repair",
    "bench/results/dos-improvisation": "MS-DOS · Improvisation",
    "bench/results/dos-v0": "MS-DOS 4.00",
    "bench/results/exchange-v0/adapt": "Memory exchange",
    "bench/results/m2-exit/positron": "HTTP service",
    "bench/results/adaptive-servo-v0/live-upgrade": "Adaptive servo",
    "bench/results/exchange-v0/live": "Planner handoff",
    "bench/results/exchange-v0/controls/exclusive": "Exclusive transfer",
}
BATCH = 512 * 1024


def discover(root=ROOT):
    """Expose only regular transcript files within the two recording trees."""
    paths = {}
    for base in (root / "run", root / "bench/results"):
        if not base.is_dir() or base.is_symlink():
            continue
        for dirname, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.endswith(".blobs") and not d.startswith(".")]
            if "transcript.jsonl" not in files:
                continue
            folder = Path(dirname)
            file = folder / "transcript.jsonl"
            if not file.is_file() or file.is_symlink():
                continue
            trial = folder.parent if folder.name == "machine" else folder
            key = trial.relative_to(root).as_posix()
            if key in paths:
                key = folder.relative_to(root).as_posix()
            paths[key] = file
    return paths


def profile(key, path):
    trial = path.parent.parent if path.parent.name == "machine" else path.parent
    if (trial / "input.json").is_file() or "exchange-v0" in key:
        return "exchange"
    if "servo" in key:
        return "servo"
    if (trial / "session.json").exists() or "unix" in key:
        return "unix"
    if "interactive" in key:
        return "interactive"
    if key.startswith("run/") or key.startswith(("bench/results/dos-", "bench/results/synthesis/", "bench/results/continuity/")):
        with path.open("rb") as stream:
            head = stream.readline(4096)
            if b'"world":"dos"' in head:
                return "dos"
            if b'"world":"unix"' in head:
                return "unix"
    return "gate"


def is_exchange(key, path):
    return key.startswith("run/") and profile(key, path) == "exchange" and path.parent.name == "machine"


def active_socket(key, path):
    if not is_exchange(key, path):
        return None
    trial = path.parent.parent
    if (trial / "final.json").exists():
        return None
    sock = trial / "control.sock"
    if not sock.is_socket() and trial.name.startswith("trial"):
        sock = trial.parent / "control.sock"
    if sock.is_socket() and not sock.is_symlink():
        return sock
    return None


def description(key, path):
    kind = profile(key, path)
    title = {"exchange": "Memory exchange", "unix": "Unix console", "servo": "Adaptive servo",
             "interactive": "Interactive world", "dos": "MS-DOS 4.00", "gate": "Gate session"}[kind]
    mtime = path.stat().st_mtime
    recent = key.startswith("run/") and time.time() - mtime < 6
    if recent:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 512))
            tail = stream.read()
            recent = b'"text":"rig closed"' not in tail and b'"text":"session aborted"' not in tail
    return dict(id=key, title=FEATURED.get(key, title), kind=kind, mtime=mtime, recent=recent,
                control=bool(active_socket(key, path)), featured=key in FEATURED)


def payload(path, obj):
    """Only follow content hashes next to this log. Never take a path from a record."""
    n = obj.get("len", 0)
    if not isinstance(n, int) or not 0 < n <= 4096:
        return b""
    if "hex" in obj:
        if len(obj["hex"]) != 2*n:
            return b""
        data = bytes.fromhex(obj["hex"])
    elif re.fullmatch("sha256:[a-f0-9]{64}", obj.get("blob", "")):
        folder = path.with_name(path.name + ".blobs")
        item = folder / (obj["blob"][7:] + ".bin")
        if folder.is_symlink() or item.is_symlink() or not item.is_file() or item.stat().st_size != n:
            return b""
        data = item.read_bytes()
    else:
        return b""
    expected = "sha256:" + hashlib.sha256(data).hexdigest()
    if len(data) != n or obj.get("sha256", expected) != expected or obj.get("blob", expected) != expected:
        return b""
    return data


def hardware(path, records):
    """Assemble the device tree only if the operator actually read it."""
    base = None
    buf = bytearray()
    for r in records:
        if r["name"] == "hello" and r.get("ok"):
            base = (r.get("result") or {}).get("dtb_addr")
        if not base or r["name"] != "peek":
            continue
        addr = r["args"].get("addr")
        if addr == base:
            buf.clear()
        if addr != base + len(buf):
            continue
        buf.extend(payload(path, r.get("result") or {}))
        if len(buf) >= 8 and buf[:4] == b"\xd0\x0d\xfe\xed":
            size = int.from_bytes(buf[4:8], "big")
            if size <= len(buf):
                desc = Dtb.parse(bytes(buf[:size])).summary()
                return dict(seq=r["seq"], devices=desc["devices"], memory=desc["memory"],
                            model=desc.get("model"), warnings=desc.get("warnings", []))
    return None


def boot_peek(path, rows):
    """Check for a device-tree read split across live polls during startup."""
    addresses = [r["args"].get("addr") for r in rows if r["name"] == "peek"]
    if not addresses:
        return False
    with path.open("rb") as stream:
        for _ in range(16):
            line = stream.readline(16384)
            if not line:
                break
            r = json.loads(line)
            if r.get("name") == "hello":
                addr = (r.get("result") or {}).get("dtb_addr")
                return addr and any(addr <= a < addr + 65536 for a in addresses)
    return False


def safe_integer(item):
    # JavaScript would round 64-bit registers, addresses and seeds in JSON.
    if isinstance(item, dict):
        return {k: safe_integer(v) for k, v in item.items()}
    if isinstance(item, list):
        return [safe_integer(v) for v in item]
    if isinstance(item, int) and abs(item) >= 2**53:
        return hex(item)
    return item


def enrich(r, path, kind):
    a = r["args"]
    if r["name"] == "route":
        r["vector"] = vec_describe(a["vec"])
    if r["name"] != "peek" or not r["ok"]:
        return
    addr = a["addr"]
    if kind == "exchange":
        if addr == STREAM and META <= a["length"] <= META + MAX*80:
            raw = payload(path, r.get("result") or {})
            if len(raw) == a["length"] and 1 <= int.from_bytes(raw[40:48], "little") <= MAX:
                state = decode(raw)
                if 1 <= state["count"] <= MAX:
                    r["sample"] = state
            else:
                r["warning"] = "Missing frame counters"
        if addr in (STREAM + 16, PROGRESS, CONSUMER + 0x6000) and a["length"] == 8:
            raw = payload(path, r.get("result") or {})
            if raw:
                r["metric"] = {"verified" if addr == STREAM + 16 else "passes": int.from_bytes(raw, "little")}
    if a["length"] == 16 and 0x10000000 <= addr < 0x20000000:
        raw = payload(path, r.get("result") or {})
        if raw.startswith(b"virt"):
            _, ver, device, vendor = struct.unpack("<4I", raw)
            r["virtio"] = dict(version=ver, device=device, vendor=vendor)


def read_batch(path, kind, offset=0):
    """Byte offsets allow cheap live polling. Retry an incomplete final line."""
    size = path.stat().st_size
    if not 0 <= offset <= size:
        offset = 0
    rows, warnings = [], []
    with path.open("rb") as stream:
        stream.seek(offset)
        while stream.tell() - offset < BATCH:
            start = stream.tell()
            line = stream.readline()
            if not line.endswith(b"\n"):
                stream.seek(start)
                break
            try:
                r = json.loads(line)
                if not (isinstance(r.get("args"), dict) and isinstance(r.get("seq"), int)
                        and isinstance(r.get("name"), str) and isinstance(r.get("t_wall"), (float, int))):
                    raise ValueError("incomplete record")
                for field in ("sample", "metric", "virtio", "vector"):
                    r.pop(field, None)
                r.setdefault("ok", True)
                if type(r["ok"]) is not bool:
                    raise ValueError("invalid command status")
                r["outcome"] = outcome(r["ok"], r.get("error"))
                enrich(r, path, kind)
                if r.get("warning"):
                    warnings.append(f"Record {r['seq']} · {r['warning']}")
                rows.append(r)
            except (AttributeError, ValueError, KeyError, IndexError, TypeError, struct.error, OSError):
                warnings.append(f"Unreadable record at byte {start}")
        pos = stream.tell()
    hw = None
    # A browser can attach during boot before the DTB read is complete.
    try:
        if not offset:
            hw = hardware(path, rows)
        elif offset < BATCH and boot_peek(path, rows):
            hw = read_batch(path, kind)["hardware"]
    except (DtbError, KeyError, ValueError, TypeError, AttributeError, OSError, struct.error):
        warnings.append("Could not decode the recorded device tree")
    return safe_integer(dict(rows=rows, offset=pos, reset=offset == 0, more=pos < size and pos-offset >= BATCH,
                             hardware=hw, warnings=warnings[:8], age=time.time() - path.stat().st_mtime))
