"""End-to-end run: load export, build features, score detectors, evaluate, write report.

Personal research only. Not a medical device.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .detectors import CORE, RobustBaseline, build_detectors, directional_z
from .events import apply_budget, day_mask, evaluate, load_events
from .features import FEATURES, build_features
from .loader import load_export

NOTE = "Personal research only. Deviation from personal baseline; possible early-warning flags for personal review. Not a medical device."


def run(export_path: Path, out_dir: Path, tz: str = "America/Los_Angeles", episodes: Path | None = None,
        budget: float = 2.0, autoencoder: bool = True, n_perm: int = 300) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    export = load_export(Path(export_path))
    daily = build_features(export, tz)
    if daily.empty:
        raise SystemExit("No usable samples found in the export.")
    events = load_events(export.events, tz, episodes)
    illness = events[events["category"] == "illness"].reset_index(drop=True)
    confounders = events[events["category"] == "confounder"].reset_index(drop=True)

    index = daily.index
    event_days = day_mask(index, illness, before=7, after=7) if len(illness) else pd.Series(False, index=index)
    eligible = daily["watch_worn"].astype(bool)
    context = {"event_days": event_days}

    detectors, skipped = build_detectors(include_autoencoder=autoencoder)
    scores, flags = {}, {}
    for det in detectors:
        try:
            s = det.score(daily, context).reindex(index).astype(float)
        except Exception as exc:  # keep the run going; record the failure
            skipped[det.name] = f"failed: {exc.__class__.__name__}: {exc}"
            continue
        scores[det.name] = s
        flags[det.name], _ = apply_budget(s, eligible, budget)

    # Ensemble: robust baseline AND Isolation Forest both fire (within 1 day of each other).
    if "robust_baseline" in flags and "isolation_forest" in flags:
        a = flags["robust_baseline"].astype(int)
        b = flags["isolation_forest"].astype(int)
        # Both must fire on the same day or on neighbouring days.
        near_b = b.rolling(3, center=True, min_periods=1).max().astype(bool)
        near_a = a.rolling(3, center=True, min_periods=1).max().astype(bool)
        flags["ensemble_baseline_and_iforest"] = (a.astype(bool) & near_b) | (b.astype(bool) & near_a)
        scores["ensemble_baseline_and_iforest"] = pd.concat(
            [scores["robust_baseline"].rank(pct=True), scores["isolation_forest"].rank(pct=True)], axis=1).min(axis=1)

    metrics = {name: evaluate(f, illness, confounders, eligible, n_perm=n_perm) for name, f in flags.items()}

    # Daily table
    table = pd.DataFrame(index=index)
    for name in FEATURES:
        table[name] = daily[name]
    for name in FEATURES:
        table[f"miss_{name}"] = daily[f"miss_{name}"]
    table["watch_worn"] = daily["watch_worn"]
    z = directional_z(daily)
    for name in FEATURES:
        table[f"z_{name}"] = z[name].round(3)
    for name, s in scores.items():
        table[f"score_{name}"] = s.round(4)
    for name, f in flags.items():
        table[f"flag_{name}"] = f.astype(int)
    table["logged_illness"] = day_mask(index, illness).astype(int) if len(illness) else 0
    table["logged_confounder"] = day_mask(index, confounders).astype(int) if len(confounders) else 0
    table.index = table.index.date
    table.index.name = "day"
    table.to_csv(out_dir / "daily_scores.csv")

    events_out = events.copy()
    if not events_out.empty:
        events_out["start"] = events_out["start"].dt.date
        events_out["end"] = events_out["end"].dt.date
    events_out.to_csv(out_dir / "events_used.csv", index=False)

    per_event_rows = []
    for name, m in metrics.items():
        for pe in m["per_event"]:
            per_event_rows.append({"detector": name, **pe})
    pd.DataFrame(per_event_rows, columns=["detector", "event_start", "label", "hit", "lead_days"]).to_csv(
        out_dir / "event_alignment.csv", index=False)

    summary_rows = []
    for name, m in metrics.items():
        summary_rows.append({k: v for k, v in m.items() if k not in ("per_event", "onsets", "lead_days")} | {
            "detector": name, "lead_days": ";".join(str(x) for x in m["lead_days"])})
    pd.DataFrame(summary_rows).to_csv(out_dir / "detector_metrics.csv", index=False)

    _plots(out_dir, daily, scores, flags, illness, confounders)
    _markdown(out_dir, daily, events, illness, confounders, metrics, skipped, budget, tz)
    result = {
        "days": int(len(daily)),
        "illness_events": int(len(illness)),
        "confounder_events": int(len(confounders)),
        "detectors": {n: {k: m[k] for k in ("hits", "events", "lead_days", "false_alerts_unexplained",
                                            "false_alerts_explained_by_confounder", "false_alerts_per_month",
                                            "event_free_week_specificity", "permutation_p")}
                      for n, m in metrics.items()},
        "skipped": skipped,
        "summary": str(out_dir / "summary.md"),
    }
    (out_dir / "run.json").write_text(json.dumps(result, indent=2, default=str))
    return result


def _plots(out_dir, daily, scores, flags, illness, confounders):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = list(flags)
    fig, axes = plt.subplots(2, 1, figsize=(13, 8), sharex=True, constrained_layout=True)
    ax = axes[0]
    for col, label in (("resting_hr", "Resting HR"), ("night_hr", "Night HR")):
        ax.plot(daily.index, daily[col], lw=1, label=label)
    ax.set_ylabel("bpm")
    ax.legend(fontsize=8, loc="upper left")
    ax2 = axes[1]
    for i, name in enumerate(names):
        s = scores[name]
        r = s.rank(pct=True)
        ax2.plot(daily.index, r + i * 1.1, lw=0.8, color="gray")
        f = flags[name].astype(bool)
        ax2.scatter(daily.index[f], (r + i * 1.1)[f], s=12, color="crimson")
        ax2.text(daily.index[0], i * 1.1 + 0.5, name, fontsize=7, va="center")
    ax2.set_yticks([])
    ax2.set_ylabel("detector scores (rank) and flags")
    for a in axes:
        for _, ev in illness.iterrows():
            a.axvspan(ev["start"], ev["end"] + pd.Timedelta(days=1), color="orange", alpha=0.25)
        for _, ev in confounders.iterrows():
            a.axvline(ev["start"], color="purple", ls=":", lw=1)
    fig.suptitle("Personal baseline deviations — " + NOTE, fontsize=9)
    fig.savefig(out_dir / "timeline.png", dpi=110)
    plt.close(fig)

    z = directional_z(daily)[CORE]
    fig, ax = plt.subplots(figsize=(13, 4.5), constrained_layout=True)
    im = ax.imshow(z.T.to_numpy(dtype=float), aspect="auto", cmap="coolwarm", vmin=-4, vmax=4,
                   extent=[0, len(z), len(CORE) - 0.5, -0.5], interpolation="nearest")
    ax.set_yticks(range(len(CORE)))
    ax.set_yticklabels(CORE, fontsize=8)
    ticks = np.linspace(0, len(z) - 1, min(12, len(z))).astype(int)
    ax.set_xticks(ticks)
    ax.set_xticklabels([z.index[t].date().isoformat() for t in ticks], rotation=45, fontsize=7)
    fig.colorbar(im, ax=ax, label="directional robust z")
    ax.set_title("Deviation from personal baseline (positive = illness-like direction)", fontsize=9)
    fig.savefig(out_dir / "zscore_heatmap.png", dpi=110)
    plt.close(fig)


def _fmt(v, digits=2):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{digits}f}"
    return str(v)


def _markdown(out_dir, daily, events, illness, confounders, metrics, skipped, budget, tz):
    lines = ["# Personal vitals deviation report", "", NOTE, "",
             f"- Days covered: {len(daily)} ({daily.index.min().date()} to {daily.index.max().date()}, timezone {tz})",
             f"- Days with watch worn: {int(daily['watch_worn'].sum())}",
             f"- Logged illness/symptom events: {len(illness)}; confounder events (alcohol, travel, vaccine, hard workout, poor sleep): {len(confounders)}",
             f"- Alert budget: about {budget:g} alerts per 30 days per detector", "",
             "## Coverage (share of days present)", ""]
    for name in FEATURES:
        lines.append(f"- {name}: {100 * (1 - daily[f'miss_{name}'].mean()):.0f}%")
    lines += ["", "## Detectors at the shared alert budget", "",
              "Hit = an alert onset within 7 days before to 1 day after a logged illness/symptom start. Lead days are positive when the alert came first.", "",
              "| detector | hits | lead days | median lead | false alerts (unexplained) | explained by confounder | false alerts/month | event-free week specificity | permutation p |",
              "|---|---|---|---|---|---|---|---|---|"]
    for name, m in metrics.items():
        lines.append(
            f"| {name} | {m['hits']}/{m['events']} | {', '.join(str(x) for x in m['lead_days']) or '-'} | "
            f"{_fmt(m['median_lead_days'], 1)} | {m['false_alerts_unexplained']} | {m['false_alerts_explained_by_confounder']} | "
            f"{_fmt(m['false_alerts_per_month'])} | {_fmt(m['event_free_week_specificity'])} | {_fmt(m['permutation_p'], 3)} |")
    if skipped:
        lines += ["", "## Skipped detectors", ""] + [f"- {k}: {v}" for k, v in skipped.items()]
    recent = daily.index[-14:]
    ens = None
    lines += ["", "## Recent deviations (last 14 days, aggregate)", ""]
    z = directional_z(daily)
    for name in CORE:
        vals = z.loc[recent, name].dropna()
        if len(vals):
            lines.append(f"- {name}: max directional z {_fmt(float(vals.max()))}, days beyond 2.5 MAD: {int((vals > 2.5).sum())}")
    lines += ["", "Files: daily_scores.csv, detector_metrics.csv, event_alignment.csv, events_used.csv, timeline.png, zscore_heatmap.png.", ""]
    (out_dir / "summary.md").write_text("\n".join(lines))
