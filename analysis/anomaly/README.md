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


## v2: percentile scoring and injection-based model selection

`python -m analysis.anomaly v2 --export <zip> --out <dir> [--episodes recalled.csv] [--injections 400] [--jobs 11] [--chronos tiny,small|none] [--no-stability] [--era-b-start YYYY-MM-DD]`

Personal research only. Deviation from personal baseline; possible early-warning flags for personal review. Not a medical device.

What v2 changes:

- **Era split.** Era B starts at the first stretch with >= 3 core night signals (resting HR, night HR, HRV, respiratory rate, wrist temperature). Night detectors use Era B only; Era A feeds only a steps/activity baseline (diagnostic). A night with fewer than 3 core signals is marked *insufficient* and gets no score.
- **Observed-night windows** (`scoring.window_index`): each feature's baseline is its last 30 OBSERVED nights (minimum 14), skipping the 3 most recent, so gaps never shrink a baseline.
- **Empirical tail probabilities** (`scoring.tail_p`): each night's percentile within its window (mid-rank for ties) turned into a one-sided tail p in the direction of interest (resting/night HR up, HRV down, respiratory rate up, wrist temp up, sleep worse, SpO2 down). A value tied with a ceiling gets p >= 0.5, never an extreme.
- **Floored z** (`scoring.floored_scale`): any remaining z uses scale = max(1.4826*MAD, Sn, feature resolution, 0.25*long-run SD). Used only to break ties and to size injections.
- **Ceilings** (`scoring.ceiling_check`): a feature whose mode holds > 30% of nights is a ceiling; only movement beyond it in the direction of interest is scored. Sleep efficiency is always modelled as `sleep_drop` = drop below the personal ceiling (0 at the ceiling) plus a below-ceiling indicator.

Detectors (`v2detectors.py`):

| name | role |
|---|---|
| robust_pct | primary: mean of the top-3 directional -log10(tail p), two-night mean |
| iforest_pct | primary: walk-forward Isolation Forest on tail scores + 3-day deltas + missingness count, 10 seeds averaged |
| ensemble | primary: robust AND iForest (min of their real-data ECDF ranks) |
| cusum_drift | separate slow-drift channel: two-sided CuSum on resting HR and wrist temp |
| kofn_k2/k3/k4 | challenger: k of n features with tail p <= 0.10; k picked by the injection test |
| rollmed_resid | challenger baseline: distance outside a rolling-median 10-90% band (RHR, HRV, temp) |
| chronos_tiny / chronos_small | challenger (needs torch): Chronos-Bolt one-night-ahead 10-90% band residual; kept only if its interval calibration beats the rolling median |

ECOD/COPOD, matrix profile, NightSignal and CuSum-RHR-only are computed as diagnostics, not alerters. BOCPD (`bocpd.py`) on the multivariate percentile series is reported as regime context only.

Model selection (`injection.py`): illness-like bumps (ramp 1-3, peak 2-4, recovery 3-5 nights) are injected one at a time into the REAL Era B nights, only on observed nights, sized in the person's own trailing robust SD: RHR +k, night HR +k, HRV -k, temp +0.8k, resp +0.5k, sleep efficiency -0.5k, plus single-feature variants, k in {0.5, 1, 1.5, 2, 3}. Thresholds are fixed on the real data at 2 alert onsets per 30 scored nights. A hit is a new alert from start-1 to peak end+1; injections mostly in gaps count as undetectable. Winner = lowest minimum detectable effect (smallest k with >= 80% hits), ties broken by earlier median lead.

Stability (`stability.py`): reruns with 10 iForest seed sets, start offsets of 30/60/90 days and windows of 21/30/45 nights; Jaccard overlap of real-data alert days vs the base run; mean below 0.5 rejects a detector.

Labels later (`labels.py`): with 5-20 recalled episodes, leave-one-event-out tuning of the alert budget. With fewer, episodes are only used to check hits. Nothing is tuned on labels yet.

Outputs (local folder, 0700): `summary_v2.md`, `run_v2.json`, `detector_table.csv`, `injection_summary.csv`, `chronos_calibration.csv`, `ceilings.csv`, `daily_scores_v2.csv`. Never copy these off the machine that ran them.

Jetson: `analysis/anomaly/jetson/setup_torch_venv.sh` builds `.venv-torch` (numpy 1.26.4 + JetPack torch wheel + chronos-forecasting, weights downloaded on the Jetson); `analysis/anomaly/jetson/run_v2.sh` runs the tests and the full v2 report and prints one PASS/FAIL line with the report path.

## v4: research-backed rhythm channels (optional k-of-n inputs)

`python -m analysis.anomaly inventory` prints an aggregate-only data inventory (HealthKit types,
SDNN samples per day and time of day, daytime HR density, heartbeat series, ECG count, sleep stages,
walking/VO2max/AF presence) plus each rhythm channel's coverage. `python -m analysis.anomaly v4`
adds these daily channels (`rhythm.py`), each directional, and compares channel sets at the same
flag budget on the locked operating point `kofn_k2|p91|x0.5|L10` with the window fixed at 30
observed nights (v3 window Jaccard 0.68 < 0.8). iForest is a severity tag only.

| channel | definition | risk direction | source |
|---|---|---|---|
| hrv_mesor / hrv_amplitude | 5-day trailing 24 h cosinor on SDNN (>= 3 of 4 six-hour bins) | lower | Hirten 2021/2025 (IBD/RA flares); RECOVER 2026 |
| dipping | (previous-day daytime HR - night HR) / daytime HR | blunted (lower) | Ben-Dov 2007 [C3] |
| sri, midsleep_shift, onset/offset SD | 7-day Sleep Regularity Index on 5-min epochs; midsleep vs 28-night median | irregular | Windred 2024; Phillips 2017 [M1] |
| ra, is_, iv, act_amp | 7-day L5/M10 relative amplitude, interdaily stability, intradaily variability, cosinor amplitude | flatter | Feng 2023 [M2] |
| steps | daily steps | lower | Radin 2021; RECOVER 2026 |

Recovery: nights after a stretch until resting HR (fallback night HR) tail p >= 0.25 on two
consecutive observed nights (Radin 2021 return-to-baseline). Literature-sized injections: RHR/night HR
+5 bpm, HRV -4 ms, steps -1,000 to -3,000/day, acute (1-3 night ramp) and slow (14-49 day ramp).
Sources: `/workspace/research/2026-12-29-wearable-clinical-timeseries-brief.md`,
`/workspace/research/2026-12-29-wearable-prognosis-broad-sweep.md`,
`/workspace/health-specialist/wearable-signal-brief.md`.

## v5: lead-time pass

`python -m analysis.anomaly v5` tests, on the locked base alerter: (a) 2-of-3 over observed nights
within 5 calendar days, (b) a one-night fast path (kofn at p98, or RHR / wrist-temp robust z at p99),
(c) an internal early-watch tier capped at 4 starts per 30 nights. A change is kept only if it
improves onset lead (or onset hit with no lead loss) and alert starts stay <= 1 per 30 scored nights.
Jetson: `bash analysis/anomaly/jetson/run_v4.sh` runs tests, v4, then v5 (one PASS/FAIL line).

## Locked alerter (ML Ideas R&D sign-off, 2026-12-30)

The single source of truth is `analysis/anomaly/locked_config.py` (asserted by
`analysis/test_locked_config.py`):

- Alerter: `kofn_k2`, entry at the 91st percentile, exit 0.5 score-SD below entry, max length 10
  scored nights, baseline = fixed trailing window of 30 observed nights.
- Isolation Forest: severity tag on active alerts only; it never starts or ends an alert.
- Watch tier: one night above the kofn 70th percentile, outside an alert. Internal only
  (dashboard or morning summary), never a push alert.
- Dipping, HRV cosinor, sleep regularity (SRI), rest-activity and steps stay out of the alerter;
  they are trend panels only.

Diagnostics: `python -m analysis.anomaly.lock_diagnostics --export EXPORT.zip --out DIR`
(watch-tier precision by year and the per-year MDE diagnosis; aggregates only).

### Known limits

- Smallest reliably caught change (MDE): 2.0 SD at 80% clean detection.
- Onset hit rate 0.61 at a 1.5 SD change.
- Median lead 0 to +1 night.
- Personal experiment; not a diagnosis.

Later, not now: a CuSum slow-drift channel on resting HR and temperature, and re-evaluation at
90 days live or once 5 or more events are logged (used only to check hits and lead, no tuning
below 5 events).
