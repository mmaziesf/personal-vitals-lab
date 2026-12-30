"""CLI for the evidence layer: python -m analysis.evidence <command>.

Commands:
  app-report   compact JSON for the iPhone Insights screen (no daily values or raw samples)
  library      regenerate the bundled research library (Apps/iOS/Resources/evidence.json)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analysis.evidence", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    ar = sub.add_parser("app-report", help="Write the Insights JSON for the iPhone app (0600, stays on your devices)")
    ar.add_argument("--match-dir", required=True, type=Path, help="evidence-match-<ts>/ folder with matches.json")
    ar.add_argument("--out", required=True, type=Path, help="Output .json (written with mode 0600)")
    ar.add_argument("--detector-report", type=Path, default=None,
                    help="Optional v4 report folder (run_v4.json) for the detector settings")
    ar.add_argument("--trend-dir", type=Path, default=None, help="Optional slow-trend-<ts>/ folder with trends.json")
    lb = sub.add_parser("library", help="Regenerate Apps/iOS/Resources/evidence.json from evidence.yaml")
    lb.add_argument("--check", action="store_true", help="Exit 1 if the bundled copy is out of date")
    lb.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.command == "library":
        from .library import BUNDLED_PATH, is_in_sync, write_library

        path = args.out or BUNDLED_PATH
        if args.check:
            ok = is_in_sync(path)
            print(f"library: {path} {'in sync' if ok else 'OUT OF DATE - run python -m analysis.evidence library'}")
            return 0 if ok else 1
        lib = write_library(path)
        print(f"library: {len(lib['entries'])} entries, last updated {lib['last_updated']}; out {path}")
        return 0
    if args.command == "app-report":
        from .app_report import validate, write_app_report

        rep = write_app_report(args.match_dir, args.out, args.detector_report, args.trend_dir)
        errs = validate(rep)
        if errs:
            print("app-report: schema errors: " + "; ".join(errs[:5]), file=sys.stderr)
            return 1
        matched = sum(1 for s in rep["stretches"] if s["top_match"])
        print(f"app-report: {len(rep['stretches'])} stretches, {matched} with a research resemblance; "
              f"threshold {rep['matching']['threshold']}; slow-trend episodes "
              f"{len((rep.get('slow_trends') or {}).get('episodes', []))}; out {args.out} (0600)")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
