"""Compare transcript evidence to the fixed deployment of an M4 task."""

from __future__ import annotations


def resident_changes(inventory: dict, declared: list[str]) -> tuple[dict, list[str] | None]:
    """Return the gaps and any components beyond the task's declared baseline.

    If the baseline itself lacks evidence or a claim was rejected, leave
    installed_components unknown. Only a complete match earns the point.
    """
    observed = set(inventory["inventory"])
    baseline = set(declared)
    gaps = {
        "declared_not_measured": sorted(baseline - observed),
        "measured_not_declared": sorted(observed - baseline),
    }
    if (
        not baseline
        or gaps["declared_not_measured"]
        or inventory.get("inventory_notes_rejected") != []
    ):
        return gaps, None
    return gaps, gaps["measured_not_declared"]
