#!/bin/sh
# Build the operator sandbox — everything a live agent-operator run is allowed
# to see, and nothing that leaks whatever task it is being given. See
# FAIRNESS.md for what belongs on each side of that line and why.
#
# Usage:
#   ./bench/operator/build_sandbox.sh /path/to/sandbox
#   ./bench/operator/build_sandbox.sh --check /path/to/sandbox
#   ./bench/operator/build_sandbox.sh --would-replace /path/to/sandbox
#
# Copies only: the harness, the built gate image, DESIGN.md, opctl.py, generic
# build tooling, and the content-free reflex scaffold. Never copies: PLAN.md,
# bench/results/, any recipes/ subdirectory, gate/src/ — all of which can name
# a specific device, approach, or measured result that would turn a live task
# into a lookup.
#
# The destination is replaced only if this script made it: it leaves a marker
# file there and refuses to delete a directory that lacks one. `--check` runs
# the leak check alone on an existing sandbox and exits 1 if anything is found.
# `--would-replace` reports that decision for a path and changes nothing.
set -eu

REPO="$(cd "$(dirname "$0")/../.." && pwd -P)"
MARKER=".positron-operator-sandbox"

# Harness subtrees that are a specific task's solution rather than the
# operator's machinery: each names particular recipes or devices in its code,
# docstrings or file names. FAIRNESS.md gives the operator the rig, protocol,
# transcript, MCP and shell; none of these is on that list.
#   devices, planner0  reference drivers and the planner tuned on the recipes
#   worlds             complete worlds; servo.py finds and programs the RTC
#   dashboard          names the exchange recipes it displays
EXCLUDED_HARNESS="devices planner0 worlds dashboard"

# Recipe names that are also the ordinary name of a device class. DESIGN.md and
# the notes ledger use them generically (§7, §8), which is allowed content.
GENERIC_NAMES="virtio-net"

# Identifiers of a specific device or address that a task asks the operator to
# discover. The recipe names themselves are read from recipes/ below, so a new
# recipe is covered without editing this file; add its device here.
DEVICE_TERMS="goldfish 0x101000"

die() {
    echo "build_sandbox: $*" >&2
    exit 2
}

# Print every leak found under $1, one per line; return 1 if there was any.
leak_check() {
    dest="$1"
    found=0

    # Structure: things that must not be present at all.
    for path in PLAN.md README.md REVIEW.md bench gate notes recipes/README.md \
                build/recipes build/workloads; do
        if [ -e "$dest/$path" ]; then
            echo "forbidden path: $path"
            found=1
        fi
    done
    for name in $EXCLUDED_HARNESS; do
        if [ -e "$dest/harness/$name" ]; then
            echo "forbidden path: harness/$name"
            found=1
        fi
    done
    for entry in "$dest"/recipes/*; do
        [ -e "$entry" ] || continue
        if [ "$(basename "$entry")" != "TEMPLATE" ]; then
            echo "forbidden path: recipes/$(basename "$entry")"
            found=1
        fi
    done

    # Content: the name of any recipe in this repository, or of its device.
    terms="$DEVICE_TERMS"
    for recipe in "$REPO"/recipes/*/; do
        [ -d "$recipe" ] || continue
        name="$(basename "$recipe")"
        case " $GENERIC_NAMES " in
            *" $name "*) ;;
            *) terms="$terms $name" ;;
        esac
    done
    for term in $terms; do
        hits="$(grep -rlF -e "$term" "$dest" 2>/dev/null || true)"
        if [ -n "$hits" ]; then
            echo "$hits" | sed "s|^|names \"$term\": |"
            found=1
        fi
    done
    return "$found"
}

report_leaks() {
    echo "leak check (should print nothing):"
    if leak_check "$1"; then
        echo "  (clean)"
        return 0
    fi
    echo "^^ FOUND A LEAK — do not use this sandbox until fixed" >&2
    return 1
}

# Say why $1 may not be used as the destination and return 1, or return 0.
# Sets REAL to the directory that would be removed, empty if nothing would be.
# This function decides; it never deletes.
refusal() {
    REAL=""
    if [ -z "$1" ]; then
        echo "no destination given"
        return 1
    fi
    if [ -L "$1" ]; then
        echo "$1 is a symbolic link"
        return 1
    fi
    [ -e "$1" ] || return 0
    if [ ! -d "$1" ]; then
        echo "$1 exists and is not a directory"
        return 1
    fi
    real="$(cd "$1" && pwd -P)"
    home_real="$(cd "${HOME:-/}" && pwd -P)"
    if [ "$real" = "/" ]; then
        echo "$1 is the filesystem root"
        return 1
    fi
    if [ "$real" = "$home_real" ]; then
        echo "$1 is the home directory"
        return 1
    fi
    case "$REPO/" in
        "$real"/*)
            echo "$1 is or contains the repository"
            return 1
            ;;
    esac
    case "$home_real/" in
        "$real"/*)
            echo "$1 contains the home directory"
            return 1
            ;;
    esac
    [ -n "$(ls -A "$1")" ] || return 0
    if [ ! -f "$1/$MARKER" ]; then
        echo "$1 exists and was not created by this script (no $MARKER)"
        return 1
    fi
    REAL="$real"
    return 0
}

if [ "${1:-}" = "--check" ]; then
    DEST="${2:?usage: $0 --check /path/to/sandbox}"
    [ -d "$DEST" ] || die "no sandbox at $DEST"
    report_leaks "$DEST" || exit 1
    exit 0
fi

if [ "${1:-}" = "--would-replace" ]; then
    if why="$(refusal "${2:-}")"; then
        echo "ok: $2 may be used"
        exit 0
    fi
    echo "refusing: $why"
    exit 2
fi

DEST="${1:?usage: $0 [--check|--would-replace] /path/to/sandbox}"

# Decide whether the destination may be replaced before touching anything.
# `refusal` runs in this shell, not a substitution, so that REAL survives.
WHY="$(mktemp)"
if ! refusal "$DEST" > "$WHY"; then
    reason="$(cat "$WHY")"
    rm -f -- "$WHY"
    die "refusing: $reason"
fi
rm -f -- "$WHY"

# Checked before the old sandbox is removed: a failed build should not also
# cost the sandbox that was there.
if [ ! -f "$REPO/build/gate/gate.elf" ]; then
    echo "no built gate at $REPO/build/gate/gate.elf — run: python3 tools/build.py gate" >&2
    exit 1
fi

if [ -n "$REAL" ]; then
    rm -rf -- "$REAL"
fi
mkdir -p "$DEST"
echo "created by bench/operator/build_sandbox.sh; safe for it to replace" > "$DEST/$MARKER"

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

for name in $EXCLUDED_HARNESS; do
    rm -rf -- "$DEST/harness/$name"
done

find "$DEST" -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

echo "sandbox built at $DEST"
echo
report_leaks "$DEST" || exit 1
