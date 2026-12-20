#!/usr/bin/env bash
# The toolchain version itself lives in formal/lean-toolchain.
set -euo pipefail
cd "${RUNNER_TEMP:?run only in CI}"
url=https://github.com/leanprover/elan/releases/download/v4.2.4/elan-x86_64-unknown-linux-gnu.tar.gz
curl -fsSL --retry 4 --retry-all-errors --max-time 120 "$url" -o elan.tar.gz
echo '42b94d4244e8353142c456ec0e4ca6528fd898a6c604d4059f494e706e431f63  elan.tar.gz' | sha256sum -c -
tar xzf elan.tar.gz elan-init
./elan-init -y --default-toolchain none --no-modify-path
echo "$HOME/.elan/bin" >> "$GITHUB_PATH"
