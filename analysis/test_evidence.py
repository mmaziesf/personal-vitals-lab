"""Tests for the evidence layer on SYNTHETIC data and canned fixtures only (no network, no personal data)."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis.evidence import matcher, research_watch, schema  # noqa: E402

INFECTION = {"covid19", "influenza", "viral_respiratory_infection"}
FIX = Path(__file__).resolve().parent / "evidence" / "fixtures" / "pubmed_sample.xml"
MEANS = {"resting_hr": (60, 2.0), "night_hr": (58, 2.0), "hrv_sdnn_night": (55, 6.0), "rmssd_night": (45, 6.0),
         "resp_rate_night": (14.5, 0.5), "wrist_temp": (0.0, 0.15), "sleep_hours": (7.2, 0.5),
         "sleep_efficiency": (0.9, 0.03), "steps": (9000, 1500), "spo2_night_median": (96, 0.8),
         "hr_steps_ratio": (0.01, 0.002), "hrv_amplitude": (8, 2)}


def synth(days=200, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2030-01-01", periods=days, freq="D")
    return pd.DataFrame({k: rng.normal(m, s, days) for k, (m, s) in MEANS.items()}, index=idx)


def plant(df, start, nights, shifts, pre=0):
    for k, z in shifts.items():
        m, s = MEANS[k]
        sl = slice(start - pd.Timedelta(days=pre), start + pd.Timedelta(days=nights - 1))
        df.loc[sl, k] = m + z * s
    return df


class SchemaTests(unittest.TestCase):
    def test_repo_table_is_valid(self):
        doc = schema.load_raw()
        self.assertEqual(schema.validate(doc), [])
        self.assertGreaterEqual(len(doc["entries"]), 20)

    def test_json_mirror_in_sync(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML not installed")
        self.assertEqual(schema.load_raw(schema.YAML_PATH), json.loads(schema.JSON_PATH.read_text()))

    def test_validator_catches_malformed_entry(self):
        good = copy.deepcopy(schema.load_raw()["entries"][0])
        self.assertEqual(schema.validate_entry(good), [])
        bad = copy.deepcopy(good)
        bad["evidence_grade"] = "D"
        bad["condition_class"] = "menstrual"
        bad["citation"].pop("doi")
        bad["citation"].pop("pmid")
        bad["signals"][0]["direction"] = "sideways"
        del bad["applies_to_apple_watch"]
        errs = " | ".join(schema.validate_entry(bad))
        for needle in ("evidence_grade", "out of scope", "DOI or PMID", "direction", "applies_to_apple_watch"):
            self.assertIn(needle, errs)

    def test_duplicate_reference_rejected(self):
        e = schema.load_raw()["entries"][0]
        dup = copy.deepcopy(e)
        dup["id"] = "dup"
        self.assertTrue(any("duplicate reference" in x for x in schema.validate({"entries": [e, dup]})))

    def test_no_clinical_wording_in_notes(self):
        e = copy.deepcopy(schema.load_raw()["entries"][0])
        e["notes"] = "You have COVID"
        self.assertTrue(any("clinical" in x for x in schema.validate_entry(e)))


class WatchParserTests(unittest.TestCase):
    def test_parse_fixture_offline(self):
        recs = research_watch.parse_pubmed_xml(FIX.read_bytes())
        self.assertEqual([r["pmid"] for r in recs], ["99999901", "35236896"])
        r = recs[0]
        self.assertEqual(r["doi"], "10.0000/fixture.001")
        self.assertEqual(r["year"], 2026)
        self.assertIn("RESULTS:", r["abstract"])
        nums = research_watch.key_numbers(r["abstract"])
        self.assertTrue(any("AUC of 0.81" in n for n in nums))
        self.assertEqual(recs[1]["doi"], "10.1038/s41598-022-07314-0")

    def test_dedupe_and_render(self):
        recs = research_watch.parse_pubmed_xml(FIX.read_bytes())
        known = schema.known_refs(schema.load_evidence())
        fresh = research_watch.dedupe(recs, known)
        self.assertEqual([r["pmid"] for r in fresh], ["99999901"])
        for r in fresh:
            r["relevance"] = research_watch.relevance(r)
        md = research_watch.render(fresh, 7, "q", 2, 1)
        self.assertIn("never merged", md)
        self.assertIn("PMID 99999901", md)

    def test_query_excludes_menstrual(self):
        self.assertIn("NOT (menstrua", research_watch.build_query())


class MatcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = schema.load_evidence()

    def _match(self, df, start, nights, thr=matcher.DEFAULT_FLOOR):
        s = pd.Timestamp(start)
        w = matcher.Window(s, s + pd.Timedelta(days=nights - 1), "test", s + pd.Timedelta(days=min(1, nights - 1)))
        return matcher.match_window(df, w, self.entries, thr)

    def test_infection_like_signature_matches_infection_entry(self):
        df = plant(synth(), pd.Timestamp("2030-05-01"), 4,
                   {"resting_hr": 2.5, "night_hr": 2.5, "hrv_sdnn_night": -2.5, "wrist_temp": 2.5,
                    "resp_rate_night": 2.5}, pre=2)
        r = self._match(df, "2030-05-01", 4)
        self.assertEqual(r["result"], "match")
        self.assertIn(r["matches"][0]["condition_class"], INFECTION)
        self.assertIn("wrist_temp", r["matches"][0]["agree"])
        self.assertTrue(r["matches"][0]["text"].startswith("Resembles the pre-symptom pattern reported in"))

    def test_alcohol_like_one_night_matches_alcohol_entry(self):
        df = plant(synth(seed=1), pd.Timestamp("2030-05-10"), 1,
                   {"resting_hr": 2.5, "night_hr": 2.5, "hrv_sdnn_night": -2.5, "rmssd_night": -2.5,
                    "sleep_hours": -2.0})
        df = plant(df, pd.Timestamp("2030-05-10"), 2, {"steps": -2.0})
        r = self._match(df, "2030-05-10", 1)
        self.assertEqual(r["result"], "match")
        self.assertEqual(r["matches"][0]["condition_class"], "alcohol")

    def test_noise_gives_no_match(self):
        df = synth(seed=3)
        hits = 0
        days = pd.date_range("2030-03-01", periods=40, freq="3D")
        for d in days:
            hits += self._match(df, d, 3)["result"] == "match"
        self.assertLessEqual(hits / len(days), 0.1)

    def test_missing_signals_reported(self):
        df = synth(seed=4).drop(columns=["wrist_temp", "resp_rate_night"])
        r = self._match(df, "2030-05-01", 3)
        self.assertIn("wrist_temp", r["missing_signals"])

    def test_calibration_false_match_rate(self):
        df = synth(days=400, seed=5)
        flagged = [matcher.Window(pd.Timestamp("2030-06-01"), pd.Timestamp("2030-06-05"))]
        cal = matcher.calibrate(df, flagged, self.entries, n=60, seed=1)
        self.assertEqual(cal["n"], 60)
        self.assertGreaterEqual(cal["threshold"], matcher.DEFAULT_FLOOR)
        self.assertLessEqual(cal["false_match_rate"], 0.06)

    def test_confounder_context(self):
        gym = pd.DatetimeIndex(["2030-05-09"])
        travel = pd.DataFrame({"departure": pd.to_datetime(["2030-05-05"]), "return": pd.to_datetime(["2030-05-12"]),
                               "destination": ["Somewhere"], "tz_shift_h": [3]})
        c = matcher.confounder_context(pd.Timestamp("2030-05-10"), gym, travel)
        self.assertEqual(c, {"gym_last_2d": True, "travel_day": False, "away": True})


if __name__ == "__main__":
    unittest.main()
