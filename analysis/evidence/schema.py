"""Schema and validator for analysis/evidence/evidence.yaml.

Loads YAML with PyYAML when installed, otherwise falls back to evidence.json (kept in sync by
`python -m analysis.evidence.schema --export-json` and a unit test).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
YAML_PATH = HERE / "evidence.yaml"
JSON_PATH = HERE / "evidence.json"

CONDITION_CLASSES = {
    "viral_respiratory_infection",
    "covid19",
    "influenza",
    "inflammation_autoimmune_flare",
    "overtraining_illness_load",
    "sleep_circadian_disruption",
    "alcohol",
    "vaccination_response",
    "cardiovascular_rhythm",
    "systemic_inflammation",
    "long_covid_post_viral",
    "sleep_disordered_breathing",
    "metabolic_risk",
    "mood_depression",
    "cardiovascular_risk",
}
# How strong a claim the study can support (shown in the app):
#   prediction = forecasts or detects an outcome (prospective, or tested on held-out data);
#   within_person_change = signals change inside the same people around an event;
#   cross_sectional_association = people with X differ from people without X (no timing, no causation).
EVIDENCE_TYPES = {"prediction", "within_person_change", "cross_sectional_association"}
# acute = days (matched against flagged stretches); chronic = weeks to months (matched against slow trends).
TIMESCALES = {"acute", "chronic"}
SKIPPED_CLASSES = {"menstrual"}
GRADES = {"A", "B", "C"}
DIRECTIONS = {"up", "down", "either"}
ANCHORS = {"symptom_onset", "diagnosis", "test", "dose", "exposure", "event"}
# Feature names the pipeline produces (features.py + rhythm.py). Others are allowed but count as missing.
KNOWN_FEATURES = {
    "resting_hr", "night_hr", "hr_steps_ratio", "hrv_sdnn_night", "rmssd_night", "resp_rate_night",
    "wrist_temp", "spo2_night_median", "spo2_night_min", "sleep_hours", "sleep_efficiency", "steps",
    "hrv_mesor", "hrv_amplitude", "dipping", "sri", "act_amp", "iv",
}
# Named in entries but not computed from the current HealthKit reads (count as missing; see README).
UNCOMPUTED_FEATURES = {"vo2max", "activity_temp_coupling", "breathing_disturbances", "irregular_rhythm_notification", "sleep_rem_pct",
                       "sleep_light_pct"}
REQUIRED = ["id", "citation", "study_type", "population", "device", "condition_class", "evidence_type", "timescale", "signals",
            "performance", "evidence_grade", "applies_to_apple_watch", "notes"]
CITATION_REQUIRED = ["authors", "year", "title", "venue", "url"]
# Words that would turn a resemblance note into a clinical statement.
BANNED = re.compile(r"\b(diagnos(e|es|ed|ing)\s+(you|the user)|you have|you are (sick|ill|infected)|treat(ment)? (with|plan))\b", re.I)


def load_raw(path: Path | None = None) -> dict:
    path = Path(path) if path else YAML_PATH
    if path.suffix == ".json":
        return json.loads(path.read_text())
    try:
        import yaml  # type: ignore
    except ImportError:
        return json.loads(JSON_PATH.read_text())
    return yaml.safe_load(path.read_text())


def _num_or_none(x) -> bool:
    return x is None or isinstance(x, (int, float)) and not isinstance(x, bool)


def validate_entry(e: dict) -> list[str]:
    errs: list[str] = []
    eid = e.get("id", "?") if isinstance(e, dict) else "?"
    if not isinstance(e, dict):
        return [f"{eid}: entry is not a mapping"]
    for k in REQUIRED:
        if k not in e:
            errs.append(f"{eid}: missing {k}")
    c = e.get("citation") or {}
    for k in CITATION_REQUIRED:
        if not c.get(k):
            errs.append(f"{eid}: citation.{k} missing")
    if not (c.get("doi") or c.get("pmid")):
        errs.append(f"{eid}: citation needs a DOI or PMID")
    if c.get("pmid") and not re.fullmatch(r"\d{6,9}", str(c["pmid"])):
        errs.append(f"{eid}: bad pmid {c['pmid']}")
    if c.get("doi") and not str(c["doi"]).startswith("10."):
        errs.append(f"{eid}: bad doi {c['doi']}")
    if not isinstance(c.get("year"), int):
        errs.append(f"{eid}: citation.year must be an int")
    cls = e.get("condition_class")
    if cls in SKIPPED_CLASSES:
        errs.append(f"{eid}: condition_class {cls} is out of scope")
    elif cls not in CONDITION_CLASSES:
        errs.append(f"{eid}: unknown condition_class {cls}")
    if e.get("evidence_type") not in EVIDENCE_TYPES:
        errs.append(f"{eid}: evidence_type must be one of {sorted(EVIDENCE_TYPES)}")
    if e.get("timescale") not in TIMESCALES:
        errs.append(f"{eid}: timescale must be acute or chronic")
    if e.get("evidence_grade") not in GRADES:
        errs.append(f"{eid}: evidence_grade must be A, B or C")
    if not isinstance(e.get("applies_to_apple_watch"), bool):
        errs.append(f"{eid}: applies_to_apple_watch must be true/false")
    pop = e.get("population") or {}
    if not isinstance(pop, dict) or "n" not in pop or not (pop["n"] is None or isinstance(pop["n"], int)):
        errs.append(f"{eid}: population.n must be an int or null")
    sig = e.get("signals")
    if not isinstance(sig, list) or not sig:
        errs.append(f"{eid}: signals must be a non-empty list")
        sig = []
    for i, s in enumerate(sig):
        if not isinstance(s, dict) or not s.get("name"):
            errs.append(f"{eid}: signal {i} needs a name")
            continue
        if s.get("direction") not in DIRECTIONS:
            errs.append(f"{eid}: signal {s['name']} direction must be up/down/either")
        m = s.get("magnitude")
        if m is not None:
            if not isinstance(m, dict) or not _num_or_none(m.get("native")) or not _num_or_none(m.get("sd")):
                errs.append(f"{eid}: signal {s['name']} magnitude must have numeric native/sd or null")
        t = s.get("timing")
        if not isinstance(t, dict) or t.get("anchor") not in ANCHORS:
            errs.append(f"{eid}: signal {s['name']} timing.anchor must be one of {sorted(ANCHORS)}")
        elif not (_num_or_none(t.get("from_day")) and _num_or_none(t.get("to_day"))):
            errs.append(f"{eid}: signal {s['name']} timing days must be numbers or null")
        elif t.get("from_day") is not None and t.get("to_day") is not None and t["from_day"] > t["to_day"]:
            errs.append(f"{eid}: signal {s['name']} timing from_day > to_day")
    perf = e.get("performance")
    if perf is not None:
        if not isinstance(perf, dict):
            errs.append(f"{eid}: performance must be a mapping")
        else:
            for k in ("auc", "sensitivity", "specificity"):
                v = perf.get(k)
                if v is not None and not (isinstance(v, (int, float)) and 0 <= v <= 1):
                    errs.append(f"{eid}: performance.{k} must be in [0, 1] or null")
    if "episodic" in e and not isinstance(e["episodic"], bool):
        errs.append(f"{eid}: episodic must be true/false")
    if BANNED.search(str(e.get("notes", ""))):
        errs.append(f"{eid}: notes read like a clinical statement")
    return errs


def validate(doc: dict) -> list[str]:
    errs: list[str] = []
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        return ["document needs an 'entries' list"]
    seen_id, seen_ref = set(), set()
    for e in doc["entries"]:
        errs += validate_entry(e)
        if not isinstance(e, dict):
            continue
        if e.get("id") in seen_id:
            errs.append(f"duplicate id {e.get('id')}")
        seen_id.add(e.get("id"))
        c = e.get("citation") or {}
        for ref in (c.get("doi"), c.get("pmid")):
            if ref:
                key = str(ref).lower()
                if key in seen_ref:
                    errs.append(f"duplicate reference {ref}")
                seen_ref.add(key)
    return errs


VERIFICATION_PATH = Path(__file__).resolve().parent / "verification.json"


def load_verification(path: Path | None = None) -> dict:
    """id -> verification record written by `python -m analysis.evidence audit` (missing = needs_review)."""
    import json as _json
    p = Path(path or VERIFICATION_PATH)
    if not p.exists():
        return {}
    return _json.loads(p.read_text()).get("entries", {})


def load_evidence(path: Path | None = None, strict: bool = True, verification: dict | None = None) -> list[dict]:
    """All entries, each with a `verification` record attached (status verified or needs_review)."""
    doc = load_raw(path)
    errs = validate(doc)
    if errs and strict:
        raise ValueError("evidence.yaml invalid:\n" + "\n".join(errs))
    ver = load_verification() if verification is None else verification
    for e in doc["entries"]:
        e["verification"] = ver.get(e["id"]) or {"status": "needs_review", "reason": "not audited"}
    return doc["entries"]


def verified_entries(entries: list[dict] | None = None) -> list[dict]:
    """Only entries that passed every audit layer; the matchers and the app bundle use these."""
    entries = load_evidence() if entries is None else entries
    return [e for e in entries if (e.get("verification") or {}).get("status") == "verified"]


def known_refs(entries: list[dict]) -> set[str]:
    out = set()
    for e in entries:
        c = e.get("citation") or {}
        for ref in (c.get("doi"), c.get("pmid")):
            if ref:
                out.add(str(ref).lower())
    return out


def counts_by(entries: list[dict], key: str) -> dict:
    out: dict = {}
    for e in entries:
        out[e.get(key)] = out.get(e.get(key), 0) + 1
    return out


def counts(entries: list[dict]) -> dict:
    by_class: dict = {}
    for e in entries:
        d = by_class.setdefault(e["condition_class"], {"A": 0, "B": 0, "C": 0})
        d[e["evidence_grade"]] += 1
    return by_class


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Validate evidence.yaml")
    p.add_argument("--export-json", action="store_true", help="Write evidence.json from evidence.yaml")
    a = p.parse_args(argv)
    doc = load_raw(YAML_PATH)
    errs = validate(doc)
    for e in errs:
        print("ERROR", e)
    if a.export_json and not errs:
        JSON_PATH.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(doc.get('entries', []))} entries, {len(errs)} errors")
    print(json.dumps(counts(doc["entries"])) if not errs else "")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
