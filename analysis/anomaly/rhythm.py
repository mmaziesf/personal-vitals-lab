"""Research-backed rhythm and regularity channels (daily, directional) built from the export.

Sources (read on the box, 2026-12-29):
- /workspace/research/2026-12-29-wearable-clinical-timeseries-brief.md: circadian (cosinor) SDNN
  features (MESOR, amplitude, acrophase over 3-7 day windows) from the Mount Sinai IBD Forecast
  (Hirten et al., Gastroenterology 2025) and RA Forecast (Hirten et al., Sci Rep 2025); night HR as a
  channel; literature-sized effects (resting HR +5 bpm, HRV -4 ms from RECOVER-Adult 2026, steps
  -1,000 to -3,000/day). Open question there: SDNN may be too sparse for cosinor fits.
- /workspace/research/2026-12-29-wearable-prognosis-broad-sweep.md: Sleep Regularity Index
  (Phillips 2017; Windred et al., Sleep 2023 [M1]); rest-activity rhythm relative amplitude
  (Feng 2023 [M2]); nocturnal HR dipping, (day HR - sleep HR) / day HR, non-dip < 0.1
  (Ben-Dov 2007 [C3]); return-to-baseline days (Radin 2024).
- /workspace/health-specialist/wearable-signal-brief.md: illness-like patterns (RHR and resp up, HRV
  down) and the non-diagnostic wording rules.

Channels (direction of interest in DIRECTION_EXTRA):
- hrv_mesor, hrv_amplitude, hrv_acrophase: cosinor y = M + A*cos(2*pi*(h - phi)/24) by least
  squares on SDNN samples in a trailing 5-day window. Fit only when the window has >= 3 samples per
  covered day on average, >= 2 covered days, and samples in >= 3 of the four 6-hour bins (needed to
  identify the phase). Otherwise NaN; the nightly beat-to-beat RMSSD channel is the fallback.
- dipping: (daytime mean HR [09-21 h, awake, previous day] - sleep HR) / daytime mean HR, where
  sleep HR is the nightly median HR during sleep (the night_hr channel), so injections on night HR
  move dipping consistently. Needs >= 20 daytime HR samples.
- sri: Sleep Regularity Index over the trailing 7 noon-to-noon blocks, 5-minute epochs:
  200 * P(same sleep/wake state 24 h apart) - 100.
- midsleep_shift: |midsleep - median midsleep of the previous 28 observed nights| (hours).
- sleep_onset_sd, sleep_offset_sd: SD of main-sleep onset / offset over the trailing 7 observed nights.
- ra, is_, iv, act_amp: rest-activity rhythm from hourly steps over the trailing 7 worn days (>= 5
  needed): relative amplitude (M10 - L5) / (M10 + L5), interdaily stability, intradaily variability,
  cosinor amplitude / MESOR of the hourly profile.
- steps: daily steps as a channel.
Personal research only. Deviation from personal baseline; not a medical device.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .features import HEART_RATE, HRV, STEPS, _in_windows, _local, _numeric, sleep_windows
from .loader import Export

DIRECTION_EXTRA = {"hrv_mesor": -1, "hrv_amplitude": -1, "hrv_acrophase": 0, "dipping": -1, "sri": -1,
                   "midsleep_shift": 1, "sleep_onset_sd": 1, "sleep_offset_sd": 1, "ra": -1, "is_": -1,
                   "iv": 1, "act_amp": -1, "steps": -1}
GROUPS = {"hrv_rhythm": ["hrv_mesor", "hrv_amplitude", "hrv_acrophase"], "dipping": ["dipping"],
          "sleep_regularity": ["sri", "midsleep_shift", "sleep_onset_sd", "sleep_offset_sd"],
          "rest_activity": ["ra", "is_", "iv", "act_amp"], "steps": ["steps"]}
EXTRA = [c for g in GROUPS.values() for c in g]


def cosinor(hours: np.ndarray, y: np.ndarray, period: float = 24.0):
    """Least-squares cosinor: returns (MESOR, amplitude, acrophase hours in [0, period))."""
    w = 2 * np.pi * hours / period
    X = np.column_stack([np.ones_like(w), np.cos(w), np.sin(w)])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    m, b, g = beta
    amp = float(np.hypot(b, g))
    phase = float((np.arctan2(g, b) * period / (2 * np.pi)) % period)
    return float(m), amp, phase


def hrv_cosinor(export: Export, tz: str, index: pd.DatetimeIndex, window: int = 5) -> pd.DataFrame:
    fr = _numeric(export.sample(HRV))
    out = pd.DataFrame(np.nan, index=index, columns=["hrv_mesor", "hrv_amplitude", "hrv_acrophase"])
    if fr.empty:
        return out
    loc = _local(fr["start"], tz)
    day = loc.dt.tz_localize(None).dt.normalize().to_numpy()
    hour = (loc.dt.hour + loc.dt.minute / 60.0).to_numpy()
    val = fr["value"].to_numpy(dtype=float)
    order = np.argsort(day)
    day, hour, val = day[order], hour[order], val[order]
    for t in index:
        lo = np.searchsorted(day, (t - pd.Timedelta(days=window - 1)).to_datetime64(), "left")
        hi = np.searchsorted(day, t.to_datetime64(), "right")
        if hi - lo < 6:
            continue
        h, y, d = hour[lo:hi], val[lo:hi], day[lo:hi]
        covered = len(np.unique(d))
        if covered < 2 or (hi - lo) / covered < 3 or len(np.unique((h // 6).astype(int))) < 3:
            continue
        out.loc[t] = cosinor(h, y)
    return out


def daytime_hr(export: Export, tz: str, windows: pd.DataFrame) -> pd.Series:
    fr = _numeric(export.sample(HEART_RATE))
    if fr.empty:
        return pd.Series(dtype=float)
    loc = _local(fr["start"], tz)
    asleep = windows[windows["stage"] == "asleep"] if not windows.empty else windows
    insleep = _in_windows(loc, asleep) if not asleep.empty else np.zeros(len(loc), dtype=bool)
    m = (~insleep) & loc.dt.hour.between(9, 20).to_numpy()
    d = loc[m].dt.tz_localize(None).dt.normalize()
    g = fr.loc[m, "value"].groupby(d.to_numpy())
    mean, n = g.mean(), g.size()
    return mean[n >= 20]


def _main_sleep(windows: pd.DataFrame) -> pd.DataFrame:
    """Per night: onset/offset (hours after noon of the previous day) of the longest sleep cluster."""
    a = windows[windows["stage"] == "asleep"].sort_values("start")
    rows = []
    for night, g in a.groupby("night"):
        noon = pd.Timestamp(night) - pd.Timedelta(hours=12)
        s = (g["start"].dt.tz_localize(None) - noon).dt.total_seconds().to_numpy() / 3600
        e = (g["end"].dt.tz_localize(None) - noon).dt.total_seconds().to_numpy() / 3600
        clusters, cs, ce = [], s[0], e[0]
        for si, ei in zip(s[1:], e[1:]):
            if si - ce <= 1.0:
                ce = max(ce, ei)
            else:
                clusters.append((cs, ce))
                cs, ce = si, ei
        clusters.append((cs, ce))
        cs, ce = max(clusters, key=lambda c: c[1] - c[0])
        if ce - cs >= 3:
            rows.append({"night": pd.Timestamp(night), "onset": cs, "offset": ce})
    return pd.DataFrame(rows).set_index("night") if rows else pd.DataFrame(columns=["onset", "offset"])


def sleep_regularity(windows: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    out = pd.DataFrame(np.nan, index=index, columns=["sri", "midsleep", "midsleep_shift", "sleep_onset_sd", "sleep_offset_sd"])
    if windows.empty:
        return out
    ms = _main_sleep(windows)
    if ms.empty:
        return out
    # 5-minute epochs per noon-to-noon block labelled by the morning date.
    a = windows[windows["stage"] == "asleep"]
    t0 = index[0] - pd.Timedelta(hours=12)
    n_ep = len(index) * 288
    state = np.zeros(n_ep, dtype=bool)
    s = ((a["start"].dt.tz_localize(None) - t0).dt.total_seconds() // 300).astype(int).to_numpy()
    e = ((a["end"].dt.tz_localize(None) - t0).dt.total_seconds() // 300).astype(int).to_numpy()
    for si, ei in zip(s, e):
        si, ei = max(si, 0), min(ei, n_ep)
        if ei > si:
            state[si:ei] = True
    blocks = state.reshape(len(index), 288)
    observed = index.isin(ms.index)
    for i, t in enumerate(index):
        lo = max(0, i - 6)
        pairs = [(j, j + 1) for j in range(lo, i) if observed[j] and observed[j + 1]]
        if len(pairs) >= 3:
            agree = np.mean([np.mean(blocks[j] == blocks[k]) for j, k in pairs])
            out.iloc[i, 0] = 200 * agree - 100
    m = ms.reindex(index)
    mid = (m["onset"] + m["offset"]) / 2
    out["midsleep"] = mid
    obs = mid.dropna()
    base = obs.shift(1).rolling(28, min_periods=7).median()
    out.loc[obs.index, "midsleep_shift"] = (obs - base).abs()
    on, off = m["onset"].dropna(), m["offset"].dropna()
    out.loc[on.index, "sleep_onset_sd"] = on.rolling(7, min_periods=4).std()
    out.loc[off.index, "sleep_offset_sd"] = off.rolling(7, min_periods=4).std()
    return out


def hourly_steps(export: Export, tz: str, index: pd.DatetimeIndex) -> pd.DataFrame:
    fr = _numeric(export.sample(STEPS))
    H = pd.DataFrame(0.0, index=index, columns=range(24))
    if fr.empty:
        return H
    loc = _local(fr["start"], tz)
    d = loc.dt.tz_localize(None).dt.normalize()
    g = fr["value"].groupby([d.to_numpy(), loc.dt.hour.to_numpy()]).sum().unstack(fill_value=0.0)
    g = g.reindex(index=index, columns=range(24), fill_value=0.0).fillna(0.0)
    return g


def rest_activity(H: pd.DataFrame, min_steps: float = 500.0, window: int = 7, need: int = 5) -> pd.DataFrame:
    out = pd.DataFrame(np.nan, index=H.index, columns=["ra", "is_", "iv", "act_amp", "m10", "l5"])
    X = H.to_numpy(dtype=float)
    worn = X.sum(axis=1) >= min_steps
    hrs = np.arange(24) + 0.5
    for i in range(len(X)):
        lo = max(0, i - window + 1)
        sel = np.flatnonzero(worn[lo: i + 1]) + lo
        if len(sel) < need or not worn[i]:
            continue
        x = X[sel]
        prof = x.mean(axis=0)
        flat = x.ravel()
        mu = flat.mean()
        var = np.sum((flat - mu) ** 2)
        if var <= 0:
            continue
        n = flat.size
        is_ = n * np.sum((prof - mu) ** 2) / (24 * var)
        iv = n * np.sum(np.diff(flat) ** 2) / ((n - 1) * var)
        ext = np.concatenate([prof, prof])
        m10 = max(ext[k: k + 10].mean() for k in range(24))
        l5 = min(ext[k: k + 5].mean() for k in range(24))
        ra = (m10 - l5) / (m10 + l5) if (m10 + l5) > 0 else np.nan
        m, amp, _ = cosinor(hrs, prof)
        out.iloc[i] = [ra, is_, iv, amp / m if m > 0 else np.nan, m10, l5]
    return out


def build_rhythm(export: Export, daily: pd.DataFrame, tz: str = "America/Los_Angeles") -> pd.DataFrame:
    """Extra daily channels aligned to daily.index (night features use the morning date)."""
    idx = daily.index
    win = sleep_windows(export, tz)
    out = pd.DataFrame(index=idx)
    out = out.join(hrv_cosinor(export, tz, idx))
    dh = daytime_hr(export, tz, win).reindex(idx)
    out["day_hr"] = dh.shift(1)  # daytime of the previous day, then that night
    out = out.join(sleep_regularity(win, idx))
    out = out.join(rest_activity(hourly_steps(export, tz, idx)))
    out["steps"] = daily["steps"]
    return out


def dipping_from(day_hr, night_hr):
    day_hr, night_hr = np.asarray(day_hr, dtype=float), np.asarray(night_hr, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        return (day_hr - night_hr) / day_hr
