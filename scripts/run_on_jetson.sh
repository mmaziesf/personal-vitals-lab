#!/usr/bin/env bash
# Run the personal-vitals deviation analysis on the Jetson (or any Linux box).
# Usage: scripts/run_on_jetson.sh <export.zip|export_dir> [out_dir] [extra CLI args, e.g. --episodes past.csv]
# Prints only PASS/FAIL and the summary path. Data stays on this machine.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
EXPORT="${1:-}"
OUT="${2:-$REPO/analysis/output/anomaly}"
[ $# -ge 2 ] && shift 2 || shift $#
if [ -z "$EXPORT" ]; then echo "FAIL: usage: $0 <export.zip|export_dir> [out_dir]"; exit 2; fi
PY="python3"
[ -x "$REPO/.venv-anomaly/bin/python" ] && PY="$REPO/.venv-anomaly/bin/python"
LOG="$(mktemp)"
cd "$REPO"
if "$PY" -W ignore -m analysis.anomaly run --export "$EXPORT" --out "$OUT" --quiet "$@" >"$LOG" 2>&1 && [ -f "$OUT/summary.md" ]; then
  echo "PASS"
  echo "summary: $OUT/summary.md"
else
  echo "FAIL"
  tail -n 3 "$LOG"
  rm -f "$LOG"
  exit 1
fi
rm -f "$LOG"
