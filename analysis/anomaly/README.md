# Personal vitals deviation and early-warning analysis (n=1)

Personal research only. The outputs describe **deviation from personal baseline** and
**possible early-warning flags for personal review**. This is not a medical device and
makes no diagnosis or prognosis.

## Run

```bash
python -m analysis.anomaly run --export <export.zip | export_dir> --out <report_dir> \
    [--timezone America/Los_Angeles] [--episodes past_episodes.csv] [--budget 2] [--no-autoencoder]
```

- `--export`: the iOS app's export zip or unzipped folder (`samples/*.csv`, `series/heartbeat_*.csv`,
  `series/ecg_*.csv`, `user_events.csv`, `daily_features.csv`, `raw/*.csv`, `manifest.json`).
- `--episodes`: optional CSV `start_date,end_date,type,note` for past illness or confounder
  dates you remember that are not in `user_events.csv`.
- `--budget`: alert budget per 30 days, shared by every detector (default 2).

## Features (daily, local-timezone day boundaries)

Resting HR; night-time HR from sleep windows (00:00–06:00 fallback); HR-over-steps ratio
(HROS-style, `resting HR / log10(steps + 10)`); night median HRV SDNN; night RMSSD from
heartbeat-series RR intervals (beats after a gap skipped); night respiratory rate; sleeping
wrist temperature; night SpO2 median and min; sleep duration and efficiency; steps.
Nightly values are assigned to the morning the night ends.

Every row has a `miss_<feature>` mask and a `watch_worn` flag. Gaps of up to 3 days are
forward-filled from past values for model input only; longer gaps stay missing.

## Methods

| detector | idea |
|---|---|
| `robust_baseline` | Trailing median/MAD baseline (42-day window, last 3 days excluded), directional robust z per signal, combined as the mean positive z over physiological signals, 2-day mean. RHR-Diff idea. |
| `cusum_rhr` | One-sided online CuSum of RHR elevations above baseline. |
| `nightsignal` | NightSignal-style rule: 2-night mean z of night-time HR vs baseline. |
| `cusum_two_sided` | Two-sided CuSum on RHR, night HR, HRV, wrist temperature, respiratory rate. |
| `k_of_n_vote` | Count of physiological features beyond 2.5 MAD in the illness-like direction. |
| `hr_steps_ratio` feature | HROS anomaly pattern (used as an input signal). |
| `isolation_forest` | Isolation Forest on the multivariate daily vector (directional z + missingness masks), walk-forward refit every 14 days on past days only. |
| `autoencoder` | Small 1D-conv autoencoder on 14-day windows, walk-forward, trained only on windows without logged illness/symptom days, masked reconstruction loss; CUDA if available. Skipped without torch. |
| `changepoint` | ruptures cost reduction for an upward break in the last days of a trailing 30-day window. Optional. |
| `pyod_ecod`, `pyod_copod` | pyod ECOD/COPOD, walk-forward. Optional. |
| `matrix_profile` | stumpy matrix-profile discord on contiguous RHR/HRV segments, 5-day window, left (past-only) neighbours. Optional. |
| `ensemble_baseline_and_iforest` | Alerts when the robust baseline and Isolation Forest both fire on the same or neighbouring days. |

All detectors are causal: the score for a day uses only data up to that day. Each detector's
score is turned into alerts by the same causal rule: day t alerts if its score exceeds a high
quantile of earlier scores, with the quantile tightened if past alerts exceeded the budget.

### Events, confounders, evaluation

`user_events.csv` kinds `illness` and `symptom` (and illness words in titles) are events.
Alcohol, travel, vaccine, hard workout and poor sleep are treated as confounders. Alerts near a
confounder are reported separately as "explained by confounder".

Evaluation is event-level: a hit is an alert onset from 7 days before to 1 day after an event
start; results are counts (e.g. 2/3) and lead days, not AUC. Also reported: false alerts per
month, specificity on event-free weeks, and a permutation test against random event dates.

## Output (`--out`)

`daily_scores.csv` (features, masks, z-scores, detector scores and flags), `detector_metrics.csv`,
`event_alignment.csv`, `events_used.csv`, `timeline.png`, `zscore_heatmap.png`, `summary.md`
(aggregate stats only, no raw samples), `run.json`.

## Jetson AGX Orin (JetPack 6 / L4T R36.4, Python 3.10)

```bash
cd personal-vitals-lab
python3 -m venv .venv-anomaly
.venv-anomaly/bin/pip install -r analysis/requirements-anomaly.txt
.venv-anomaly/bin/pip install ruptures          # optional
# Optional torch: do NOT pip install plain torch on the Jetson. Use NVIDIA's PyTorch wheel
# for your JetPack version (https://docs.nvidia.com/deeplearning/frameworks/install-pytorch-jetson-platform/)
# or run inside an nvcr.io/nvidia/l4t-pytorch (dustynv) container.
# Without torch the CLI still works and skips the autoencoder.

scripts/run_on_jetson.sh /path/to/PersonalVitalsExport.zip /path/to/report
# prints PASS or FAIL and the summary path
```

## Privacy

All processing is local. Do not upload exports or reports to cloud services; reports hold
aggregate statistics only, but the input export is personal health data.

## Citations

- Mishra et al. 2020, Nature Biomedical Engineering (RHR-Diff, HROS-AD, CuSum): https://www.nature.com/articles/s41551-020-00640-6
- Alavi et al. 2022, Nature Medicine (NightSignal; alcohol, travel, vaccines as confounders): https://www.nature.com/articles/s41591-021-01593-2
- Quer et al., Nature Medicine (Scripps DETECT): https://www.nature.com/articles/s41591-020-1123-x
- Gadaleta et al. 2021, npj Digital Medicine (HRV features): https://www.nature.com/articles/s41746-021-00533-1
- Cacheda et al. 2026, Digital Health: https://journals.sagepub.com/doi/full/10.1177/20552076261477919
- Oura temperature/HR detection, Sensors 2024: https://www.mdpi.com/1424-8220/24/6/1818
- N-of-1 review, Frontiers Digital Health 2026: https://www.frontiersin.org/journals/digital-health/articles/10.3389/fdgth.2026.2038174/full
- Code: NightSignal https://github.com/StanfordBioinformatics/wearable-infection · AnomalyDetect (RHR-AD/HROS-AD) https://github.com/gireeshkbogu/AnomalyDetect · LSTM autoencoder https://github.com/gireeshkbogu/LAAD

## Extension point and future work

Subclass `analysis.anomaly.detectors.Detector`, implement `score(daily, context)`, and add it in
`build_detectors`. Planned next steps, not implemented:

- Chronos-Bolt zero-shot forecast residual scoring, only if it beats a rolling-median
  forecast's calibration on the same walk-forward protocol.
- OpenMHC WBM reimplementation (CC-BY-4.0, https://huggingface.co/MyHeartCounts/openmhc-wbm-dp)
  as a frozen weekly encoder, pending a check that its input channels map onto this export.
