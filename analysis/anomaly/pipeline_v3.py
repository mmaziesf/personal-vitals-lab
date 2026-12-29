"""v3 run: alert shaping grid x candidates, injection re-selection, stability, real report.

Metrics per Shape (multi-feature injections into real Era B nights, k in SD units):
- clean-window hit: injections with no real flag within 7 nights of start..peak end; hit = a new
  alert entry from start to peak end + 1.
- onset hit: over all detectable injections, a new alert entry with no real alert in the prior 6 nights.
- escalation hit: injections that land during an existing real alert (start-1..peak end+1); hit if
  the score is pushed past high threshold + 1 SD where the real score was not, or (two_tier)
  watch moves to alert.
Constraints: <= 2 alert starts per 30 scored nights AND <= 10% of scored nights flagged.
Selection among settings meeting both: best clean hit at k=1.5, then onset hit at k=1.5, then Jaccard.
Personal research only. Deviation from personal baseline; not a medical device.
"""

from __future__ import annotations

import json
import math
import multiprocessing as mp
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .events import day_mask, load_events
from .features import build_features
from .injection import KS, MULTI, detectable, inject, plan, sd_table
from .loader import load_export
from .scoring import DIRECTION_V2, build_frame, derive, era_b_start
from .shaping import (Shape, episodes, grid, local_run, meets_constraints, real_run, refit_bank, thresholds)
from .stability import OFFSETS, SEED_BASES, WINDOWS, jaccard
from .v2detectors import alert_flags, calibrate, full_scores

NOTE = ("Personal research only. Deviation from personal baseline; possible early-warning flags for "
        "personal review. Not a medical device.")
_G: dict = {}


def _f(v, d=2):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "n/a"
    return f"{v:.{d}f}" if isinstance(v, float) else str(v)


def _real_job(i):
    g = _G
    sh = g["shapes"][i]
    out = real_run(g["frame"], sh, g["thr"][i], g["bank"] if sh.candidate == "two_tier" else None)
    return i, out


def classify(frame, sh: Shape, thr: dict, real: dict, loc: dict, inj: tuple) -> dict:
    s, r, p, c = inj
    ps, pe = s + r, s + r + p - 1
    e = min(frame.n - 1, pe + 1)
    A = real["alert"]
    F = real["alert"] | real["flag"]
    clean = not F[max(0, s - 7): pe + 8].any()
    in_alert = bool(F[max(0, s - 1): e + 1].any())
    ent = [d for d in loc["alert_entries"] if s <= d <= e]
    onset = next((d - ps for d in ent if not A[max(0, d - 6): d + 1].any()), None)
    clean_hit = (ent[0] - ps) if (clean and ent) else None
    esc = None
    if in_alert:
        for d in range(s, e + 1):
            pushed = (np.isfinite(loc["score"][d]) and loc["score"][d] >= thr["esc"]
                      and not (np.isfinite(real["score"][d]) and real["score"][d] >= thr["esc"]))
            moved = sh.candidate == "two_tier" and loc["tier"][d] and not real["tier"][d]
            if pushed or moved:
                esc = d - ps
                break
    return {"clean": clean, "in_alert": in_alert, "onset": onset, "clean_hit": clean_hit, "esc": esc}


def _inj_job(task):
    k, items, refit = task
    g = _G
    frame, shapes, thr, reals, bank, sd = g["frame"], g["shapes"], g["thr"], g["reals"], g["bank"], g["sd"]
    any_tt = any(sh.candidate == "two_tier" for sh in shapes)
    out = []
    for i, inj in items:
        s, r, p, c = inj
        e = min(frame.n - 1, s + r + p)
        det = detectable(frame, inj, MULTI)
        vals = derive(inject(frame, inj, MULTI, k, sd), frame.transforms)
        b = bank
        if any_tt and refit and bank is not None:
            b = refit_bank(bank, frame, vals, s, e)
        res = []
        for j, sh in enumerate(shapes):
            loc = local_run(frame, sh, thr[j], reals[j], vals, s, e, b if sh.candidate == "two_tier" else None)
            res.append(classify(frame, sh, thr[j], reals[j], loc, inj))
        out.append((i, det, res))
    return k, out


def _stab_job(cfg):
    family, label, offset, window, seed_base, shape_idx = cfg
    g = _G
    daily, start, shapes = g["daily"], g["start"], g["shapes"]
    frame = build_frame(daily, pd.Timestamp(start) + pd.Timedelta(days=offset), window=window)
    need_tt = any(shapes[i].candidate == "two_tier" for i in shape_idx)
    if need_tt:
        scores, cache = full_scores(frame, seeds=range(seed_base, seed_base + 10))
    else:
        scores, cache = full_scores(frame, seeds=range(1), n_estimators=10)
    res = {}
    for i in shape_idx:
        sh = shapes[i]
        thr = thresholds(frame, scores, cache, sh)
        out = real_run(frame, sh, thr, cache["bank"] if sh.candidate == "two_tier" else None)
        res[i] = (set(frame.days[out["alert"]]), set(frame.days[frame.scored_mask]))
    return family, label, res


def aggregate(results: dict, shapes: list, ks) -> dict:
    """results[k] = [(i, det, [per-shape dict])]."""
    agg = {}
    for j, sh in enumerate(shapes):
        row = {}
        for k in ks:
            rs = [res[j] for _, det, res in results.get(k, []) if det]
            if not rs:
                continue
            cl = [x for x in rs if x["clean"]]
            ia = [x for x in rs if x["in_alert"]]
            ch = [x["clean_hit"] for x in cl if x["clean_hit"] is not None]
            on = [x["onset"] for x in rs if x["onset"] is not None]
            es = [x["esc"] for x in ia if x["esc"] is not None]
            row[k] = {"n": len(rs), "n_clean": len(cl), "share_in_alert": len(ia) / len(rs),
                      "clean_hit": len(ch) / len(cl) if cl else float("nan"),
                      "onset_hit": len(on) / len(rs), "esc_hit": len(es) / len(ia) if ia else float("nan"),
                      "clean_lead": float(np.median(ch)) if ch else float("nan"),
                      "onset_lead": float(np.median(on)) if on else float("nan")}
        agg[sh.key] = row
    return agg


def _mde(row: dict, field: str, target: float = 0.8):
    for k in sorted(row):
        v = row[k][field]
        if math.isfinite(v) and v >= target:
            return k
    return None


def run_v3(export_path: Path, out_dir: Path, tz: str = "America/Los_Angeles", episodes_csv: Path | None = None,
           n_inj: int = 300, jobs: int = 1, ks=KS, shapes=None, stability: bool = True, refit: bool = True,
           refit_check: int = 50, max_starts: float = 2.0, max_share: float = 0.10, era_b: str | None = None,
           seed: int = 20261229) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    timings, notes = {}, []
    t = time.time()
    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    events = load_events(export.events, tz, episodes_csv)
    illness = events[events["category"] == "illness"].reset_index(drop=True)
    timings["load_features_s"] = round(time.time() - t, 1)

    t = time.time()
    start = pd.Timestamp(era_b) if era_b else era_b_start(daily)
    frame = build_frame(daily, start)
    scores, cache = full_scores(frame)
    shapes = list(shapes or grid())
    thr = [thresholds(frame, scores, cache, sh) for sh in shapes]
    _G.clear()
    _G.update(frame=frame, shapes=shapes, thr=thr, bank=cache["bank"], daily=daily, start=start)
    pool_ctx = mp.get_context("fork")
    if jobs > 1:
        with pool_ctx.Pool(jobs) as pool:
            got = dict(pool.map(_real_job, range(len(shapes))))
    else:
        got = dict(_real_job(i) for i in range(len(shapes)))
    reals = [got[i] for i in range(len(shapes))]
    _G["reals"] = reals
    timings["real_runs_s"] = round(time.time() - t, 1)

    t = time.time()
    ev_mask = day_mask(frame.days, illness).to_numpy() if len(illness) else None
    plans = plan(frame, n_inj, seed, ev_mask)
    _G["sd"] = sd_table(frame, sorted(MULTI))
    items = list(enumerate(plans))
    chunk = max(1, len(items) // max(1, jobs * 2))
    tasks = [(k, items[j: j + chunk], refit) for k in ks for j in range(0, len(items), chunk)]
    results: dict = {}
    if jobs > 1:
        with pool_ctx.Pool(jobs) as pool:
            for k, out in pool.imap_unordered(_inj_job, tasks):
                results.setdefault(k, []).extend(out)
    else:
        for tk in tasks:
            k, out = _inj_job(tk)
            results.setdefault(k, []).extend(out)
    agg = aggregate(results, shapes, ks)
    timings["injection_s"] = round(time.time() - t, 1)

    # Refit check: two_tier only, k = 1.5, first refit_check injections, refit on vs off.
    t = time.time()
    refit_cmp = {}
    tt = [j for j, sh in enumerate(shapes) if sh.candidate == "two_tier"]
    if tt and refit_check:
        sub = items[:refit_check]
        k = 1.5 if 1.5 in ks else ks[len(ks) // 2]
        on_ = {k: _inj_job((k, sub, True))[1]}
        off = {k: _inj_job((k, sub, False))[1]}
        a_on, a_off = aggregate(on_, shapes, [k]), aggregate(off, shapes, [k])
        diffs = []
        for j in tt:
            key = shapes[j].key
            for fld in ("clean_hit", "onset_hit", "esc_hit"):
                x, y = a_on[key][k][fld], a_off[key][k][fld]
                if math.isfinite(x) and math.isfinite(y):
                    diffs.append(abs(x - y))
        refit_cmp = {"k": k, "n": len(sub), "max_abs_diff": max(diffs) if diffs else float("nan"),
                     "mean_abs_diff": float(np.mean(diffs)) if diffs else float("nan")}
    timings["refit_check_s"] = round(time.time() - t, 1)

    # Table and constraints.
    rows = []
    for j, sh in enumerate(shapes):
        rr, a = reals[j], agg[sh.key]
        g = lambda k, fld: a.get(k, {}).get(fld, float("nan"))  # noqa: E731
        rows.append({"shape": sh.key, "candidate": sh.candidate, "entry_pct": sh.entry_pct, "exit_sd": sh.exit_sd,
                     "max_len": sh.max_len, "starts_per_30": rr["starts_per_30"], "flag_share": rr["flag_share"],
                     "watch_share": rr["watch_share"], "mean_alert_len": rr["mean_alert_len"],
                     "resets": rr["n_resets"], "episodes": rr["n_episodes"],
                     "meets_C": meets_constraints(rr, max_starts, max_share),
                     "clean_k1": g(1.0, "clean_hit"), "clean_k1.5": g(1.5, "clean_hit"), "clean_k2": g(2.0, "clean_hit"),
                     "onset_k1": g(1.0, "onset_hit"), "onset_k1.5": g(1.5, "onset_hit"), "onset_k2": g(2.0, "onset_hit"),
                     "esc_k1.5": g(1.5, "esc_hit"), "share_in_alert": g(1.5, "share_in_alert"),
                     "n_clean_k1.5": g(1.5, "n_clean"), "clean_lead_k1.5": g(1.5, "clean_lead"),
                     "onset_lead_k1.5": g(1.5, "onset_lead"), "mde_clean": _mde(a, "clean_hit"),
                     "mde_onset": _mde(a, "onset_hit"), "jaccard": float("nan")})

    # Stability for settings meeting the constraints.
    t = time.time()
    ok_idx = [j for j, r in enumerate(rows) if r["meets_C"]]
    if stability and ok_idx:
        tt_ok = [j for j in ok_idx if shapes[j].candidate == "two_tier"]
        cfgs = [("seeds", f"seeds{b}", 0, 30, b, tt_ok) for b in SEED_BASES if b != 0 and tt_ok]
        cfgs += [("start", f"offset{o}", o, 30, 0, ok_idx) for o in OFFSETS]
        cfgs += [("window", f"window{w}", 0, w, 0, ok_idx) for w in WINDOWS]
        if jobs > 1:
            with pool_ctx.Pool(min(jobs, len(cfgs))) as pool:
                runs = pool.map(_stab_job, cfgs)
        else:
            runs = [_stab_job(c) for c in cfgs]
        for j in ok_idx:
            base_a = set(frame.days[reals[j]["alert"]])
            base_s = set(frame.days[frame.scored_mask])
            fam: dict = {}
            for family, label, res in runs:
                if j in res:
                    a2, s2 = res[j]
                    fam.setdefault(family, []).append(jaccard(base_a, a2, base_s & s2))
            if shapes[j].candidate != "two_tier":
                fam["seeds"] = [1.0] * (len(SEED_BASES) - 1)
            allv = [x for v in fam.values() for x in v if math.isfinite(x)]
            rows[j]["jaccard"] = float(np.mean(allv)) if allv else float("nan")
            for fname in ("seeds", "start", "window"):
                v = [x for x in fam.get(fname, []) if math.isfinite(x)]
                rows[j][f"jaccard_{fname}"] = float(np.mean(v)) if v else float("nan")
    timings["stability_s"] = round(time.time() - t, 1)

    # Selection.
    def key(r):
        c = r["clean_k1.5"] if math.isfinite(r["clean_k1.5"]) else -1
        o = r["onset_k1.5"] if math.isfinite(r["onset_k1.5"]) else -1
        jv = r["jaccard"] if math.isfinite(r["jaccard"]) else -1
        return (-c, -o, -jv)

    ranked = sorted([r for r in rows if r["meets_C"]], key=key) + sorted([r for r in rows if not r["meets_C"]], key=key)
    winner = ranked[0]["shape"] if ranked and ranked[0]["meets_C"] else None
    if winner is None:
        notes.append("No setting met both constraints; reporting the best unconstrained setting.")
        winner = ranked[0]["shape"] if ranked else None
    wj = next(j for j, sh in enumerate(shapes) if sh.key == winner)
    best_by_cand = {}
    for r in ranked:
        if r["meets_C"] and r["candidate"] not in best_by_cand:
            best_by_cand[r["candidate"]] = r["shape"]

    # Real report with the winner.
    t = time.time()
    wr, wsh = reals[wj], shapes[wj]
    eps = episodes(wr["alert"], wsh.merge)
    stretches = []
    for a, b in eps:
        span = np.arange(a, b + 1)
        sig = {}
        for fi, fname in enumerate(frame.channels):
            u, p = wr["U"][span, fi], wr["P"][span, fi]
            ok = np.isfinite(p)
            if ok.any():
                du = u[ok] if DIRECTION_V2[fname] > 0 else 1 - u[ok]
                sig[fname] = {"median_directional_pct": float(np.median(du)), "min_tail_p": float(p[ok].min())}
        stretches.append({"start": str(frame.days[a].date()), "end": str(frame.days[b].date()),
                          "flag_nights": int(wr["alert"][span].sum()), "peak_score": float(np.nanmax(wr["score"][span])),
                          "closed_at_max_len": bool(any(a <= x <= b for x in wr["resets"])), "signals": sig})
    top = sorted(stretches, key=lambda s: (-s["peak_score"], -s["flag_nights"]))[:8]
    top.sort(key=lambda s: s["start"])
    from .pipeline_v2 import bocpd_context

    regime = bocpd_context(frame)
    reset_dates = [str(frame.days[x].date()) for x in wr["resets"]]
    rd = [pd.Timestamp(x) for x in regime]
    near = sum(1 for x in reset_dates if any(abs((pd.Timestamp(x) - y).days) <= 14 for y in rd))
    cus = scores["cusum_drift"]
    cthr = calibrate(cus, frame.scored_mask, max_starts)
    drift_eps = episodes(alert_flags(cus, cthr, frame.scored_mask))
    timings["report_s"] = round(time.time() - t, 1)

    daily_out = pd.DataFrame(index=frame.days.date)
    daily_out.index.name = "day"
    daily_out["scored"] = frame.scored_mask.astype(int)
    daily_out["score"] = np.round(wr["score"], 4)
    daily_out["watch"] = wr["flag"].astype(int)
    daily_out["alert"] = wr["alert"].astype(int)
    for fi, fname in enumerate(frame.channels):
        daily_out[f"tailp_{fname}"] = np.round(wr["P"][:, fi], 4)
    daily_out.to_csv(out_dir / "daily_scores_v3.csv")
    pd.DataFrame(rows).to_csv(out_dir / "grid_v3.csv", index=False)
    result = {"note": NOTE, "era_b_start": str(pd.Timestamp(start).date()), "scored_nights": int(frame.scored_mask.sum()),
              "injections_per_k": len(plans), "ks": list(ks), "n_settings": len(shapes),
              "n_meeting_constraints": len(ok_idx), "winner": winner, "winner_row": rows[wj],
              "best_by_candidate": best_by_cand, "top_rows": ranked[:10], "refit_check": refit_cmp,
              "winner_stretches_total": len(stretches), "winner_top_stretches": top,
              "winner_resets": reset_dates, "resets_near_bocpd": near, "bocpd_regime_changes": regime,
              "drift_channel_cusum_stretches": [(str(frame.days[a].date()), str(frame.days[b].date())) for a, b in drift_eps],
              "timings": timings, "notes": notes, "illness_events": int(len(illness)),
              "injection_by_k_winner": agg[winner]}
    (out_dir / "run_v3.json").write_text(json.dumps(result, indent=2, default=str))
    L = ["# Personal vitals deviation report (v3: alert shaping)", "", NOTE, "",
         f"- Winner: {winner}", f"- Settings tested: {len(shapes)}; meeting <= {max_starts:g} starts/30 and "
         f"<= {max_share:.0%} flagged: {len(ok_idx)}", f"- Refit check: {refit_cmp}", "",
         "| setting | starts/30 | flag share | mean len | resets | clean k1 | clean k1.5 | clean k2 | onset k1.5 | esc k1.5 | lead k1.5 | MDE clean | Jaccard |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in ranked[:10]:
        L.append(f"| {r['shape']} | {_f(r['starts_per_30'])} | {_f(r['flag_share'])} | {_f(r['mean_alert_len'], 1)} | "
                 f"{r['resets']} | {_f(r['clean_k1'])} | {_f(r['clean_k1.5'])} | {_f(r['clean_k2'])} | "
                 f"{_f(r['onset_k1.5'])} | {_f(r['esc_k1.5'])} | {_f(r['clean_lead_k1.5'], 1)} | "
                 f"{r['mde_clean'] if r['mde_clean'] is not None else '>3'} | {_f(r['jaccard'])} |")
    L += ["", f"## Winner flagged stretches ({len(stretches)} total, top 8)", ""]
    for s in top:
        sig = "; ".join(f"{k}: pct {v['median_directional_pct']:.2f}, min p {v['min_tail_p']:.3f}"
                        for k, v in s["signals"].items() if v["min_tail_p"] < 0.1)
        L.append(f"- {s['start']} to {s['end']} ({s['flag_nights']} nights): {sig}")
    L += ["", f"Baseline resets (sustained shifts): {reset_dates}; within 14 days of a BOCPD change: {near}",
          f"Timings: {timings}"] + [f"- note: {x}" for x in notes]
    (out_dir / "summary_v3.md").write_text(chr(10).join(L))
    for pth in out_dir.iterdir():
        os.chmod(pth, 0o600)
    result["summary"] = str(out_dir / "summary_v3.md")
    return result
