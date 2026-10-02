#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
  printf '%s\n' 'Python 3 is required / 需要 Python 3。'
  exit 2
fi
exec python3 "$SCRIPT_DIR/launcher.py" "$@"
