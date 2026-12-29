#!/bin/sh
# Reuse the pinned archive, headers and libraries from bench/operator/E3_LOCAL.md.
set -eu
base=build/isolated
bin="$base/lbuild/bin"
c++ -std=c++17 -O2 -Wall -Wextra -Werror -I"$base/llama/include" -I"$base/llama/ggml/include" \
    bench/control_language/choice.cpp -L"$bin" -Wl,-rpath,"$PWD/$bin" \
    -lllama -o "$bin/positron-control-language"
