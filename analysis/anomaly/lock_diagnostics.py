"""Lock diagnostics for the locked alerter (analysis/anomaly/locked_config.py).

1. Watch-tier precision per year: share of real watch starts followed by a kofn alert start within
   4 nights (same night included), and watch starts per 30 scored nights.
2. Why the 2026 clean MDE (3.0 SD) is worse than 2025 (1.5 SD): per year, the effective entry
   threshold, real alert starts per 30 nights, share of injections inside existing real alerts,
   1 SD in native units (resting HR, night HR bpm; HRV SDNN ms), share of nights flagged, plus the
   clean-detection curve and a corrected MDE that drops injections overlapping real alerts.
Aggregates only; writes lock_diagnostics.json (0600). Personal research only; not a medical device.

    python -m analysis.anomaly.lock_diagnostics --export EXPORT.zip --out ~/vitals-data/lock-diag-<ts>
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
from pathlib import Path

import numpy as np
import pandas as pd

from .events import day_mask, load_events
from .features import build_features
from .injection import KS, MULTI, detectable, plan, sd_table
from .loader import load_export
from .locked_config import BASELINE_WINDOW, as_dict, locked_shape
from .pipeline_v3 import classify
from .pipeline_v4 import inject_abs
from .pipeline_v5 import _frame_scores
from .scoring import build_frame, derive, era_b_start
from .shaping import local_run, real_run, thresholds

FOLLOW_NIGHTS = 4
NATIVE = ("resting_hr", "night_hr", "hrv_sdnn_night")
_G: dict = {}


def _year(frame, t):
    return int(pd.Timestamp(frame.days[t]).year)


def watch_precision(frame, real) -> dict:
    days = pd.DatetimeIndex(pd.to_datetime(frame.days))
    alerts = list(real["alert_entries"])
    out = {}
    for yr in sorted({_year(frame, t) for t in np.flatnonzero(frame.scored_mask)}):
        sc = int(sum(1 for t in np.flatnonzero(frame.scored_mask) if _year(frame, t) == yr))
        ws = [w for w in real["watch_entries"] if _year(frame, w) == yr]
        foll = 0
        lead = []
        for w in ws:
            nxt = [a for a in alerts if 0 <= (days[a] - days[w]).days <= FOLLOW_NIGHTS]
            if nxt:
                foll += 1
                lead.append((days[nxt[0]] - days[w]).days)
        # watch starts that fall inside an alert episode are not counted as starts by construction
        out[yr] = {"scored_nights": sc, "watch_starts": len(ws), "followed_by_alert_within_4": foll,
                   "precision": foll / len(ws) if ws else float("nan"),
                   "watch_starts_per_30": len(ws) / max(sc, 1) * 30.0,
                   "median_nights_to_alert": float(np.median(lead)) if lead else None,
                   "alert_starts": sum(1 for a in alerts if _year(frame, a) == yr),
                   "alert_starts_per_30": sum(1 for a in alerts if _year(frame, a) == yr) / max(sc, 1) * 30.0,
                   "flag_share": float(real["alert"][np.array([_year(frame, t) == yr for t in range(frame.n)])
                                                          & frame.scored_mask].mean()) if sc else float("nan")}
    return out


def _inj_job(task):
    k, items = task
    g = _G
    frame, sh = g["frame"], g["shape"]
    out = []
    for i, inj in items:
        s, r, p, c = inj
        amps = {f: m * k * g["sd"][f][s] for f, m in MULTI.items() if f in frame.base}
        det = detectable(frame, inj, {f: 1 for f in amps})
        vals = derive(inject_abs(frame, inj, amps), frame.transforms)
        e = min(frame.n - 1, s + r + p + 7)
        loc = local_run(frame, sh, g["thr"], g["real"], vals, s, e)
        x = classify(frame, sh, g["thr"], g["real"], loc, inj)
        pe = s + r + p - 1
        A = g["real"]["alert"]
        x["peak_in_alert"] = bool(A[s: min(frame.n, pe + 2)].any())
        out.append((i, det, _year(frame, s), x))
    return k, out


def _rate(rs, key="clean_hit"):
    v = [x[key] for x in rs if x[key] is not None]
    return len(v) / len(rs) if rs else float("nan")


def _mde(curve, target=0.8):
    for k in sorted(curve):
        v = curve[k]
        if isinstance(v, float) and math.isfinite(v) and v >= target:
            return k
    return None


def mde_diagnostics(frame, results, real, thr, sd) -> dict:
    yrs = sorted({yr for rows in results.values() for _, _, yr, _ in rows})
    out = {}
    groups = {"all": None, **{str(y): y for y in yrs}}
    for label, yr in groups.items():
        idx = [t for t in range(frame.n) if frame.scored_mask[t] and (yr is None or _year(frame, t) == yr)]
        curves = {"clean": {}, "clean_nonoverlap": {}, "onset_nonoverlap": {}, "onset_all": {}}
        counts = {}
        for k in KS:
            rows = [(det, y, x) for _, det, y, x in results[k] if det and (yr is None or y == yr)]
            xs = [x for _, _, x in rows]
            clean = [x for x in xs if x["clean"]]
            nonov = [x for x in xs if not x["in_alert"]]
            clean_nonov = [x for x in clean if not x["peak_in_alert"]]
            curves["clean"][k] = _rate(clean)
            curves["clean_nonoverlap"][k] = _rate(clean_nonov)
            curves["onset_nonoverlap"][k] = (sum(1 for x in nonov if x["onset"] is not None) / len(nonov)) if nonov else float("nan")
            curves["onset_all"][k] = (sum(1 for x in xs if x["onset"] is not None) / len(xs)) if xs else float("nan")
            if k == 1.5:
                counts = {"n_detectable": len(xs), "n_clean": len(clean),
                          "share_in_alert": (sum(1 for x in xs if x["in_alert"]) / len(xs)) if xs else float("nan"),
                          "share_peak_in_alert": (sum(1 for x in xs if x["peak_in_alert"]) / len(xs)) if xs else float("nan"),
                          "n_nonoverlap": len(nonov)}
        score = real["score"][idx]
        score = score[np.isfinite(score)]
        starts = sum(1 for a in real["alert_entries"] if yr is None or _year(frame, a) == yr)
        native = {}
        for f in NATIVE:
            if f in sd:
                v = np.asarray(sd[f], dtype=float)[idx]
                v = v[np.isfinite(v)]
                native[f] = {"median_1sd": float(np.median(v)) if len(v) else float("nan"),
                             "iqr_1sd": [float(np.percentile(v, 25)), float(np.percentile(v, 75))] if len(v) else None}
        out[label] = {
            "scored_nights": len(idx),
            "entry_threshold_score": thr["hi"],
            "year_p91_of_score": float(np.percentile(score, 91)) if len(score) else float("nan"),
            "score_sd": thr["sd"],
            "share_nights_score_above_entry": float((score > thr["hi"]).mean()) if len(score) else float("nan"),
            "alert_starts": starts, "alert_starts_per_30": starts / max(len(idx), 1) * 30.0,
            "flag_share": float(real["alert"][idx].mean()) if idx else float("nan"),
            **counts,
            "native_1sd": native,
            "curves": {nm: {f"{k:g}": v for k, v in c.items()} for nm, c in curves.items()},
            "mde_clean": _mde(curves["clean"]),
            "mde_clean_nonoverlap": _mde(curves["clean_nonoverlap"]),
            "mde_onset_nonoverlap": _mde(curves["onset_nonoverlap"]),
        }
    return out


def run(export_path: Path, out_dir: Path, tz="America/Los_Angeles", n_inj=300, jobs=1, seed=20261229) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    events = load_events(export.events, tz, None)
    illness = events[events["category"] == "illness"].reset_index(drop=True)
    start = era_b_start(daily)
    frame = build_frame(daily, start, window=BASELINE_WINDOW)
    scores, cache = _frame_scores(frame)
    sh = locked_shape(watch=True)
    thr = thresholds(frame, scores, cache, sh)
    real = real_run(frame, sh, thr)
    # the watch tier must not change alerts: compare with the same shape without it
    real_nw = real_run(frame, locked_shape(watch=False), thresholds(frame, scores, cache, locked_shape(watch=False)))
    watch_neutral = bool(np.array_equal(real["alert"], real_nw["alert"]) and real["alert_entries"] == real_nw["alert_entries"])
    ev = day_mask(frame.days, illness).to_numpy() if len(illness) else None
    acute = plan(frame, n_inj, seed, ev)
    sd = sd_table(frame, sorted(MULTI))
    _G.clear()
    _G.update(frame=frame, shape=sh, thr=thr, real=real, sd=sd)
    items = list(enumerate(acute))
    ch = max(1, len(items) // max(1, jobs))
    tasks = [(k, items[j: j + ch]) for k in KS for j in range(0, len(items), ch)]
    results: dict = {k: [] for k in KS}
    if jobs > 1:
        with mp.get_context("fork").Pool(jobs) as pl:
            for k, out in pl.map(_inj_job, tasks, chunksize=1):
                results[k].extend(out)
    else:
        for t in tasks:
            k, out = _inj_job(t)
            results[k].extend(out)
    res = {"note": "Personal research only; not a medical device. Aggregates only.",
           "locked_config": as_dict(), "shape": sh.key, "era_b_start": str(pd.Timestamp(start).date()),
           "channels": list(frame.channels), "watch_tier_leaves_alerts_unchanged": watch_neutral,
           "alert_starts_total": len(real["alert_entries"]), "watch_starts_total": len(real["watch_entries"]),
           "injections": len(acute),
           "watch_precision": {str(k): v for k, v in watch_precision(frame, real).items()},
           "mde": mde_diagnostics(frame, results, real, thr, sd)}
    p = out_dir / "lock_diagnostics.json"
    p.write_text(json.dumps(res, indent=2, default=str))
    os.chmod(p, 0o600)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--timezone", default="America/Los_Angeles")
    ap.add_argument("--injections", type=int, default=300)
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args(argv)
    res = run(a.export, a.out, a.timezone, a.injections, a.jobs)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
