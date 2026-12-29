#!/usr/bin/env bash
# Build ~/personal-vitals-lab/.venv-torch on the Jetson: numpy 1.26.4 + JetPack torch wheel + chronos-forecasting.
set -euo pipefail
cd ~/personal-vitals-lab
python3 -m venv .venv-torch
P=.venv-torch/bin/pip
C=$(mktemp)
echo "numpy==1.26.4" > "$C"
$P install -q -U pip wheel
$P install -q -c "$C" numpy==1.26.4
$P install -q -c "$C" ~/jetson_wheels/torch-2.8.0-cp310-cp310-linux_aarch64.whl
$P install -q -c "$C" pandas scipy scikit-learn matplotlib ruptures stumpy pyod "chronos-forecasting>=1.5,<3"
.venv-torch/bin/python - <<'EOF'
import numpy, torch
from chronos import BaseChronosPipeline
print("numpy", numpy.__version__, "torch", torch.__version__, "cuda", torch.cuda.is_available())
for m in ("amazon/chronos-bolt-tiny", "amazon/chronos-bolt-small"):
    BaseChronosPipeline.from_pretrained(m, device_map="cuda" if torch.cuda.is_available() else "cpu")
    print(m, "ok")
EOF
