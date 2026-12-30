"""Research pattern matcher (personal experiment, not a medical device).

For each flagged stretch (and each internal watch-tier start) it computes signal deltas against the
person's own baseline (robust z and native units) over four phases: the 3 nights before, the start
night, the peak night and the 3 nights after. It then scores how much the direction and size of those
deltas resemble each episodic entry in evidence.yaml. Output wording is always "resembles the pattern
reported in <study>"; it never states that the person has a condition.

Runs where the data lives (the Jetson). summary.md holds aggregates and citations only.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .schema import load_evidence

Z0 = 2.0                 # |z| at which a signal counts as fully agreeing
GRADE_W = {"A": 1.0, "B": 0.9, "C": 0.75}
DEFAULT_FLOOR = 0.50     # similarity floor; calibration can only raise it
BASELINE_NIGHTS = 30     # same 30 observed nights as the locked alerter
BASELINE_GAP = 3         # baseline ends before the 3-night pre window
MIN_BASELINE = 10
# Heuristic episode lengths per class (nights). Repo choice for matching, not a study finding.
CLASS_EPISODE_NIGHTS = {
    "covid19": (2, 30), "influenza": (2, 30), "viral_respiratory_infection": (2, 30),
    "vaccination_response": (1, 6), "alcohol": (1, 2), "sleep_circadian_disruption": (1, 3),
    "overtraining_illness_load": (7, 120), "inflammation_autoimmune_flare": (3, 60),
    "cardiovascular_rhythm": (1, 365),
}
PHASE_WORD = {
    "covid19": "pre-symptom", "influenza": "pre-symptom", "viral_respiratory_infection": "pre-symptom",
    "vaccination_response": "post-vaccination", "alcohol": "post-alcohol", "sleep_circadian_disruption": "post-travel",
    "overtraining_illness_load": "training-load", "inflammation_autoimmune_flare": "pre-flare",
    "cardiovascular_rhythm": "",
}
NATIVE_UNITS = {"bpm": ("resting_hr", "night_hr"), "ms": ("hrv_sdnn_night", "rmssd_night"),
                "degC": ("wrist_temp",), "breaths/min": ("resp_rate_night",)}


@dataclass
class Window:
    start: pd.Timestamp
    end: pd.Timestamp
    kind: str = "base"
    peak: pd.Timestamp | None = None
    meta: dict = field(default_factory=dict)


def signal_names(entries: list[dict]) -> list[str]:
    out: list[str] = []
    for e in entries:
        for s in e["signals"]:
            if s["name"] not in out:
                out.append(s["name"])
    return out


def baseline_stats(df: pd.DataFrame, start: pd.Timestamp, signals: list[str], exclude: np.ndarray | None = None,
                   nights: int = BASELINE_NIGHTS, gap: int = BASELINE_GAP, min_obs: int = MIN_BASELINE) -> dict:
    """Median and robust SD of the last `nights` observed values ending before start-gap."""
    cut = start - pd.Timedelta(days=gap)
    hist = df.loc[df.index < cut]
    if exclude is not None:
        ex = pd.Series(exclude, index=df.index).reindex(hist.index).fillna(False).to_numpy(bool)
        hist = hist.loc[~ex]
    out = {}
    for s in signals:
        if s not in hist.columns:
            continue
        v = pd.to_numeric(hist[s], errors="coerce").dropna().tail(nights)
        if len(v) < min_obs:
            continue
        med = float(v.median())
        sd = 1.4826 * float((v - med).abs().median())
        if not np.isfinite(sd) or sd < 1e-9:
            sd = float(v.std(ddof=1))
        if np.isfinite(sd) and sd > 1e-9:
            out[s] = (med, sd)
    return out


def phase_days(w: Window) -> dict:
    s, e = w.start.normalize(), w.end.normalize()
    p = (w.peak or s).normalize()
    one = pd.Timedelta(days=1)
    return {"pre": (s - 3 * one, s - one), "start": (s, s), "peak": (p, p), "recovery": (e + one, e + 3 * one)}


def phase_offsets(w: Window) -> dict:
    s = w.start.normalize()
    return {k: ((a - s).days, (b - s).days) for k, (a, b) in phase_days(w).items()}


def phase_deltas(df: pd.DataFrame, w: Window, base: dict) -> dict:
    out = {}
    for ph, (a, b) in phase_days(w).items():
        sub = df.loc[(df.index >= a) & (df.index <= b)]
        out[ph] = {}
        for s, (med, sd) in base.items():
            v = pd.to_numeric(sub[s], errors="coerce").dropna() if s in sub.columns else pd.Series(dtype=float)
            if len(v):
                m = float(v.mean())
                out[ph][s] = {"z": (m - med) / sd, "native": m - med}
    return out


def _phases_for(timing: dict, offs: dict) -> list[str]:
    lo, hi = timing.get("from_day"), timing.get("to_day")
    if lo is None and hi is None:
        return ["pre", "start", "peak"]
    lo = -1e9 if lo is None else lo
    hi = 1e9 if hi is None else hi
    return [ph for ph, (a, b) in offs.items() if a <= hi and b >= lo]


def _plausibility(sig: dict, name: str, z: float, native: float) -> float:
    m = sig.get("magnitude") or {}
    if m.get("sd") is not None and abs(z) > max(4.0, 4.0 * abs(m["sd"])):
        return 0.7
    unit, val = m.get("unit"), m.get("native")
    if val not in (None, 0) and unit in NATIVE_UNITS and name in NATIVE_UNITS[unit]:
        if abs(native) > 6.0 * abs(val) + 1e-9:
            return 0.8
    return 1.0


def _signal_agreement(sig: dict, z: float, native: float) -> tuple[float, float]:
    d = sig["direction"]
    if d == "up":
        a = float(np.clip(z / Z0, -1, 1))
    elif d == "down":
        a = float(np.clip(-z / Z0, -1, 1))
    else:
        a = 0.5 * float(np.clip(abs(z) / Z0, 0, 1))
    return a, _plausibility(sig, sig["name"], z, native)


def entry_similarity(entry: dict, deltas: dict, w: Window) -> dict:
    """Score one entry. All signals are read from the SAME phase (pre, start, peak or recovery) so that
    a match needs the signals to move together; the best-scoring allowed phase is kept."""
    offs = phase_offsets(w)
    n_sig = len(entry["signals"])
    lo, hi = CLASS_EPISODE_NIGHTS.get(entry["condition_class"], (1, 365))
    length = (w.end - w.start).days + 1
    dur = 1.0 if lo <= length <= hi else 0.6
    allowed = {sig["name"]: _phases_for(sig.get("timing") or {}, offs) for sig in entry["signals"]}
    best = None
    for ph in ("pre", "start", "peak", "recovery"):
        rows, total, missing = [], 0.0, []
        for sig in entry["signals"]:
            name = sig["name"]
            if ph not in allowed[name] or name not in deltas.get(ph, {}):
                missing.append(name)
                continue
            z, nat = deltas[ph][name]["z"], deltas[ph][name]["native"]
            a, pl = _signal_agreement(sig, z, nat)
            total += a * pl
            rows.append({"signal": name, "direction": sig["direction"], "z": round(z, 2), "native": round(nat, 3),
                         "phase": ph, "agreement": round(a, 2)})
        present = len(rows)
        # Coverage gate: never claim a match when more than half of the signature's signals are missing.
        if present == 0 or 2 * present < n_sig or (n_sig >= 2 and present < 2):
            continue
        sim = (total / present) * math.sqrt(present / n_sig) * min(1.0, present / 3.0) \
            * GRADE_W[entry["evidence_grade"]] * dur
        if best is None or sim > best[0]:
            best = (sim, ph, rows, missing)
    res = {"id": entry["id"], "condition_class": entry["condition_class"], "grade": entry["evidence_grade"],
           "similarity": None, "duration_ok": dur == 1.0}
    if best is None:
        res.update({"agree": [], "disagree": [], "signals": [], "phase": None,
                    "missing": [s["name"] for s in entry["signals"]], "skipped": "insufficient coverage"})
        return res
    sim, ph, rows, missing = best
    res.update({"similarity": round(sim, 3), "phase": ph, "signals": rows, "missing": missing,
                "agree": [r["signal"] for r in rows if r["agreement"] >= 0.33],
                "disagree": [r["signal"] for r in rows if r["agreement"] <= -0.33]})
    return res


def describe(entry: dict) -> str:
    c, p = entry["citation"], entry.get("population") or {}
    first = str(c["authors"]).split(",")[0].split(" ")[0]
    perf = entry.get("performance") or {}
    eff = []
    if perf.get("auc") is not None:
        eff.append(f"AUC {perf['auc']}")
    if perf.get("sensitivity") is not None:
        eff.append(f"sensitivity {perf['sensitivity']:.0%}")
    if not eff:
        for s in entry["signals"]:
            m = s.get("magnitude") or {}
            if m.get("text"):
                eff.append(f"{s['name']} {m['text']}")
                break
    n = f"n={p['n']:,}" if isinstance(p.get("n"), int) else "n not reported"
    word = PHASE_WORD.get(entry["condition_class"], "")
    pattern = f"{word} pattern" if word else "pattern"
    effs = ("; " + eff[0]) if eff else ""
    return (f"Resembles the {pattern} reported in {first} {c['year']} ({c['venue']}; "
            f"{p.get('description', '')}, {n}{effs}). Research resemblance only; not medical advice.")


def match_window(df: pd.DataFrame, w: Window, entries: list[dict], threshold: float,
                 exclude: np.ndarray | None = None, top: int = 3) -> dict:
    episodic = [e for e in entries if e.get("episodic", True) and e.get("timescale", "acute") == "acute"]
    sigs = signal_names(episodic)
    base = baseline_stats(df, w.start, sigs, exclude)
    deltas = phase_deltas(df, w, base)
    scored = [entry_similarity(e, deltas, w) for e in episodic]
    ok = sorted([s for s in scored if s["similarity"] is not None], key=lambda s: -s["similarity"])
    by_id = {e["id"]: e for e in entries}
    best = ok[0]["similarity"] if ok else None
    matches = []
    for s in ok:
        if s["similarity"] < threshold or len(matches) >= top:
            continue
        e = by_id[s["id"]]
        c = e["citation"]
        matches.append({**s, "text": describe(e), "doi": c.get("doi"), "pmid": c.get("pmid"),
                        "citation": f"{c['authors']} ({c['year']}). {c['title']} {c['venue']}."})
    present = sorted({k for ph in deltas.values() for k in ph})
    return {"start": str(w.start.date()), "end": str(w.end.date()), "kind": w.kind,
            "nights": (w.end - w.start).days + 1, "peak": str((w.peak or w.start).date()),
            "baseline_signals": sorted(base), "observed_signals": present,
            "missing_signals": [s for s in sigs if s not in present],
            "deltas": {ph: {k: {"z": round(v["z"], 2), "native": round(v["native"], 3)} for k, v in d.items()}
                       for ph, d in deltas.items()},
            "best_similarity": best, "matches": matches,
            "result": "match" if matches else "no strong match",
            "runner_up": ok[:3] if not matches else []}


def peak_day(score: pd.Series | None, start, end):
    if score is None:
        return start
    s = score.loc[(score.index >= start) & (score.index <= end)].dropna()
    return s.idxmax() if len(s) else start


def flagged_mask(index: pd.DatetimeIndex, windows: list[Window], pad: int = 0) -> np.ndarray:
    m = np.zeros(len(index), bool)
    for w in windows:
        m |= (index >= w.start - pd.Timedelta(days=pad)) & (index <= w.end + pd.Timedelta(days=pad))
    return m


def tie_safe_threshold(tops, floor: float, target: float = 0.05) -> float:
    """Smallest threshold >= floor whose false-match share on the null sample is <= target.
    A plain quantile can sit on a block of tied null scores (e.g. saturated single-signal matches), which
    would leave the real false-match share above target; this steps past the ties. Rounded UP (4 dp)."""
    tops = np.asarray(tops, float)
    if not len(tops):
        return floor
    cands = np.unique(np.concatenate([[floor], tops[tops >= floor]]))
    thr = None
    for t in cands:
        if float((tops >= t).mean()) <= target + 1e-12:
            thr = float(t)
            break
    if thr is None:
        thr = float(np.nextafter(tops.max(), np.inf))
    return math.ceil(thr * 1e4 - 1e-9) / 1e4 if (tops >= math.ceil(thr * 1e4 - 1e-9) / 1e4).mean() <= target + 1e-12         else math.ceil(thr * 1e4) / 1e4


def calibrate(df: pd.DataFrame, flagged: list[Window], entries: list[dict], n: int = 200, seed: int = 7,
              score: pd.Series | None = None, floor: float = DEFAULT_FLOOR, q: float = 0.95,
              eligible: np.ndarray | None = None) -> dict:
    """Null distribution of the best similarity on random non-flagged windows with matched lengths."""
    rng = np.random.default_rng(seed)
    idx = df.index
    lengths = [max(1, (w.end - w.start).days + 1) for w in flagged] or [3]
    near = flagged_mask(idx, flagged, pad=7)
    excl = flagged_mask(idx, flagged, pad=0)
    ok = ~near if eligible is None else (~near & eligible)
    cands = np.flatnonzero(ok)
    cands = cands[cands >= BASELINE_NIGHTS + BASELINE_GAP]
    tops = []
    tries = 0
    while len(tops) < n and tries < n * 20 and len(cands):
        tries += 1
        i = int(rng.choice(cands))
        L = int(rng.choice(lengths))
        s = idx[i]
        e = s + pd.Timedelta(days=L - 1)
        span = (idx >= s) & (idx <= e + pd.Timedelta(days=3))
        if near[span].any():
            continue
        w = Window(s, e, "null", peak_day(score, s, e))
        r = match_window(df, w, entries, threshold=9.0, exclude=excl)
        if len(r["observed_signals"]) < 3:
            continue
        tops.append(r["best_similarity"] if r["best_similarity"] is not None else 0.0)
    tops = np.asarray(tops, float)
    thr = tie_safe_threshold(tops, floor, 1 - q) if len(tops) else floor
    return {"n": int(len(tops)), "threshold": thr, "quantile": q, "floor": floor,
            "false_match_rate": round(float((tops >= thr).mean()), 4) if len(tops) else None,
            "false_match_rate_at_floor": round(float((tops >= floor).mean()), 4) if len(tops) else None,
            "null_median": round(float(np.median(tops)), 3) if len(tops) else None,
            "null_p95": round(float(np.quantile(tops, 0.95)), 3) if len(tops) else None}


def confounder_context(day: pd.Timestamp, gym_days: pd.DatetimeIndex | None, travel: pd.DataFrame | None) -> dict:
    ctx = {"gym_last_2d": None, "travel_day": None, "away": None}
    if gym_days is not None:
        ctx["gym_last_2d"] = bool(((gym_days >= day - pd.Timedelta(days=2)) & (gym_days <= day)).any())
    if travel is not None and len(travel):
        from analysis.anomaly.confounders import travel_covariates
        cov = travel_covariates(travel, pd.DatetimeIndex([day]))
        ctx["travel_day"] = bool(cov["travel_pm1"].iloc[0])
        ctx["away"] = bool(cov["away"].iloc[0])
    return ctx


def watch_starts(score: pd.Series, scored: pd.Series, pct: float, alerts: list[Window]) -> list[Window]:
    """Approximate internal watch tier: first night at or above the pct-th percentile of scored nights,
    outside alert stretches. Never an alert by itself."""
    s = score.where(scored.astype(bool))
    thr = float(np.nanpercentile(s.to_numpy(float), pct))
    above = (s >= thr).fillna(False).to_numpy(bool)
    inside = flagged_mask(s.index, alerts, pad=0)
    out = []
    prev = False
    for i, d in enumerate(s.index):
        if above[i] and not prev and not inside[i]:
            out.append(Window(d, d, "watch", d))
        prev = above[i] if not np.isnan(s.iloc[i]) else prev
    return out


def summarize(res: dict) -> str:
    cal = res["calibration"]
    L = ["# Evidence pattern match", "",
         "Personal experiment, not a medical device. Each line says which published group-level pattern a",
         "flagged stretch resembles; research resemblance only, not medical advice. Data stayed on this machine.", "",
         f"- Evidence entries: {res['n_entries']} ({res['n_episodic']} matchable). Threshold {cal['threshold']} "
         f"(max of floor {cal['floor']} and p{int(cal['quantile']*100)} of {cal['n']} random non-flagged windows).",
         f"- False-match rate on random windows: {cal['false_match_rate']:.1%} at threshold; "
         f"{cal['false_match_rate_at_floor']:.1%} at the floor. Null median {cal['null_median']}.",
         f"- Watch-tier starts: {res['watch']['n']} (p{res['watch']['pct']:g}); with a match: {res['watch']['matched']};"
         f" classes: {res['watch']['classes']}", "",
         "| Stretch | Nights | Top match | Similarity | Agreeing | Disagreeing | Missing | Gym ≤2d | Travel day | Away |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["stretches"]:
        m = r["matches"][0] if r["matches"] else None
        c = r["confounders"]
        yn = lambda v: "-" if v is None else ("yes" if v else "no")
        L.append(f"| {r['start']}→{r['end']} ({r['kind']}) | {r['nights']} | "
                 f"{m['id'] if m else 'no strong match'} | {m['similarity'] if m else r['best_similarity']} | "
                 f"{', '.join(m['agree']) if m else '-'} | {', '.join(m['disagree']) if m else '-'} | "
                 f"{', '.join(m['missing']) if m else '-'} | {yn(c['gym_last_2d'])} | {yn(c['travel_day'])} | {yn(c['away'])} |")
    L += ["", "## Wording per stretch", ""]
    for r in res["stretches"]:
        L.append(f"- {r['start']}→{r['end']}: " + ("; ".join(m["text"] for m in r["matches"]) or "no strong match"))
    cited = sorted({m["id"] for r in res["stretches"] for m in r["matches"]})
    L += ["", "## Citations", ""]
    for e in res["entries_cited"]:
        L.append(f"- {e}")
    if not cited:
        L.append("- none")
    return "\n".join(L) + "\n"


def run_evidence_match(export_path: Path, report_dir: Path, out_root: Path, gym_csv: Path | None = None,
                       travel_csv: Path | None = None, tz: str = "America/Los_Angeles", n_random: int = 200,
                       watch_pct: float | None = None, seed: int = 7) -> dict:
    from analysis.anomaly.confounders import build_daily, load_gym, load_travel, stretches_from_report
    from analysis.anomaly.features import build_features
    from analysis.anomaly.loader import load_export
    from analysis.anomaly.rhythm import build_rhythm

    from analysis.anomaly.integrity import require, run_integrity, write_integrity
    from analysis.evidence.manifest import build_manifest
    from analysis.evidence.schema import verified_entries

    entries = verified_entries(load_evidence())
    report_dir = Path(report_dir)
    integ, ex, daily = run_integrity(Path(export_path), travel_csv=travel_csv, tz=tz)
    require(integ)            # a failed integrity check stops the run
    base_daily, _ = build_daily(Path(export_path), report_dir, tz)
    rh = build_rhythm(ex, daily, tz)
    full = daily.join(rh.drop(columns=[c for c in rh.columns if c in daily.columns]), how="left")
    full.index = pd.DatetimeIndex(pd.to_datetime(full.index)).normalize()
    full = full.reindex(base_daily.index.union(full.index))
    score = base_daily["score"].reindex(full.index)
    scored = base_daily["scored"].reindex(full.index).astype("boolean").fillna(False).astype(bool)

    base, extra = stretches_from_report(report_dir)
    wins = [Window(pd.Timestamp(a), pd.Timestamp(b), "base") for a, b in base]
    wins += [Window(pd.Timestamp(a), pd.Timestamp(b), "dipping") for a, b in extra]
    for w in wins:
        w.peak = peak_day(score, w.start, w.end)
    if watch_pct is None:
        v5 = report_dir / "run_v5.json"
        watch_pct = 70.0
        if v5.exists():
            watch_pct = float(json.loads(v5.read_text()).get("watch_pct") or 70.0)
    watches = watch_starts(score, scored, watch_pct, wins)

    gym_days = None
    if gym_csv and Path(gym_csv).exists():
        g = load_gym(Path(gym_csv))
        gym_days = pd.DatetimeIndex(g.loc[g["status"].str.startswith("complet"), "date"]).normalize()
    travel = load_travel(Path(travel_csv)) if travel_csv and Path(travel_csv).exists() else None

    excl = flagged_mask(full.index, wins)
    cal = calibrate(full, wins, entries, n=n_random, seed=seed, score=score, eligible=scored.to_numpy(bool))
    thr = cal["threshold"]
    rows = []
    for w in wins:
        r = match_window(full, w, entries, thr, exclude=excl)
        r["confounders"] = confounder_context(w.start, gym_days, travel)
        rows.append(r)
    wrows = []
    for w in watches:
        r = match_window(full, w, entries, thr, exclude=excl)
        r["confounders"] = confounder_context(w.start, gym_days, travel)
        wrows.append(r)
    classes: dict = {}
    for r in wrows:
        if r["matches"]:
            k = r["matches"][0]["condition_class"]
            classes[k] = classes.get(k, 0) + 1
    by_id = {e["id"]: e for e in entries}
    cited = sorted({m["id"] for r in rows for m in r["matches"]})
    res = {"generated": dt.datetime.now().isoformat(timespec="seconds"), "n_entries": len(entries),
           "n_episodic": sum(1 for e in entries if e.get("episodic", True) and e.get("timescale", "acute") == "acute"), "calibration": cal,
           "stretches": rows, "watch": {"pct": watch_pct, "n": len(wrows), "matched": sum(1 for r in wrows if r["matches"]),
                                        "classes": classes, "rows": wrows},
           "entries_cited": [f"{by_id[i]['citation']['authors']} ({by_id[i]['citation']['year']}). "
                             f"{by_id[i]['citation']['title']} {by_id[i]['citation']['venue']}. "
                             f"doi:{by_id[i]['citation'].get('doi')} PMID {by_id[i]['citation'].get('pmid')}" for i in cited]}
    res["integrity"] = integ.to_dict(details=False)
    res["manifest"] = build_manifest("evidence-match", integ.file.get("sha256"),
                                     {"n_random": n_random, "seed": seed, "watch_pct": watch_pct, "tz": tz,
                                      "z0": Z0, "floor": DEFAULT_FLOOR, "baseline_nights": BASELINE_NIGHTS,
                                      "report_dir": Path(report_dir).name}, res["integrity"])
    out = Path(out_root) / f"evidence-match-{dt.datetime.now().strftime('%Y%m%d-%H%M')}"
    out.mkdir(parents=True, exist_ok=True)
    write_integrity(integ, out)
    (out / "matches.json").write_text(json.dumps(res, indent=1, default=str))
    (out / "summary.md").write_text(summarize(res))
    res["out_dir"] = str(out)
    return res
