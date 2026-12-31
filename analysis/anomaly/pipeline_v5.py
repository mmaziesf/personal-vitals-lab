"""v5 lead-time pass on top of the locked base alerter (kofn_k2 p91 x0.5 L10, window 30).

Approved by Arash (Rule 13 OK, 2026-12-29 13:39 PT). Options tested (each alone and combined):
(a) 2-of-3 above-threshold nights counted over observed (worn, scored) nights that fall within a
    5-calendar-day window, instead of the last 3 scored nights regardless of gaps.
(b) Fast-path entry on one very abnormal night: kofn score >= its 98th percentile, or resting HR /
    wrist temperature robust z >= its 99th percentile (percentiles of the real unshaped scores).
(c) Early watch tier: internal only, one night above a lower kofn percentile, calibrated to the
    lowest percentile giving <= 4 watch starts per 30 scored nights. It never starts or ends an alert.
The optional short-memory CuSum is not implemented in this pass.
Real data has no labelled episodes, so every real alert start counts toward false starts per 30
scored nights. A change is kept only if it improves onset lead or onset hit at k=1.5 and the
alerter stays at <= 1 start per 30 scored nights (clean/onset hit changes are reported, not used
to drop an option). Leads are nights relative to the injected peak start.
Personal research only. Deviation from personal baseline; not a medical device.
"""

from __future__ import annotations

import json
import math
import multiprocessing as mp
import os
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from .events import day_mask, load_events
from .features import build_features
from .injection import KS, MULTI, detectable, plan, sd_table
from .loader import load_export
from .pipeline_v3 import NOTE, _f, classify
from .pipeline_v4 import LIT, SLOW, inject_abs, plan_slow
from .scoring import build_frame, derive, era_b_start
from .shaping import Shape, local_run, real_run, thresholds
from .stability import OFFSETS, jaccard
from .v2detectors import full_scores

from .locked_config import BASELINE_WINDOW, LOCKED_SHAPE as BASE, WATCH_PCT  # locked 2026-12-30
WATCH_PCTS = tuple(float(x) for x in range(70, 91, 2))
MAX_STARTS = 1.0
_G: dict = {}


def variants(watch_pct: float) -> dict:
    w = dict(watch_pct=watch_pct)
    return {"base": replace(BASE, **w),
            "a_obs5d": replace(BASE, win_days=5, **w),
            "b_fast": replace(BASE, fast_pct=98.0, fast_ch_pct=99.0, **w),
            "b_fast_kofn": replace(BASE, fast_pct=98.0, **w),
            "b_fast_rhr_temp": replace(BASE, fast_ch_pct=99.0, **w),
            "ab": replace(BASE, win_days=5, fast_pct=98.0, fast_ch_pct=99.0, **w)}


def _frame_scores(frame):
    return full_scores(frame, seeds=range(1), n_estimators=10)


def _real_job(task):
    name, sh = task
    g = _G
    thr = thresholds(g["frame"], g["scores"], g["cache"], sh)
    return name, sh, thr, real_run(g["frame"], sh, thr)


def per30(frame, entries):
    return len(entries) / max(int(frame.scored_mask.sum()), 1) * 30.0


def watch_onset(loc, real, inj, n):
    s, r, p, _ = inj
    ps, e = s + r, min(n - 1, s + r + p)
    seen = real["alert"] | real["watch"]
    firsts = sorted(d for d in loc["watch_entries"] + loc["alert_entries"] if s <= d <= e)
    for d in firsts:
        if not seen[max(0, d - 6): d].any() and not real["alert"][d]:
            return d - ps
    return None


def _inj_job(task):
    variant, k, items = task
    g = _G
    frame = g["frame"]
    out = []
    for i, inj in items:
        s, r, p, c = inj
        amps = (LIT.get(variant) or SLOW[variant]) if k is None else \
            {f: m * k * g["sd"][f][s] for f, m in MULTI.items()}
        amps = {f: a for f, a in amps.items() if f in frame.base}
        det = detectable(frame, inj, {f: 1 for f in amps})
        vals = derive(inject_abs(frame, inj, amps), frame.transforms)
        e = min(frame.n - 1, s + r + p + 7)
        res = {}
        for name, sh in g["shapes"].items():
            loc = local_run(frame, sh, g["thr"][name], g["reals"][name], vals, s, e)
            x = classify(frame, sh, g["thr"][name], g["reals"][name], loc, inj)
            x["watch_onset"] = watch_onset(loc, g["reals"][name], inj, frame.n)
            res[name] = x
        out.append((i, det, int(frame.days[s].year), res))
    return variant, k, out


def agg(rows, name, year=None):
    rs = [res[name] for _, det, yr, res in rows if det and (year is None or yr == year)]
    if not rs:
        return {"n": 0}
    cl = [x for x in rs if x["clean"]]
    ia = [x for x in rs if x["in_alert"]]
    ch = [x["clean_hit"] for x in cl if x["clean_hit"] is not None]
    on = [x["onset"] for x in rs if x["onset"] is not None]
    es = [x["esc"] for x in ia if x["esc"] is not None]
    wo = [x["watch_onset"] for x in rs if x["watch_onset"] is not None]
    med = lambda v: float(np.median(v)) if v else float("nan")  # noqa: E731
    return {"n": len(rs), "n_clean": len(cl), "clean_hit": len(ch) / len(cl) if cl else float("nan"),
            "onset_hit": len(on) / len(rs), "esc_hit": len(es) / len(ia) if ia else float("nan"),
            "clean_lead": med(ch), "onset_lead": med(on), "esc_lead": med(es),
            "watch_hit": len(wo) / len(rs), "watch_lead": med(wo)}


def mde(byk, field="clean_hit", target=0.8):
    for k in sorted(byk):
        v = byk[k].get(field, float("nan"))
        if isinstance(v, float) and math.isfinite(v) and v >= target:
            return k
    return None


def _stab_job(task):
    name, sh, kind, val = task
    g = _G
    start = g["start"] + pd.Timedelta(days=val if kind == "start" else 0)
    fr = build_frame(g["daily"], start, window=val if kind == "window" else 30)
    sc, cc = _frame_scores(fr)
    o = real_run(fr, sh, thresholds(fr, sc, cc, sh))
    return name, kind, val, set(fr.days[o["alert"]]), set(fr.days[fr.scored_mask])


def run_v5(export_path: Path, out_dir: Path, tz: str = "America/Los_Angeles", episodes_csv: Path | None = None,
           n_inj: int = 300, n_slow: int = 200, jobs: int = 1, ks=KS, stability: bool = True,
           era_b: str | None = None, seed: int = 20261229) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    timings, notes = {}, []
    t = time.time()
    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    events = load_events(export.events, tz, episodes_csv)
    illness = events[events["category"] == "illness"].reset_index(drop=True)
    start = pd.Timestamp(era_b) if era_b else era_b_start(daily)
    frame = build_frame(daily, start, window=BASELINE_WINDOW)
    scores, cache = _frame_scores(frame)
    _G.clear()
    _G.update(frame=frame, scores=scores, cache=cache, daily=daily, start=start)
    timings["load_s"] = round(time.time() - t, 1)

    t = time.time()
    ctx = mp.get_context("fork")

    def mapf(f, xs):  # a fresh fork pool per phase so workers see the current _G
        if jobs <= 1:
            return list(map(f, xs))
        with ctx.Pool(jobs) as pl:
            return pl.map(f, xs, chunksize=1)
    cal = mapf(_real_job, [(f"w{p:g}", replace(BASE, watch_pct=p)) for p in WATCH_PCTS])
    wp, wstarts = None, {}
    for name, sh, thr, rr in sorted(cal, key=lambda x: x[1].watch_pct):
        wstarts[sh.watch_pct] = per30(frame, rr["watch_entries"])
        if wp is None and wstarts[sh.watch_pct] <= 4.0:
            wp = sh.watch_pct
    calibrated_wp = wp or max(WATCH_PCTS)
    wp = WATCH_PCT  # locked: the internal watch tier stays at p70
    shapes = variants(wp)
    got = mapf(_real_job, list(shapes.items()))
    thr = {nm: th for nm, _, th, _ in got}
    reals = {nm: rr for nm, _, _, rr in got}
    _G.update(shapes=shapes, thr=thr, reals=reals)
    timings["real_runs_s"] = round(time.time() - t, 1)

    t = time.time()
    ev = day_mask(frame.days, illness).to_numpy() if len(illness) else None
    acute, slow = plan(frame, n_inj, seed, ev), plan_slow(frame, n_slow, seed + 1, ev)
    _G["sd"] = sd_table(frame, sorted(MULTI))
    tasks, A, S = [], list(enumerate(acute)), list(enumerate(slow))
    ca, cs = max(1, len(A) // max(1, jobs)), max(1, len(S) // max(1, jobs))
    for k in ks:
        tasks += [("ksweep", k, A[j: j + ca]) for j in range(0, len(A), ca)]
    tasks += [("lit_combo", None, A[j: j + ca]) for j in range(0, len(A), ca)]
    tasks += [("slow_combo", None, S[j: j + cs]) for j in range(0, len(S), cs)]
    results: dict = {}
    for v, k, out in mapf(_inj_job, tasks):
        results.setdefault((v, k), []).extend(out)
    timings["injection_s"] = round(time.time() - t, 1)

    t = time.time()
    stab = {nm: {} for nm in shapes}
    if stability:
        st_tasks = [(nm, sh, "start", o) for nm, sh in shapes.items() for o in OFFSETS] + \
                   [(nm, sh, "window", w) for nm, sh in shapes.items() for w in (21, 45)]
        ref = {nm: (set(frame.days[reals[nm]["alert"]]), set(frame.days[frame.scored_mask])) for nm in shapes}
        for nm, kind, val, al, sc in mapf(_stab_job, st_tasks):
            stab[nm].setdefault(kind, []).append(jaccard(ref[nm][0], al, ref[nm][1] & sc))
    timings["stability_s"] = round(time.time() - t, 1)

    table, per_year = [], {}
    yrs = sorted({yr for _, _, yr, _ in results[("ksweep", ks[0])]})
    for nm, sh in shapes.items():
        rr = reals[nm]
        byk = {k: agg(results[("ksweep", k)], nm) for k in ks}
        lc, sl = agg(results[("lit_combo", None)], nm), agg(results[("slow_combo", None)], nm)
        js = {kd: [x for x in v if math.isfinite(x)] for kd, v in stab[nm].items()}
        allj = [x for v in js.values() for x in v]
        row = {"variant": nm, "shape": sh.key, "starts_per_30": rr["starts_per_30"],
               "fast_starts_per_30": per30(frame, rr["fast_entries"]), "watch_starts_per_30": per30(frame, rr["watch_entries"]),
               "flag_share": rr["flag_share"], "mean_alert_len": rr["mean_alert_len"], "resets": rr["n_resets"]}
        for k in (1.0, 1.5, 2.0):
            b = byk.get(k, {})
            row.update({f"clean_k{k:g}": b.get("clean_hit", float("nan")), f"onset_k{k:g}": b.get("onset_hit", float("nan")),
                        f"onset_lead_k{k:g}": b.get("onset_lead", float("nan")), f"esc_k{k:g}": b.get("esc_hit", float("nan")),
                        f"esc_lead_k{k:g}": b.get("esc_lead", float("nan")), f"watch_lead_k{k:g}": b.get("watch_lead", float("nan")),
                        f"watch_hit_k{k:g}": b.get("watch_hit", float("nan"))})
        row.update({"mde_clean": mde(byk), "mde_onset": mde(byk, "onset_hit"),
                    "lit_combo_onset": lc.get("onset_hit", float("nan")), "lit_combo_onset_lead": lc.get("onset_lead", float("nan")),
                    "slow_combo_onset": sl.get("onset_hit", float("nan")), "slow_combo_onset_lead": sl.get("onset_lead", float("nan")),
                    "slow_combo_watch_lead": sl.get("watch_lead", float("nan")),
                    "jaccard": float(np.mean(allj)) if allj else float("nan"),
                    "jaccard_start": float(np.mean(js["start"])) if js.get("start") else float("nan"),
                    "jaccard_window": float(np.mean(js["window"])) if js.get("window") else float("nan")})
        table.append(row)
        per_year[nm] = {}
        for yr in yrs:
            byy = {k: agg(results[("ksweep", k)], nm, yr) for k in ks}
            per_year[nm][yr] = {"n": byy[ks[0]].get("n", 0), "mde_clean": mde(byy), "mde_onset": mde(byy, "onset_hit"),
                                "clean_by_k": {f"{k:g}": byy[k].get("clean_hit", float("nan")) for k in ks}}

    b = table[0]
    keep = {}
    for r in table[1:]:
        dl = b["onset_lead_k1.5"] - r["onset_lead_k1.5"] if math.isfinite(r["onset_lead_k1.5"]) and math.isfinite(b["onset_lead_k1.5"]) else 0.0
        dh = r["onset_k1.5"] - b["onset_k1.5"]
        dc = r["clean_k1.5"] - b["clean_k1.5"]
        ok = r["starts_per_30"] <= MAX_STARTS + 1e-9 and (dl >= 0.5 or (dh >= 0.03 and dl >= 0))
        keep[r["variant"]] = {"kept": bool(ok), "lead_gain_nights": dl, "onset_hit_gain": dh, "clean_hit_change": dc}
    kept = [r for r in table[1:] if keep[r["variant"]]["kept"]]
    rec = max(kept, key=lambda r: (keep[r["variant"]]["lead_gain_nights"], r["onset_k1.5"], r["clean_k1.5"],
                                   r["jaccard"])) if kept else b
    if not kept:
        notes.append("No lead-time option improved lead within 1 start per 30 nights; the base alerter stays.")
    result = {"note": NOTE, "era_b_start": str(start.date()), "scored_nights": int(frame.scored_mask.sum()),
              "watch_pct": wp, "watch_pct_calibrated": calibrated_wp, "watch_calibration": wstarts, "acute_injections": len(acute),
              "slow_injections": len(slow), "table": table, "keep": keep, "recommended": rec["variant"],
              "recommended_shape": rec["shape"], "per_year_mde": per_year, "timings": timings, "notes": notes}
    (out_dir / "run_v5.json").write_text(json.dumps(result, indent=2, default=str))
    pd.DataFrame(table).to_csv(out_dir / "table_v5.csv", index=False)
    L = ["# Personal vitals deviation report (v5: lead-time pass)", "", NOTE, "",
         f"- Base: {BASE.key}, window 30; watch tier at p{wp:g} (internal)",
         f"- Recommended: {rec['variant']} ({rec['shape']})", "",
         "| variant | starts/30 | fast/30 | watch/30 | flag | onset k1/1.5/2 | onset lead k1.5 | esc k1.5 | esc lead | clean k1.5 | MDE | Jaccard | kept |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in table:
        L.append(f"| {r['variant']} | {_f(r['starts_per_30'])} | {_f(r['fast_starts_per_30'])} | {_f(r['watch_starts_per_30'])} | "
                 f"{_f(r['flag_share'])} | {_f(r['onset_k1'])}/{_f(r['onset_k1.5'])}/{_f(r['onset_k2'])} | "
                 f"{_f(r['onset_lead_k1.5'], 1)} | {_f(r['esc_k1.5'])} | {_f(r['esc_lead_k1.5'], 1)} | {_f(r['clean_k1.5'])} | "
                 f"{r['mde_clean'] or '>3'} | {_f(r['jaccard'])} | {keep.get(r['variant'], {}).get('kept', 'base')} |")
    L += ["", f"Per-year MDE: {per_year}", f"Timings: {timings}"] + [f"- note: {x}" for x in notes]
    (out_dir / "summary_v5.md").write_text(chr(10).join(L))
    for pth in out_dir.iterdir():
        os.chmod(pth, 0o600)
    result["summary"] = str(out_dir / "summary_v5.md")
    return result
