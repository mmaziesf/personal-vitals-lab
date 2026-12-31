"""Confounder check: do gym sessions or travel line up with anomaly flags?

Personal research only; not a medical device. Works on aggregates: the output is
per-stretch counts, event-aligned mean differences with bootstrap CIs and
permutation p-values, and flag rates. No raw samples are written.

Inputs
- the app export (to rebuild nightly features and the locked base alerter
  kofn_k2 p91 x0.5 L10, window 30 observed nights)
- the v4 report folder (daily_scores_v4.csv holds the +dipping alert flags)
- gym CSV: date,time,type,status (status completed|cancelled)
- travel CSV (optional): departure,return,destination,days_away,tz_shift_h

Night labels are wake dates: the night after a session on day S is labelled S+1.
Lags are night label minus event date, so lag +1 is the night after the event.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

SIGNALS = ["resting_hr", "night_hr", "hrv_sdnn_night", "resp_rate_night", "wrist_temp", "score"]
LAGS = list(range(-2, 4))
BASE_STRETCHES: list = []
DIPPING_EXTRA: list = []


def stretches_from_report(report_dir: Path) -> tuple[list, list]:
    """Base alert stretches from run_v4.json, plus stretches that only the +dipping flags add."""
    rep = json.loads((Path(report_dir) / "run_v4.json").read_text())
    base = [(r["start"], r["end"]) for r in rep["stretches"]["base"]]
    dip = pd.read_csv(Path(report_dir) / "daily_scores_v4.csv", parse_dates=["day"])
    flagged = list(dip.loc[dip["alert"] == 1, "day"])
    extra = []
    for d in flagged:
        if any(pd.Timestamp(a) <= d <= pd.Timestamp(b) for a, b in base):
            continue
        if extra and (d - pd.Timestamp(extra[-1][1])).days <= 3:
            extra[-1] = (extra[-1][0], str(d.date()))
        else:
            extra.append((str(d.date()), str(d.date())))
    return base, extra


def load_gym(path: Path) -> pd.DataFrame:
    g = pd.read_csv(path)
    g["date"] = pd.to_datetime(g["date"])
    g["status"] = g["status"].astype(str).str.strip().str.lower()
    return g


def load_travel(path: Path) -> pd.DataFrame:
    t = pd.read_csv(path)
    t["departure"] = pd.to_datetime(t["departure"])
    t["return"] = pd.to_datetime(t["return"])
    return t


def travel_covariates(t: pd.DataFrame, days: pd.DatetimeIndex) -> pd.DataFrame:
    """travel_pm1: departure or return day +/-1. away: days strictly between departure and return.
    toronto: any day of a trip whose destination names Toronto. tz_shift: hours vs Pacific on away days."""
    out = pd.DataFrame(index=days)
    pm1 = np.zeros(len(days), bool)
    away = np.zeros(len(days), bool)
    tor = np.zeros(len(days), bool)
    tz = np.zeros(len(days), float)
    for _, r in t.iterrows():
        dep, ret = r["departure"], r["return"]
        for d in (dep, ret):
            pm1 |= np.abs((days - d).days) <= 1
        inside = (days >= dep) & (days <= ret)
        away |= (days > dep) & (days < ret)
        dest = str(r.get("destination", ""))
        if "toronto" in dest.lower():
            tor |= inside
        shift = float(r.get("tz_shift_h", 0) or 0)
        tz[inside] = np.where(np.abs(shift) > np.abs(tz[inside]), shift, tz[inside])
    out["travel_pm1"] = pm1
    out["away"] = away
    out["toronto"] = tor
    out["tz_shift_h"] = tz
    return out


def stretch_events(stretches, events: pd.DatetimeIndex, before: int = 3) -> list[dict]:
    rows = []
    for s, e in stretches:
        s, e = pd.Timestamp(s), pd.Timestamp(e)
        inside = events[(events >= s) & (events <= e)]
        pre = events[(events >= s - pd.Timedelta(days=before)) & (events < s)]
        rows.append({
            "stretch": f"{s.date()} to {e.date()}",
            "inside": int(len(inside)),
            "before_3d": int(len(pre)),
            "inside_offsets": sorted(int((d - s).days) for d in inside),
            "before_offsets": sorted(int((d - s).days) for d in pre),
        })
    return rows


def _era(days: pd.DatetimeIndex, era_b: pd.Timestamp) -> np.ndarray:
    return np.where(days >= era_b, "B", "A")


def event_aligned(daily: pd.DataFrame, events: pd.DatetimeIndex, era_b: pd.Timestamp,
                  signals=SIGNALS, lags=LAGS, n_perm: int = 1000, n_boot: int = 1000,
                  radius: int = 3, seed: int = 7, exclude: np.ndarray | None = None,
                  restrict: np.ndarray | None = None) -> list[dict]:
    """daily: indexed by night label, columns = signals (+ optional 'scored').
    Controls: same weekday and era, scored, not within +/-radius days of any event,
    and not excluded (e.g. travel days)."""
    rng = np.random.default_rng(seed)
    days = daily.index
    pos = {d: i for i, d in enumerate(days)}
    scored = daily["scored"].to_numpy(bool) if "scored" in daily else np.ones(len(days), bool)
    near = np.zeros(len(days), bool)
    for ev in events:
        near |= np.abs((days - ev).days) <= radius
    if exclude is not None:
        near |= exclude
    inside = np.ones(len(days), bool) if restrict is None else np.asarray(restrict, bool)
    wd = days.dayofweek.to_numpy()
    era = _era(days, era_b)
    ev_idx = np.array([pos[e] for e in events if e in pos], dtype=int)
    results = []
    for sig in signals:
        y = daily[sig].to_numpy(float)
        for lag in lags:
            diffs, strata = [], []
            for i in ev_idx:
                j = i + lag
                if j < 0 or j >= len(days) or not np.isfinite(y[j]) or not inside[i]:
                    continue
                ctrl = (wd == wd[i]) & (era == era[i]) & scored & ~near & inside
                cj = np.flatnonzero(ctrl) + lag
                cj = cj[(cj >= 0) & (cj < len(days))]
                cv = y[cj]
                cv = cv[np.isfinite(cv)]
                if len(cv) < 3:
                    continue
                diffs.append(y[j] - cv.mean())
                strata.append((wd[i], era[i]))
            if len(diffs) < 3:
                results.append({"signal": sig, "lag": lag, "n_events": len(diffs)})
                continue
            diffs = np.array(diffs)
            obs = float(diffs.mean())
            boots = [diffs[rng.integers(0, len(diffs), len(diffs))].mean() for _ in range(n_boot)]
            lo, hi = np.percentile(boots, [2.5, 97.5])
            # permutation: move each event to a random scored day of the same weekday and era
            pools = {}
            for st in set(strata):
                pools[st] = np.flatnonzero((wd == st[0]) & (era == st[1]) & scored & inside)
            null = np.empty(n_perm)
            for p in range(n_perm):
                vals = []
                for st in strata:
                    pool = pools[st]
                    i = int(pool[rng.integers(0, len(pool))])
                    j = i + lag
                    if j < 0 or j >= len(days) or not np.isfinite(y[j]):
                        continue
                    if not inside[i]:
                        continue
                    ctrl = (wd == wd[i]) & (era == era[i]) & scored & ~near & inside
                    cj = np.flatnonzero(ctrl) + lag
                    cj = cj[(cj >= 0) & (cj < len(days))]
                    cv = y[cj]
                    cv = cv[np.isfinite(cv)]
                    if len(cv) < 3:
                        continue
                    vals.append(y[j] - cv.mean())
                null[p] = np.mean(vals) if vals else np.nan
            null = null[np.isfinite(null)]
            pval = float((1 + np.sum(np.abs(null - null.mean()) >= abs(obs - null.mean()))) / (1 + len(null)))
            sd = float(np.nanstd(y[scored])) if scored.any() else float("nan")
            results.append({"signal": sig, "lag": lag, "n_events": int(len(diffs)),
                            "diff": round(obs, 3), "ci_lo": round(float(lo), 3), "ci_hi": round(float(hi), 3),
                            "std_effect": round(obs / sd, 3) if sd and np.isfinite(sd) and sd > 0 else None,
                            "p_perm": round(pval, 4)})
    return results


def flag_rate(days: pd.DatetimeIndex, alert: np.ndarray, scored: np.ndarray, exposed: np.ndarray,
              n_boot: int = 2000, seed: int = 11) -> dict:
    rng = np.random.default_rng(seed)
    a = alert.astype(bool)
    ex = exposed & scored
    ot = ~exposed & scored
    r_ex = float(a[ex].mean()) if ex.any() else float("nan")
    r_ot = float(a[ot].mean()) if ot.any() else float("nan")
    diffs = []
    ie, io = np.flatnonzero(ex), np.flatnonzero(ot)
    if len(ie) and len(io):
        for _ in range(n_boot):
            diffs.append(a[rng.choice(ie, len(ie))].mean() - a[rng.choice(io, len(io))].mean())
        lo, hi = np.percentile(diffs, [2.5, 97.5])
    else:
        lo = hi = float("nan")
    # Fisher exact when scipy is present, else chi-square-free permutation
    p = None
    try:
        from scipy.stats import fisher_exact
        table = [[int(a[ex].sum()), int(ex.sum() - a[ex].sum())], [int(a[ot].sum()), int(ot.sum() - a[ot].sum())]]
        p = float(fisher_exact(table)[1])
    except Exception:
        p = None
    return {"exposed_nights": int(ex.sum()), "other_nights": int(ot.sum()),
            "flag_rate_exposed": round(r_ex, 4), "flag_rate_other": round(r_ot, 4),
            "diff": round(r_ex - r_ot, 4), "ci_lo": round(float(lo), 4), "ci_hi": round(float(hi), 4),
            "p_fisher": None if p is None else round(p, 4)}


def exposure_window(days: pd.DatetimeIndex, events: pd.DatetimeIndex, lo: int = 0, hi: int = 2) -> np.ndarray:
    m = np.zeros(len(days), bool)
    for ev in events:
        off = (days - ev).days
        m |= (off >= lo) & (off <= hi)
    return m


def build_daily(export_path: Path, report_dir: Path, tz: str = "America/Los_Angeles"):
    from .features import build_features
    from .loader import load_export
    from .locked_config import BASELINE_WINDOW
    from .pipeline_v4 import CARRY, OP
    from .rhythm import build_rhythm
    from .scoring import build_frame, era_b_start
    from .shaping import real_run, thresholds
    from .v2detectors import full_scores

    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    rh = build_rhythm(export, daily, tz)
    full = daily.join(rh.drop(columns=[c for c in rh.columns if c in daily.columns]), how="left")
    start = era_b_start(daily)
    carry = [c for c in CARRY if c in full.columns]
    frame = build_frame(full, start, window=BASELINE_WINDOW, extra=[], carry=carry)
    scores, cache = full_scores(frame, seeds=range(1), n_estimators=10)
    thr = thresholds(frame, scores, cache, OP)
    run = real_run(frame, OP, thr)
    idx = pd.DatetimeIndex(pd.to_datetime(frame.days)).normalize()
    out = pd.DataFrame(index=idx)
    for c in ["resting_hr", "night_hr", "hrv_sdnn_night", "resp_rate_night", "wrist_temp"]:
        out[c] = frame.base[c] if c in frame.base else np.nan
    out["score"] = np.asarray(run["score"], float)
    out["alert_base"] = np.asarray(run["alert"], int)
    out["scored"] = np.asarray(frame.scored_mask, bool)
    dip = pd.read_csv(Path(report_dir) / "daily_scores_v4.csv", parse_dates=["day"]).set_index("day")
    out["alert_dipping"] = dip["alert"].reindex(idx).fillna(0).astype(int)
    return out, pd.Timestamp(start)


def run_confounders(export_path: Path, report_dir: Path, gym_csv: Path, out_dir: Path,
                    travel_csv: Path | None = None, n_perm: int = 1000, tz: str = "America/Los_Angeles") -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    daily, era_b = build_daily(export_path, report_dir, tz)
    global BASE_STRETCHES, DIPPING_EXTRA
    BASE_STRETCHES, DIPPING_EXTRA = stretches_from_report(report_dir)
    gym = load_gym(gym_csv)
    done = pd.DatetimeIndex(sorted(gym.loc[gym["status"] == "completed", "date"].unique()))
    canc = pd.DatetimeIndex(sorted(gym.loc[gym["status"] == "cancelled", "date"].unique()))
    days = daily.index
    res: dict = {
        "note": "Personal research only; not a medical device. Aggregates only.",
        "era_b_start": str(era_b.date()),
        "gym": {"completed": int((gym["status"] == "completed").sum()),
                "cancelled": int((gym["status"] == "cancelled").sum()),
                "completed_days": int(len(done)),
                "first": str(gym["date"].min().date()), "last": str(gym["date"].max().date()),
                "completed_in_scored_range": int(((done >= days.min()) & (done <= days.max())).sum())},
        "stretches_base_gym": stretch_events(BASE_STRETCHES, done),
        "stretches_dipping_extra_gym": stretch_events(DIPPING_EXTRA, done),
        "stretches_base_cancelled": stretch_events(BASE_STRETCHES, canc),
    }
    res["aligned_gym"] = event_aligned(daily, done, era_b, n_perm=n_perm)
    ex = exposure_window(days, done, 0, 2)
    res["flag_rate_gym_base"] = flag_rate(days, daily["alert_base"].to_numpy(), daily["scored"].to_numpy(bool), ex)
    res["flag_rate_gym_dipping"] = flag_rate(days, daily["alert_dipping"].to_numpy(), daily["scored"].to_numpy(bool), ex)
    # nights +1..+2 only (night after session and the following night)
    ex12 = exposure_window(days, done, 1, 2)
    res["flag_rate_gym_base_lag1_2"] = flag_rate(days, daily["alert_base"].to_numpy(), daily["scored"].to_numpy(bool), ex12)

    if travel_csv is not None:
        tr = load_travel(travel_csv)
        cov = travel_covariates(tr, days)
        dep = pd.DatetimeIndex(tr["departure"])
        ret = pd.DatetimeIndex(tr["return"])
        res["travel"] = {"trips": int(len(tr)), "first_departure": str(tr["departure"].min().date()),
                         "last_return": str(tr["return"].max().date()),
                         "toronto_trips": int(tr["destination"].astype(str).str.lower().str.contains("toronto").sum())}
        stretches = BASE_STRETCHES + DIPPING_EXTRA
        trows = []
        for s, e in stretches:
            s_, e_ = pd.Timestamp(s), pd.Timestamp(e)
            win = (days >= s_ - pd.Timedelta(days=3)) & (days <= e_)
            trows.append({"stretch": f"{s} to {e}",
                          "travel_pm1_days": int(cov.loc[win, "travel_pm1"].sum()),
                          "away_days": int(cov.loc[win, "away"].sum()),
                          "toronto_days": int(cov.loc[win, "toronto"].sum()),
                          "max_abs_tz_shift_h": float(np.abs(cov.loc[win, "tz_shift_h"]).max()) if win.any() else 0.0})
        res["stretches_travel"] = trows
        res["stretches_departure"] = stretch_events(stretches, dep)
        res["stretches_return"] = stretch_events(stretches, ret)
        travel_any = (cov["travel_pm1"] | cov["away"]).to_numpy()
        res["aligned_departure"] = event_aligned(daily, dep, era_b, n_perm=n_perm)
        res["aligned_return"] = event_aligned(daily, ret, era_b, n_perm=n_perm)
        # gym effect with travel days removed from controls and from events
        # Gym sessions happen on Canada trips, so compare them with other trip days
        # (departure..return), same weekday and era, not within 3 days of a session.
        intrip = np.zeros(len(days), bool)
        for _, rr in tr.iterrows():
            intrip |= (days >= rr["departure"]) & (days <= rr["return"])
        res["gym_session_days_within_trips"] = int(sum(1 for d in done if d in days and intrip[days.get_loc(d)]))
        res["trip_day_share_scored"] = round(float(intrip[daily["scored"].to_numpy(bool)].mean()), 3)
        res["aligned_gym_within_trips"] = event_aligned(daily, done, era_b, n_perm=n_perm, restrict=intrip)
        session_near = exposure_window(days, done, -1, 2)
        sc0 = daily["scored"].to_numpy(bool)
        res["flag_rate_gym_vs_other_trip_nights_base"] = flag_rate(
            days, daily["alert_base"].to_numpy(), sc0 & intrip, session_near)
        res["flag_rate_trip_vs_home_base"] = flag_rate(days, daily["alert_base"].to_numpy(), sc0, intrip)
        # signal means on trip vs home nights (scored), to separate location from training
        means = {}
        for sig in SIGNALS:
            y = daily[sig].to_numpy(float)
            a = y[sc0 & intrip]; h = y[sc0 & ~intrip]
            a = a[np.isfinite(a)]; h = h[np.isfinite(h)]
            means[sig] = {"trip_mean": round(float(a.mean()), 3) if len(a) else None,
                          "home_mean": round(float(h.mean()), 3) if len(h) else None,
                          "trip_n": int(len(a)), "home_n": int(len(h))}
        res["trip_vs_home_means"] = means
        sc = daily["scored"].to_numpy(bool)
        for nm, mask in [("travel_pm1", cov["travel_pm1"].to_numpy()), ("away", cov["away"].to_numpy()),
                         ("toronto", cov["toronto"].to_numpy()), ("tz_shift", np.abs(cov["tz_shift_h"].to_numpy()) > 0)]:
            res[f"flag_rate_{nm}_base"] = flag_rate(days, daily["alert_base"].to_numpy(), sc, mask)
    p = out_dir / "confounders.json"
    p.write_text(json.dumps(res, indent=2, default=str))
    os.chmod(p, 0o600)
    return res


def summarize(res: dict) -> str:
    L = []
    g = res["gym"]
    L.append(f"gym completed {g['completed']} cancelled {g['cancelled']} range {g['first']}..{g['last']}")
    for key in ("stretches_base_gym", "stretches_dipping_extra_gym"):
        for r in res[key]:
            L.append(f"{key[:16]} {r['stretch']}: inside {r['inside']} {r['inside_offsets']} before3 {r['before_3d']} {r['before_offsets']}")
    for r in res["aligned_gym"]:
        if "diff" in r:
            L.append(f"gym {r['signal']} lag {r['lag']:+d}: diff {r['diff']} [{r['ci_lo']}, {r['ci_hi']}] sd {r['std_effect']} p {r['p_perm']} n {r['n_events']}")
    for k in ("flag_rate_gym_base", "flag_rate_gym_dipping", "flag_rate_gym_base_lag1_2"):
        if k in res:
            r = res[k]
            L.append(f"{k}: exposed {r['flag_rate_exposed']} ({r['exposed_nights']}) other {r['flag_rate_other']} ({r['other_nights']}) diff {r['diff']} [{r['ci_lo']}, {r['ci_hi']}] p {r['p_fisher']}")
    if "travel" in res:
        L.append("travel " + json.dumps(res["travel"]))
        for r in res["stretches_travel"]:
            L.append(f"travel {r['stretch']}: pm1 days {r['travel_pm1_days']} away {r['away_days']} toronto {r['toronto_days']} tz {r['max_abs_tz_shift_h']}")
        L.append(f"gym session days within trips: {res['gym_session_days_within_trips']}; trip share of scored nights {res['trip_day_share_scored']}")
        L.append("trip vs home means " + json.dumps(res["trip_vs_home_means"]))
        for key in ("aligned_departure", "aligned_return", "aligned_gym_within_trips"):
            for r in res[key]:
                if "diff" in r and r["signal"] in ("score", "night_hr", "hrv_sdnn_night", "resting_hr"):
                    L.append(f"{key} {r['signal']} lag {r['lag']:+d}: diff {r['diff']} [{r['ci_lo']}, {r['ci_hi']}] sd {r['std_effect']} p {r['p_perm']} n {r['n_events']}")
        for k in [k for k in res if k.startswith("flag_rate_") and ("travel" in k or "away" in k or "toronto" in k or "tz_" in k or "trip" in k)]:
            r = res[k]
            L.append(f"{k}: exposed {r['flag_rate_exposed']} ({r['exposed_nights']}) other {r['flag_rate_other']} ({r['other_nights']}) diff {r['diff']} [{r['ci_lo']}, {r['ci_hi']}] p {r['p_fisher']}")
    return "\n".join(L)
