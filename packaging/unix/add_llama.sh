#!/bin/bash
# Puts llama.cpp's llama-server into <engine>/llama, so GGUF models run with nothing else installed.
# Usage: add_llama.sh <engine-dir> <macos-arm64|macos-x64|linux-x64>        (needs LLAMA_TAG, e.g. b12977)
#
# macOS: built from source here, because llama.cpp's own Mac builds need macOS 13.3+ and we want
#        Monterey (and Intel Macs back to Catalina) to work. Apple Silicon gets Metal; Intel runs on the CPU.
# Linux: llama.cpp's Vulkan build (uses the GPU when a Vulkan driver is there, else the CPU).
set -euo pipefail
engine=$1; plat=$2
mkdir -p "$engine/llama"
out=$(cd "$engine/llama" && pwd)
tmp=$(mktemp -d)

case "$plat" in
  macos-*)
    git clone -q --depth 1 --branch "$LLAMA_TAG" https://github.com/ggml-org/llama.cpp "$tmp/src"
    if [ "$plat" = macos-arm64 ]; then
      flags=(-DCMAKE_OSX_ARCHITECTURES=arm64 -DCMAKE_OSX_DEPLOYMENT_TARGET=12.0 -DGGML_METAL=ON -DGGML_METAL_EMBED_LIBRARY=ON)
    else
      flags=(-DCMAKE_OSX_ARCHITECTURES=x86_64 -DCMAKE_OSX_DEPLOYMENT_TARGET=10.15 -DGGML_METAL=OFF
             -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON)
    fi
    # Accelerate's BLAS calls need macOS 13.3, and the server doesn't need HTTPS: leave both out.
    cmake -S "$tmp/src" -B "$tmp/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
      -DGGML_BLAS=OFF -DGGML_ACCELERATE=OFF -DLLAMA_CURL=OFF -DLLAMA_OPENSSL=OFF \
      -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF "${flags[@]}" >/dev/null
    cmake --build "$tmp/build" --target llama-server -j "$(sysctl -n hw.ncpu)" >/dev/null
    cp "$tmp/build/bin/llama-server" "$out/"
    cp "$tmp/src/LICENSE" "$out/LICENSE-llama.cpp"
    otool -l "$out/llama-server" | grep -A3 LC_BUILD_VERSION | grep -E "minos" || true
    ;;
  linux-x64)
    tarball="llama-${LLAMA_TAG}-bin-ubuntu-vulkan-x64.tar.gz"
    curl -fsSL -o "$tmp/$tarball" "https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_TAG}/${tarball}"
    tar -xzf "$tmp/$tarball" -C "$tmp"
    src=$(find "$tmp" -maxdepth 2 -type f -name llama-server -exec dirname {} \;)
    cp -a "$src/llama-server" "$src"/*.so* "$out/"
    cp "$src/LICENSE" "$out/LICENSE-llama.cpp" 2>/dev/null || true
    ;;
  *) echo "unknown platform $plat"; exit 1 ;;
esac
rm -rf "$tmp"

# smoke test: it starts (the Intel Mac build is checked under Rosetta on Apple Silicon)
if [ "$plat" = macos-x64 ] && [ "$(uname -m)" = arm64 ]; then
  arch -x86_64 "$out/llama-server" --version 2>&1 | head -1
else
  "$out/llama-server" --version 2>&1 | head -1
fi
