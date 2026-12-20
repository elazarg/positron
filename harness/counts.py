"""Expose checked UTF-8 statistics as a result the workspace can keep."""

from harness.keep import Computation, Keep
from harness.workspace import Counts, Statistics, Workspace, local_counts

REPORT = "text-statistics"


def encode(counts: Counts) -> bytes:
    def line(n, unit):
        return f"{n} {unit}{'' if n == 1 else 's'}\n"

    return (line(counts.characters, "character") + line(counts.lines, "line")).encode()


def local() -> Computation:
    return Computation(
        "local", REPORT, lambda size: True, lambda draft: encode(local_counts(draft))
    )


def attached(stats: Statistics) -> Computation:
    """Only the service the caller selected can receive this snapshot."""
    name, provider = stats.name, stats.provider
    if provider is None:
        raise ValueError("Attach a count service first")

    def available(size):
        return (
            stats.provider is provider
            and stats.name == name
            and stats.offer is not None
            and size <= stats.offer.max_bytes
        )

    def compute(draft):
        if not available(len(draft)):
            raise ValueError("Count service changed")
        # Statistics compares the external reply with a local count.
        _, result = stats.measure(draft)
        return encode(result)

    return Computation(name, REPORT, available, compute)


class FirstReady:
    """Compute early when explicitly requested. Keep supplies all eligible actions."""

    def choose(self, goal, known, offers):
        if goal in known:
            return None
        return next((step for step in offers if step.requires in known), None)


def keep_report(
    workspace: Workspace, draft: bytes, target="folder", *, reopen=True
) -> Keep:
    """Prepare counts now and keep the report in the selected store."""
    if target not in workspace.stores:
        raise ValueError("Attach storage before keeping counts")
    providers = [local()]
    if workspace.statistics.provider is not None:
        providers.insert(0, attached(workspace.statistics))
    job = Keep(
        workspace,
        draft,
        (target,),
        product=REPORT,
        computations=providers,
        reopen=reopen,
    )
    job.replace(FirstReady())
    return job


def progress(job: Keep) -> str:
    if not job.active:
        return job.reason
    if job.workspace.pending:
        return "Waiting to verify the original report"
    name = next(iter(job.stores))
    offer = job.workspace.offers.get(name)
    if name == "folder" and (not offer or not offer.reopen):
        return "Waiting for the original folder"
    if offer and offer.remaining == 0:
        return "Waiting for writable space"
    return job.reason
