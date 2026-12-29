"""Export data inventory (aggregates only): which HealthKit types exist and how dense they are.

Answers the open questions in /workspace/research/2026-12-29-wearable-clinical-timeseries-brief.md
(SDNN density for cosinor fits) and /workspace/research/2026-12-29-wearable-prognosis-broad-sweep.md
(daytime HR for dipping, walking metrics, VO2max, AF history). No raw samples are written.
Personal research only; not a medical device.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .features import HEART_RATE, HRV, SLEEP, STEPS, _local, sleep_windows, _in_windows
from .loader import load_export

OPTIONAL = {
    "walking": ["HKQuantityTypeIdentifierWalkingSpeed", "HKQuantityTypeIdentifierWalkingStepLength",
                "HKQuantityTypeIdentifierWalkingAsymmetryPercentage", "HKQuantityTypeIdentifierWalkingDoubleSupportPercentage",
                "HKQuantityTypeIdentifierSixMinuteWalkTestDistance", "HKQuantityTypeIdentifierAppleWalkingSteadiness"],
    "vo2max": ["HKQuantityTypeIdentifierVO2Max"],
    "af": ["HKQuantityTypeIdentifierAtrialFibrillationBurden", "HKCategoryTypeIdentifierIrregularHeartRhythmEvent"],
}


def _q(v):
    v = np.asarray(v, dtype=float)
    v = v[np.isfinite(v)]
    if len(v) == 0:
        return None
    return {"median": float(np.median(v)), "p25": float(np.percentile(v, 25)), "p75": float(np.percentile(v, 75))}


def inventory(export_path: Path, tz: str = "America/Los_Angeles") -> dict:
    ex = load_export(Path(export_path))
    out: dict = {"types": {}}
    for ident, fr in sorted(ex.samples.items()):
        if fr.empty or "start" not in fr:
            out["types"][ident] = {"n": 0}
            continue
        loc = _local(fr["start"], tz).dropna()
        days = loc.dt.tz_localize(None).dt.normalize()
        per = days.value_counts()
        out["types"][ident] = {"n": int(len(fr)), "days": int(per.size),
                               "first": str(days.min().date()) if len(days) else None,
                               "last": str(days.max().date()) if len(days) else None,
                               "per_day_median": float(per.median()) if per.size else 0.0}
    win = sleep_windows(ex, tz)
    asleep = win[win["stage"] == "asleep"] if not win.empty else win
    # SDNN density and time of day
    sd = ex.sample(HRV)
    if not sd.empty:
        loc = _local(sd["start"], tz).dropna()
        h = loc.dt.hour
        per = loc.dt.tz_localize(None).dt.normalize().value_counts()
        bins = pd.cut(h, [-1, 5, 11, 17, 23], labels=["00-06", "06-12", "12-18", "18-24"])
        day = loc.dt.tz_localize(None).dt.normalize()
        periods = pd.DataFrame({"d": day.to_numpy(), "b": bins.to_numpy()}).groupby("d")["b"].nunique()
        out["sdnn"] = {"per_day": _q(per.to_numpy()), "share_days_ge3": float((per >= 3).mean()),
                       "share_days_ge3_and_2plus_periods": float(((per >= 3) & (periods.reindex(per.index) >= 2)).mean()),
                       "time_of_day_share": {str(k): float(v) for k, v in bins.value_counts(normalize=True).sort_index().items()},
                       "share_in_sleep": float(_in_windows(loc, asleep).mean()) if not asleep.empty else None}
    # Daytime HR density
    hr = ex.sample(HEART_RATE)
    if not hr.empty:
        loc = _local(hr["start"], tz).dropna()
        insleep = _in_windows(loc, asleep) if not asleep.empty else np.zeros(len(loc), dtype=bool)
        dmask = (~insleep) & loc.dt.hour.between(9, 20).to_numpy()
        dday = loc[dmask].dt.tz_localize(None).dt.normalize().value_counts()
        sday = loc[insleep].dt.tz_localize(None).dt.normalize().value_counts()
        out["heart_rate"] = {"daytime_per_day": _q(dday.to_numpy()), "days_daytime_ge20": int((dday >= 20).sum()),
                             "sleep_per_night": _q(sday.to_numpy()), "days_total": int(loc.dt.tz_localize(None).dt.normalize().nunique())}
    # Heartbeat series
    hs = ex.heartbeat_series
    if not hs.empty and "start" in hs:
        loc = _local(hs["start"], tz).dropna()
        n = loc.dt.tz_localize(None).dt.normalize().value_counts()
        out["heartbeat_series"] = {"n": int(len(hs)), "days": int(n.size), "per_day": _q(n.to_numpy()),
                                   "first": str(n.index.min().date()), "last": str(n.index.max().date()),
                                   "beats_rows": int(len(ex.heartbeat_beats)),
                                   "share_in_sleep": float(_in_windows(loc, asleep).mean()) if not asleep.empty else None}
    ecg = ex.ecg_records
    if not ecg.empty:
        col = next((c for c in ("start", "start_date", "startDate") if c in ecg.columns), None)
        info = {"n": int(len(ecg))}
        if col:
            d = pd.to_datetime(ecg[col], utc=True, errors="coerce").dropna()
            info.update(first=str(d.min().date()), last=str(d.max().date()), distinct_months=int(d.dt.strftime("%Y-%m").nunique()))
        out["ecg"] = info
    sl = ex.sample(SLEEP)
    if not sl.empty:
        txt = sl["value_text"].astype(str) if "value_text" in sl else sl.get("value", pd.Series(dtype=str)).astype(str)
        out["sleep"] = {"stage_counts": {str(k): int(v) for k, v in txt.value_counts().items()},
                        "nights": int(win["night"].nunique()) if not win.empty else 0,
                        "nights_with_stages": int(win[win["stage"] == "asleep"]["night"].nunique()) if not win.empty else 0}
    st = ex.sample(STEPS)
    if not st.empty:
        loc = _local(st["start"], tz).dropna()
        key = pd.DataFrame({"d": loc.dt.tz_localize(None).dt.normalize().to_numpy(), "h": loc.dt.hour.to_numpy()})
        hrs = key.groupby("d")["h"].nunique()
        out["steps_intraday"] = {"samples_per_day": _q(key.groupby("d").size().to_numpy()), "hours_with_steps_per_day": _q(hrs.to_numpy()),
                                 "days_ge12_hours": int((hrs >= 12).sum()), "days": int(hrs.size)}
    out["optional"] = {g: {i: out["types"].get(i, {"n": 0}) for i in ids} for g, ids in OPTIONAL.items()}
    out["events"] = int(len(ex.events))
    return out


def main(export: Path, out: Path | None = None, tz: str = "America/Los_Angeles") -> dict:
    res = inventory(export, tz)
    if out:
        Path(out).write_text(json.dumps(res, indent=2, default=str))
    return res
