"""Build a measured optional page on the unchanged generation 13 dashboard."""

from hashlib import sha256
from pathlib import Path

from tools import build_x86, kloc, live_x86, touch_observer


def build(files, unit, generation, entry, mouse=None, *, archived=None):
    _, base = touch_observer.unsigned(13)
    if base["sha256"] != touch_observer.GEN13_SHA:
        raise ValueError("Expected the measured generation 13")
    inputs = {name: (build_x86.SOURCE / name).read_bytes() for name in base["sources"]}
    additions = {name: (Path(__file__).parent / name).read_bytes() for name in files}
    if archived:
        additions.update(archived)
    lines = {name: len(kloc.strip_c(data.decode())) for name, data in additions.items()}
    total = base["resident_lines"] + sum(lines.values())
    if total > kloc.BUDGETS["stage2"]:
        raise ValueError(f"Dashboard handoff exceeds budget: {total}")
    raw = touch_observer.link_dashboard(
        inputs | additions,
        unit,
        generation,
        mouse,
        entry=entry,
    )
    body = raw[live_x86.HEADER.size :]
    return raw, {
        "baseline": base["sha256"],
        "sources": {k: sha256(v).hexdigest() for k, v in additions.items()},
        "lines": lines,
        "handoff_lines": total,
        "body_bytes": len(body),
        "sha256": sha256(body).hexdigest(),
    }
