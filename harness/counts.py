"""Expose checked UTF-8 statistics as a result the workspace can keep."""

from harness.keep import Computation
from harness.workspace import Counts, Statistics, local_counts

REPORT = "text-statistics"


def encode(counts: Counts) -> bytes:
    return f"{counts.characters} characters\n{counts.lines} lines\n".encode()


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
