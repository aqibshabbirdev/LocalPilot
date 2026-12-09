#!/bin/bash
# Copies the engine into <dest> and gives it its own Python (python-build-standalone),
# so the packaged app runs without anything else installed.
# Usage: add_engine.sh <dest> <target-triple>     (needs PBS_RELEASE and PBS_PYTHON)
set -euo pipefail
dest=$1; triple=$2
root=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$dest"
dest=$(cd "$dest" && pwd)                   # absolute, so later steps don't depend on the current folder
cp "$root"/*.py "$dest/"

tarball="cpython-${PBS_PYTHON}+${PBS_RELEASE}-${triple}-install_only_stripped.tar.gz"
tmp=$(mktemp -d)
curl -fsSL -o "$tmp/$tarball" \
  "https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_RELEASE}/${tarball}"
tar -xzf "$tmp/$tarball" -C "$dest"          # → $dest/python/bin/python3
rm -rf "$tmp"

py="$dest/python/bin/python3"
if ! "$py" --version; then
  echo "bundled Python does not run:"; ls -la "$dest/python/bin" | head; file "$py" "$(readlink -f "$py")" || true
  exit 1
fi
# huggingface_hub: downloading models; pypdf: reading PDF files (pure Python, no extra libraries)
"$py" -m pip install --quiet --disable-pip-version-check huggingface_hub pypdf
# drop caches and test suites to keep the download small
find "$dest/python" -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -rf "$dest/python/lib/python3."*/test "$dest/python/include" "$dest/python/share"

# smoke test: the packaged Python can load the engine
(cd "$dest" && "$py" -c "import mini_claude, extensions, guards, web, models; print('engine imports OK')")
