#!/usr/bin/env bash
# One-shot Jetson stage: pull, run v2 tests, run the full v2 report. Prints one PASS/FAIL line.
# Data and reports stay in ~/vitals-data (0700). Personal research only; not a medical device.
set -uo pipefail
umask 077
cd ~/personal-vitals-lab || exit 1
git pull -q --ff-only || { echo "FAIL git pull"; exit 1; }
VENV=.venv-torch
[ -x "$VENV/bin/python" ] || VENV=.venv-anomaly
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
STAMP=$(date +%Y%m%d-%H%M)
OUT=~/vitals-data/report-v2-$STAMP
mkdir -p "$OUT" && chmod 700 ~/vitals-data "$OUT"
EXPORT=$(ls -t ~/vitals-data/PersonalVitalsExport-*.zip | head -1)
t0=$(date +%s)
if ! "$VENV/bin/python" -m unittest analysis.test_anomaly_v2 > "$OUT/tests.log" 2>&1; then
  echo "FAIL tests ($(tail -1 "$OUT/tests.log")) log=$OUT/tests.log"; exit 1
fi
t1=$(date +%s)
if "$VENV/bin/python" -m analysis.anomaly v2 --export "$EXPORT" --out "$OUT" --jobs "${JOBS:-11}" \
     --injections "${INJECTIONS:-400}" --chronos "${CHRONOS:-tiny,small}" "$@" > "$OUT/run.log" 2>&1; then
  t2=$(date +%s)
  echo "PASS tests $((t1-t0))s v2 $((t2-t1))s summary=$OUT/summary_v2.md json=$OUT/run_v2.json"
else
  echo "FAIL v2 ($(tail -3 "$OUT/run.log" | tr '\n' ' ')) log=$OUT/run.log"; exit 1
fi
chmod -R go-rwx "$OUT"
