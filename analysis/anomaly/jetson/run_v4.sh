#!/usr/bin/env bash
# One-shot Jetson stage: pull, run tests, run v4 (rhythm channels) then v5 (lead-time pass).
# Prints one PASS/FAIL line. Data and reports stay in ~/vitals-data (0700). Personal research only.
set -uo pipefail
umask 077
cd ~/personal-vitals-lab || exit 1
git pull -q --ff-only || { echo "FAIL git pull"; exit 1; }
VENV=.venv-torch
[ -x "$VENV/bin/python" ] || VENV=.venv-anomaly
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
OUT=~/vitals-data/report-v4-$(date +%Y%m%d-%H%M)
mkdir -p "$OUT" && chmod 700 ~/vitals-data "$OUT"
EXPORT=$(ls -t ~/vitals-data/PersonalVitalsExport-*.zip | head -1)
t0=$(date +%s)
if ! "$VENV/bin/python" -m unittest analysis.test_anomaly_v3 analysis.test_anomaly_v4 analysis.test_anomaly_v5 > "$OUT/tests.log" 2>&1; then
  echo "FAIL tests ($(tail -1 "$OUT/tests.log")) log=$OUT/tests.log"; exit 1
fi
t1=$(date +%s)
if "$VENV/bin/python" -m analysis.anomaly v4 --export "$EXPORT" --out "$OUT" --jobs "${JOBS:-11}" \
     --injections "${INJECTIONS:-300}" --slow-injections "${SLOW:-200}" "$@" > "$OUT/run.log" 2>&1; then
  t2=$(date +%s)
  chmod -R go-rwx "$OUT"
  if "$VENV/bin/python" -m analysis.anomaly v5 --export "$EXPORT" --out "$OUT" --jobs "${JOBS:-11}" \
       --injections "${INJECTIONS:-300}" --slow-injections "${SLOW:-200}" > "$OUT/run5.log" 2>&1; then
    t3=$(date +%s)
    chmod -R go-rwx "$OUT"
    echo "PASS tests $((t1-t0))s v4 $((t2-t1))s v5 $((t3-t2))s summary=$OUT/summary_v4.md summary5=$OUT/summary_v5.md"
  else
    echo "FAIL v5 ($(tail -3 "$OUT/run5.log" | tr '\n' ' ')) v4 ok in $((t2-t1))s log=$OUT/run5.log"; exit 1
  fi
else
  echo "FAIL v4 ($(tail -3 "$OUT/run.log" | tr '\n' ' ')) log=$OUT/run.log"; exit 1
fi
