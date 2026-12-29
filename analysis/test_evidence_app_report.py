"""Tests for the iPhone app report (SYNTHETIC data only; no personal data, no network)."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis.evidence import app_report  # noqa: E402
from analysis.evidence.__main__ import main as evidence_main  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "analysis" / "evidence" / "fixtures" / "app_report_synthetic.json"
SWIFT_TEST = ROOT / "Tests" / "VitalsCoreTests" / "LabReportTests.swift"
NOW = dt.datetime(2030, 3, 1, 12, 0, tzinfo=dt.timezone.utc)


def synthetic_matches() -> dict:
    sig = lambda n, d, z: {"signal": n, "direction": d, "z": z, "native": 1.234, "phase": "start", "agreement": 0.9}
    match = {"id": "mason2022_tempredict", "condition_class": "covid19", "grade": "A", "similarity": 0.781,
             "duration_ok": True, "phase": "start",
             "signals": [sig("wrist_temp", "up", 2.4), sig("night_hr", "up", 1.9), sig("hrv_sdnn_night", "down", -1.1),
                         sig("steps", "down", 0.3)],
             "missing": ["resp_rate_night"], "agree": ["wrist_temp", "night_hr", "hrv_sdnn_night"], "disagree": ["steps"],
             "text": "x", "doi": "10.1038/s41598-022-07314-0", "pmid": "35236896", "citation": "x"}
    stretch = lambda s, e, n, kind, matches, best, gym: {
        "start": s, "end": e, "kind": kind, "nights": n, "peak": s, "baseline_signals": ["night_hr"],
        "observed_signals": ["night_hr"], "missing_signals": ["spo2_night_median"],
        "deltas": {"pre": {"night_hr": {"z": 1.5, "native": 3.25}}}, "best_similarity": best, "matches": matches,
        "result": "match" if matches else "no strong match", "runner_up": [],
        "confounders": {"gym_last_2d": gym, "travel_day": False, "away": None}}
    return {"generated": "2030-03-01T04:00:00", "n_entries": 26, "n_episodic": 22,
            "calibration": {"n": 200, "threshold": 0.724, "quantile": 0.95, "floor": 0.5, "false_match_rate": 0.05,
                            "false_match_rate_at_floor": 0.28, "null_median": 0.4, "null_p95": 0.724},
            "stretches": [stretch("2030-02-10", "2030-02-16", 7, "base", [match], 0.781, False),
                          stretch("2030-02-20", "2030-02-21", 2, "dipping", [], 0.41, True)],
            "watch": {"pct": 70.0, "n": 5, "matched": 1, "classes": {"alcohol": 1},
                      "rows": [{"start": "2030-02-06", "end": "2030-02-06", "matches": [{"condition_class": "alcohol"}]},
                               {"start": "2030-01-01", "end": "2030-01-01", "matches": []}]},
            "entries_cited": []}


def build() -> dict:
    return app_report.build_app_report(synthetic_matches(), {"operating_point": "kofn_k2|p91|x0.5|L10|W30",
                                                             "scored_nights": 400}, now=NOW)


class AppReportTests(unittest.TestCase):
    def test_validates_against_schema(self):
        self.assertEqual(app_report.validate(build()), [])

    def test_schema_rejects_extra_keys_and_bad_version(self):
        rep = build()
        rep["stretches"][0]["daily_values"] = [1, 2, 3]
        rep["schema_version"] = 2
        errs = app_report.validate(rep)
        self.assertTrue(any("daily_values" in e for e in errs))
        self.assertTrue(any("schema_version" in e for e in errs))

    def test_no_values_or_raw_samples_leak(self):
        text = json.dumps(build())
        for key in ('"z"', '"native"', '"deltas"', '"baseline_signals"', '"runner_up"', '"peak"', '"rows"'):
            self.assertNotIn(key, text)
        self.assertNotIn("3.25", text)
        self.assertNotIn("1.234", text)

    def test_content(self):
        rep = build()
        a, b = rep["stretches"]
        self.assertEqual(rep["generated_at"], "2030-03-01T12:00:00Z")
        self.assertEqual(a["result"], "match")
        tm = a["top_match"]
        self.assertTrue(tm["label_plain"].startswith("A pattern seen before COVID-19 symptoms (Mason 2022)"))
        self.assertEqual([s["observed"] for s in tm["agreeing"]], ["up", "up", "down"])
        self.assertEqual(tm["disagreeing"][0]["observed"], "flat")
        self.assertEqual(tm["citation"]["url"], "https://doi.org/10.1038/s41598-022-07314-0")
        self.assertEqual(tm["citation"]["n"], 63153)
        self.assertEqual(a["watch_tier_before"], {"starts_7d_before": 1, "matched_classes": ["alcohol"]})
        self.assertIsNone(b["top_match"])
        self.assertEqual(b["result"], "no_strong_match")
        self.assertTrue(b["confounders"]["gym_last_2d"])
        self.assertEqual(rep["detector"]["entry_percentile"], 91.0)
        self.assertEqual(rep["detector"]["baseline_nights"], 30)
        self.assertIn("top 9%", " ".join(rep["detector"]["plain"]))
        self.assertIn("Not a diagnosis", rep["disclaimer"])

    def test_cli_writes_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "evidence-match-x"
            md.mkdir()
            (md / "matches.json").write_text(json.dumps(synthetic_matches()))
            rd = Path(tmp) / "report-v4"
            rd.mkdir()
            (rd / "run_v4.json").write_text(json.dumps({"operating_point": "kofn_k2|p91|x0.5|L10|W30",
                                                        "scored_nights": 10}))
            out = Path(tmp) / "out" / "app-report.json"
            old = os.umask(0o022)
            try:
                rc = evidence_main(["app-report", "--match-dir", str(md), "--out", str(out),
                                    "--detector-report", str(rd)])
            finally:
                os.umask(old)
            self.assertEqual(rc, 0)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
            self.assertEqual(app_report.validate(json.loads(out.read_text())), [])

    def test_fixture_matches_builder_and_swift_test(self):
        fixture = json.loads(FIXTURE.read_text())
        self.assertEqual(fixture, build(), "regenerate the fixture: see analysis/evidence/fixtures/README")
        src = SWIFT_TEST.read_text()
        m = re.search(r'let syntheticReportJSON = """\n(.*?)\n\s*"""', src, re.S)
        self.assertIsNotNone(m, "Swift fixture block not found")
        embedded = "\n".join(line.strip() for line in m.group(1).splitlines())
        self.assertEqual(json.loads(embedded), fixture)


if __name__ == "__main__":
    unittest.main()
