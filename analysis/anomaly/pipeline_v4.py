"""v4 feature stage: research-backed rhythm channels as optional k-of-n inputs.

Operating point (ML review, 2026-12-29): kofn_k2, entry at the 91st percentile, exit 0.5 SD, max
length 10, window fixed at 30 observed nights (window Jaccard 0.68 < 0.8 in v3, so the window is
not varied). The Isolation Forest score is only a severity tag ("iForest agrees") on active alerts;
it never starts or ends one. Lead-time changes (observed-night 2-of-3, fast path, early watch) are
NOT implemented here; they need Arash's OK.

Channel sets are compared at the same flag budget: each set's entry percentile is moved until its
share of flagged scored nights matches the base set's (never above it by more than 0.5 points).

Injections (into real Era B nights, gaps never filled):
- k-SD sweep (v3 multi-feature pattern, plus HRV MESOR when present).
- Literature-sized absolute shifts, acute (1-3 night ramp, 2-4 night peak, 3-5 night recovery):
  resting/night HR +5 bpm (Radin 2020; Mishra 2020; Hirten 2025), HRV -4 ms (Hirten 2021/2025;
  RECOVER 2026), steps -1,000/-2,000/-3,000 per day (Radin 2021; RECOVER 2026), and a combination.
- Slow onsets: linear ramp over 14-49 days, then a 7-day plateau; lead is relative to the plateau start.
Sources: /workspace/research/2026-12-29-wearable-clinical-timeseries-brief.md,
/workspace/research/2026-12-29-wearable-prognosis-broad-sweep.md,
/workspace/health-specialist/wearable-signal-brief.md (see rhythm.py for per-channel citations).

Day HR is held fixed in lit_hr, so nocturnal dipping falls by about 5/day_hr; lit_hr_day also raises
day HR by 5 bpm (dipping then changes much less). Step reductions move RA through M10 (7-day
trailing mean of the daily reduction / 10 h); IS, IV and cosinor amplitude are left unchanged
(conservative). HRV MESOR is a 5-day trailing fit, so its shift is the 5-day trailing mean.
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
from .injection import KS, MULTI, detectable, plan, profile, sd_table
from .loader import load_export
from .pipeline_v3 import NOTE, _f, classify
from .rhythm import build_rhythm, dipping_from
from .scoring import DIRECTION_V2, build_frame, derive, era_b_start
from .shaping import Shape, episodes, local_run, real_run, thresholds
from .stability import OFFSETS, jaccard
from .v2detectors import full_scores

GROUPS = {"hrv_rhythm": ["hrv_mesor", "hrv_amplitude"], "dipping": ["dipping"],
          "sleep_regularity": ["sri", "midsleep_shift", "sleep_onset_sd", "sleep_offset_sd"],
          "rest_activity": ["ra", "is_", "iv", "act_amp"], "steps": ["steps"]}
ALL_EXTRA = [c for g in GROUPS.values() for c in g]
CHANNEL_SETS = {"base": [], **{f"+{g}": cs for g, cs in GROUPS.items()}, "+all": ALL_EXTRA}
CARRY = ["hrv_mesor", "hrv_amplitude", "hrv_acrophase", "day_hr", "sri", "midsleep", "midsleep_shift",
         "sleep_onset_sd", "sleep_offset_sd", "ra", "is_", "iv", "act_amp", "m10", "l5"]
TRAILING = {"hrv_mesor": 5}
from .locked_config import BASELINE_WINDOW, LOCKED_SHAPE as OP  # locked 2026-12-30
MULTI_EXT = {**MULTI, "hrv_mesor": -1.0}
LIT = {"lit_hr": {"resting_hr": 5.0, "night_hr": 5.0},
       "lit_hr_day": {"resting_hr": 5.0, "night_hr": 5.0, "day_hr": 5.0},
       "lit_hrv": {"hrv_sdnn_night": -4.0, "rmssd_night": -4.0, "hrv_mesor": -4.0},
       "lit_steps1000": {"steps": -1000.0}, "lit_steps2000": {"steps": -2000.0}, "lit_steps3000": {"steps": -3000.0},
       "lit_combo": {"resting_hr": 5.0, "night_hr": 5.0, "hrv_sdnn_night": -4.0, "rmssd_night": -4.0,
                     "hrv_mesor": -4.0, "steps": -2000.0}}
SLOW = {"slow_" + k[4:]: LIT[k] for k in ("lit_hr", "lit_hrv", "lit_steps2000", "lit_combo")}
TREND = ["resting_hr", "night_hr", "dipping", "hrv_sdnn_night", "hrv_mesor", "hrv_amplitude", "sri", "midsleep",
         "sleep_onset_sd", "ra", "is_", "iv", "act_amp", "steps"]
_G: dict = {}


def trailing_mean(x: np.ndarray, w: int) -> np.ndarray:
    c = np.concatenate([[0.0], np.cumsum(x)])
    i = np.arange(len(x))
    lo = np.maximum(0, i - w + 1)
    return (c[i + 1] - c[lo]) / w


def inject_abs(frame, inj: tuple, amps: dict) -> dict:
    """Add absolute amplitudes (units of each base feature) shaped by the injection profile."""
    s, r, p, c = inj
    prof = profile(r, p, c)
    L = min(len(prof), frame.n - s)
    base = dict(frame.base)
    for f, amp in amps.items():
        if f not in base or not np.isfinite(amp):
            continue
        sh = np.zeros(frame.n)
        sh[s: s + L] = amp * prof[:L]
        if f in TRAILING:
            sh = trailing_mean(sh, TRAILING[f])
        v = base[f].copy()
        m = np.isfinite(v) & (sh != 0)
        v[m] = v[m] + sh[m]
        if f == "steps":
            v = np.where(np.isfinite(v), np.fmax(v, 0.0), v)
        base[f] = v
        if f == "steps" and "m10" in base and "l5" in base:
            m10 = base["m10"] + trailing_mean(sh, 7) / 10.0
            l5 = base["l5"]
            m10 = np.fmax(m10, l5)
            with np.errstate(invalid="ignore", divide="ignore"):
                ra_new = (m10 - l5) / (m10 + l5)
            ra = base["ra"].copy()
            mm = np.isfinite(ra) & np.isfinite(ra_new) & (trailing_mean(sh, 7) != 0)
            ra[mm] = ra_new[mm]
            base["ra"] = ra
    return base


def plan_slow(frame, n_inj: int, seed: int = 0, event_mask=None, skip_first: int = 30) -> list[tuple]:
    """(start, ramp R in 14..49, plateau 7, recovery 0)."""
    sc = np.flatnonzero(frame.scored_mask)
    if len(sc) <= skip_first:
        return []
    first, n = int(sc[skip_first]), frame.n
    excl = np.zeros(n, dtype=bool)
    if event_mask is not None:
        for t in np.flatnonzero(np.asarray(event_mask)):
            excl[max(0, t - 14): t + 15] = True
    rng = np.random.default_rng(seed)
    out, tries = [], 0
    while len(out) < n_inj and tries < n_inj * 50:
        tries += 1
        R = int(rng.integers(14, 50))
        Ln = R + 7
        if n - Ln <= first:
            break
        s = int(rng.integers(first, n - Ln + 1))
        if excl[s: s + Ln].any():
            continue
        out.append((s, R, 7, 0))
    return out


def recovery_days(frame, real: dict, a: int, b: int, cap: int = 60):
    """Nights after stretch end until resting HR (fallback night HR) tail p >= 0.25 on 2 consecutive
    observed nights (Radin 2021-style return-to-baseline)."""
    for f in ("resting_hr", "night_hr"):
        if f not in frame.channels:
            continue
        P = real["P"][:, frame.channels.index(f)]
        obs = [t for t in range(b + 1, min(frame.n, b + 1 + cap)) if np.isfinite(P[t])]
        for x, y in zip(obs, obs[1:]):
            if P[x] >= 0.25 and P[y] >= 0.25:
                return int(x - b)
        if obs:
            return None
    return None


def match_budget(frame, scores, cache, target: float, pcts=None) -> tuple[Shape, dict, dict]:
    pcts = pcts if pcts is not None else np.arange(85.0, 98.01, 0.5)
    best = None
    for pc in pcts:
        sh = Shape(OP.candidate, float(pc), OP.exit_sd, OP.max_len)
        thr = thresholds(frame, scores, cache, sh)
        out = real_run(frame, sh, thr)
        gap = out["flag_share"] - target
        ok = gap <= 0.005
        key = (0 if ok else 1, abs(gap))
        if best is None or key < best[0]:
            best = (key, sh, thr, out)
    return best[1], best[2], best[3]


def _set_job(name):
    g = _G
    frame = g["frames"][name]
    scores, cache = full_scores(frame, seeds=range(1), n_estimators=10)
    if name == "base":
        thr = thresholds(frame, scores, cache, OP)
        return name, OP, thr, real_run(frame, OP, thr)
    sh, thr, out = match_budget(frame, scores, cache, g["target"])
    return name, sh, thr, out


def _inj_job(task):
    variant, k, items = task
    g = _G
    frames, ref = g["frames"], g["frames"]["base"]
    out = []
    for i, inj in items:
        s, r, p, c = inj
        if k is None:
            amps = (LIT.get(variant) or SLOW[variant])
        else:
            amps = {f: m * k * g["sd"][f][s] for f, m in MULTI_EXT.items() if f in g["sd"]}
        det = detectable(ref, inj, {f: 1 for f in amps if f in ref.base and f != "day_hr"})
        base = inject_abs(ref, inj, amps)
        e = min(ref.n - 1, s + r + p + max(TRAILING.values()) + 2)
        res = {}
        for name, frame in frames.items():
            vals = derive(base, frame.transforms)
            loc = local_run(frame, g["shapes"][name], g["thr"][name], g["reals"][name], vals, s, e)
            res[name] = classify(frame, g["shapes"][name], g["thr"][name], g["reals"][name], loc, inj)
        out.append((i, det, int(ref.days[s].year), res))
    return variant, k, out


def agg(rows: list, name: str, year: int | None = None) -> dict:
    rs = [res[name] for _, det, yr, res in rows if det and (year is None or yr == year)]
    if not rs:
        return {"n": 0}
    cl = [x for x in rs if x["clean"]]
    ch = [x["clean_hit"] for x in cl if x["clean_hit"] is not None]
    on = [x["onset"] for x in rs if x["onset"] is not None]
    return {"n": len(rs), "n_clean": len(cl), "clean_hit": len(ch) / len(cl) if cl else float("nan"),
            "onset_hit": len(on) / len(rs), "clean_lead": float(np.median(ch)) if ch else float("nan"),
            "onset_lead": float(np.median(on)) if on else float("nan"),
            "before_plateau": (sum(1 for x in ch if x < 0) / len(cl)) if cl else float("nan")}


def mde(byk: dict, field: str = "clean_hit", target: float = 0.8):
    for k in sorted(byk):
        v = byk[k].get(field, float("nan"))
        if isinstance(v, float) and math.isfinite(v) and v >= target:
            return k
    return None


def trend_panels(daily: pd.DataFrame, rh: pd.DataFrame, min_n: int = 30) -> dict:
    d = daily.join(rh.drop(columns=[c for c in rh.columns if c in daily.columns]), how="left")
    d["dipping"] = dipping_from(d["day_hr"], d["night_hr"]) if "day_hr" in d else np.nan
    q = pd.PeriodIndex(pd.to_datetime(d.index), freq="Q").astype(str)
    out = {}
    for c in TREND:
        if c not in d:
            continue
        g = d[c].groupby(q)
        med, cnt = g.median(), g.count()
        out[c] = {k: round(float(med[k]), 3) for k in med.index if cnt[k] >= min_n and np.isfinite(med[k])}
    return out


def run_v4(export_path: Path, out_dir: Path, tz: str = "America/Los_Angeles", episodes_csv: Path | None = None,
           n_inj: int = 300, n_slow: int = 200, jobs: int = 1, ks=KS, sets=None, iforest: bool = True,
           stability: bool = True, era_b: str | None = None, seed: int = 20261229) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    timings, notes = {}, []
    t = time.time()
    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    rh = build_rhythm(export, daily, tz)
    full = daily.join(rh.drop(columns=[c for c in rh.columns if c in daily.columns]), how="left")
    events = load_events(export.events, tz, episodes_csv)
    illness = events[events["category"] == "illness"].reset_index(drop=True)
    timings["load_features_s"] = round(time.time() - t, 1)

    t = time.time()
    start = pd.Timestamp(era_b) if era_b else era_b_start(daily)
    sets = dict(sets or CHANNEL_SETS)
    carry = [c for c in CARRY if c in full.columns]
    frames = {nm: build_frame(full, start, window=BASELINE_WINDOW, extra=cs, carry=carry) for nm, cs in sets.items()}
    _G.clear()
    _G.update(frames=frames)
    _, OPthr, OPreal = _set_job("base")[1:]
    _G["target"] = OPreal["flag_share"]
    ctx = mp.get_context("fork")
    others = [nm for nm in sets if nm != "base"]
    if jobs > 1:
        with ctx.Pool(min(jobs, len(others) or 1)) as pool:
            got = pool.map(_set_job, others)
    else:
        got = [_set_job(nm) for nm in others]
    shapes, thr, reals = {"base": OP}, {"base": OPthr}, {"base": OPreal}
    for nm, sh, th, rr in got:
        shapes[nm], thr[nm], reals[nm] = sh, th, rr
    _G.update(shapes=shapes, thr=thr, reals=reals)
    timings["real_runs_s"] = round(time.time() - t, 1)

    t = time.time()
    ref = frames["base"]
    ev = day_mask(ref.days, illness).to_numpy() if len(illness) else None
    acute = plan(ref, n_inj, seed, ev)
    slow = plan_slow(ref, n_slow, seed + 1, ev)
    _G["sd"] = sd_table(ref, [f for f in MULTI_EXT if f in ref.base])
    tasks = []
    ch = max(1, len(acute) // max(1, jobs))
    for k in ks:
        tasks += [("ksweep", k, list(enumerate(acute))[j: j + ch]) for j in range(0, len(acute), ch)]
    for v in LIT:
        tasks += [(v, None, list(enumerate(acute))[j: j + ch]) for j in range(0, len(acute), ch)]
    chs = max(1, len(slow) // max(1, jobs))
    for v in SLOW:
        tasks += [(v, None, list(enumerate(slow))[j: j + chs]) for j in range(0, len(slow), chs)]
    results: dict = {}
    if jobs > 1:
        with ctx.Pool(jobs) as pool:
            for v, k, out in pool.imap_unordered(_inj_job, tasks):
                results.setdefault((v, k), []).extend(out)
    else:
        for tk in tasks:
            v, k, out = _inj_job(tk)
            results.setdefault((v, k), []).extend(out)
    timings["injection_s"] = round(time.time() - t, 1)

    # Tables.
    table, per_year = [], {}
    for nm in sets:
        rr = reals[nm]
        byk = {k: agg(results[("ksweep", k)], nm) for k in ks}
        row = {"set": nm, "entry_pct": shapes[nm].entry_pct, "starts_per_30": rr["starts_per_30"],
               "flag_share": rr["flag_share"], "mean_alert_len": rr["mean_alert_len"], "resets": rr["n_resets"],
               "episodes": rr["n_episodes"],
               **{f"clean_k{k:g}": byk[k].get("clean_hit", float("nan")) for k in ks},
               "onset_k1.5": byk.get(1.5, {}).get("onset_hit", float("nan")),
               "clean_lead_k1.5": byk.get(1.5, {}).get("clean_lead", float("nan")),
               "n_clean_k1.5": byk.get(1.5, {}).get("n_clean", 0),
               "mde_clean": mde(byk), "mde_onset": mde(byk, "onset_hit")}
        for v in list(LIT) + list(SLOW):
            a = agg(results[(v, None)], nm)
            row[f"{v}_clean"] = a.get("clean_hit", float("nan"))
            row[f"{v}_onset"] = a.get("onset_hit", float("nan"))
            row[f"{v}_lead"] = a.get("clean_lead", float("nan"))
            if v in SLOW:
                row[f"{v}_before_plateau"] = a.get("before_plateau", float("nan"))
                row[f"{v}_n_clean"] = a.get("n_clean", 0)
        table.append(row)
        yrs = sorted({yr for _, _, yr, _ in results[("ksweep", ks[0])]})
        per_year[nm] = {}
        for yr in yrs:
            byy = {k: agg(results[("ksweep", k)], nm, yr) for k in ks}
            per_year[nm][yr] = {"n": byy[ks[0]].get("n", 0), "n_clean_k1.5": byy.get(1.5, {}).get("n_clean", 0),
                                "clean_by_k": {f"{k:g}": byy[k].get("clean_hit", float("nan")) for k in ks},
                                "mde_clean": mde(byy)}
    base_row = table[0]
    value = {}
    for row in table[1:]:
        value[row["set"]] = {fld: (row[fld] - base_row[fld]) if all(isinstance(x, float) and math.isfinite(x)
                                                                    for x in (row[fld], base_row[fld])) else float("nan")
                             for fld in row if fld.endswith(("_clean", "_onset", "_lead")) or fld.startswith("clean_k")
                             or fld == "onset_k1.5"}
        value[row["set"]]["mde_clean"] = (base_row["mde_clean"], row["mde_clean"])

    def gain(r):
        c = r.get("clean_k1.5", float("nan"))
        return c if math.isfinite(c) else -1
    sel = max(table, key=gain)
    selected = sel["set"] if gain(sel) >= gain(base_row) + 0.03 else "base"
    if selected == "base":
        notes.append("No channel set improved clean hit at k=1.5 by >= 0.03 at the same flag budget; base stays.")

    # iForest severity tag + stretches with recovery days.
    t = time.time()
    report_sets = ["base"] + ([selected] if selected != "base" else [])
    stretches, tags = {}, {}
    for nm in report_sets:
        frame, rr, sh = frames[nm], reals[nm], shapes[nm]
        ifs, ithr = None, float("inf")
        if iforest:
            sc, _ = full_scores(frame)
            ifs = sc["iforest_pct"]
            v = ifs[np.isfinite(ifs)]
            ithr = float(np.percentile(v, 80.0)) if len(v) else float("inf")
        out = []
        for a, b in episodes(rr["alert"], sh.merge):
            span = np.arange(a, b + 1)
            on = span[rr["alert"][span]]
            agree = float(np.mean(ifs[on] >= ithr)) if ifs is not None and len(on) else float("nan")
            sig = {}
            for fi, fname in enumerate(frame.channels):
                pp = rr["P"][span, fi]
                ok = np.isfinite(pp)
                if ok.any() and pp[ok].min() < 0.1:
                    u = rr["U"][span, fi][ok]
                    du = u if DIRECTION_V2.get(fname, 1) > 0 else 1 - u
                    sig[fname] = {"median_directional_pct": round(float(np.median(du)), 2),
                                  "min_tail_p": round(float(pp[ok].min()), 3)}
            out.append({"start": str(frame.days[a].date()), "end": str(frame.days[b].date()),
                        "flag_nights": int(rr["alert"][span].sum()), "peak_score": float(np.nanmax(rr["score"][span])),
                        "iforest_agrees": bool(agree >= 0.5) if math.isfinite(agree) else None,
                        "iforest_share": agree, "recovery_days": recovery_days(frame, rr, a, b), "signals": sig})
        stretches[nm] = out
        tags[nm] = {"stretches": len(out), "iforest_agrees": sum(1 for s in out if s["iforest_agrees"]),
                    "recovery_median": float(np.median([s["recovery_days"] for s in out if s["recovery_days"] is not None]))
                    if any(s["recovery_days"] is not None for s in out) else None,
                    "recovery_not_within_60": sum(1 for s in out if s["recovery_days"] is None)}
    timings["report_s"] = round(time.time() - t, 1)

    # Stability across start offsets (window fixed at 30).
    t = time.time()
    stab = {}
    if stability:
        for nm in report_sets + (["+all"] if "+all" in sets and "+all" not in report_sets else []):
            ref_days = set(frames[nm].days[reals[nm]["alert"]])
            js = []
            for off in OFFSETS:
                fr = build_frame(full, start + pd.Timedelta(days=off), window=BASELINE_WINDOW, extra=sets[nm], carry=carry)
                sc, cc = full_scores(fr, seeds=range(1), n_estimators=10)
                th = thresholds(fr, sc, cc, shapes[nm])
                o = real_run(fr, shapes[nm], th)
                common = set(fr.days[fr.scored_mask]) & set(frames[nm].days[frames[nm].scored_mask])
                js.append(jaccard(ref_days, set(fr.days[o["alert"]]), common))
            stab[nm] = {"jaccard_start": float(np.mean(js)), "by_offset": dict(zip(OFFSETS, js))}
    timings["stability_s"] = round(time.time() - t, 1)

    trends = trend_panels(daily, rh)
    cov = {c: float(frames["+all"].observed[c][frames["+all"].scored_mask].mean())
           for c in ALL_EXTRA if "+all" in frames and c in frames["+all"].observed}
    pd.DataFrame(table).to_csv(out_dir / "table_v4.csv", index=False)
    sf = frames[selected]
    dd = pd.DataFrame(index=sf.days.date)
    dd.index.name = "day"
    dd["scored"] = sf.scored_mask.astype(int)
    dd["score"] = np.round(reals[selected]["score"], 4)
    dd["alert"] = reals[selected]["alert"].astype(int)
    dd.to_csv(out_dir / "daily_scores_v4.csv")
    result = {"note": NOTE, "operating_point": OP.key + "|W30", "era_b_start": str(start.date()),
              "scored_nights": int(ref.scored_mask.sum()), "acute_injections": len(acute), "slow_injections": len(slow),
              "target_flag_share": _G["target"], "table": table, "value_added": value, "selected": selected,
              "per_year_mde": per_year, "stretches": stretches, "tags": tags, "stability": stab,
              "trend_panels": trends, "extra_coverage_scored": cov, "timings": timings, "notes": notes}
    (out_dir / "run_v4.json").write_text(json.dumps(result, indent=2, default=str))
    L = ["# Personal vitals deviation report (v4: rhythm channels)", "", NOTE, "",
         f"- Operating point: {OP.key}, window 30 observed nights; iForest = severity tag only",
         f"- Flag budget matched to base: {_G['target']:.3f}; selected set: {selected}", "",
         "| set | pct | starts/30 | flag | clean k1 | clean k1.5 | clean k2 | onset k1.5 | lead k1.5 | MDE | lit_hr | lit_hrv | lit_steps2000 | lit_combo | slow_combo lead |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in table:
        L.append(f"| {r['set']} | {r['entry_pct']:g} | {_f(r['starts_per_30'])} | {_f(r['flag_share'])} | "
                 f"{_f(r.get('clean_k1'))} | {_f(r.get('clean_k1.5'))} | {_f(r.get('clean_k2'))} | {_f(r['onset_k1.5'])} | "
                 f"{_f(r['clean_lead_k1.5'], 1)} | {r['mde_clean'] or '>3'} | {_f(r['lit_hr_clean'])} | "
                 f"{_f(r['lit_hrv_clean'])} | {_f(r['lit_steps2000_clean'])} | {_f(r['lit_combo_clean'])} | "
                 f"{_f(r['slow_combo_lead'], 1)} |")
    L += ["", "## Stretches", ""]
    for nm, ss in stretches.items():
        L.append(f"### {nm} ({len(ss)})")
        for s in ss:
            L.append(f"- {s['start']} to {s['end']} ({s['flag_nights']} nights), iForest agrees: {s['iforest_agrees']}, "
                     f"back to baseline after: {s['recovery_days'] if s['recovery_days'] is not None else '>60 or n/a'}")
    L += ["", f"Per-year MDE (base): {per_year.get('base')}", f"Stability: {stab}", f"Timings: {timings}"]
    L += [f"- note: {x}" for x in notes]
    (out_dir / "summary_v4.md").write_text(chr(10).join(L))
    for pth in out_dir.iterdir():
        os.chmod(pth, 0o600)
    result["summary"] = str(out_dir / "summary_v4.md")
    return result
