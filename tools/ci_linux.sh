#!/usr/bin/env bash
# Ubuntu 24.04 GitHub runners only. Use an isolated signed package snapshot.
set -euo pipefail

case "${1-}" in
    efi) packages=(clang lld qemu-system-x86 ovmf) ;;
    board) packages=(qemu-system-misc libelf-dev libyaml-dev zlib1g-dev libssl-dev) ;;
    suite) packages=(clang lld qemu-system-x86 qemu-system-misc ovmf zstd linux-firmware
                      nasm mtools fuse3 dosbox-x xvfb xauth) ;;
    *) echo "usage: bash tools/ci_linux.sh efi|board|suite" >&2; exit 2 ;;
esac

temp=${RUNNER_TEMP:?run only in CI}
snapshot=https://snapshot.ubuntu.com/ubuntu/20261217T000000Z/
list=$temp/positron.list
for suite in noble noble-updates noble-security; do
    echo "deb [arch=amd64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] $snapshot $suite main restricted universe"
done >"$list"
args=(-o Dir::Etc::sourcelist="$list" -o Dir::Etc::sourceparts=- -o Acquire::Retries=4)
sudo apt-get "${args[@]}" --error-on=any update
sudo apt-get "${args[@]}" install -y --no-install-recommends "${packages[@]}"
dpkg-query --show "${packages[@]}"
