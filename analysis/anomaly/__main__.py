"""CLI: python -m analysis.anomaly run|v2 --export <zip or dir> --out <dir>"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .pipeline import run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analysis.anomaly",
                                     description="Personal-baseline deviation analysis. Personal research only; not a medical device.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="Analyze an export and write a report folder")
    p.add_argument("--export", required=True, type=Path, help="Export zip or directory from the iPhone app")
    p.add_argument("--out", required=True, type=Path, help="Report output folder")
    p.add_argument("--timezone", default="America/Los_Angeles", help="IANA timezone for day boundaries")
    p.add_argument("--episodes", type=Path, default=None,
                   help="Optional CSV with columns start_date,end_date,type,note for remembered past episodes")
    p.add_argument("--budget", type=float, default=2.0, help="Alert budget per 30 days (default 2)")
    p.add_argument("--no-autoencoder", action="store_true", help="Skip the torch autoencoder")
    p.add_argument("--permutations", type=int, default=300)
    p.add_argument("--quiet", action="store_true", help="Print only the summary path")
    q = sub.add_parser("v2", help="v2: percentile scoring, injection model selection, stability, Chronos, report")
    q.add_argument("--export", required=True, type=Path)
    q.add_argument("--out", required=True, type=Path)
    q.add_argument("--timezone", default="America/Los_Angeles")
    q.add_argument("--episodes", type=Path, default=None,
                   help="Optional CSV start_date,end_date,type,note of recalled episodes (check only until 5+)")
    q.add_argument("--budget", type=float, default=2.0, help="Alert onsets per 30 scored nights (default 2)")
    q.add_argument("--injections", type=int, default=400, help="Injections per k and variant (default 400)")
    q.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    q.add_argument("--chronos", default="tiny,small", help="Chronos-Bolt sizes, comma separated, or 'none'")
    q.add_argument("--no-stability", action="store_true")
    q.add_argument("--era-b-start", default=None, help="Override the detected Era B start (YYYY-MM-DD)")
    q.add_argument("--quiet", action="store_true")
    w = sub.add_parser("v3", help="v3: alert shaping grid (hysteresis, baseline freeze, max length, merge) and re-selection")
    w.add_argument("--export", required=True, type=Path)
    w.add_argument("--out", required=True, type=Path)
    w.add_argument("--timezone", default="America/Los_Angeles")
    w.add_argument("--episodes", type=Path, default=None)
    w.add_argument("--injections", type=int, default=300)
    w.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    w.add_argument("--no-stability", action="store_true")
    w.add_argument("--no-refit", action="store_true", help="Reuse real-data iForest models for injections")
    w.add_argument("--refit-check", type=int, default=50)
    w.add_argument("--era-b-start", default=None)
    v4 = sub.add_parser("v4", help="v4: rhythm channels (HRV cosinor, dipping, SRI, rest-activity) at a matched flag budget")
    v4.add_argument("--export", type=Path, required=True)
    v4.add_argument("--out", type=Path, required=True)
    v4.add_argument("--timezone", default="America/Los_Angeles")
    v4.add_argument("--episodes", type=Path, default=None)
    v4.add_argument("--injections", type=int, default=300)
    v4.add_argument("--slow-injections", type=int, default=200)
    v4.add_argument("--jobs", type=int, default=1)
    v4.add_argument("--no-iforest", action="store_true")
    v4.add_argument("--no-stability", action="store_true")
    v4.add_argument("--era-b-start", default=None)
    v5 = sub.add_parser("v5", help="v5: lead-time pass (observed-night 5-day window, fast path, early watch)")
    v5.add_argument("--export", type=Path, required=True)
    v5.add_argument("--out", type=Path, required=True)
    v5.add_argument("--timezone", default="America/Los_Angeles")
    v5.add_argument("--episodes", type=Path, default=None)
    v5.add_argument("--injections", type=int, default=300)
    v5.add_argument("--slow-injections", type=int, default=200)
    v5.add_argument("--jobs", type=int, default=1)
    v5.add_argument("--no-stability", action="store_true")
    v5.add_argument("--era-b-start", default=None)
    iv = sub.add_parser("inventory", help="Aggregate data inventory and rhythm-channel coverage (no raw rows)")
    iv.add_argument("--export", required=True, type=Path)
    iv.add_argument("--out", required=True, type=Path)
    iv.add_argument("--timezone", default="America/Los_Angeles")
    cf = sub.add_parser("confounders", help="Gym/travel events vs anomaly flags: stretch overlap, event-aligned effects, flag rates")
    cf.add_argument("--export", required=True, type=Path)
    cf.add_argument("--report", required=True, type=Path, help="v4 report folder with daily_scores_v4.csv")
    cf.add_argument("--gym", required=True, type=Path, help="CSV date,time,type,status")
    cf.add_argument("--travel", type=Path, default=None, help="Optional CSV departure,return,destination,days_away,tz_shift_h")
    cf.add_argument("--out", required=True, type=Path)
    cf.add_argument("--permutations", type=int, default=1000)
    cf.add_argument("--timezone", default="America/Los_Angeles")
    em = sub.add_parser("evidence-match", help="Research pattern match: flagged stretches vs evidence.yaml (resemblance, not diagnosis)")
    em.add_argument("--export", required=True, type=Path)
    em.add_argument("--report", required=True, type=Path, help="v4 report folder (run_v4.json, daily_scores_v4.csv)")
    em.add_argument("--gym", type=Path, default=None, help="Optional CSV date,time,type,status")
    em.add_argument("--travel", type=Path, default=None, help="Optional CSV departure,return,destination,...")
    em.add_argument("--out-root", required=True, type=Path, help="Folder that gets evidence-match-<ts>/")
    em.add_argument("--random-windows", type=int, default=200)
    em.add_argument("--watch-pct", type=float, default=None)
    em.add_argument("--timezone", default="America/Los_Angeles")
    ig = sub.add_parser("integrity", help="Data-integrity checks; exit 3 on FAIL (run before any scoring)")
    ig.add_argument("--export", required=True, type=Path)
    ig.add_argument("--travel", type=Path, default=None)
    ig.add_argument("--expected-sha256", default=None)
    ig.add_argument("--out-root", required=True, type=Path, help="Folder that gets integrity-<ts>/")
    ig.add_argument("--timezone", default="America/Los_Angeles")
    st = sub.add_parser("slow-trend", help="Weeks-to-months drifts vs chronic evidence entries (resemblance, not diagnosis)")
    st.add_argument("--export", required=True, type=Path)
    st.add_argument("--gym", type=Path, default=None)
    st.add_argument("--travel", type=Path, default=None)
    st.add_argument("--out-root", required=True, type=Path, help="Folder that gets slow-trend-<ts>/")
    st.add_argument("--random-windows", type=int, default=200)
    st.add_argument("--timezone", default="America/Los_Angeles")
    args = parser.parse_args(argv)
    from .integrity import IntegrityError
    try:
        return _dispatch(args)
    except IntegrityError as err:
        print(f"STOPPED: {err}", file=sys.stderr)
        return 3


def _dispatch(args) -> int:
    if args.command == "integrity":
        import datetime as _dt

        from .integrity import run_integrity, write_integrity
        res, _, _ = run_integrity(args.export, travel_csv=args.travel, expected_sha=args.expected_sha256,
                                  tz=args.timezone)
        p = write_integrity(res, args.out_root / f"integrity-{_dt.datetime.now():%Y%m%d-%H%M}")
        print(res.line() + f"; out {p}")
        return 3 if res.status == "fail" else 0
    if args.command == "slow-trend":
        from analysis.evidence.trends import run_slow_trend_cli

        res = run_slow_trend_cli(args.export, args.out_root, gym_csv=args.gym, travel_csv=args.travel,
                                 tz=args.timezone, n_random=args.random_windows)
        cal = res["calibration"]
        cur = [r for r in res["current"] if r["matched"]]
        print(f"slow-trend: threshold {res['threshold']} false-match {cal['false_match_rate']} on {cal['n']}; "
              f"episodes {len(res['episodes'])}; current windows matched {len(cur)}/{len(res['current'])}; "
              f"out {res['out_dir']}")
        return 0
    if args.command == "evidence-match":
        from analysis.evidence.matcher import run_evidence_match

        res = run_evidence_match(args.export, args.report, args.out_root, gym_csv=args.gym, travel_csv=args.travel,
                                 tz=args.timezone, n_random=args.random_windows, watch_pct=args.watch_pct)
        cal = res["calibration"]
        print(f"evidence-match: {len(res['stretches'])} stretches, "
              f"{sum(1 for r in res['stretches'] if r['matches'])} matched; threshold {cal['threshold']}; "
              f"false-match {cal['false_match_rate']} on {cal['n']} random windows; out {res['out_dir']}")
        return 0
    if args.command == "confounders":
        from .confounders import run_confounders, summarize

        res = run_confounders(args.export, args.report, args.gym, args.out, travel_csv=args.travel,
                              n_perm=args.permutations, tz=args.timezone)
        print(summarize(res))
        return 0
    if args.command == "inventory":
        import json

        from .features import build_features
        from .inventory import inventory
        from .loader import load_export
        from .rhythm import build_rhythm
        from .scoring import era_b_start

        res = inventory(args.export, args.timezone)
        ex = load_export(args.export)
        daily = build_features(ex, args.timezone)
        rh = build_rhythm(ex, daily, args.timezone)
        b = era_b_start(daily)
        res["rhythm_coverage"] = {c: {"era_a": float(rh.loc[rh.index < b, c].notna().mean()),
                                      "era_b": float(rh.loc[rh.index >= b, c].notna().mean())} for c in rh.columns}
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(res, indent=2, default=str))
        print(json.dumps({k: v for k, v in res.items() if k != "types"}, default=str))
        print("TYPES " + json.dumps({k: [v.get("n"), v.get("days"), v.get("first"), v.get("last")] for k, v in res["types"].items()}))
        return 0
    if args.command == "v5":
        from .pipeline_v5 import run_v5

        res = run_v5(args.export, args.out, tz=args.timezone, episodes_csv=args.episodes, n_inj=args.injections,
                     n_slow=args.slow_injections, jobs=args.jobs, stability=not args.no_stability, era_b=args.era_b_start)
        print(f"recommended: {res['recommended_shape']}  watch pct: {res['watch_pct']}")
        print(f"timings: {res['timings']}")
        print(f"PASS v5 summary: {res['summary']}")
        return 0
    if args.command == "v4":
        from .pipeline_v4 import run_v4

        res = run_v4(args.export, args.out, tz=args.timezone, episodes_csv=args.episodes, n_inj=args.injections,
                     n_slow=args.slow_injections, jobs=args.jobs, iforest=not args.no_iforest,
                     stability=not args.no_stability, era_b=args.era_b_start)
        print(f"selected: {res['selected']}  target flag share: {res['target_flag_share']:.3f}")
        print(f"timings: {res['timings']}")
        print(f"PASS v4 summary: {res['summary']}")
        return 0
    if args.command == "v3":
        from .pipeline_v3 import run_v3

        res = run_v3(args.export, args.out, tz=args.timezone, episodes_csv=args.episodes, n_inj=args.injections,
                     jobs=args.jobs, stability=not args.no_stability, refit=not args.no_refit,
                     refit_check=args.refit_check, era_b=args.era_b_start)
        print(f"winner: {res['winner']}  meeting constraints: {res['n_meeting_constraints']}/{res['n_settings']}")
        print(f"timings: {res['timings']}")
        print(f"PASS v3 summary: {res['summary']}")
        return 0
    if args.command == "v2":
        from .pipeline_v2 import run_v2

        sizes = [] if args.chronos.strip().lower() == "none" else [s.strip() for s in args.chronos.split(",") if s.strip()]
        res = run_v2(args.export, args.out, tz=args.timezone, episodes=args.episodes, budget=args.budget,
                     n_inj=args.injections, jobs=args.jobs, chronos_sizes=sizes, stability=not args.no_stability,
                     era_b=args.era_b_start)
        if not args.quiet:
            for d, t in res["detectors"].items():
                print(f"{d}: MDE {t['mde']} hit@k2 {t['hit_k2']:.2f} alerts/30 {t['real_alerts_per_30']:.2f} "
                      f"jaccard {t['jaccard']:.2f} rejected {t['rejected']}")
            print(f"winner: {res['winner']} ({res['winner_why']})")
            print(f"timings: {res['timings']}")
            for n in res["notes"]:
                print(f"note: {n}")
        print(f"PASS v2 summary: {res['summary']}")
        return 0
    result = run(args.export, args.out, tz=args.timezone, episodes=args.episodes, budget=args.budget,
                 autoencoder=not args.no_autoencoder, n_perm=args.permutations)
    if args.quiet:
        print(result["summary"])
    else:
        print(f"days: {result['days']}  illness events: {result['illness_events']}  confounders: {result['confounder_events']}")
        for name, m in result["detectors"].items():
            print(f"{name}: hits {m['hits']}/{m['events']}, lead days {m['lead_days']}, "
                  f"false alerts {m['false_alerts_unexplained']} unexplained / {m['false_alerts_explained_by_confounder']} confounder")
        for name, why in result["skipped"].items():
            print(f"skipped {name}: {why}")
        print(f"summary: {result['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
