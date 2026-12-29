"""CLI: python -m analysis.anomaly run --export <zip or dir> --out <dir>"""

from __future__ import annotations

import argparse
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
    args = parser.parse_args(argv)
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
