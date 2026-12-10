#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

CLEAR_ALL=false
if [ "${1:-}" = "--all" ]; then
  CLEAR_ALL=true
fi

if [ -f "logs.txt" ]; then
  if command -v fuser >/dev/null 2>&1 && fuser "logs.txt" >/dev/null 2>&1; then
    : > "logs.txt"
    echo "Truncated active logs.txt to 0 bytes."
  else
    rm -f "logs.txt"
    echo "Removed logs.txt."
  fi
else
  echo "logs.txt does not exist (already clean)."
fi

rm -f logs.txt.* 2>/dev/null || true

if [ "$CLEAR_ALL" = true ]; then
  rm -rf logs/*.csv snapshots/*.jpg 2>/dev/null || true
  echo "Cleared telemetry CSV logs and alert snapshots."
fi
