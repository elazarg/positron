#!/bin/sh
# Build the operator sandbox — everything a live agent-operator run is allowed
# to see, and nothing that leaks whatever task it is being given. See
# FAIRNESS.md for what belongs on each side of that line and why.
#
# Usage:
#   ./bench/operator/build_sandbox.sh /path/to/sandbox
#
# Copies only: the harness, the built gate image, DESIGN.md, opctl.py, generic
# build tooling, and the content-free reflex scaffold. Never copies: PLAN.md,
# bench/results/, any recipes/ subdirectory, gate/src/ — all of which can name
# a specific device, approach, or measured result that would turn a live task
# into a lookup.
set -eu

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="${1:?usage: $0 /path/to/sandbox}"

if [ ! -f "$REPO/build/gate/gate.elf" ]; then
    echo "no built gate at $REPO/build/gate/gate.elf — run: python3 tools/build.py gate" >&2
    exit 1
fi

rm -rf "$DEST"
mkdir -p "$DEST"

cp "$REPO/positron" "$DEST/"
cp -r "$REPO/harness" "$DEST/harness"
mkdir -p "$DEST/build/gate"
cp "$REPO/build/gate/gate.elf" "$DEST/build/gate/"
cp "$REPO/DESIGN.md" "$DEST/DESIGN.md"
cp "$REPO/bench/operator/opctl.py" "$DEST/opctl.py"

mkdir -p "$DEST/tools"
cp "$REPO/tools/build.py" "$REPO/tools/blobpack.py" "$DEST/tools/"
touch "$DEST/tools/__init__.py"

mkdir -p "$DEST/recipes" "$DEST/workloads"
cp -r "$REPO/bench/operator/template" "$DEST/recipes/TEMPLATE"

# Modules that reference specific recipes/measured results in their own
# docstrings or names must not be copied even though they are otherwise
# generic. Known offenders as of this writing:
rm -rf "$DEST/harness/devices" "$DEST/harness/planner0"

find "$DEST" -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

echo "sandbox built at $DEST"
echo
echo "leak check (should print nothing):"
# Specific implementations only — DESIGN.md itself legitimately mentions
# "virtio-blk" as a generic architectural example (§7, §8), which is allowed
# content, not a leak. This list grows as new recipes are written; add each
# recipe's own identifying name/device here as it is created.
if grep -rl "rtc-tick\|goldfish\|0x101000\|ecall-reflex" "$DEST" 2>/dev/null; then
    echo "^^ FOUND A LEAK — do not use this sandbox until fixed" >&2
    exit 1
fi
echo "  (clean)"
