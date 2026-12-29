#!/usr/bin/env bash
# Ubuntu GitHub runners only. Use an isolated signed package snapshot.
set -euo pipefail

release=noble
case "${1-}" in
    efi) packages=(clang lld qemu-system-x86 ovmf) ;;
    studies) release=resolute; packages=(clang-21 lld-21) ;;
    board) packages=(qemu-system-misc libelf-dev libyaml-dev zlib1g-dev libssl-dev) ;;
    suite)
        release=resolute
        packages=(clang-21 lld-21 qemu-system-x86 qemu-system-riscv ovmf zstd linux-firmware-intel-wireless
                  nasm mtools fuse3 dosbox-x xvfb xauth bubblewrap)
        ;;
    *) echo "usage: bash tools/ci_linux.sh efi|studies|board|suite" >&2; exit 2 ;;
esac

temp=${RUNNER_TEMP:?run only in CI}
snapshot=https://snapshot.ubuntu.com/ubuntu/20261217T000000Z/
list=$temp/positron.list
source /etc/os-release
[[ $VERSION_CODENAME == "$release" ]] || { echo "Expected Ubuntu $release" >&2; exit 1; }
# Keep apt's native architecture variants. On 26.04 a runner can have
# amd64v3 libraries installed alongside the ordinary amd64 packages.
for suite in "$release" "$release-updates" "$release-security"; do
    echo "deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] $snapshot $suite main restricted universe"
done >"$list"
args=(-o Dir::Etc::sourcelist="$list" -o Dir::Etc::sourceparts=- -o Acquire::Retries=4)
sudo apt-get "${args[@]}" --error-on=any update
# A runner can ship newer updates than the snapshot. Preserve them and
# record the versions in use, including any preinstalled LLVM packages.
sudo apt-get "${args[@]}" install -y --no-upgrade --no-install-recommends "${packages[@]}"
dpkg-query --show "${packages[@]}"
if [[ $1 == suite ]]; then
    for binary in qemu-system-riscv64 qemu-system-riscv32 qemu-system-x86_64; do
        "$binary" --version
    done
fi
