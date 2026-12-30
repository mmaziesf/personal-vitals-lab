"""Tests for the evidence audit layers, verification gating and the run manifest (no network, no personal data)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis.evidence import audit as A  # noqa: E402
from analysis.evidence import library, schema  # noqa: E402
from analysis.evidence.matcher import tie_safe_threshold  # noqa: E402


class GroundingTests(unittest.TestCase):
    TEXT = ("RESULTS: Three hundred and nine participants; 47\u2008249 users; AUC 0·819; sensitivity of 82%; "
            "HR rose 2.75 days before testing; altered up to 7 weeks before flares; SpO2 fell (p<0.001).")

    def test_numbers_found(self):
        vals = A.source_numbers(self.TEXT)
        for x in (309, 47249, 0.819, 0.82, 82, 2.75, 49, 0.001):
            self.assertTrue(A.number_supported(x, vals), x)
        self.assertNotIn(2.0, vals)                       # "SpO2" is not a number

    def test_rounding_but_not_invention(self):
        vals = A.source_numbers("AUC was 0.876 and HR 68.3 vs 65.7")
        self.assertTrue(A.number_supported(0.88, vals))
        self.assertFalse(A.number_supported(0.9, vals) and A.number_supported(2.6, vals))
        self.assertFalse(A.number_supported(2.6, vals))   # a difference computed by us is not in the source

    def test_l2_entry(self):
        e = {"population": {"n": 309}, "performance": {"auc": 0.819, "other": "detected 2.75 days early"},
             "signals": [{"name": "resting_hr", "magnitude": {"native": 4.4}, "timing": {"from_day": -49, "to_day": 0}}]}
        r = A.l2_check(e, self.TEXT)
        self.assertFalse(r["pass"])
        self.assertEqual(r["unsupported"], ["resting_hr.magnitude.native=4.4"])
        self.assertFalse(A.l2_check(e, "")["pass"])


class GrokVerdictTests(unittest.TestCase):
    OK = {"citation_ok": True, "direction_ok": True, "grade_ok": True, "evidence_type_ok": True,
          "timescale_ok": True, "overclaim": False, "numbers": [{"field": "n", "supported": True}]}

    def test_pass_and_fail(self):
        self.assertTrue(A.grok_pass(self.OK)[0])
        self.assertFalse(A.grok_pass(dict(self.OK, grade_ok=False))[0])
        self.assertFalse(A.grok_pass(dict(self.OK, overclaim=True))[0])
        self.assertFalse(A.grok_pass(dict(self.OK, numbers=[{"field": "auc", "supported": False}]))[0])
        self.assertFalse(A.grok_pass(None)[0])
        self.assertFalse(A.grok_pass(dict(self.OK, timescale_ok=None))[0])   # missing = not ok

    def test_entry_hash_ignores_verification(self):
        e = {"id": "x", "a": 1}
        self.assertEqual(A.entry_hash(e), A.entry_hash(dict(e, verification={"status": "verified"})))
        self.assertNotEqual(A.entry_hash(e), A.entry_hash(dict(e, a=2)))

    def test_no_key_no_call(self):
        import os
        old = os.environ.pop("XAI_API_KEY", None)
        try:
            with self.assertRaises(RuntimeError):
                A.grok_review({"id": "x"}, "text")
        finally:
            if old is not None:
                os.environ["XAI_API_KEY"] = old


class GatingTests(unittest.TestCase):
    def test_unverified_excluded_everywhere(self):
        entries = schema.load_evidence(verification={})
        self.assertTrue(all(e["verification"]["status"] == "needs_review" for e in entries))
        self.assertEqual(schema.verified_entries(entries), [])
        one = entries[0]["id"]
        es = schema.load_evidence(verification={one: {"status": "verified", "pubmed": True, "source": True,
                                                        "grok": True, "badge": A.BADGE}})
        ok = schema.verified_entries(es)
        self.assertEqual([e["id"] for e in ok], [one])
        lib = library.build_library(ok)
        self.assertEqual(lib["entries"][0]["verification"]["badge"], A.BADGE)

    def test_bundle_has_only_verified(self):
        self.assertEqual(library.unverified_in_bundle(), [])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lib.json"
            p.write_text(json.dumps({"entries": [{"id": "x", "verification": {"status": "needs_review"}}]}))
            self.assertEqual(library.unverified_in_bundle(p), ["x"])

    def test_tie_safe_threshold(self):
        ties = np.r_[np.full(178, 0.2), np.full(22, 0.5)]
        t = tie_safe_threshold(ties, 0.5)
        self.assertLessEqual((ties >= t).mean(), 0.05)
        smooth = np.linspace(0, 1, 200)
        t2 = tie_safe_threshold(smooth, 0.5)
        self.assertLessEqual((smooth >= t2).mean(), 0.05)
        self.assertGreater((smooth >= t2 - 0.01).mean(), 0.05)

    def test_matcher_checks(self):
        res = A.matcher_checks()
        self.assertTrue(res["pass"], res)


class ManifestTests(unittest.TestCase):
    def test_manifest_fields_and_id(self):
        from analysis.evidence.manifest import build_manifest
        m = build_manifest("slow-trend", "ab" * 32, {"n_random": 200}, {"status": "pass", "line": "Integrity pass", "version": 1})
        for k in ("code_commit", "data_sha256", "parameters", "evidence_yaml_sha256", "library", "audit", "integrity", "id"):
            self.assertIn(k, m)
        self.assertEqual(len(m["id"]), 12)
        self.assertEqual(m["id"], build_manifest("slow-trend", "ab" * 32, {"n_random": 200},
                                                 {"status": "pass", "line": "Integrity pass", "version": 1})["id"])
        self.assertNotEqual(m["id"], build_manifest("slow-trend", "cd" * 32, {"n_random": 200}, None)["id"])


if __name__ == "__main__":
    unittest.main()
