"""Slow-trend mode: weeks-to-months drifts against a longer personal baseline, compared with the
chronic entries of the evidence library.

For each evaluation day t and window W in 4/8/12 weeks, every signal gets
  * a level shift: median of (t-W, t] minus the median of the 180 days before it, in native units
    and in robust SDs of that baseline (1.4826 x MAD of night-to-night values);
  * a robust slope: Theil-Sen slope over (t-W, t], per week.
Drifts are compared with chronic entries (direction agreement, magnitude plausibility, grade,
evidence type and coverage). The match threshold is calibrated on random windows where each
signal's series is circularly shifted by its own random offset, which keeps each signal's own
slow wander but breaks any shared pattern, so about 5% of those windows match by chance.

Wording: a match "resembles the pattern reported in <study>". Personal research only; not a
medical device and not a diagnosis.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import theilslopes

from .matcher import GRADE_W, _plausibility, tie_safe_threshold
from .schema import UNCOMPUTED_FEATURES, load_evidence, verified_entries

TREND_SIGNALS = ["resting_hr", "night_hr", "hrv_sdnn_night", "hrv_mesor", "hrv_amplitude", "resp_rate_night",
                 "wrist_temp", "spo2_night_median", "sri", "sleep_offset_sd", "steps", "act_amp", "ra", "sleep_hours"]
WINDOW_WEEKS = (4, 8, 12)
BASELINE_DAYS = 180
MIN_BASELINE = 60
MIN_COVER = 0.5
ZC = 1.0             # a level shift of 1 baseline SD counts as full agreement
DRIFT_Z = 0.8        # a signal is "drifting" at |level z| >= 0.8
FLOOR = 0.50
ETYPE_W = {"prediction": 1.0, "within_person_change": 1.0, "cross_sectional_association": 0.8}
CURRENT_WEEKS = 12


def chronic_entries(entries: list[dict]) -> list[dict]:
    return [e for e in entries if e.get("timescale") == "chronic"]


def _robust_sd(x: np.ndarray) -> float:
    mad = float(np.median(np.abs(x - np.median(x))))
    sd = 1.4826 * mad
    if sd <= 1e-9:
        sd = float(np.std(x))
    return sd


def drifts_at(df: pd.DataFrame, t: pd.Timestamp, weeks: int, signals: list[str] | None = None) -> dict:
    """Per-signal level shift and slope for the window ending at t (inclusive)."""
    W = weeks * 7
    r0 = t - pd.Timedelta(days=W - 1)
    b0, b1 = r0 - pd.Timedelta(days=BASELINE_DAYS), r0 - pd.Timedelta(days=1)
    out = {}
    for s in signals or [c for c in TREND_SIGNALS if c in df.columns]:
        if s not in df.columns:
            continue
        rec = df.loc[r0:t, s]
        base = df.loc[b0:b1, s].dropna().to_numpy(float)
        if len(rec) == 0 or rec.notna().sum() < MIN_COVER * W or len(base) < MIN_BASELINE:
            continue
        sd = _robust_sd(base)
        if not np.isfinite(sd) or sd <= 0:
            continue
        rv = rec.dropna()
        native = float(np.median(rv.to_numpy(float)) - np.median(base))
        x = ((rv.index - r0).days).to_numpy(float)
        slope = float(theilslopes(rv.to_numpy(float), x)[0]) * 7.0 if len(rv) >= 3 else 0.0
        out[s] = {"z": native / sd, "native": native, "slope_week": slope, "slope_z_week": slope / sd,
                  "coverage": float(rec.notna().mean()), "baseline_median": float(np.median(base))}
    return out


def trend_similarity(entry: dict, drifts: dict) -> dict | None:
    sigs = entry.get("signals", [])
    comp = [s for s in sigs if s["name"] not in UNCOMPUTED_FEATURES]
    if not comp:
        return None
    per = []
    for s in comp:
        d = drifts.get(s["name"])
        if d is None:
            continue
        z = d["z"]
        if s["direction"] == "up":
            a = float(np.clip(z / ZC, -1, 1))
        elif s["direction"] == "down":
            a = float(np.clip(-z / ZC, -1, 1))
        else:
            a = 0.5 * float(np.clip(abs(z) / ZC, 0, 1))
        p = _plausibility(s, s["name"], z, d["native"])
        per.append({"signal": s["name"], "direction": s["direction"], "z": round(z, 2), "native": round(d["native"], 3),
                    "agreement": round(a, 3), "plausibility": p})
    present, n = len(per), len(sigs)
    # Coverage gate: no match when more than half of the signature's signals are missing (uncomputed count as missing).
    if present == 0 or 2 * present < n or (len(comp) >= 2 and present < 2):
        return None
    agree = float(np.mean([q["agreement"] * q["plausibility"] for q in per]))
    sim = max(0.0, agree) * np.sqrt(present / n) * min(1.0, (present + 1) / 4) \
        * GRADE_W[entry["evidence_grade"]] * ETYPE_W.get(entry.get("evidence_type"), 0.8)
    return {"id": entry["id"], "similarity": round(float(sim), 4), "present": present, "n_signals": n,
            "grade": entry["evidence_grade"], "evidence_type": entry.get("evidence_type"),
            "condition_class": entry["condition_class"], "signals": per}


def evaluate(df: pd.DataFrame, t: pd.Timestamp, entries: list[dict], weeks_list=WINDOW_WEEKS) -> list[dict]:
    """One row per window: drifts and the matches sorted by similarity."""
    rows = []
    for w in weeks_list:
        d = drifts_at(df, t, w)
        ms = [m for m in (trend_similarity(e, d) for e in entries) if m]
        ms.sort(key=lambda m: -m["similarity"])
        rows.append({"weeks": w, "drifts": d, "matches": ms})
    return rows


def best_of(rows: list[dict]) -> tuple[float, dict | None, int | None]:
    best, bm, bw = 0.0, None, None
    for r in rows:
        if r["matches"] and r["matches"][0]["similarity"] > best:
            best, bm, bw = r["matches"][0]["similarity"], r["matches"][0], r["weeks"]
    return best, bm, bw


def eligible_days(df: pd.DataFrame) -> pd.DatetimeIndex:
    first = df.index.min() + pd.Timedelta(days=BASELINE_DAYS + 7 * min(WINDOW_WEEKS))
    return df.index[df.index >= first]


def calibrate(df: pd.DataFrame, entries: list[dict], n: int = 200, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    days = eligible_days(df)
    cols = [c for c in TREND_SIGNALS if c in df.columns]
    T = len(df)
    best = []
    if len(days) == 0 or T < 200:
        return {"threshold": FLOOR, "false_match_rate": None, "n": 0, "p95": None}
    for _ in range(n):
        sh = df[cols].copy()
        for c in cols:
            k = int(rng.integers(90, max(91, T - 90)))
            sh[c] = np.roll(sh[c].to_numpy(), k)
        t = days[int(rng.integers(0, len(days)))]
        best.append(best_of(evaluate(sh, t, entries))[0])
    best = np.asarray(best)
    p95 = float(np.quantile(best, 0.95))
    thr = tie_safe_threshold(best, FLOOR, 0.05)
    return {"threshold": thr, "p95": round(p95, 4), "n": int(n),
            "false_match_rate": round(float(np.mean(best >= thr)), 4), "floor": FLOOR}


def season(day: pd.Timestamp) -> str:
    return {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
            6: "summer", 7: "summer", 8: "summer"}.get(day.month, "fall")


def trend_confounders(start: pd.Timestamp, end: pd.Timestamp, gym_days, travel) -> dict:
    mid = start + (end - start) / 2
    ctx = {"season": season(mid), "quarter": f"{mid.year}-Q{(mid.month - 1) // 3 + 1}",
           "gym_per_week": None, "gym_per_week_before": None, "travel_days_away": None}
    weeks = max(1.0, ((end - start).days + 1) / 7)
    if gym_days is not None:
        ctx["gym_per_week"] = round(float(((gym_days >= start) & (gym_days <= end)).sum()) / weeks, 2)
        b0 = start - pd.Timedelta(days=BASELINE_DAYS)
        ctx["gym_per_week_before"] = round(float(((gym_days >= b0) & (gym_days < start)).sum()) / (BASELINE_DAYS / 7), 2)
    if travel is not None and len(travel):
        from analysis.anomaly.confounders import travel_covariates
        cov = travel_covariates(travel, pd.date_range(start, end, freq="D"))
        ctx["travel_days_away"] = int(cov["away"].sum() + cov["travel_pm1"].sum())
    return ctx


def changepoint_dates(df: pd.DataFrame) -> list[pd.Timestamp]:
    from analysis.anomaly.bocpd import bocpd, changepoints
    cols = [c for c in TREND_SIGNALS if c in df.columns]
    X = df[cols].to_numpy(float)
    med = np.nanmedian(X, axis=0)
    mad = 1.4826 * np.nanmedian(np.abs(X - med), axis=0)
    mad[~np.isfinite(mad) | (mad <= 0)] = 1.0
    Z = np.clip((X - med) / mad, -4, 4)
    rl = bocpd(Z)
    return [df.index[i] for i in changepoints(rl)]


def _drift_list(d: dict) -> list[dict]:
    out = [{"signal": s, "z": round(v["z"], 2), "native": round(v["native"], 3), "slope_week": round(v["slope_week"], 4),
            "direction": "up" if v["z"] > 0 else "down"} for s, v in d.items() if abs(v["z"]) >= DRIFT_Z]
    return sorted(out, key=lambda q: -abs(q["z"]))


def scan(df: pd.DataFrame, entries: list[dict], threshold: float, step_days: int = 7) -> list[dict]:
    pts = []
    days = eligible_days(df)
    if len(days) == 0:
        return pts
    for t in pd.date_range(days[0], df.index.max(), freq=f"{step_days}D"):
        sim, m, w = best_of(evaluate(df, t, entries))
        pts.append({"t": t, "sim": sim, "match": m, "weeks": w})
    return pts


def episodes_from(pts: list[dict], threshold: float, step_days: int = 7) -> list[dict]:
    eps, cur = [], None
    for p in pts:
        hit = p["sim"] >= threshold
        if hit and cur and (p["t"] - cur["last"]).days <= step_days:
            cur["last"] = p["t"]
            cur["points"].append(p)
        elif hit:
            cur = {"last": p["t"], "points": [p]}
            eps.append(cur)
    out = []
    for e in eps:
        top = max(e["points"], key=lambda p: p["sim"])
        start = e["points"][0]["t"] - pd.Timedelta(days=7 * e["points"][0]["weeks"] - 1)
        out.append({"start": start, "end": e["last"], "peak": top["t"], "weeks_window": top["weeks"],
                    "similarity": round(top["sim"], 3), "top_match": top["match"], "n_points": len(e["points"])})
    return out


def run_slow_trend(df: pd.DataFrame, entries: list[dict] | None = None, gym_days=None, travel=None,
                   n_random: int = 200, seed: int = 7, with_changepoints: bool = True) -> dict:
    entries = chronic_entries(entries if entries is not None else verified_entries(load_evidence()))
    df = df.sort_index()
    cal = calibrate(df, entries, n_random, seed)
    thr = cal["threshold"]
    pts = scan(df, entries, thr)
    cps = changepoint_dates(df) if with_changepoints and len(df) > 60 else []
    eps = episodes_from(pts, thr)
    for e in eps:
        rows = evaluate(df, e["peak"], entries, (e["weeks_window"],))
        e["drifts"] = _drift_list(rows[0]["drifts"])
        e["confounders"] = trend_confounders(e["start"], e["end"], gym_days, travel)
        e["changepoints"] = [c for c in cps if e["start"] - pd.Timedelta(days=14) <= c <= e["end"]]
    t = df.index.max()
    current = []
    for r in evaluate(df, t, entries):
        start = t - pd.Timedelta(days=7 * r["weeks"] - 1)
        top = r["matches"][0] if r["matches"] else None
        current.append({"weeks": r["weeks"], "start": start, "end": t, "drifts": _drift_list(r["drifts"]),
                        "all_signals": {s: {k: round(v[k], 4) for k in ("z", "native", "slope_week", "coverage")}
                                        for s, v in r["drifts"].items()},
                        "top_match": top, "matched": bool(top and top["similarity"] >= thr),
                        "confounders": trend_confounders(start, t, gym_days, travel),
                        "changepoints": [c for c in cps if start - pd.Timedelta(days=14) <= c <= t]})
    hist = [e for e in eps if e["end"] < t - pd.Timedelta(days=7 * CURRENT_WEEKS)]
    real_share = float(np.mean([p["sim"] >= thr for p in pts])) if pts else None
    return {"calibration": cal, "threshold": thr, "n_chronic_entries": len(entries), "window_weeks": list(WINDOW_WEEKS),
            "baseline_days": BASELINE_DAYS, "drift_z": DRIFT_Z, "current": current, "episodes": eps,
            "historical_episodes": len(hist), "weekly_points": len(pts), "share_weeks_matched": real_share,
            "changepoints": cps}


def summarize_trends(res: dict) -> str:
    c = res["calibration"]
    L = ["# Slow-trend drifts (personal research; not a medical device)", "",
         f"Chronic entries: {res['n_chronic_entries']}. Threshold {res['threshold']} "
         f"(p95 of {c['n']} random shifted windows {c['p95']}; false-match rate {c['false_match_rate']}).",
         f"Weekly points: {res['weekly_points']}; share at or above threshold: {res['share_weeks_matched']}", "",
         "## Current (most recent 12 weeks)", "", "| window | drifting signals | top match | similarity | confounders |",
         "|---|---|---|---|---|"]
    for r in res["current"]:
        dr = ", ".join(f"{d['signal']} {d['direction']} z{d['z']:+.1f}" for d in r["drifts"]) or "none"
        m = r["top_match"]
        cf = r["confounders"]
        L.append(f"| {r['weeks']} wk | {dr} | {(m or {}).get('id', '-')} | {(m or {}).get('similarity', '-')}"
                 f"{' (match)' if r['matched'] else ''} | {cf['season']} {cf['quarter']}, gym {cf['gym_per_week']}/wk "
                 f"(before {cf['gym_per_week_before']}), travel days {cf['travel_days_away']} |")
    L += ["", "## Drift episodes", "", "| start | end | window | drifting signals | top match | similarity | confounders | changepoints |",
          "|---|---|---|---|---|---|---|---|"]
    for e in res["episodes"]:
        dr = ", ".join(f"{d['signal']} {d['direction']} z{d['z']:+.1f}" for d in e["drifts"]) or "none"
        cf = e["confounders"]
        L.append(f"| {e['start'].date()} | {e['end'].date()} | {e['weeks_window']} wk | {dr} | {e['top_match']['id']} | "
                 f"{e['similarity']} | {cf['season']} {cf['quarter']}, gym {cf['gym_per_week']}/wk (before {cf['gym_per_week_before']}), "
                 f"travel {cf['travel_days_away']} | {', '.join(str(x.date()) for x in e['changepoints']) or '-'} |")
    L += ["", "A match means the drift resembles the pattern reported in that study. It is not a diagnosis."]
    return "\n".join(L) + "\n"


def run_slow_trend_cli(export_path: Path, out_root: Path, gym_csv: Path | None = None, travel_csv: Path | None = None,
                       tz: str = "America/Los_Angeles", n_random: int = 200, seed: int = 7) -> dict:
    from analysis.anomaly.confounders import load_gym, load_travel
    from analysis.anomaly.integrity import require, run_integrity, write_integrity
    from analysis.anomaly.rhythm import build_rhythm
    from .manifest import build_manifest

    integ, ex, daily = run_integrity(Path(export_path), travel_csv=travel_csv, tz=tz)
    require(integ)            # a failed integrity check stops the run
    rh = build_rhythm(ex, daily, tz)
    full = daily.join(rh.drop(columns=[c for c in rh.columns if c in daily.columns]), how="left")
    full.index = pd.DatetimeIndex(pd.to_datetime(full.index)).normalize()
    full = full.asfreq("D")
    gym_days = None
    if gym_csv and Path(gym_csv).exists():
        g = load_gym(Path(gym_csv))
        gym_days = pd.DatetimeIndex(g.loc[g["status"].str.startswith("complet"), "date"]).normalize()
    travel = load_travel(Path(travel_csv)) if travel_csv and Path(travel_csv).exists() else None
    res = run_slow_trend(full, gym_days=gym_days, travel=travel, n_random=n_random, seed=seed)
    res["signals_available"] = [c for c in TREND_SIGNALS if c in full.columns and full[c].notna().any()]
    from analysis.anomaly.integrity import check_gaps
    check_gaps(full, integ, [c for c in TREND_SIGNALS if c in full.columns])
    res["integrity"] = integ.to_dict(details=False)
    res["manifest"] = build_manifest("slow-trend", integ.file.get("sha256"),
                                     {"n_random": n_random, "seed": seed, "tz": tz, "windows_weeks": list(WINDOW_WEEKS),
                                      "baseline_days": BASELINE_DAYS, "zc": ZC, "drift_z": DRIFT_Z, "floor": FLOOR},
                                     res["integrity"])
    out = Path(out_root) / f"slow-trend-{pd.Timestamp.now():%Y%m%d-%H%M}"
    out.mkdir(parents=True, exist_ok=True)
    write_integrity(integ, out)
    (out / "trends.json").write_text(json.dumps(res, indent=1, default=str))
    (out / "summary.md").write_text(summarize_trends(res))
    res["out_dir"] = str(out)
    return res
