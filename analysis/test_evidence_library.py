"""Keeps the bundled research library in sync with evidence.yaml (public citations only)."""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis.evidence import library, schema  # noqa: E402

NUM = re.compile(r"\d+(?:\.\d+)?")


class EvidenceLibraryTests(unittest.TestCase):
    def test_bundled_copy_in_sync_with_yaml(self):
        self.assertTrue(library.is_in_sync(),
                        "Apps/iOS/Resources/evidence.json drifted from evidence.yaml: run python -m analysis.evidence library")

    def test_all_entries_grouped_and_graded(self):
        lib = library.build_library()
        entries = schema.verified_entries(schema.load_evidence())
        self.assertEqual(len(lib["entries"]), len(entries))
        self.assertEqual({e["id"] for e in lib["entries"]}, {e["id"] for e in entries})
        groups = {g["id"] for g in lib["groups"]}
        self.assertEqual(len(groups), len(library.GROUPS))
        for e in lib["entries"]:
            self.assertIn(e["evidence_type"], library.EVIDENCE_TYPE_PLAIN)
            self.assertIn(e["timescale"], ("acute", "chronic"))
        for e in lib["entries"]:
            self.assertIn(e["condition_class"], groups)
            self.assertEqual(e["strength"], {"A": "strong", "B": "moderate", "C": "early"}[e["grade"]])
            self.assertTrue(e["summary"].endswith("."))
            self.assertTrue(e["citation"]["url"])
        self.assertIn("weekly", lib["refresh_note"])
        self.assertIn("Not a diagnosis", lib["disclaimer"])
        self.assertRegex(lib["last_updated"] or "", r"^\d{4}-\d{2}-\d{2}$")

    def test_no_invented_numbers(self):
        raw = {e["id"]: json.dumps(e) for e in schema.load_evidence()}
        for e in library.build_library()["entries"]:
            allowed = set(NUM.findall(raw[e["id"]]))
            texts = [e["summary"], e["timing"] or ""] + [s["timing"] or "" for s in e["signals"]] \
                + [s["magnitude"] or "" for s in e["signals"]]
            for text in texts:
                for n in NUM.findall(text):
                    self.assertIn(n, allowed, f"{e['id']}: {n!r} in {text!r} is not in evidence.yaml")

    def test_timing_text(self):
        t = library.timing_text
        self.assertEqual(t({"anchor": "symptom_onset", "from_day": -3, "to_day": 0}, "covid19"),
                         "starting about 3 days before symptoms")
        self.assertEqual(t({"anchor": "test", "from_day": -1, "to_day": 0}, "covid19"), "starting about 1 day before the test")
        self.assertEqual(t({"anchor": "dose", "from_day": 1, "to_day": 5}, "vaccination_response"),
                         "from day 1 to day 5 after the vaccine dose")
        self.assertEqual(t({"anchor": "event", "from_day": 0, "to_day": 2}, "sleep_circadian_disruption"),
                         "within 2 days after travel")
        self.assertEqual(t({"anchor": "diagnosis", "from_day": -7, "to_day": 7}, "covid19"),
                         "from 7 days before to 7 days after diagnosis")
        self.assertIsNone(t({"anchor": "event", "from_day": None, "to_day": None}, "influenza"))

    def test_summary_wording(self):
        e = {"condition_class": "covid19", "signals": [
            {"name": "resting_hr", "direction": "up", "magnitude": None, "timing": {"anchor": "symptom_onset", "from_day": -2, "to_day": 0}},
            {"name": "hrv_sdnn_night", "direction": "down", "magnitude": None, "timing": {"anchor": "symptom_onset", "from_day": -2, "to_day": 0}}]}
        self.assertEqual(library.summary(e), "Resting heart rate rose; HRV (SDNN) fell, starting about 2 days before symptoms.")


if __name__ == "__main__":
    unittest.main()
