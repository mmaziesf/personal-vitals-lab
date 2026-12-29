"""Daily and nightly feature builder.

Every row is one local-timezone calendar day. Nightly features are assigned to the
morning the night ends (a night starting 23:00 on day D-1 belongs to day D).
Each feature has a ``miss_<feature>`` mask (1 = missing) and each day has a
``watch_worn`` flag. Short gaps (<= 3 days) are filled for model input only, from
past values (forward fill); longer gaps stay missing. Personal research only.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .loader import Export

HK = "HKQuantityTypeIdentifier"
RESTING_HR = HK + "RestingHeartRate"
HEART_RATE = HK + "HeartRate"
HRV = HK + "HeartRateVariabilitySDNN"
RESP = HK + "RespiratoryRate"
SPO2 = HK + "OxygenSaturation"
WRIST_TEMP = HK + "AppleSleepingWristTemperature"
STEPS = HK + "StepCount"
SLEEP = "HKCategoryTypeIdentifierSleepAnalysis"

FEATURES = [
    "resting_hr",
    "night_hr",
    "hr_steps_ratio",
    "hrv_sdnn_night",
    "rmssd_night",
    "resp_rate_night",
    "wrist_temp",
    "spo2_night_median",
    "spo2_night_min",
    "sleep_hours",
    "sleep_efficiency",
    "steps",
]

# Direction in which a deviation is "illness-like" for personal review: +1 up, -1 down, 0 either.
DIRECTION = {
    "resting_hr": 1,
    "night_hr": 1,
    "hr_steps_ratio": 1,
    "hrv_sdnn_night": -1,
    "rmssd_night": -1,
    "resp_rate_night": 1,
    "wrist_temp": 1,
    "spo2_night_median": -1,
    "spo2_night_min": -1,
    "sleep_hours": 0,
    "sleep_efficiency": -1,
    "steps": -1,
}

ASLEEP = {"asleep", "asleepunspecified", "asleepcore", "asleepdeep", "asleeprem", "core", "deep", "rem", "1", "3", "4", "5"}
INBED = {"inbed", "0"}
AWAKE = {"awake", "2"}
NIGHT_HOURS = [20, 21, 22, 23, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9]


def _local(series: pd.Series, tz: str) -> pd.Series:
    return pd.to_datetime(series, utc=True, errors="coerce").dt.tz_convert(tz)


def _day(stamps: pd.Series) -> pd.Series:
    return stamps.dt.tz_localize(None).dt.normalize()


def _numeric(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or "value" not in frame.columns or "start" not in frame.columns:
        return pd.DataFrame(columns=["start", "end", "value"])
    out = frame.copy()
    out["value"] = pd.to_numeric(out["value"], errors="coerce")
    return out.dropna(subset=["start", "value"])


def sleep_windows(export: Export, tz: str) -> pd.DataFrame:
    """Asleep/in-bed/awake intervals with local start, end, night (wake date) and stage."""
    frame = export.sample(SLEEP)
    cols = ["start", "end", "night", "stage"]
    if frame.empty:
        return pd.DataFrame(columns=cols)
    frame = frame.dropna(subset=["start"]).copy()
    if "end" not in frame.columns:
        frame["end"] = frame["start"]
    frame["end"] = frame["end"].fillna(frame["start"])
    text = frame["value_text"].astype(str).str.lower() if "value_text" in frame.columns else pd.Series("", index=frame.index)
    raw = pd.to_numeric(frame["value"], errors="coerce") if "value" in frame.columns else pd.Series(np.nan, index=frame.index)
    stage = []
    for t, v in zip(text, raw):
        key = t.strip()
        if key in ("", "nan", "none") and pd.notna(v):
            key = str(int(v))
        stage.append("asleep" if key in ASLEEP else "inBed" if key in INBED else "awake" if key in AWAKE else "other")
    frame["stage"] = stage
    frame["start"] = _local(frame["start"], tz)
    frame["end"] = _local(frame["end"], tz)
    end_naive = frame["end"].dt.tz_localize(None)
    night = end_naive.dt.normalize()
    # An interval ending in the evening (>= 20:00) belongs to the next morning.
    night = night.where(end_naive.dt.hour < 20, night + pd.Timedelta(days=1))
    frame["night"] = night
    return frame[cols].sort_values("start").reset_index(drop=True)


def _in_windows(stamps: pd.Series, windows: pd.DataFrame) -> np.ndarray:
    if windows.empty or len(stamps) == 0:
        return np.zeros(len(stamps), dtype=bool)
    starts = windows["start"].astype("int64").to_numpy()
    ends = windows["end"].astype("int64").to_numpy()
    order = np.argsort(starts)
    starts, ends = starts[order], np.maximum.accumulate(ends[order])
    t = stamps.astype("int64").to_numpy()
    idx = np.searchsorted(starts, t, side="right") - 1
    ok = idx >= 0
    result = np.zeros(len(t), dtype=bool)
    result[ok] = t[ok] <= ends[idx[ok]]
    return result


def _night_of(stamps_local: pd.Series) -> pd.Series:
    """Night label: local hours < 20:00 belong to that date, later hours to the next date."""
    naive = stamps_local.dt.tz_localize(None)
    day = naive.dt.normalize()
    return day.where(naive.dt.hour < 20, day + pd.Timedelta(days=1))


def _night_stat(frame: pd.DataFrame, windows: pd.DataFrame, tz: str, how: str = "median") -> pd.Series:
    frame = _numeric(frame)
    if frame.empty:
        return pd.Series(dtype=float)
    local = _local(frame["start"], tz)
    asleep = windows[windows["stage"] == "asleep"] if not windows.empty else windows
    mask = _in_windows(local, asleep) if not asleep.empty else np.zeros(len(local), dtype=bool)
    if mask.sum() == 0:
        mask = local.dt.hour.isin([0, 1, 2, 3, 4, 5]).to_numpy()
    # Nightly samples (e.g. wrist temperature) stamped at sleep time: if the sleep record
    # covers little, also keep samples that fall in night hours.
    if mask.sum() < 0.2 * len(local):
        mask = mask | local.dt.hour.isin(NIGHT_HOURS).to_numpy()
    sub = frame[mask]
    if sub.empty:
        return pd.Series(dtype=float)
    night = _night_of(local[mask])
    return getattr(sub.groupby(night.to_numpy())["value"], how)()


def _rmssd_by_night(export: Export, windows: pd.DataFrame, tz: str) -> pd.Series:
    series, beats = export.heartbeat_series, export.heartbeat_beats
    if series.empty or beats.empty or "rr_interval_seconds" not in beats.columns:
        return pd.Series(dtype=float)
    series = series[["hk_uuid", "start"]].dropna().copy()
    series["start_local"] = _local(series["start"], tz)
    beats = beats.copy()
    beats["rr_interval_seconds"] = pd.to_numeric(beats["rr_interval_seconds"], errors="coerce")
    if "preceded_by_gap" in beats.columns:
        beats["gap"] = beats["preceded_by_gap"].astype(str).str.lower().isin(["true", "1"])
    else:
        beats["gap"] = False
    asleep = windows[windows["stage"] == "asleep"] if not windows.empty else windows
    out: dict = {}
    starts = series.set_index("hk_uuid")["start_local"]
    for uuid, group in beats.groupby("series_hk_uuid"):
        if uuid not in starts.index:
            continue
        start = starts.loc[uuid]
        if isinstance(start, pd.Series):
            start = start.iloc[0]
        if not asleep.empty:
            if not _in_windows(pd.Series([start]), asleep)[0]:
                continue
        elif start.hour not in (0, 1, 2, 3, 4, 5, 22, 23):
            continue
        rr = group.sort_values("time_since_start") if "time_since_start" in group.columns else group
        values = rr["rr_interval_seconds"].to_numpy(dtype=float)
        gaps = rr["gap"].to_numpy(dtype=bool)
        diffs = []
        for i in range(1, len(values)):
            if gaps[i] or not (np.isfinite(values[i]) and np.isfinite(values[i - 1])):
                continue
            if 0.3 <= values[i] <= 2.0 and 0.3 <= values[i - 1] <= 2.0:
                diffs.append((values[i] - values[i - 1]) * 1000.0)
        if len(diffs) < 5:
            continue
        night = _night_of(pd.Series([start])).iloc[0]
        out.setdefault(night, []).append(float(np.sqrt(np.mean(np.square(diffs)))))
    return pd.Series({k: float(np.median(v)) for k, v in out.items()}, dtype=float)


def _sleep_stats(windows: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    empty = pd.Series(dtype=float)
    if windows.empty:
        return empty, empty
    w = windows.copy()
    w["hours"] = (w["end"] - w["start"]).dt.total_seconds() / 3600.0
    asleep = w[w["stage"] == "asleep"].groupby("night")["hours"].sum()
    if asleep.empty:
        return empty, empty
    inbed = w[w["stage"] == "inBed"].groupby("night")["hours"].sum()
    awake = w[w["stage"] == "awake"].groupby("night")["hours"].sum()
    denom = inbed.reindex(asleep.index)
    fallback = asleep + awake.reindex(asleep.index).fillna(0.0)
    denom = denom.where(denom.notna() & (denom > 0), fallback)
    return asleep, (asleep / denom).clip(upper=1.0)


def _daily_agg(frame: pd.DataFrame, tz: str, how: str) -> pd.Series:
    frame = _numeric(frame)
    if frame.empty:
        return pd.Series(dtype=float)
    day = _day(_local(frame["start"], tz))
    return getattr(frame.groupby(day.to_numpy())["value"], how)()


def _presence_days(export: Export, tz: str) -> set:
    days: set = set()
    for ident in (HEART_RATE, RESTING_HR, STEPS, HRV):
        frame = _numeric(export.sample(ident))
        if not frame.empty:
            days.update(_day(_local(frame["start"], tz)).tolist())
    return days


def fill_short_gaps(series: pd.Series, max_gap: int = 3) -> pd.Series:
    """Forward-fill (past values only) runs of at most ``max_gap`` missing days."""
    values = series.to_numpy(dtype=float).copy()
    n = len(values)
    i = 0
    while i < n:
        if np.isfinite(values[i]):
            i += 1
            continue
        j = i
        while j < n and not np.isfinite(values[j]):
            j += 1
        if i > 0 and (j - i) <= max_gap:
            values[i:j] = values[i - 1]
        i = j
    return pd.Series(values, index=series.index)


def build_features(export: Export, tz: str = "America/Los_Angeles") -> pd.DataFrame:
    windows = sleep_windows(export, tz)
    columns: dict = {
        "resting_hr": _daily_agg(export.sample(RESTING_HR), tz, "median"),
        "night_hr": _night_stat(export.sample(HEART_RATE), windows, tz),
        "hrv_sdnn_night": _night_stat(export.sample(HRV), windows, tz),
        "rmssd_night": _rmssd_by_night(export, windows, tz),
        "resp_rate_night": _night_stat(export.sample(RESP), windows, tz),
        "wrist_temp": _night_stat(export.sample(WRIST_TEMP), windows, tz),
        "spo2_night_median": _night_stat(export.sample(SPO2), windows, tz),
        "spo2_night_min": _night_stat(export.sample(SPO2), windows, tz, how="min"),
        "steps": _daily_agg(export.sample(STEPS), tz, "sum"),
    }
    columns["sleep_hours"], columns["sleep_efficiency"] = _sleep_stats(windows)

    for key in ("spo2_night_median", "spo2_night_min"):
        s = columns[key]
        if len(s) and s.max() <= 1.5:
            columns[key] = s * 100.0

    present = [s for s in columns.values() if len(s)]
    if not present:
        return pd.DataFrame(columns=FEATURES)
    index = pd.date_range(min(s.index.min() for s in present), max(s.index.max() for s in present), freq="D")
    daily = pd.DataFrame(index=index)
    for name in FEATURES:
        if name != "hr_steps_ratio":
            daily[name] = columns.get(name, pd.Series(dtype=float)).reindex(index).astype(float)

    # Fallback resting HR from the app's daily_features table if samples are absent.
    if daily["resting_hr"].notna().sum() == 0 and not export.daily_features.empty:
        df = export.daily_features
        if {"day", "feature_name", "value"} <= set(df.columns):
            sub = df[df["feature_name"].astype(str).str.lower().str.contains("resting")]
            if not sub.empty:
                s = pd.Series(pd.to_numeric(sub["value"], errors="coerce").to_numpy(),
                              index=pd.to_datetime(sub["day"]).dt.normalize())
                daily["resting_hr"] = s.groupby(level=0).median().reindex(index)

    worn_days = _presence_days(export, tz)
    daily["watch_worn"] = [int(d in worn_days or pd.notna(daily.at[d, "sleep_hours"])) for d in index]

    # HR-over-steps ratio, following the HROS idea in AnomalyDetect
    # (Mishra et al. 2020, Nat Biomed Eng, https://www.nature.com/articles/s41551-020-00640-6;
    # code https://github.com/gireeshkbogu/AnomalyDetect): heart rate relative to activity.
    # Daily form: resting HR / log10(steps + 10).
    hr = daily["resting_hr"].where(daily["resting_hr"].notna(), daily["night_hr"])
    daily["hr_steps_ratio"] = hr / np.log10(daily["steps"] + 10.0)
    daily.loc[daily["steps"].isna(), "hr_steps_ratio"] = np.nan

    for name in FEATURES:
        daily[f"miss_{name}"] = daily[name].isna().astype(int)
        daily[f"{name}_filled"] = fill_short_gaps(daily[name])
    daily.index.name = "day"
    return daily
