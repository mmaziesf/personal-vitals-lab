"""v2 end-to-end run: Era B percentile scoring, injection-based model selection, stability,
Chronos challenger, BOCPD regime context, and the v2 report.

Personal research only. Deviation from personal baseline; possible early-warning flags for
personal review. Not a medical device. Outputs stay in the local report folder (0700).
"""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .events import day_mask, load_events
from .features import build_features
from .injection import KS, ONSET, VARIANTS, add_forecaster, mde, run_injections, summarize
from .labels import event_hits, loeo_budget
from .loader import load_export
from .scoring import DIRECTION_V2, SCORED, build_frame, era_b_start, gather, tail_p, window_index
from .stability import fixed_score_stability, run_stability
from .v2detectors import (ALERTERS, CHALLENGERS, DRIFT, PRIMARY, alert_flags, alert_rate, calibrate,
                          forecast_score, full_scores)

NOTE = ("Personal research only. Deviation from personal baseline; possible early-warning flags for "
        "personal review. Not a medical device.")
DIAGNOSTIC_NAMES = ["nightsignal", "cusum_rhr", "pyod_ecod", "pyod_copod", "matrix_profile", "changepoint"]


def _f(v, d=2):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "n/a"
    return f"{v:.{d}f}" if isinstance(v, float) else str(v)


def stretches(days, flags, score, stats, top: int = 8, gap: int = 2) -> list[dict]:
    idx = np.flatnonzero(flags)
    if len(idx) == 0:
        return []
    groups, a, b = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - b <= gap + 1:
            b = i
        else:
            groups.append((a, b))
            a = b = i
    groups.append((a, b))
    out = []
    for a, b in groups:
        span = np.arange(a, b + 1)
        sig = {}
        for f in SCORED:
            u, p = stats[f]["u"][span], stats[f]["p"][span]
            ok = np.isfinite(p)
            if ok.any():
                du = u[ok] if DIRECTION_V2[f] > 0 else 1 - u[ok]
                sig[f] = {"median_directional_pct": float(np.median(du)), "min_tail_p": float(p[ok].min())}
        out.append({"start": str(days[a].date()), "end": str(days[b].date()), "flag_days": int(flags[span].sum()),
                    "peak_score": float(np.nanmax(score[span])), "signals": sig})
    out.sort(key=lambda r: (-r["peak_score"], -r["flag_days"]))
    out = out[:top]
    out.sort(key=lambda r: r["start"])
    return out


def diagnostics(daily_b: pd.DataFrame, frame, budget: float) -> dict:
    """v1 detectors kept as diagnostics only (computed on Era B, not alerters)."""
    from .detectors import ChangepointDetector, CusumRHR, MatrixProfileDiscord, NightSignal, PyodDetector

    out = {}
    for det in (NightSignal(), CusumRHR(), PyodDetector("ecod"), PyodDetector("copod"), MatrixProfileDiscord(),
                ChangepointDetector()):
        ok, why = det.available()
        if not ok:
            out[det.name] = {"skipped": why}
            continue
        try:
            s = det.score(daily_b, {}).reindex(frame.days).to_numpy(dtype=float)
            thr = calibrate(s, frame.scored_mask, budget)
            out[det.name] = {"real_alerts_per_30": alert_rate(s, thr, frame.scored_mask)}
        except Exception as exc:
            out[det.name] = {"skipped": f"failed: {exc.__class__.__name__}: {exc}"}
    return out


def steps_baseline(daily: pd.DataFrame, start) -> dict:
    """Era A + B steps/activity baseline (trailing 30 observed days); diagnostic aggregates only."""
    if "steps" not in daily:
        return {}
    v = daily["steps"].to_numpy(dtype=float)
    obs = np.isfinite(v)
    idx, ok = window_index(obs, 30, 0, 14)
    _, p = tail_p(v, gather(v, idx), -1)
    p = np.where(ok, p, np.nan)
    era_a = daily.index < pd.Timestamp(start)
    res = {}
    for name, m in (("era_a", era_a), ("era_b", ~era_a)):
        pv = p[m]
        res[name] = {"days": int(m.sum()), "steps_days": int(obs[m].sum()),
                     "median_steps": float(np.nanmedian(v[m])) if obs[m].any() else float("nan"),
                     "low_activity_share": float(np.mean(pv[np.isfinite(pv)] < 0.05)) if np.isfinite(pv).any() else float("nan")}
    return res


def bocpd_context(frame, stats_global=None) -> list[str]:
    from scipy.stats import norm

    from .bocpd import bocpd, changepoints

    rows = np.flatnonzero(frame.scored_mask)
    cols = []
    for f in SCORED:
        v = frame.scored[f][rows]
        ref = v[np.isfinite(v)]
        if len(ref) < 30:
            continue
        w = np.broadcast_to(ref, (len(v), len(ref)))
        _, p = tail_p(v, w, DIRECTION_V2[f])
        cols.append(norm.ppf(np.clip(1 - p, 1e-4, 1 - 1e-4)))
    if not cols:
        return []
    X = np.column_stack(cols)
    cps = changepoints(bocpd(X))
    return [str(frame.days[rows[c]].date()) for c in cps]


def pick_winner(table: dict, candidates: list[str]) -> tuple[str | None, str]:
    def key(n):
        t = table[n]
        m = t["mde"] if t["mde"] is not None else math.inf
        lead = t["lead_at_mde"] if t["lead_at_mde"] is not None and math.isfinite(t["lead_at_mde"]) else math.inf
        return (m, lead, -(t["hit_k3"] if math.isfinite(t["hit_k3"]) else 0))

    ok = [n for n in candidates if n in table]
    if not ok:
        return None, "no eligible detector"
    ok.sort(key=key)
    w = table[ok[0]]
    runner = ok[1] if len(ok) > 1 else None
    why = (f"lowest minimum detectable effect ({_f(w['mde'], 1) if w['mde'] is not None else '>3'} SD)"
           f" with median lead {_f(w['lead_at_mde'], 1)} days vs peak start")
    if runner:
        r = table[runner]
        why += (f"; runner-up {runner} (MDE {_f(r['mde'], 1) if r['mde'] is not None else '>3'} SD, "
                f"lead {_f(r['lead_at_mde'], 1)})")
    return ok[0], why


def run_v2(export_path: Path, out_dir: Path, tz: str = "America/Los_Angeles", episodes: Path | None = None,
           budget: float = 2.0, n_inj: int = 400, jobs: int = 1, chronos_sizes=("tiny", "small"),
           stability: bool = True, era_b: str | None = None, ks=KS, variants=None) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    timings, notes = {}, []
    t = time.time()
    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    events = load_events(export.events, tz, episodes)
    illness = events[events["category"] == "illness"].reset_index(drop=True)
    timings["load_features_s"] = round(time.time() - t, 1)

    t = time.time()
    start = pd.Timestamp(era_b) if era_b else era_b_start(daily)
    frame = build_frame(daily, start)
    ev_mask = day_mask(frame.days, illness).to_numpy() if len(illness) else None
    scores, cache = full_scores(frame)
    thr = {d: calibrate(s, frame.scored_mask, budget) for d, s in scores.items()}
    real_flags = {d: alert_flags(scores[d], thr[d], frame.scored_mask) for d in scores}
    diag = diagnostics(daily.loc[daily.index >= start], frame, budget)
    steps = steps_baseline(daily, start)
    timings["score_real_s"] = round(time.time() - t, 1)

    from . import chronos_scorer

    ch_ok, ch_why = chronos_scorer.available()
    sizes = [s for s in (chronos_sizes or []) if s]
    if sizes and not ch_ok:
        notes.append(f"Chronos skipped: {ch_why}")
    t = time.time()
    inj = run_injections(frame, cache, thr, real_flags, n_inj=n_inj, ks=ks, variants=variants, jobs=jobs,
                         event_mask=ev_mask, want_ctx=bool(sizes and ch_ok))
    timings["injection_cpu_s"] = round(time.time() - t, 1)

    t = time.time()
    stab = {}
    if stability:
        stab, _ = run_stability(daily, start, budget, jobs)
    timings["stability_s"] = round(time.time() - t, 1)

    t = time.time()
    chronos_info = {}
    calib_rows = []
    if sizes and ch_ok:
        for size in sizes:
            try:
                fc = chronos_scorer.ChronosForecaster(size)
                table = chronos_scorer.calibration_table(frame, fc)
                keep, why = chronos_scorer.beats_rolling_median(table, fc.name)
                s = forecast_score(frame, frame.scored, np.arange(frame.n), fc.quantiles)
                scores[fc.name] = s
                thr[fc.name] = calibrate(s, frame.scored_mask, budget)
                real_flags[fc.name] = alert_flags(s, thr[fc.name], frame.scored_mask)
                add_forecaster(inj, frame, fc.name, fc.quantiles, thr[fc.name], real_flags[fc.name])
                if stability:
                    stab[fc.name] = fixed_score_stability(s, frame.days, frame.scored_mask, budget)
                chronos_info[fc.name] = {"device": fc.device, "kept_by_calibration": keep, "calibration": why}
                calib_rows += table
            except Exception as exc:
                notes.append(f"chronos_{size} skipped: {exc.__class__.__name__}: {exc}")
    timings["chronos_s"] = round(time.time() - t, 1)

    t = time.time()
    dets = ALERTERS + DRIFT + list(chronos_info)
    summ = summarize(inj, dets + [d + ONSET for d in dets])
    table = {}
    for d in dets:
        def get(k, field, variant="multi"):
            r = [x for x in summ if x["detector"] == d and x["k"] == k and x["variant"] == variant]
            return r[0][field] if r else float("nan")

        def get_o(k):
            r = [x for x in summ if x["detector"] == d + ONSET and x["k"] == k and x["variant"] == "multi"]
            return r[0]["hit_rate"] if r else float("nan")
        m = mde(summ, d)
        mo = mde(summ, d + ONSET)
        st = stab.get(d, {})
        role = ("primary" if d in PRIMARY else "drift channel" if d in DRIFT else "challenger")
        table[d] = {"role": role, "mde": m, "hit_k1": get(1.0, "hit_rate"), "hit_k2": get(2.0, "hit_rate"),
                    "hit_k3": get(3.0, "hit_rate"), "lead_k2": get(2.0, "median_lead"),
                    "mde_onset": mo, "hit_onset_k1": get_o(1.0), "hit_onset_k2": get_o(2.0),
                    "lead_at_mde": get(m, "median_lead") if m is not None else get(3.0, "median_lead"),
                    "real_alerts_per_30": alert_rate(scores[d], thr[d], frame.scored_mask),
                    "jaccard": st.get("jaccard_overall", float("nan")),
                    "jaccard_seeds": st.get("jaccard_seeds", float("nan")),
                    "jaccard_start": st.get("jaccard_start", float("nan")),
                    "jaccard_window": st.get("jaccard_window", float("nan"))}
        j = table[d]["jaccard"]
        table[d]["rejected"] = bool(stability and (not math.isfinite(j) or j < 0.5))
    for name, info in chronos_info.items():
        if not info["kept_by_calibration"]:
            table[name]["rejected"] = True
            table[name]["role"] = "challenger (fails calibration vs rolling median)"
    undetectable = {v: next((x["undetectable"] for x in summ if x["variant"] == v), 0) for v in VARIANTS}
    candidates = [d for d in ALERTERS + list(chronos_info) if not table[d]["rejected"]]
    winner, why = pick_winner(table, candidates)
    kofn_best, _ = pick_winner(table, [d for d in ("kofn_k2", "kofn_k3", "kofn_k4") if d in table])

    stats = cache["stats"]
    top_ens = stretches(frame.days, real_flags["ensemble"], scores["ensemble"], stats)
    top_win = stretches(frame.days, real_flags[winner], scores[winner], stats) if winner and winner != "ensemble" else []
    drift_top = stretches(frame.days, real_flags["cusum_drift"], scores["cusum_drift"], stats, top=5)
    regime = bocpd_context(frame)
    labels = {"status": "not_tuned", "reason": "no recalled episodes yet"}
    per_event = []
    if len(illness):
        starts = [int(np.searchsorted(frame.days, pd.Timestamp(s))) for s in illness["start"]]
        starts = [s for s in starts if 0 <= s < frame.n]
        labels = loeo_budget(scores[winner], frame.scored_mask, starts) if winner else labels
        for d in ("ensemble", winner):
            if d:
                per_event.append({"detector": d, "hits": event_hits(real_flags[d], starts)})
    timings["report_s"] = round(time.time() - t, 1)

    # ---- outputs (local folder only) ----
    daily_out = pd.DataFrame(index=frame.days.date)
    daily_out.index.name = "day"
    daily_out["core_signals"] = frame.core_n
    daily_out["scored"] = frame.scored_mask.astype(int)
    for f in SCORED:
        daily_out[f"pct_{f}"] = np.round(stats[f]["u"], 4)
        daily_out[f"tailp_{f}"] = np.round(stats[f]["p"], 4)
    for d, s in scores.items():
        daily_out[f"score_{d}"] = np.round(s, 4)
        daily_out[f"flag_{d}"] = real_flags[d].astype(int)
    daily_out.to_csv(out_dir / "daily_scores_v2.csv")
    result_flag_share = {d: float(real_flags[d][frame.scored_mask].mean()) for d in real_flags}
    pd.DataFrame(summ).to_csv(out_dir / "injection_summary.csv", index=False)
    pd.DataFrame([{"detector": d, **v} for d, v in table.items()]).to_csv(out_dir / "detector_table.csv", index=False)
    pd.DataFrame(calib_rows).to_csv(out_dir / "chronos_calibration.csv", index=False)
    pd.DataFrame([{"feature": f, **c} for f, c in frame.ceilings.items()]).to_csv(out_dir / "ceilings.csv", index=False)
    coverage = {f: float(frame.observed[f].mean()) for f in SCORED}
    result = {
        "note": NOTE, "era_b_start": str(pd.Timestamp(start).date()), "days_total": int(len(daily)),
        "era_b_days": int(frame.n), "scored_nights": int(frame.scored_mask.sum()),
        "insufficient_nights": int((~frame.scored_mask).sum()), "coverage": coverage,
        "ceilings": {f: {"mode_share": round(c["mode_share"], 3), "ceiling": c["ceiling"]} for f, c in frame.ceilings.items()},
        "ceiling_transforms": {f: v for f, v in frame.transforms.items()},
        "budget_per_30": budget, "injections_per_k": len(inj["plan"]), "ks": list(ks),
        "undetectable_per_variant": undetectable, "detectors": table, "winner": winner, "winner_why": why,
        "kofn_best_k": kofn_best, "chronos": chronos_info, "diagnostics": diag, "steps_baseline": steps,
        "top_ensemble_stretches": top_ens, "top_winner_stretches": top_win, "drift_stretches": drift_top,
        "bocpd_regime_changes": regime, "labels_hook": labels, "per_event": per_event,
        "flag_day_share": result_flag_share, "timings": timings, "notes": notes, "illness_events": int(len(illness)),
    }
    (out_dir / "run_v2.json").write_text(json.dumps(result, indent=2, default=str))
    _markdown(out_dir, result, summ)
    for p in out_dir.iterdir():
        os.chmod(p, 0o600)
    result["summary"] = str(out_dir / "summary_v2.md")
    return result


def _markdown(out_dir: Path, r: dict, summ: list[dict]):
    L = ["# Personal vitals deviation report (v2)", "", r["note"], "",
         f"- Era B starts {r['era_b_start']}: {r['era_b_days']} days, {r['scored_nights']} scored nights "
         f"(>= 3 core signals), {r['insufficient_nights']} marked insufficient",
         f"- Alert budget: {r['budget_per_30']:g} alert onsets per 30 scored nights (fixed on real data)",
         f"- Injections: {r['injections_per_k']} per k, k = {r['ks']}", "",
         "## Detector comparison (multi-feature injection)", "",
         "| detector | role | MDE (SD) | hit k=1 | hit k=2 | median lead k=2 (d) | onset-only MDE | onset hit k=1 | onset hit k=2 | real alerts/30 | Jaccard | rejected |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for d, t in r["detectors"].items():
        L.append(f"| {d} | {t['role']} | {_f(t['mde'], 1) if t['mde'] is not None else '>3'} | {_f(t['hit_k1'])} | "
                 f"{_f(t['hit_k2'])} | {_f(t['lead_k2'], 1)} | {_f(t['mde_onset'], 1) if t['mde_onset'] is not None else '>3'} | "
                 f"{_f(t['hit_onset_k1'])} | {_f(t['hit_onset_k2'])} | {_f(t['real_alerts_per_30'])} | {_f(t['jaccard'])} | "
                 f"{'yes' if t['rejected'] else 'no'} |")
    L += ["", f"**Winner:** {r['winner']} - {r['winner_why']}", f"Best k-of-n: {r['kofn_best_k']}", ""]
    L += ["## Single-feature injections (hit rate at k=2)", "", "| variant | " + " | ".join(r["detectors"]) + " |",
          "|---" * (len(r["detectors"]) + 1) + "|"]
    for v in VARIANTS:
        cells = []
        for d in r["detectors"]:
            x = [s for s in summ if s["variant"] == v and s["detector"] == d and s["k"] == 2.0]
            cells.append(_f(x[0]["hit_rate"]) if x else "n/a")
        L.append(f"| {v} | " + " | ".join(cells) + " |")
    for title, key in (("Top ensemble-flagged stretches", "top_ensemble_stretches"),
                       ("Top winner-flagged stretches", "top_winner_stretches"),
                       ("Slow-drift channel (CuSum) stretches", "drift_stretches")):
        if not r[key]:
            continue
        L += ["", f"## {title}", ""]
        for s in r[key]:
            sig = "; ".join(f"{f}: pct {v['median_directional_pct']:.2f}, min p {v['min_tail_p']:.3f}"
                            for f, v in s["signals"].items() if v["min_tail_p"] < 0.2)
            L.append(f"- {s['start']} to {s['end']} ({s['flag_days']} flag days): {sig or 'no single signal below p 0.2'}")
    L += ["", "## Regime context (BOCPD, not alerts)", "", ", ".join(r["bocpd_regime_changes"]) or "none", "",
          "## Chronos", ""] + [f"- {k}: {v}" for k, v in r["chronos"].items()]
    L += ["", "## Diagnostics (not alerters)", ""] + [f"- {k}: {v}" for k, v in r["diagnostics"].items()]
    L += ["", f"Labels hook: {r['labels_hook']}", "", f"Timings: {r['timings']}", ""] + [f"- note: {n}" for n in r["notes"]]
    (out_dir / "summary_v2.md").write_text(chr(10).join(L))
