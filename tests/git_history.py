"""Historical fixtures need the exact commit that produced them."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require_revision(case, revision):
    """An unavailable pin in a complete checkout is a failure."""
    found = subprocess.run(
        ["git", "cat-file", "-e", revision + "^{commit}"],
        cwd=ROOT, stderr=subprocess.DEVNULL, check=False,
    )
    if not found.returncode:
        return
    shallow = subprocess.check_output(
        ["git", "rev-parse", "--is-shallow-repository"], cwd=ROOT, text=True
    ).strip()
    if shallow == "true":
        case.skipTest(f"Shallow checkout lacks {revision}. Run git fetch --unshallow to test it.")
    case.fail(f"Historical fixture needs commit {revision}. Check the pinned revision and fetch full history.")
