#!/usr/bin/env bash
# One-shot Jetson stage for v3: pull, run v2+v3 tests, run the v3 shaping grid and report.
# Prints one PASS/FAIL line. Data and reports stay in ~/vitals-data (0700). Personal research only.
set -uo pipefail
umask 077
cd ~/personal-vitals-lab || exit 1
git pull -q --ff-only || { echo "FAIL git pull"; exit 1; }
VENV=.venv-torch
[ -x "$VENV/bin/python" ] || VENV=.venv-anomaly
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
OUT=~/vitals-data/report-v3-$(date +%Y%m%d-%H%M)
mkdir -p "$OUT" && chmod 700 ~/vitals-data "$OUT"
EXPORT=$(ls -t ~/vitals-data/PersonalVitalsExport-*.zip | head -1)
t0=$(date +%s)
if ! "$VENV/bin/python" -m unittest analysis.test_anomaly_v3 > "$OUT/tests.log" 2>&1; then
  echo "FAIL tests ($(tail -1 "$OUT/tests.log")) log=$OUT/tests.log"; exit 1
fi
t1=$(date +%s)
if "$VENV/bin/python" -m analysis.anomaly v3 --export "$EXPORT" --out "$OUT" --jobs "${JOBS:-11}" \
     --injections "${INJECTIONS:-300}" "$@" > "$OUT/run.log" 2>&1; then
  t2=$(date +%s)
  chmod -R go-rwx "$OUT"
  echo "PASS tests $((t1-t0))s v3 $((t2-t1))s summary=$OUT/summary_v3.md json=$OUT/run_v3.json"
else
  echo "FAIL v3 ($(tail -3 "$OUT/run.log" | tr '\n' ' ')) log=$OUT/run.log"; exit 1
fi
