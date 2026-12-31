"""Compact report for the iPhone app's Insights screen (personal experiment, not a medical device).

Reads matches.json from an evidence-match-<ts>/ folder and writes a small JSON with only what the
Insights screen shows: stretch dates and lengths, the top research resemblance (if any), agreeing and
disagreeing signal DIRECTIONS, confounder flags, citations, detector settings and calibration numbers.
It never copies daily values, z-scores, native deltas or raw samples. The file is written 0600 and is
meant to stay on Arash's own devices (Jetson -> phone).

    python -m analysis.evidence app-report --match-dir ~/vitals-data/evidence-match-<ts> \
        --out ~/vitals-data/app-report-latest.json [--detector-report ~/vitals-data/report-v4-<ts>]
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path

from analysis.anomaly.locked_config import KNOWN_LIMITS as LOCKED_LIMITS

from .schema import load_evidence

SCHEMA_VERSION = 2  # v2 adds slow_trends and citation evidence_type/timescale; v1 files stay readable
SCHEMA_PATH = Path(__file__).resolve().parent / "app_report.schema.json"
DISCLAIMER = "Research resemblance only, for personal experiments. Not a diagnosis or medical advice."
# Known limits of the locked alerter (analysis/anomaly/locked_config.py). Shown by the app through
# detector.plain, which the Insights screen lists; the app's disclaimer line itself is built in.
KNOWN_LIMITS = list(LOCKED_LIMITS)

CLASS_PLAIN = {
    "covid19": "a pattern seen before COVID-19 symptoms",
    "influenza": "a pattern seen before flu-like illness",
    "viral_respiratory_infection": "a pattern seen around respiratory infections",
    "vaccination_response": "a pattern seen after vaccination",
    "alcohol": "a pattern seen after drinking alcohol",
    "sleep_circadian_disruption": "a pattern seen after travel or disrupted sleep",
    "overtraining_illness_load": "a pattern seen with heavy training load",
    "inflammation_autoimmune_flare": "a pattern seen before inflammatory flares",
    "cardiovascular_rhythm": "a heart-rhythm pattern",
    "systemic_inflammation": "a drift seen with low-grade inflammation",
    "long_covid_post_viral": "a drift seen after viral illness (long COVID)",
    "sleep_disordered_breathing": "a sleep-breathing pattern",
    "metabolic_risk": "a drift linked to metabolic risk",
    "mood_depression": "a rhythm drift linked to low mood",
    "cardiovascular_risk": "a drift linked to long-term heart and fitness risk",
}
SIGNAL_PLAIN = {
    "resting_hr": "Resting heart rate",
    "night_hr": "Heart rate during sleep",
    "hr_steps_ratio": "Heart rate per step",
    "hrv_sdnn_night": "HRV (SDNN) during sleep",
    "rmssd_night": "HRV (RMSSD) during sleep",
    "resp_rate_night": "Breathing rate during sleep",
    "wrist_temp": "Wrist temperature",
    "spo2_night_median": "Blood oxygen during sleep",
    "sleep_hours": "Sleep duration",
    "sleep_efficiency": "Sleep efficiency",
    "steps": "Steps",
    "hrv_amplitude": "HRV day-night rhythm",
    "dipping": "Night heart-rate dipping",
    "sri": "Sleep regularity",
    "sleep_offset_sd": "Wake-time variability",
    "act_amp": "Day-night activity contrast",
    "hrv_mesor": "HRV daily average (rhythm fit)",
}
KIND_PLAIN = {
    "base": "Flagged by the main detector",
    "dipping": "Flagged after adding the night heart-rate dipping channel",
}
FLAT_Z = 0.5  # |z| below this is reported as "flat"; only the direction leaves the Jetson


def first_author(authors: str) -> str:
    return str(authors).split(",")[0].strip().split(" ")[0]


def observed_direction(z) -> str:
    if z is None:
        return "unknown"
    z = float(z)
    if abs(z) < FLAT_Z:
        return "flat"
    return "up" if z > 0 else "down"


def signal_item(row: dict) -> dict:
    name = row["signal"]
    return {"signal": name, "label": SIGNAL_PLAIN.get(name, name.replace("_", " ")),
            "expected": row.get("direction") or "either", "observed": observed_direction(row.get("z"))}


def citation(entry: dict) -> dict:
    c, p = entry["citation"], entry.get("population") or {}
    doi = c.get("doi")
    return {"authors": c["authors"], "first_author": first_author(c["authors"]), "year": int(c["year"]),
            "title": c.get("title"), "venue": c["venue"], "doi": doi,
            "url": f"https://doi.org/{doi}" if doi else c.get("url"),
            "n": p.get("n") if isinstance(p.get("n"), int) else None,
            "population": p.get("description") or None, "device": entry.get("device"),
            "applies_to_apple_watch": entry.get("applies_to_apple_watch"),
            "grade": entry.get("evidence_grade"), "note": entry.get("notes"),
            "evidence_type": entry.get("evidence_type"), "timescale": entry.get("timescale")}


def top_match(stretch: dict, by_id: dict) -> dict | None:
    if not stretch.get("matches"):
        return None
    m = stretch["matches"][0]
    e = by_id[m["id"]]
    rows = {r["signal"]: r for r in m.get("signals", [])}
    plain = CLASS_PLAIN.get(m["condition_class"], "a published pattern")
    c = e["citation"]
    return {"evidence_id": m["id"], "condition_class": m["condition_class"],
            "label_plain": f"{plain[0].upper()}{plain[1:]} ({first_author(c['authors'])} {c['year']})",
            "similarity": round(float(m["similarity"]), 3), "phase": m.get("phase"),
            "agreeing": [signal_item(rows[s]) for s in m.get("agree", []) if s in rows],
            "disagreeing": [signal_item(rows[s]) for s in m.get("disagree", []) if s in rows],
            "missing": [{"signal": s, "label": SIGNAL_PLAIN.get(s, s)} for s in m.get("missing", [])],
            "citation": citation(e)}


def parse_operating_point(op: str | None) -> dict:
    """'kofn_k2|p91|x0.5|L10|W30' -> numbers + plain sentences."""
    out = {"operating_point": op, "baseline_nights": 30, "entry_percentile": None, "exit_sd": None,
           "max_nights": None, "signals_needed": None}
    if op:
        for part in op.split("|"):
            if m := re.fullmatch(r"kofn_k(\d+)", part):
                out["signals_needed"] = int(m.group(1))
            elif m := re.fullmatch(r"p([\d.]+)", part):
                out["entry_percentile"] = float(m.group(1))
            elif m := re.fullmatch(r"x([\d.]+)", part):
                out["exit_sd"] = float(m.group(1))
            elif m := re.fullmatch(r"L(\d+)", part):
                out["max_nights"] = int(m.group(1))
            elif m := re.fullmatch(r"W(\d+)", part):
                out["baseline_nights"] = int(m.group(1))
    plain = [f"Each night is compared with your own last {out['baseline_nights']} nights with data."]
    if out["signals_needed"]:
        plain.append(f"A night scores high when at least {out['signals_needed']} signals are unusual at once.")
    if out["entry_percentile"] is not None:
        plain.append(f"A stretch starts when the score is in your top {100 - out['entry_percentile']:g}% "
                     "on 2 of 3 nights.")
    if out["exit_sd"] is not None:
        plain.append(f"It ends after 2 nights back within {out['exit_sd']:g} SD of normal"
                     + (f", and lasts at most {out['max_nights']} nights." if out["max_nights"] else "."))
    plain.extend(KNOWN_LIMITS)
    out["plain"] = plain
    return out


TREND_UNITS = {"resting_hr": "bpm", "night_hr": "bpm", "hrv_sdnn_night": "ms", "hrv_mesor": "ms", "hrv_amplitude": "ms",
               "resp_rate_night": "breaths/min", "wrist_temp": "degC", "steps": "steps/day", "sleep_hours": "h"}
ETYPE_PLAIN = {"prediction": "Prediction study", "within_person_change": "Within-person change",
               "cross_sectional_association": "Association only (group difference, no timing)"}


def trend_signal(d: dict) -> dict:
    s = d["signal"]
    return {"signal": s, "label": SIGNAL_PLAIN.get(s, s.replace("_", " ")), "direction": d["direction"],
            "shift_sd": round(float(d["z"]), 2), "change": round(float(d["native"]), 3), "unit": TREND_UNITS.get(s),
            "slope_per_week": round(float(d["slope_week"]), 4)}


def trend_match(m: dict | None, by_id: dict) -> dict | None:
    if not m or m.get("id") not in by_id:
        return None
    e, c = by_id[m["id"]], by_id[m["id"]]["citation"]
    plain = CLASS_PLAIN.get(m["condition_class"], "a published pattern")
    sig = m.get("signals", [])
    item = lambda r: signal_item({"signal": r["signal"], "direction": r["direction"], "z": r["z"]})
    return {"evidence_id": m["id"], "condition_class": m["condition_class"],
            "label_plain": f"{plain[0].upper()}{plain[1:]} ({first_author(c['authors'])} {c['year']})",
            "similarity": round(float(m["similarity"]), 3), "evidence_type": e.get("evidence_type"),
            "evidence_type_plain": ETYPE_PLAIN.get(e.get("evidence_type"), "Study"),
            "agreeing": [item(r) for r in sig if r["agreement"] > 0],
            "disagreeing": [item(r) for r in sig if r["agreement"] < 0],
            "citation": citation(e)}


def trend_conf(c: dict) -> dict:
    return {k: c.get(k) for k in ("season", "quarter", "gym_per_week", "gym_per_week_before", "travel_days_away")}


def _d(x) -> str:
    return str(x)[:10]


def build_slow_trends(tr: dict, by_id: dict) -> dict:
    cal = tr["calibration"]
    fmr = cal.get("false_match_rate")
    cur = [{"weeks": int(r["weeks"]), "start": _d(r["start"]), "end": _d(r["end"]),
            "drifting": [trend_signal(d) for d in r["drifts"]],
            "top_match": trend_match(r["top_match"], by_id) if r.get("matched") else None,
            "best_similarity": None if not r.get("top_match") else round(float(r["top_match"]["similarity"]), 3),
            "confounders": trend_conf(r["confounders"]),
            "changepoints": [_d(x) for x in r.get("changepoints", [])]} for r in tr["current"]]
    eps = [{"start": _d(e["start"]), "end": _d(e["end"]), "weeks_window": int(e["weeks_window"]),
            "similarity": round(float(e["similarity"]), 3),
            "drifting": [trend_signal(d) for d in e["drifts"]],
            "top_match": trend_match(e["top_match"], by_id),
            "confounders": trend_conf(e["confounders"]),
            "changepoints": [_d(x) for x in e.get("changepoints", [])]} for e in tr["episodes"]]
    return {"threshold": tr["threshold"], "false_match_rate": fmr, "random_windows": cal.get("n"),
            "chronic_entries": tr.get("n_chronic_entries"), "baseline_days": tr.get("baseline_days"),
            "window_weeks": tr.get("window_weeks"),
            "plain": (f"Weeks-to-months drifts against the {tr.get('baseline_days')} days before each window. "
                      f"A drift counts as resembling a study only at similarity {tr['threshold']} or more; "
                      + (f"{fmr:.0%} of {cal.get('n')} shuffled random windows reach that bar." if fmr is not None else "")),
            "current": cur, "episodes": eps}


def report_manifest(trends: dict | None, matches: dict) -> dict:
    """Short manifest for the phone: ids and the integrity line only (full manifests stay on the Jetson)."""
    ms = [m for m in ((trends or {}).get("manifest"), matches.get("manifest")) if m]
    status = [m["integrity"]["status"] for m in ms]
    worst = "fail" if "fail" in status else "warn" if "warn" in status else "pass" if status else "not_run"
    lines = [m["integrity"].get("line") for m in ms if m["integrity"].get("line")]
    return {"id": "+".join(m["id"] for m in ms), "integrity": worst,
            "integrity_line": lines[0] if lines else "Integrity not run",
            "code_commit": (ms[0].get("code_commit") or "")[:12], "audit_file": (ms[0].get("audit") or {}).get("file")}


def build_app_report(matches: dict, detector: dict | None = None, entries: list[dict] | None = None,
                     now: dt.datetime | None = None, trends: dict | None = None) -> dict:
    entries = entries if entries is not None else load_evidence()
    by_id = {e["id"]: e for e in entries}
    cal = matches["calibration"]
    det = parse_operating_point((detector or {}).get("operating_point"))
    if detector and detector.get("scored_nights") is not None:
        det["scored_nights"] = int(detector["scored_nights"])
    watch = matches.get("watch") or {}
    wrows = watch.get("rows") or []
    stretches = []
    for s in matches["stretches"]:
        start = dt.date.fromisoformat(s["start"])
        before = [w for w in wrows if 0 < (start - dt.date.fromisoformat(w["start"])).days <= 7]
        tm = top_match(s, by_id)
        c = s.get("confounders") or {}
        stretches.append({
            "start": s["start"], "end": s["end"], "nights": int(s["nights"]), "kind": s.get("kind", "base"),
            "kind_plain": KIND_PLAIN.get(s.get("kind", "base"), "Flagged"),
            "result": "match" if tm else "no_strong_match",
            "best_similarity": None if s.get("best_similarity") is None else round(float(s["best_similarity"]), 3),
            "top_match": tm,
            "confounders": {"gym_last_2d": c.get("gym_last_2d"), "travel_day": c.get("travel_day"),
                            "away": c.get("away")},
            "signals_missing": [SIGNAL_PLAIN.get(x, x) for x in s.get("missing_signals", [])],
            "watch_tier_before": {"starts_7d_before": len(before),
                                  "matched_classes": sorted({w["matches"][0]["condition_class"]
                                                             for w in before if w.get("matches")})},
        })
    now = now or dt.datetime.now(dt.timezone.utc)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source_generated": matches.get("generated"),
        "disclaimer": DISCLAIMER + " " + " ".join(KNOWN_LIMITS),
        "detector": det,
        "matching": {"threshold": cal["threshold"], "false_match_rate": cal["false_match_rate"],
                     "random_windows": cal["n"], "floor": cal.get("floor"),
                     "evidence_entries": matches.get("n_entries"), "matchable_entries": matches.get("n_episodic"),
                     "plain": (f"A stretch counts as resembling a study only at similarity {cal['threshold']} or more. "
                               f"Only {cal['false_match_rate']:.0%} of {cal['n']} random quiet stretches of your own "
                               "data reach that bar.")},
        "watch_tier": {"percentile": watch.get("pct"), "starts": watch.get("n", 0), "with_match": watch.get("matched", 0),
                       "classes": watch.get("classes") or {},
                       "plain": "Single unusual nights below the alert bar. Internal only; never an alert by itself."},
        "stretches": stretches,
        **({"slow_trends": build_slow_trends(trends, by_id)} if trends else {}),
        **({"manifest": report_manifest(trends, matches)} if (trends or {}).get("manifest") or matches.get("manifest") else {}),
    }


def load_detector(report_dir: Path | None) -> dict | None:
    if report_dir is None:
        return None
    p = Path(report_dir) / "run_v4.json"
    if not p.exists():
        return None
    d = json.loads(p.read_text())
    return {"operating_point": d.get("operating_point"), "scored_nights": d.get("scored_nights")}


def write_app_report(match_dir: Path, out: Path, detector_report: Path | None = None,
                     trend_dir: Path | None = None) -> dict:
    matches = json.loads((Path(match_dir) / "matches.json").read_text())
    trends = json.loads((Path(trend_dir) / "trends.json").read_text()) if trend_dir else None
    rep = build_app_report(matches, load_detector(detector_report), trends=trends)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(rep, fh, indent=1)
        fh.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, out)
    return rep


# --- tiny JSON Schema subset validator (no third-party dependency) -------------------------------

def validate(instance, schema: dict | None = None, path: str = "$", root: dict | None = None) -> list[str]:
    """Supports type, enum, required, properties, additionalProperties, items, minimum, maximum, $ref, const."""
    if schema is None:
        schema = json.loads(SCHEMA_PATH.read_text())
    root = root or schema
    if "$ref" in schema:
        ref = schema["$ref"].split("/")[-1]
        return validate(instance, root["$defs"][ref], path, root)
    errs: list[str] = []
    types = schema.get("type")
    if types is not None:
        types = types if isinstance(types, list) else [types]
        ok = {"object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list),
              "string": lambda v: isinstance(v, str), "boolean": lambda v: isinstance(v, bool),
              "null": lambda v: v is None,
              "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
              "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)}
        if not any(ok[t](instance) for t in types):
            return [f"{path}: expected {types}, got {type(instance).__name__}"]
    if "const" in schema and instance != schema["const"]:
        errs.append(f"{path}: expected {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errs.append(f"{path}: {instance!r} not in {schema['enum']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errs.append(f"{path}: below minimum")
        if "maximum" in schema and instance > schema["maximum"]:
            errs.append(f"{path}: above maximum")
    if isinstance(instance, dict):
        for k in schema.get("required", []):
            if k not in instance:
                errs.append(f"{path}: missing {k}")
        props = schema.get("properties", {})
        for k, v in instance.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}", root)
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected key {k}")
            elif isinstance(schema.get("additionalProperties"), dict):
                errs += validate(v, schema["additionalProperties"], f"{path}.{k}", root)
    if isinstance(instance, list) and "items" in schema:
        for i, v in enumerate(instance):
            errs += validate(v, schema["items"], f"{path}[{i}]", root)
    return errs
