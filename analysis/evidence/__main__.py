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
    au = sub.add_parser("audit", help="L1 PubMed, L2 source numbers, L3 Grok review, L4 deterministic + matcher checks")
    au.add_argument("--no-grok", action="store_true", help="Skip new Grok calls (cached verdicts still count)")
    au.add_argument("--refresh-sources", action="store_true")
    au.add_argument("--model", default=None)
    au.add_argument("--code-review", default=None, metavar="BASE",
                    help="Instead: ask Grok to review the matcher/slow-trend code diff since BASE (public code only)")
    lb = sub.add_parser("library", help="Regenerate Apps/iOS/Resources/evidence.json from evidence.yaml")
    lb.add_argument("--check", action="store_true", help="Exit 1 if the bundled copy is out of date")
    lb.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.command == "audit":
        import datetime as _dt
        import json as _json
        import subprocess

        from . import audit as A
        model = args.model or A.GROK_MODEL
        if args.code_review:
            files = ["analysis/evidence/matcher.py", "analysis/evidence/trends.py", "analysis/anomaly/integrity.py"]
            diff = subprocess.run(["git", "diff", args.code_review, "--", *files], capture_output=True, text=True,
                                  cwd=A.HERE.parents[1]).stdout
            full = (A.HERE / "trends.py").read_text()
            v = A.grok_code_review("DIFF:\n" + diff + "\n\nFULL trends.py:\n" + full, model)
            A.AUDIT_DIR.mkdir(parents=True, exist_ok=True)
            p = A.AUDIT_DIR / f"code-review-{_dt.date.today().isoformat()}.json"
            p.write_text(_json.dumps(v, indent=1) + "\n")
            print(f"code review: {len(v.get('issues', []))} issues; out {p}")
            return 0
        res = A.run_audit(grok=not args.no_grok, refresh_sources=args.refresh_sources, model=model,
                          log=lambda *_: None)
        c = res["counts"]
        print("audit: " + ", ".join(f"{k.upper()} {v['pass']} pass / {v['fail']} fail" for k, v in c.items())
              + f"; verified {res['verified']}; needs_review {len(res['needs_review'])}; bundle in sync {res['bundle_in_sync']}; "
              f"matcher checks {'pass' if res['matcher_checks']['pass'] else 'FAIL'}")
        for i in res["needs_review"]:
            print("  needs_review", i, "|", "; ".join(_json.loads(A.VERIFICATION_PATH.read_text())["entries"][i].get("reasons", [])[:3]))
        return 0 if res["matcher_checks"]["pass"] and res["bundle_in_sync"] else 1
    if args.command == "library":
        from .library import BUNDLED_PATH, is_in_sync, write_library

        path = args.out or BUNDLED_PATH
        if args.check:
            from .library import unverified_in_bundle
            ok = is_in_sync(path)
            bad = unverified_in_bundle(path)
            print(f"library: {path} {'in sync' if ok else 'OUT OF DATE - run python -m analysis.evidence library'}; "
                  f"unverified entries in bundle: {len(bad)}" + (f" ({', '.join(bad[:5])})" if bad else ""))
            return 0 if ok and not bad else 1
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
