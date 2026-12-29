"""Logged events, confounders, supplementary episodes, alert budgets and evaluation.

Evaluation is event-level: a hit is an alert onset within -7..+1 days of an event start.
Results are counts (e.g. 2/3) and lead days, not AUC. Personal research only.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ILLNESS_KINDS = {"illness", "symptom"}
CONFOUNDER_WORDS = {
    "alcohol": ["alcohol", "drink", "wine", "beer", "cocktail"],
    "travel": ["travel", "flight", "jet lag", "jetlag", "trip"],
    "vaccine": ["vaccine", "vaccin", "shot", "booster", "immuniz"],
    "hard_workout": ["hard workout", "hard training", "race", "marathon", "intense", "heavy workout", "hard exercise"],
    "poor_sleep": ["poor sleep", "bad sleep", "insomnia", "sleep deprivation", "no sleep", "short sleep"],
}
ILLNESS_WORDS = ["illness", "sick", "ill", "fever", "cold", "flu", "covid", "infection", "symptom"]


def classify(kind: str, text: str) -> tuple[str, str]:
    """Return (category, label): category is 'illness', 'confounder' or 'other'."""
    kind = (kind or "").strip().lower()
    blob = f"{kind} {text or ''}".lower()
    for label, words in CONFOUNDER_WORDS.items():
        if any(w in blob for w in words):
            return "confounder", label
    if kind in ILLNESS_KINDS or any(w in blob for w in ILLNESS_WORDS):
        return "illness", kind or "illness"
    return "other", kind or "note"


def _local_day(series: pd.Series, tz: str) -> pd.Series:
    return pd.to_datetime(series, utc=True, errors="coerce").dt.tz_convert(tz).dt.tz_localize(None).dt.normalize()


def load_events(events: pd.DataFrame, tz: str, episodes_csv: Path | None = None) -> pd.DataFrame:
    """Combine user_events.csv and optional --episodes CSV into start,end,category,label,source."""
    rows = []
    if events is not None and not events.empty and "started_at" in events.columns:
        starts = _local_day(events["started_at"], tz)
        ends = _local_day(events["ended_at"], tz) if "ended_at" in events.columns else starts
        for i, row in events.iterrows():
            if pd.isna(starts.loc[i]):
                continue
            text = " ".join(str(row.get(c, "")) for c in ("title", "notes"))
            cat, label = classify(str(row.get("kind", "")), text)
            end = ends.loc[i] if pd.notna(ends.loc[i]) else starts.loc[i]
            rows.append({"start": starts.loc[i], "end": max(end, starts.loc[i]), "category": cat,
                         "label": label, "source": "user_events"})
    if episodes_csv is not None:
        extra = pd.read_csv(episodes_csv)
        missing = {"start_date", "end_date", "type"} - set(extra.columns)
        if missing:
            raise ValueError(f"--episodes CSV is missing columns: {sorted(missing)}")
        for _, row in extra.iterrows():
            start = pd.to_datetime(row["start_date"], errors="coerce")
            if pd.isna(start):
                continue
            end = pd.to_datetime(row.get("end_date"), errors="coerce")
            end = start if pd.isna(end) else end
            note = str(row.get("note", ""))
            cat, label = classify(str(row["type"]), note)
            if str(row["type"]).strip().lower() in CONFOUNDER_WORDS:
                cat, label = "confounder", str(row["type"]).strip().lower()
            rows.append({"start": start.normalize(), "end": max(end.normalize(), start.normalize()),
                         "category": cat, "label": label, "source": "episodes_csv"})
    frame = pd.DataFrame(rows, columns=["start", "end", "category", "label", "source"])
    return frame.sort_values("start").reset_index(drop=True)


def day_mask(index: pd.DatetimeIndex, spans: pd.DataFrame, before: int = 0, after: int = 0) -> pd.Series:
    mask = pd.Series(False, index=index)
    for _, row in spans.iterrows():
        lo = row["start"] - pd.Timedelta(days=before)
        hi = row["end"] + pd.Timedelta(days=after)
        mask |= (index >= lo) & (index <= hi)
    return mask


def alert_onsets(flags: pd.Series, merge_gap: int = 0) -> pd.DatetimeIndex:
    """First day of each run of flagged days; runs separated by <= merge_gap days merge."""
    f = flags.fillna(False).astype(bool).to_numpy()
    idx = flags.index
    onsets = []
    last_flag = -10**6
    for i, v in enumerate(f):
        if v:
            if i - last_flag > merge_gap + 1:
                onsets.append(idx[i])
            last_flag = i
        elif i - last_flag > merge_gap and last_flag >= 0:
            pass
    return pd.DatetimeIndex(onsets)


def apply_budget(score: pd.Series, eligible: pd.Series, budget_per_month: float = 2.0,
                 warmup: int = 60, refractory: int = 6, alert_len: int = 3) -> tuple[pd.Series, float]:
    """Causal alert rule at a shared budget.

    Day t starts an alert if its score exceeds the (1 - q_t) quantile of earlier scores and no
    alert started in the previous ``refractory`` days. q_t adapts from past alert counts so the
    long-run onset rate stays near ``budget_per_month`` per 30 days, for every detector alike.
    An alert marks ``alert_len`` days. Returns daily flags and the final quantile.
    """
    target = budget_per_month / 30.4
    s = score.astype(float).to_numpy()
    n = len(s)
    flags = np.zeros(n, dtype=bool)
    onsets: list[int] = []
    q = target
    for t in range(n):
        if t < warmup or not np.isfinite(s[t]) or not bool(eligible.iloc[t]):
            continue
        past = s[warmup // 2: t]
        past = past[np.isfinite(past)]
        if len(past) < 20:
            continue
        observed = sum(1 for o in onsets if o >= warmup) / max(t - warmup, 1)
        # Too many past alerts -> stricter; too few -> looser (bounded).
        ratio = (observed + 0.5 * target) / (1.5 * target)
        # Never loosen beyond the budget itself; only tighten when past alerts ran high.
        q_t = float(np.clip(target / max(ratio, 1.0) ** 2, target / 4, target))
        q = q_t
        thr = np.quantile(past, 1 - q_t)
        if s[t] > thr and s[t] > np.median(past):
            onsets.append(t)
            flags[t: t + alert_len] = True
    return pd.Series(flags, index=score.index), q


def evaluate(flags: pd.Series, illness: pd.DataFrame, confounders: pd.DataFrame, eligible: pd.Series,
             before: int = 7, after: int = 1, n_perm: int = 500, seed: int = 0) -> dict:
    """Event-level metrics for one detector's flags."""
    index = flags.index
    onsets = alert_onsets(flags)
    hits, leads, per_event = 0, [], []
    flagged = flags.fillna(False).astype(bool)
    onset_set = set(onsets)
    for _, ev in illness.iterrows():
        lo, hi = ev["start"] - pd.Timedelta(days=before), ev["start"] + pd.Timedelta(days=after)
        # A hit needs an alert that starts inside the window, or an alert day inside the
        # window that continues a run begun earlier. Lead is measured from the first such day
        # inside the window, so an unrelated earlier alert cannot inflate the lead.
        starts = [o for o in onsets if lo <= o <= hi]
        hit = bool(starts)
        lead = None
        if hit:
            first = min(starts)
            lead = int((ev["start"] - first).days)
            hits += 1
            leads.append(lead)
        per_event.append({"event_start": ev["start"].date().isoformat(), "label": ev["label"],
                          "hit": bool(hit), "lead_days": lead})

    near_illness = day_mask(index, illness, before=before, after=7) if len(illness) else pd.Series(False, index=index)
    near_conf = day_mask(index, confounders, before=1, after=2) if len(confounders) else pd.Series(False, index=index)
    eval_days = eligible.copy()
    eval_days.iloc[:60] = False
    explained = unexplained = 0
    for o in onsets:
        if not bool(eval_days.get(o, False)) or bool(near_illness.get(o, False)):
            continue
        if bool(near_conf.get(o, False)):
            explained += 1
        else:
            unexplained += 1
    free_days = int((eval_days & ~near_illness).sum())
    months = max(free_days / 30.4, 1e-9)

    # Specificity on event-free weeks: share of 7-day blocks with no illness/confounder and no alert.
    weeks_total = weeks_clean = 0
    days = index[eval_days.to_numpy()]
    if len(days):
        start = days.min()
        block = ((index - start).days // 7)
        for b in np.unique(block[eval_days.to_numpy()]):
            sel = (block == b) & eval_days.to_numpy()
            if sel.sum() < 5:
                continue
            if near_illness.to_numpy()[sel].any() or near_conf.to_numpy()[sel].any():
                continue
            weeks_total += 1
            if not flags.to_numpy(dtype=bool)[sel].any():
                weeks_clean += 1

    # Permutation test: random event dates on eligible days, same count as illness events.
    p_value = None
    if len(illness) and len(onsets):
        rng = np.random.default_rng(seed)
        pool = index[(eval_days | near_illness).to_numpy()]
        observed = hits / len(illness)
        if len(pool) > len(illness):
            ge = 0
            for _ in range(n_perm):
                fake = rng.choice(len(pool), size=len(illness), replace=False)
                h = 0
                for k in fake:
                    d = pool[k]
                    if any(d - pd.Timedelta(days=before) <= o <= d + pd.Timedelta(days=after) for o in onsets):
                        h += 1
                ge += (h / len(illness)) >= observed
            p_value = (ge + 1) / (n_perm + 1)

    return {
        "events": int(len(illness)),
        "hits": int(hits),
        "hit_rate": (hits / len(illness)) if len(illness) else None,
        "lead_days": leads,
        "median_lead_days": float(np.median(leads)) if leads else None,
        "lead_ge_1": int(sum(1 for l in leads if l >= 1)),
        "alerts": int(len(onsets)),
        "false_alerts_unexplained": int(unexplained),
        "false_alerts_explained_by_confounder": int(explained),
        "false_alerts_per_month": unexplained / months,
        "event_free_weeks": weeks_total,
        "event_free_week_specificity": (weeks_clean / weeks_total) if weeks_total else None,
        "permutation_p": p_value,
        "per_event": per_event,
        "onsets": [o.date().isoformat() for o in onsets],
    }
