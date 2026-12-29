#!/usr/bin/env bash
# Feature stage A: data inventory + rhythm-channel coverage + v3 window stability for kofn_k2 p91.
set -uo pipefail
umask 077
cd ~/personal-vitals-lab || exit 1
git pull -q --ff-only || { echo "FAIL git pull"; exit 1; }
OUT=~/vitals-data/inventory-$(date +%Y%m%d-%H%M)
mkdir -p "$OUT" && chmod 700 "$OUT"
EXPORT=$(ls -t ~/vitals-data/PersonalVitalsExport-*.zip | head -1)
if .venv-torch/bin/python -m analysis.anomaly inventory --export "$EXPORT" --out "$OUT/inventory.json" > "$OUT/run.log" 2>&1; then
  grep -v Warning "$OUT/run.log" | grep -v "return pd.read_csv" | tail -2
  G=$(ls -td ~/vitals-data/report-v3-* | head -1)/grid_v3.csv
  .venv-torch/bin/python -c "import pandas as pd; g=pd.read_csv('$G'); print(g[g['shape'].isin(['kofn_k2|p91|x0.5|L10','two_tier|p88|x0.5|L10'])][['shape','jaccard','jaccard_seeds','jaccard_start','jaccard_window']].round(3).to_string(index=False))"
  echo "PASS inventory=$OUT/inventory.json"
else
  echo "FAIL $(tail -3 "$OUT/run.log")"
fi
