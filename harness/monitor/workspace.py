"""Present a workspace observation in Tk or WebAssembly. Never inspect note contents."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Report:
    tone: str
    now: str
    evidence: str
    next: str
    detail: str
    target: str | None = None


def report(size, *, workspace, names, verified="", activity="", hint=""):
    """While an operation owns the stores, use only the editor's local state."""
    amount = f"{size} byte" + ("" if size == 1 else "s")
    if activity:
        return Report(
            "info",
            activity,
            f"{amount} in the editor",
            "Wait for the result",
            "You can keep typing.",
        )
    pending = workspace.pending
    if pending:
        name = names[pending.source]
        derived = pending.product != "draft"
        return Report(
            "attention",
            "Report unverified" if derived else "Save unverified",
            f"{name} · revision {pending.revision}",
            "Check report" if derived else "Check save",
            f"{amount} in the editor. Check the original revision before saving again.",
        )
    if verified:
        tone, now, evidence = (
            "confirmed",
            f"Verified · {verified}",
            f"{amount} read back unchanged",
        )
    else:
        tone, now, evidence = (
            "attention",
            "In memory",
            f"{amount} · No verified copy of this draft",
        )
    plan = workspace.plan(size)
    if plan.target:
        target = names[plan.target]
        reason = hint or plan.reason
    elif workspace.stores:
        target, reason = "Check storage", plan.reason
    else:
        target, reason = "Attach storage", "Choose where to keep revisions."
    return Report(tone, now, evidence, target, reason, plan.target)


def cancelled(*, counting, pending):
    if pending:
        return "Check the original report." if counting else "Check the original save."
    return "Counts report cancelled." if counting else "Queued copy cancelled."
