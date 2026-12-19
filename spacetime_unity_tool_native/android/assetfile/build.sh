#!/usr/bin/env bash
set -euo pipefail

# Resolve the module root so the wrapper works from any current directory.
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# Prefer python3 on macOS/Linux and fall back to python when necessary.
if command -v python3 >/dev/null 2>&1; then
    exec python3 "$script_dir/build_assetfile.py" "$@"
fi

if command -v python >/dev/null 2>&1; then
    exec python "$script_dir/build_assetfile.py" "$@"
fi

echo "[assetfile] python3/python not found" >&2
exit 1
