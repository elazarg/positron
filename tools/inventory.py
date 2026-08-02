#!/usr/bin/env python3
"""Abstraction inventory — what a machine actually has, computed from its history.

DESIGN.md §8 ends a worked example with the machine's whole abstraction
inventory: `{uart-reflex, virtio-net-reflex, http-wiring, tiny-mux}`. §14's
metrics table asks for that list "enumerated for every deployment", and PLAN.md
M2 item 6 asks for it to be *computed from the transcript* rather than claimed.

This is that computation. It reads a transcript and reports what the operator
installed, which is the only honest way to answer "what is this machine made
of": the notes say what the operator meant to build, the transcript says what it
built. Where those two disagree, `./positron notes check` is the tool that says so.

The point of measuring it at all: a general-purpose OS cannot produce this list,
because the answer is always "everything". A POSITRON machine's answer is short,
and how short is the whole claim of §2 corollary 1 (pay-as-you-go abstraction).
"""

from __future__ import annotations

import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from harness.protocol import schema  # noqa: E402
from harness.transcript.record import read_jsonl  # noqa: E402


def inventory_from_transcript(path: str) -> dict:
    """Everything this machine has that a bare machine does not."""
    pokes: list[tuple[int, int]] = []
    routes: dict[int, dict] = {}
    runs: list[dict] = []
    refusals: dict[str, int] = {}
    ticks: list[int] = []
    sysregs: set[str] = set()
    sysreg_writes: set[tuple[str, int, int]] = set()
    events: dict[str, int] = {}
    inventory_claims: list[dict] = []
    backend = "unknown"
    caps: list[str] = []

    for rec in read_jsonl(path):
        if rec.dir == "note":
            if rec.name == "session":
                backend = rec.args.get("backend", backend)
                caps = rec.args.get("capabilities", caps)
            elif rec.name == "note" and isinstance(rec.args.get("inventory"), dict):
                inventory_claims.append(rec.args["inventory"])
            continue
        if rec.dir == "evt":
            events[rec.name] = events.get(rec.name, 0) + 1
            continue
        if rec.dir != "cmd":
            continue
        if not rec.ok:
            refusals[rec.name] = refusals.get(rec.name, 0) + 1
            continue
        if rec.name == "poke":
            addr = rec.args.get("addr")
            length = (rec.args.get("data") or {}).get("len", 0)
            if isinstance(addr, int):
                pokes.append((addr, length))
        elif rec.name == "route":
            routes[rec.args.get("vec", -1)] = rec.args.get("target", {})
        elif rec.name == "run":
            runs.append({"hart": rec.args.get("hart"), "pc": rec.args.get("pc"),
                         "priv": rec.args.get("priv")})
        elif rec.name == "tick":
            ticks.append(rec.args.get("period_us", 0))
        elif rec.name == "sysreg":
            sysregs.add(str(rec.args.get("csr")))
            if rec.args.get("rw") == "w":
                sysreg_writes.add(
                    (
                        str(rec.args.get("csr")),
                        rec.args.get("hart", -1),
                        rec.args.get("value", -1),
                    )
                )

    # Installed code is a poked region that some vector or some hart entered.
    entered = {r["pc"] for r in runs if isinstance(r.get("pc"), int)}
    entered |= {t.get("pc") for t in routes.values() if isinstance(t.get("pc"), int)}
    regions = _coalesce(pokes)
    installed = [
        {"addr": lo, "len": hi - lo,
         "entered_at": sorted(pc for pc in entered if lo <= pc < hi)}
        for lo, hi in regions
        if any(lo <= pc < hi for pc in entered)
    ]

    reflexes = [
        {"vec": vec, "name": schema.vec_describe(vec), "pc": t.get("pc"),
         "priv": t.get("priv"), "target": t.get("kind")}
        for vec, t in sorted(routes.items())
        if t.get("kind") == "direct"
    ]

    semantic, rejected, named_regions, named_entries, named_vectors = (
        _validate_inventory_claims(
            inventory_claims,
            backend=backend,
            poked_regions=regions,
            entered=entered,
            routes=routes,
            sysreg_writes=sysreg_writes,
        )
    )

    items: list[str] = list(semantic)
    items += [
        f"reflex:{r['name']}" for r in reflexes if r["vec"] not in named_vectors
    ]
    items += [
        f"code@0x{i['addr']:x}"
        for i in installed
        if not _covered_by(i["addr"], i["len"], named_regions)
        and not set(i["entered_at"]) <= named_entries
    ]
    if ticks:
        items.append(f"watchdog@{ticks[-1]}us")

    return {
        "transcript": os.path.relpath(path, REPO) if path.startswith(REPO) else path,
        "backend": backend,
        "capabilities": caps,
        "inventory": sorted(set(items)),
        "inventory_notes_rejected": rejected,
        "installed_code": installed,
        "reflexes": reflexes,
        "vectors_routed_to_port": [
            {"vec": v, "name": schema.vec_describe(v)}
            for v, t in sorted(routes.items()) if t.get("kind") == "port"
        ],
        "harts_used": sorted({r["hart"] for r in runs if r.get("hart") is not None}),
        "privileges_used": sorted({_priv_name(r["priv"]) for r in runs
                                   if r.get("priv") is not None}),
        "sysregs_touched": sorted(sysregs),
        "watchdog_periods_us": ticks,
        "events_seen": events,
        "refused": refusals,
        "poked_bytes": sum(n for _, n in pokes),
        "note": (
            "An empty inventory is a valid machine (anti-requirement §9.7) and a "
            "short one is the point: every entry here was paid for by a decision "
            "somebody can be asked about."
        ),
    }


def _priv_name(priv: int) -> str:
    try:
        return schema.Priv(priv).name
    except ValueError:
        return str(priv)


def _coalesce(pokes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge pokes into the contiguous regions they actually formed."""
    spans = sorted((a, a + n) for a, n in pokes if n)
    out: list[list[int]] = []
    for lo, hi in spans:
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [(lo, hi) for lo, hi in out]


def _covered_by(addr: int, length: int, regions: list[tuple[int, int]]) -> bool:
    end = addr + length
    cursor = addr
    for lo, hi in sorted(regions):
        if hi <= cursor:
            continue
        if lo > cursor:
            return False
        cursor = max(cursor, hi)
        if cursor >= end:
            return True
    return cursor >= end


def _validate_inventory_claims(
    claims: list[dict],
    *,
    backend: str,
    poked_regions: list[tuple[int, int]],
    entered: set[int],
    routes: dict[int, dict],
    sysreg_writes: set[tuple[str, int, int]],
) -> tuple[list[str], list[dict], list[tuple[int, int]], set[int], set[int]]:
    """Accept semantic names only when their transcript evidence exists."""
    accepted: list[str] = []
    rejected: list[dict] = []
    named_regions: list[tuple[int, int]] = []
    named_entries: set[int] = set()
    named_vectors: set[int] = set()

    for claim in claims:
        item = claim.get("item")
        evidence = claim.get("evidence")
        reason = ""
        claim_regions: list[tuple[int, int]] = []
        claim_entries: set[int] = set()
        claim_vectors: set[int] = set()
        if not isinstance(item, str) or not item:
            reason = "item must be a non-empty string"
        elif not isinstance(evidence, dict) or not evidence:
            reason = "evidence must be a non-empty object"
        elif set(evidence) - {"backend", "regions", "entries", "routes", "sysregs"}:
            reason = "evidence contains an unknown key"
        elif "backend" in evidence and evidence["backend"] != backend:
            reason = f"backend is {backend!r}, not {evidence['backend']!r}"

        if not reason:
            for region in evidence.get("regions", []):
                if (
                    not isinstance(region, dict)
                    or not isinstance(region.get("addr"), int)
                    or not isinstance(region.get("len"), int)
                    or region["len"] <= 0
                ):
                    reason = "region evidence must contain positive integer addr/len"
                    break
                lo, hi = region["addr"], region["addr"] + region["len"]
                if not _covered_by(lo, region["len"], poked_regions):
                    reason = f"no successful poke covers 0x{lo:x}+{region['len']}"
                    break
                claim_regions.append((lo, hi))

        if not reason:
            raw_entries = evidence.get("entries", [])
            if not isinstance(raw_entries, list) or not all(
                isinstance(entry, int) for entry in raw_entries
            ):
                reason = "entries evidence must be a list of integers"
            else:
                claim_entries = set(raw_entries)
                missing = claim_entries - entered
                if missing:
                    reason = (
                        "entries were never run or routed: "
                        + ", ".join(f"0x{entry:x}" for entry in sorted(missing))
                    )

        if not reason:
            for route in evidence.get("routes", []):
                if (
                    not isinstance(route, dict)
                    or not isinstance(route.get("vec"), int)
                    or not isinstance(route.get("pc"), int)
                ):
                    reason = "route evidence must contain integer vec/pc"
                    break
                actual = routes.get(route["vec"], {})
                if actual.get("kind") != "direct" or actual.get("pc") != route["pc"]:
                    reason = (
                        f"vector {route['vec']} is not routed direct to "
                        f"0x{route['pc']:x}"
                    )
                    break
                claim_vectors.add(route["vec"])

        if not reason:
            for write in evidence.get("sysregs", []):
                if (
                    not isinstance(write, dict)
                    or not isinstance(write.get("csr"), (str, int))
                    or not isinstance(write.get("hart"), int)
                    or not isinstance(write.get("value"), int)
                ):
                    reason = "sysreg evidence must contain csr and integer hart/value"
                    break
                wanted = (str(write["csr"]), write["hart"], write["value"])
                if wanted not in sysreg_writes:
                    reason = (
                        f"no successful sysreg write matches {write['csr']} "
                        f"on hart{write['hart']} = 0x{write['value']:x}"
                    )
                    break

        if reason:
            rejected.append({"item": item, "reason": reason})
            continue
        accepted.append(item)
        named_regions.extend(claim_regions)
        named_entries.update(claim_entries)
        named_vectors.update(claim_vectors)

    return accepted, rejected, named_regions, named_entries, named_vectors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("transcript")
    ap.add_argument("--brief", action="store_true", help="just the inventory set")
    args = ap.parse_args(argv)
    inv = inventory_from_transcript(args.transcript)
    if args.brief:
        print("{" + ", ".join(inv["inventory"]) + "}")
    else:
        json.dump(inv, sys.stdout, indent=2, sort_keys=True)
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
