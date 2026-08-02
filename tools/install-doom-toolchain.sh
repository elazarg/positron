#!/bin/sh
# Install the freestanding RISC-V C toolchain (and optionally Freedoom) under
# $HOME, without root.
#
# Doom is C, and a C program compiled for a bare machine needs a C compiler and
# a C library for that machine. Nothing about POSITRON requires either — the
# gate and the whole Rust corpus are built without them — so this is operator
# cargo, fetched the same way tools/install-qemu.sh fetches the workshop:
# unpack the distribution's own .deb files into a prefix under $HOME and change
# nothing outside it.
#
# tools/build_doom.py looks in this prefix on its own, so after running this
# there is nothing to export and nothing to configure.
#
# Verified on Ubuntu 25.10. On other distributions install a
# riscv64-unknown-elf gcc and picolibc the normal way and ignore this script.
set -eu

PREFIX="${POSITRON_RISCV_ELF_PREFIX:-$HOME/.local/opt/riscv-elf}"
WAD_PREFIX="${POSITRON_FREEDOOM_PREFIX:-$HOME/.local/opt/freedoom}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

PKGS="gcc-riscv64-unknown-elf binutils-riscv64-unknown-elf
      picolibc-riscv64-unknown-elf"

# Game data is the operator's, always. Freedoom is here only because it is the
# one Doom-compatible IWAD anyone can fetch without buying anything; pass
# --no-iwad and supply your own to --iwad instead.
WANT_IWAD=1
for arg in "$@"; do
    case "$arg" in
        --no-iwad) WANT_IWAD=0 ;;
        *) echo "usage: $0 [--no-iwad]" >&2; exit 2 ;;
    esac
done
[ "$WANT_IWAD" -eq 1 ] && PKGS="$PKGS freedoom"

if ! command -v apt-get >/dev/null 2>&1; then
    echo "no apt-get here; install a riscv64-unknown-elf gcc and picolibc" >&2
    echo "with your package manager, then run tools/build_doom.py" >&2
    exit 1
fi

echo "downloading into $WORK ..."
( cd "$WORK" && apt-get download $PKGS )

echo "unpacking the toolchain into $PREFIX ..."
rm -rf "$PREFIX"
mkdir -p "$PREFIX"
for deb in "$WORK"/gcc-riscv64-*.deb "$WORK"/binutils-riscv64-*.deb \
           "$WORK"/picolibc-riscv64-*.deb; do
    [ -f "$deb" ] || continue
    dpkg-deb -x "$deb" "$PREFIX"
done

if [ "$WANT_IWAD" -eq 1 ]; then
    echo "unpacking Freedoom into $WAD_PREFIX ..."
    rm -rf "$WAD_PREFIX"
    mkdir -p "$WAD_PREFIX"
    dpkg-deb -x "$WORK"/freedoom_*.deb "$WAD_PREFIX"
fi

GCC="$PREFIX/usr/bin/riscv64-unknown-elf-gcc"
SPECS="$PREFIX/usr/lib/picolibc/riscv64-unknown-elf/picolibc.specs"
[ -x "$GCC" ] || { echo "no gcc at $GCC" >&2; exit 1; }
[ -f "$SPECS" ] || { echo "no picolibc at $SPECS" >&2; exit 1; }
"$GCC" --version | head -1
echo "picolibc: $SPECS"

echo
echo "Now build the cargo and run it:"
if [ "$WANT_IWAD" -eq 1 ]; then
    WAD="$WAD_PREFIX/usr/share/games/doom/freedoom1.wad"
    echo "    python3 tools/build_doom.py $WAD"
    echo "    ./positron world doom --iwad $WAD"
else
    echo "    python3 tools/build_doom.py /path/to/your.wad"
    echo "    ./positron world doom --iwad /path/to/your.wad"
fi
