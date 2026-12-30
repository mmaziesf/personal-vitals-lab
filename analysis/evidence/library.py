"""Plain-language research library for the iPhone app (public citations only; no personal data).

Generates Apps/iOS/Resources/evidence.json from evidence.yaml. Every number in the output is copied
from evidence.yaml (timing days, magnitude text, population n, reported results); nothing is invented.
analysis/test_evidence_library.py regenerates it and fails CI when the bundled copy drifts.

    python -m analysis.evidence library            # rewrite the bundled copy
    python -m analysis.evidence library --check    # exit 1 if it is out of date
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .schema import HERE, load_evidence

ROOT = HERE.parents[1]
BUNDLED_PATH = ROOT / "Apps" / "iOS" / "Resources" / "evidence.json"
CANDIDATES = HERE / "candidates"
LIBRARY_SCHEMA_VERSION = 1
DISCLAIMER = "Research resemblance only, for personal experiments. Not a diagnosis or medical advice."
REFRESH_NOTE = "Refreshed weekly from PubMed after review"

GROUPS = [
    ("covid19", "COVID-19"),
    ("influenza", "Flu"),
    ("viral_respiratory_infection", "Other infections"),
    ("inflammation_autoimmune_flare", "Autoimmune / inflammatory flare"),
    ("systemic_inflammation", "Low-grade inflammation"),
    ("long_covid_post_viral", "Long COVID / post-viral"),
    ("vaccination_response", "Vaccination"),
    ("alcohol", "Alcohol"),
    ("overtraining_illness_load", "Overtraining"),
    ("sleep_circadian_disruption", "Sleep / circadian"),
    ("sleep_disordered_breathing", "Sleep breathing"),
    ("metabolic_risk", "Metabolic"),
    ("mood_depression", "Mood"),
    ("cardiovascular_risk", "Heart and fitness (long-term)"),
    ("cardiovascular_rhythm", "Heart rhythm"),
]
EVIDENCE_TYPE_PLAIN = {
    "prediction": "Prediction: the signal forecast or detected the outcome in the study",
    "within_person_change": "Within-person change: the same people's signals moved around the event",
    "cross_sectional_association": "Association only: people with the condition differed on average; no timing or cause",
}
TIMESCALE_PLAIN = {"acute": "Days", "chronic": "Weeks to months"}
SIGNAL_LABEL = {
    "resting_hr": "Resting heart rate",
    "night_hr": "Heart rate during sleep",
    "hr_steps_ratio": "Heart rate per step",
    "hrv_sdnn_night": "HRV (SDNN)",
    "rmssd_night": "HRV (RMSSD)",
    "hrv_amplitude": "HRV day-night rhythm",
    "resp_rate_night": "Breathing rate",
    "wrist_temp": "Skin temperature",
    "spo2_night_median": "Blood oxygen during sleep",
    "sleep_hours": "Sleep duration",
    "sleep_efficiency": "Sleep efficiency",
    "sleep_rem_pct": "REM sleep share",
    "sleep_light_pct": "Light sleep share",
    "steps": "Steps",
    "dipping": "Night heart-rate dipping",
    "sri": "Sleep regularity",
    "sleep_offset_sd": "Wake-time variability",
    "irregular_rhythm_notification": "Irregular rhythm notifications",
    "act_amp": "Day-night activity contrast",
    "vo2max": "Cardio fitness (VO2max)",
    "breathing_disturbances": "Breathing disturbances",
    "spo2_night_min": "Lowest blood oxygen during sleep",
}
VERB = {"up": "rose", "down": "fell", "either": "changed"}
VERB_OVERRIDE = {("irregular_rhythm_notification", "up"): "were sent"}
STRENGTH = {"A": "strong", "B": "moderate", "C": "early"}
ANCHOR = {"symptom_onset": "symptoms", "test": "the test", "diagnosis": "diagnosis", "dose": "the vaccine dose",
          "exposure": "drinking"}
EVENT_BY_CLASS = {"influenza": "flu-like illness", "inflammation_autoimmune_flare": "a flare",
                  "systemic_inflammation": "the measurement", "long_covid_post_viral": "the measurement",
                  "metabolic_risk": "the measurement", "mood_depression": "the episode",
                  "cardiovascular_risk": "the measurement", "sleep_disordered_breathing": "the measurement",
                  "overtraining_illness_load": "overreaching", "sleep_circadian_disruption": "travel"}


def days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def anchor_word(anchor: str | None, cls: str) -> str:
    if anchor == "event":
        return EVENT_BY_CLASS.get(cls, "the event")
    return ANCHOR.get(anchor or "", "the event")


def timing_text(timing: dict | None, cls: str) -> str | None:
    t = timing or {}
    f, to = t.get("from_day"), t.get("to_day")
    if f is None and to is None:
        return None
    a = anchor_word(t.get("anchor"), cls)
    if f is None:
        f = to
    if to is None:
        to = f
    if f < 0 and to == 0:
        return f"starting about {days(-f)} before {a}"
    if f < 0 and to < 0:
        return f"from {-f} to {days(-to)} before {a}"
    if f < 0 < to:
        return f"from {days(-f)} before to {days(to)} after {a}"
    if f == 0 and to == 0:
        return f"on the day of {a}"
    if f == 0:
        return f"within {days(to)} after {a}"
    if f == to:
        return f"{days(f)} after {a}"
    return f"from day {f} to day {to} after {a}"


def join_and(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def lower_first(text: str) -> str:
    """Lower-case a label for mid-sentence use, keeping acronyms such as HRV and REM."""
    return text if text[:2].isupper() else text[:1].lower() + text[1:]


def upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]


def summary(entry: dict) -> str:
    sigs = entry["signals"]
    cls = entry["condition_class"]
    clauses: list[str] = []
    for direction in ("up", "down", "either"):
        plain = [s for s in sigs if s["direction"] == direction and not (s.get("magnitude") or {}).get("text")]
        if plain:
            verb = VERB_OVERRIDE.get((plain[0]["name"], direction), VERB[direction]) if len(plain) == 1 else VERB[direction]
            clauses.append(f"{join_and([lower_first(SIGNAL_LABEL.get(x['name'], x['name'])) for x in plain])} {verb}")
        for s in sigs:
            m = (s.get("magnitude") or {}).get("text")
            if s["direction"] == direction and m:
                clauses.append(f"{lower_first(SIGNAL_LABEL.get(s['name'], s['name']))} {VERB[direction]} ({m})")
    text = upper_first("; ".join(clauses))
    timings = {json.dumps(s.get("timing") or {}, sort_keys=True) for s in sigs}
    if len(timings) == 1:
        t = timing_text(sigs[0].get("timing"), cls)
        if t:
            text += f", {t}"
    else:
        text += ", timing varies by signal"
    return text + "."


def last_updated() -> str | None:
    dates = sorted(p.stem for p in CANDIDATES.glob("*.md") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem))
    return dates[-1] if dates else None


def matchable(e: dict) -> bool:
    """Acute entries feed the stretch matcher; chronic entries with a computed signal feed slow trends."""
    from .schema import UNCOMPUTED_FEATURES
    if e.get("timescale") == "chronic":
        return any(s["name"] not in UNCOMPUTED_FEATURES for s in e.get("signals", []))
    return bool(e.get("episodic", True))


def verification_row(e: dict) -> dict:
    v = e.get("verification") or {}
    return {"status": v.get("status", "needs_review"), "badge": v.get("badge"), "audited": v.get("audited"),
            "pubmed": bool(v.get("pubmed")), "source": bool(v.get("source")), "grok": bool(v.get("grok"))}


def unverified_in_bundle(path: Path = BUNDLED_PATH) -> list[str]:
    """Ids in the bundled file that are not fully verified (CI fails on any)."""
    if not path.exists():
        return []
    lib = json.loads(path.read_text(encoding="utf-8"))
    bad = []
    for e in lib.get("entries", []):
        v = e.get("verification") or {}
        if not (v.get("status") == "verified" and v.get("pubmed") and v.get("source") and v.get("grok")):
            bad.append(e.get("id", "?"))
    return bad


def build_library(entries: list[dict] | None = None) -> dict:
    from .schema import verified_entries
    entries = entries if entries is not None else verified_entries(load_evidence())
    titles = dict(GROUPS)
    order = {k: i for i, (k, _) in enumerate(GROUPS)}
    rows = []
    for e in sorted(entries, key=lambda x: (order.get(x["condition_class"], 99), -int(x["citation"]["year"]), x["id"])):
        c, p, perf = e["citation"], e.get("population") or {}, e.get("performance") or {}
        cls = e["condition_class"]
        doi = c.get("doi")
        rows.append({
            "id": e["id"], "condition_class": cls, "group": titles.get(cls, "Other"),
            "summary": summary(e),
            "timing": None if len({json.dumps(s.get("timing") or {}, sort_keys=True) for s in e["signals"]}) != 1
            else timing_text(e["signals"][0].get("timing"), cls),
            "signals": [{"name": s["name"], "label": SIGNAL_LABEL.get(s["name"], s["name"]),
                         "direction": s["direction"], "reported_metric": s.get("reported_metric"),
                         "magnitude": (s.get("magnitude") or {}).get("text"),
                         "timing": timing_text(s.get("timing"), cls)} for s in e["signals"]],
            "population": p.get("description"), "n": p.get("n") if isinstance(p.get("n"), int) else None,
            "device": e.get("device"), "study_type": e.get("study_type"),
            "grade": e["evidence_grade"], "strength": STRENGTH[e["evidence_grade"]],
            "evidence_type": e["evidence_type"], "evidence_type_plain": EVIDENCE_TYPE_PLAIN[e["evidence_type"]],
            "timescale": e["timescale"], "timescale_plain": TIMESCALE_PLAIN[e["timescale"]],
            "result": perf.get("other"), "notes": e.get("notes"),
            "applies_to_apple_watch": e.get("applies_to_apple_watch"), "matchable": matchable(e),
            "verification": verification_row(e),
            "citation": {"authors": c["authors"], "first_author": str(c["authors"]).split(",")[0].split(" ")[0],
                         "year": int(c["year"]), "title": c.get("title"), "venue": c["venue"], "doi": doi,
                         "pmid": str(c["pmid"]) if c.get("pmid") else None,
                         "url": f"https://doi.org/{doi}" if doi else c.get("url")},
        })
    return {"schema_version": LIBRARY_SCHEMA_VERSION, "source": "analysis/evidence/evidence.yaml",
            "last_updated": last_updated(), "refresh_note": REFRESH_NOTE, "disclaimer": DISCLAIMER,
            "groups": [{"id": k, "title": t} for k, t in GROUPS], "entries": rows}


def render(lib: dict) -> str:
    return json.dumps(lib, indent=1, ensure_ascii=False) + "\n"


def write_library(path: Path = BUNDLED_PATH) -> dict:
    lib = build_library()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(lib), encoding="utf-8")
    return lib


def is_in_sync(path: Path = BUNDLED_PATH) -> bool:
    return path.exists() and path.read_text(encoding="utf-8") == render(build_library())
