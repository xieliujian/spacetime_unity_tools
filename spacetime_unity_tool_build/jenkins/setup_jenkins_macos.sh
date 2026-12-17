#!/bin/bash
set -euo pipefail

# macOS 部署入口：通过 PYTHON_EXE 指定持久 Python，其余参数原样传给 job_setup.py。
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON_BIN="${PYTHON_EXE:-$(command -v python3 || true)}"
if [ -z "$PYTHON_BIN" ] || [ ! -x "$PYTHON_BIN" ]; then
  echo "找不到可用的 Python，请先设置 PYTHON_EXE=/绝对路径/python3" >&2
  exit 1
fi

exec "$PYTHON_BIN" "$SCRIPT_DIR/job_setup.py" "$@"
