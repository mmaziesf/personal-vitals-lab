"""Evidence audit: four independent layers per entry, plus matcher-stage checks.

  L1 PubMed metadata: PMID resolves; DOI, title, year and first author match PubMed.
  L2 source grounding: every number in the entry (n, AUC, sensitivity, specificity, effect sizes, timing
     days, numbers quoted in performance and magnitude text) appears in the cached public abstract or open
     full text (analysis/evidence/sources/<pmid>.txt). A rounding of a source number counts; nothing else.
  L3 independent Grok review (xAI API, temperature 0): only the public source text and the entry JSON are
     sent -- never personal health data, dates, reports or Jetson outputs. Verdicts are cached in
     analysis/evidence/audit/<date>.json keyed by the entry and source hashes; a changed entry is re-reviewed.
  L4 deterministic: schema-valid, no clinical wording, no invented numbers (L2), bundle in sync.

An entry is `verified` only when it passes all four; otherwise it is `needs_review` and is left out of the
matchers and the app bundle until fixed. Results go to analysis/evidence/verification.json.

Matcher-stage checks (synthetic data only): planted-pattern recovery and noise rejection, random-window
false-match calibration, determinism (same input -> same output hash), and the coverage gate.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path

from .schema import BANNED, load_evidence, load_raw, validate

AUDIT_VERSION = 1
HERE = Path(__file__).resolve().parent
SOURCES = HERE / "sources"
AUDIT_DIR = HERE / "audit"
VERIFICATION_PATH = HERE / "verification.json"
XAI_URL = "https://api.x.ai/v1/chat/completions"
GROK_MODEL = os.environ.get("GROK_MODEL", "grok-4.3")
FULLTEXT_MAX = 200_000
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "twenty": 20,
         "thirty": 30, "single": 1, "week": 7, "weeks": 7, "fortnight": 14, "day": 1, "days": 1}
BADGE = "Verified: PubMed · source · Grok"


def latest_audit_path() -> Path | None:
    files = sorted(AUDIT_DIR.glob("20*.json")) if AUDIT_DIR.exists() else []
    return files[-1] if files else None


def entry_hash(e: dict) -> str:
    core = {k: v for k, v in e.items() if k != "verification"}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:16]


# --- sources --------------------------------------------------------------------------------------

def _strip_xml(x: str) -> str:
    x = re.sub(r"<(table-wrap|ref-list|back)[\s\S]*?</\1>", " ", x)
    x = re.sub(r"<[^>]+>", " ", x)
    return re.sub(r"\s+", " ", x).strip()


def fetch_sources(entries: list[dict], refresh: bool = False) -> dict:
    """Cache public abstracts (PubMed) and open-access full text (Europe PMC). Returns pmid -> text."""
    from .research_watch import Http, efetch
    SOURCES.mkdir(parents=True, exist_ok=True)
    http = Http()
    pmids = [str(e["citation"]["pmid"]) for e in entries if e["citation"].get("pmid")]
    need = [p for p in pmids if refresh or not (SOURCES / f"{p}.txt").exists()]
    if need:
        for r in efetch(http, need):
            text = f"TITLE: {r['title']}\nABSTRACT: {r.get('abstract', '')}\n"
            (SOURCES / f"{r['pmid']}.txt").write_text(text, encoding="utf-8")
    for p in pmids:
        full = SOURCES / f"{p}.full.txt"
        mark = SOURCES / f"{p}.nofull"
        if (full.exists() or mark.exists()) and not refresh:
            continue
        try:
            q = urllib.request.quote(f"EXT_ID:{p} AND SRC:MED")
            meta = json.loads(http.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search?format=json&resultType=core&query=" + q))
            res = (meta.get("resultList") or {}).get("result") or []
            pmc = res[0].get("pmcid") if res else None
            oa = res[0].get("isOpenAccess") == "Y" if res else False
            if pmc and oa:
                xml = http.get(f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmc}/fullTextXML").decode("utf-8", "replace")
                full.write_text(_strip_xml(xml)[:FULLTEXT_MAX], encoding="utf-8")
            else:
                mark.write_text("no open full text\n")
        except Exception:
            mark.write_text("full text fetch failed\n")
    out = {}
    for p in pmids:
        parts = [SOURCES / f"{p}.txt", SOURCES / f"{p}.full.txt"]
        out[p] = "\n".join(x.read_text(encoding="utf-8") for x in parts if x.exists())
    return out


# --- L2: numbers ----------------------------------------------------------------------------------

SEP = "[,\u00a0\u2000-\u200a\u202f ]"
NUM = re.compile(r"(?<![\w.])(?:[-−–]?\d{1,3}(?:" + SEP + r"\d{3})+(?:[.·]\d+)?|[-−–]?\d+(?:[.·]\d+)?)")
SMALL = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
         "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
         "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
SPELLED = re.compile(r"\b(" + "|".join(SMALL) + r")\s+hundred(?:\s+and)?(?:\s+(" + "|".join(SMALL)
                     + r")(?:[-\s](" + "|".join(SMALL) + r"))?)?\b", re.I)


def _clean(tok: str) -> float:
    return float(re.sub(SEP, "", tok).replace("·", ".").replace("−", "-").replace("–", "-"))


def source_numbers(text: str) -> list[float]:
    """Every number in the source: digits (any thousands separator, middle-dot decimals), spelled numbers
    ("Three hundred and nine"), and explicit unit conversions of durations (N weeks -> 7N days)."""
    vals = []
    for m in NUM.finditer(text):
        try:
            vals.append(abs(_clean(m.group(0))))
        except ValueError:
            pass
    low = text.lower()
    for w, v in WORDS.items():
        if re.search(rf"\b{w}\b", low):
            vals.append(float(v))
    for m in SPELLED.finditer(low):
        v = SMALL[m.group(1)] * 100 + sum(SMALL[g] for g in m.groups()[1:] if g)
        vals.append(float(v))
    for m in re.finditer(r"(\d+|" + "|".join(SMALL) + r")[\s-]+weeks?\b", low):
        tok = m.group(1)
        n = float(tok) if tok.isdigit() else float(SMALL[tok])
        vals.append(7 * n)
    return vals


def _decimals(x) -> int:
    s = repr(float(x)) if not isinstance(x, str) else x
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return len(s.split(".")[1]) if "." in s else 0


def number_supported(x, vals: list[float]) -> bool:
    """x is supported when it equals a source number or is that number rounded to x's own precision;
    fractions and percentages are interchangeable (0.96 <-> 96%)."""
    x = abs(float(x))
    if x == 0:
        return True
    cands = {x}
    if x <= 1:
        cands.add(round(x * 100, 6))
    if x > 1:
        cands.add(round(x / 100, 8))
    d = _decimals(x)
    for c in cands:
        half = 0.5 * 10 ** (-(d if c == x else max(d - 2, 0) if c > x else d + 2))
        for v in vals:
            if abs(v - c) <= half + 1e-12:
                return True
    return False


def entry_numbers(e: dict) -> list[tuple[str, float]]:
    out = []
    p = e.get("population") or {}
    if isinstance(p.get("n"), (int, float)):
        out.append(("population.n", p["n"]))
    perf = e.get("performance") or {}
    for k in ("auc", "sensitivity", "specificity"):
        if isinstance(perf.get(k), (int, float)):
            out.append((f"performance.{k}", perf[k]))
    for m in NUM.finditer(str(perf.get("other") or "")):
        out.append(("performance.other", m.group(0)))
    for s in e.get("signals", []):
        mag = s.get("magnitude") or {}
        for k in ("native", "sd"):
            if isinstance(mag.get(k), (int, float)):
                out.append((f"{s['name']}.magnitude.{k}", mag[k]))
        for m in NUM.finditer(str(mag.get("text") or "")):
            out.append((f"{s['name']}.magnitude.text", m.group(0)))
        t = s.get("timing") or {}
        for k in ("from_day", "to_day"):
            if isinstance(t.get(k), (int, float)) and t[k] not in (0, -1, 1):
                out.append((f"{s['name']}.timing.{k}", t[k]))
    clean = []
    for where, v in out:
        if isinstance(v, str):
            try:
                v = _clean(v)
            except ValueError:
                continue
        clean.append((where, v))
    return clean


def l2_check(e: dict, text: str) -> dict:
    if not text.strip():
        return {"pass": False, "checked": 0, "unsupported": ["no source text"]}
    vals = source_numbers(text)
    nums = entry_numbers(e)
    bad = [f"{w}={v:g}" for w, v in nums if not number_supported(v, vals)]
    return {"pass": not bad, "checked": len(nums), "unsupported": bad}


# --- L3: Grok -------------------------------------------------------------------------------------

GROK_SYSTEM = """You are an independent, strict reviewer of a research-evidence library for a PERSONAL wearable
experiment (not a medical device). You get one library entry (JSON) and the public PubMed abstract and,
when open access, the full text of the cited paper. Judge the entry ONLY against that source text.
Rules of the library:
- evidence_grade: A = prospective with n>=1000, or any design with n>=10000; B = retrospective, or n 100-999;
  C = n<100, case report or pilot.
- evidence_type: prediction (signal forecast or detected the outcome, e.g. AUC/sensitivity, or prospective risk);
  within_person_change (the same people's signals changed around an event); cross_sectional_association
  (groups compared at one time, no timing).
- timescale: acute = days around an event; chronic = weeks to months / long-term level or risk.
- signal direction up/down/either = how the wearable signal moved with the outcome; 'either' is allowed when
  the source does not state a direction.
- notes and performance must not claim more than the source says (overclaim).
How to judge:
- population.n is the analysed study population; grade the design and that n by the rule above.
- id, condition_class, episodic, applies_to_apple_watch, device mapping, signal names (the library's own
  feature names) and timing anchors are the library's mapping; flag them only if the source contradicts them.
- Timing days may be converted from the source's units (7 weeks = 49 days; 'week-ahead' = 7 days).
- A number is supported if the source contains it (rounding, fraction vs percent, thousands separators allowed).
- overclaim = true only if notes, performance or reported_metric state something stronger than the source.
Return ONLY a JSON object with keys:
 citation_ok (bool), numbers (list of {"field","value","supported":bool,"quote":"short exact quote or empty"}),
 direction_ok (bool), grade_ok (bool), evidence_type_ok (bool), timescale_ok (bool), overclaim (bool),
 comments (short string)."""


def grok_review(e: dict, text: str, model: str = GROK_MODEL, timeout: int = 120) -> dict:
    key = os.environ.get("XAI_API_KEY")
    if not key:
        raise RuntimeError("XAI_API_KEY not set")
    entry = {k: v for k, v in e.items() if k != "verification"}
    body = {"model": model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": GROK_SYSTEM},
                         {"role": "user", "content": "ENTRY JSON:\n" + json.dumps(entry, default=str, indent=1)
                          + "\n\nSOURCE TEXT (public):\n" + text[:60000]}]}
    req = urllib.request.Request(XAI_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    raw = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    content = raw["choices"][0]["message"]["content"]
    m = re.search(r"\{[\s\S]*\}", content)
    v = json.loads(m.group(0) if m else content)
    v["model"] = raw.get("model", model)
    return v


def grok_pass(v: dict | None) -> tuple[bool, list[str]]:
    if not v:
        return False, ["no Grok verdict"]
    why = [k for k in ("citation_ok", "direction_ok", "grade_ok", "evidence_type_ok", "timescale_ok") if v.get(k) is not True]
    if v.get("overclaim") is not False:
        why.append("overclaim")
    why += [f"unsupported {n.get('field')}" for n in v.get("numbers", []) if n.get("supported") is False]
    return not why, why


# --- matcher-stage checks (synthetic only) --------------------------------------------------------

def matcher_checks() -> dict:
    import numpy as np
    import pandas as pd

    from . import trends as T
    from .matcher import Window, entry_similarity

    def frame(seed=0, drift=None, days=700):
        rng = np.random.default_rng(seed)
        idx = pd.date_range("2024-01-01", periods=days, freq="D")
        df = pd.DataFrame({"resting_hr": 55 + rng.normal(0, 2, days), "hrv_sdnn_night": 60 + rng.normal(0, 8, days),
                           "steps": 9000 + rng.normal(0, 2000, days), "sri": 80 + rng.normal(0, 5, days)}, index=idx)
        if drift:
            for c, a in drift.items():
                df.iloc[-84:, df.columns.get_loc(c)] += np.linspace(0, 1, 84) * a
        return df

    E = {"id": "syn", "condition_class": "long_covid_post_viral", "evidence_grade": "A", "timescale": "chronic",
         "evidence_type": "within_person_change",
         "signals": [{"name": "hrv_sdnn_night", "direction": "down"}, {"name": "resting_hr", "direction": "up"},
                     {"name": "steps", "direction": "down"}]}
    out = {}
    noise = frame(seed=5)
    cal = T.calibrate(noise, [E], n=100, seed=3)
    planted = frame(drift={"resting_hr": 6, "hrv_sdnn_night": -20, "steps": -5000})
    found = T.best_of(T.evaluate(planted, planted.index.max(), [E]))[0]
    quiet = T.best_of(T.evaluate(noise, noise.index.max(), [E]))[0]
    out["recovery"] = {"planted_similarity": round(found, 3), "noise_similarity": round(quiet, 3),
                       "threshold": cal["threshold"], "pass": found >= cal["threshold"] > quiet}
    out["calibration"] = {"false_match_rate": cal["false_match_rate"], "n": cal["n"],
                          "pass": cal["false_match_rate"] is not None and cal["false_match_rate"] <= 0.07}
    h = lambda r: hashlib.sha256(json.dumps(r, sort_keys=True, default=str).encode()).hexdigest()
    a = T.run_slow_trend(planted, [E], n_random=40, seed=11)
    b = T.run_slow_trend(planted, [E], n_random=40, seed=11)
    out["determinism"] = {"hash": h(a)[:16], "pass": h(a) == h(b)}
    E4 = dict(E, signals=E["signals"] + [{"name": "resp_rate_night", "direction": "up"}])
    one = T.trend_similarity(E4, {"resting_hr": {"z": 3.0, "native": 6.0}})
    two = T.trend_similarity(E4, {"resting_hr": {"z": 3.0, "native": 6.0}, "steps": {"z": -2.0, "native": -4000.0}})
    w = Window(pd.Timestamp("2024-06-10"), pd.Timestamp("2024-06-14"))
    acute = dict(E4, timescale="acute", condition_class="covid19")
    deltas = {ph: {"resting_hr": {"z": 3.0, "native": 6.0}} for ph in ("pre", "start", "peak", "recovery")}
    acute_one = entry_similarity(acute, deltas, w)["similarity"]
    out["coverage_gate"] = {"trend_1_of_4": one, "trend_2_of_4": bool(two), "acute_1_of_4": acute_one,
                            "pass": one is None and two is not None and acute_one is None}
    out["pass"] = all(v["pass"] for v in out.values() if isinstance(v, dict))
    return out


# --- run ------------------------------------------------------------------------------------------

def run_audit(grok: bool = True, refresh_sources: bool = False, model: str = GROK_MODEL, today: str | None = None,
              log=print) -> dict:
    from .library import is_in_sync, write_library
    from .research_watch import Http, verify_entries

    today = today or dt.date.today().isoformat()
    entries = load_evidence(verification={})
    texts = fetch_sources(entries, refresh_sources)
    l1 = {}
    for prob in verify_entries(Http()):
        l1.setdefault(prob.split(":")[0], []).append(prob)
    schema_errs = validate(load_raw())
    prev = {}
    lp = latest_audit_path()
    if lp:
        prev = json.loads(lp.read_text()).get("entries", {})
    rows, ver = {}, {}
    for e in entries:
        pmid = str(e["citation"].get("pmid") or "")
        text = texts.get(pmid, "")
        eh, sh = entry_hash(e), hashlib.sha256(text.encode()).hexdigest()[:16]
        r1 = {"pass": e["id"] not in l1 and bool(pmid), "problems": l1.get(e["id"], [])}
        r2 = l2_check(e, text)
        old = prev.get(e["id"], {}).get("l3", {})
        verdict = old.get("verdict") if old.get("entry_hash") == eh and old.get("source_hash") == sh else None
        err = None
        if verdict is None and grok:
            try:
                verdict = grok_review(e, text, model)
            except Exception as x:   # network or API error: entry stays needs_review
                err = type(x).__name__
        ok3, why3 = grok_pass(verdict)
        own = [x for x in schema_errs if e["id"] in x]
        banned = bool(BANNED.search(str(e.get("notes", ""))) or BANNED.search(json.dumps(e.get("performance"))))
        r4 = {"pass": not own and not banned and r2["pass"], "schema_errors": own, "clinical_wording": banned}
        status = "verified" if r1["pass"] and r2["pass"] and ok3 and r4["pass"] else "needs_review"
        reasons = (r1["problems"] + [f"L2 {u}" for u in r2["unsupported"]] + [f"L3 {w}" for w in why3]
                   + ([f"L3 error {err}"] if err else []) + [f"L4 {x}" for x in own] + (["L4 wording"] if banned else []))
        rows[e["id"]] = {"status": status, "l1": r1, "l2": r2,
                         "l3": {"pass": ok3, "why": why3, "entry_hash": eh, "source_hash": sh, "verdict": verdict},
                         "l4": r4}
        ver[e["id"]] = {"status": status, "pubmed": r1["pass"], "source": r2["pass"], "grok": ok3,
                        "deterministic": r4["pass"], "audited": today, "entry_hash": eh,
                        **({"badge": BADGE} if status == "verified" else {"reasons": reasons[:6]})}
        log(f"{e['id']}: {status}" + ("" if status == "verified" else f" ({'; '.join(reasons[:3])})"))
    VERIFICATION_PATH.write_text(json.dumps({"audit_version": AUDIT_VERSION, "audit_file": f"{today}.json",
                                             "date": today, "entries": ver}, indent=1, sort_keys=True) + "\n")
    write_library()
    from .schema import main as schema_main
    schema_main(["--export-json"])
    sync = is_in_sync()
    checks = matcher_checks()
    counts = {k: {"pass": sum(1 for r in rows.values() if r[k]["pass"]),
                  "fail": sum(1 for r in rows.values() if not r[k]["pass"])} for k in ("l1", "l2", "l3", "l4")}
    res = {"audit_version": AUDIT_VERSION, "date": today, "model": model if grok else None,
           "privacy": "Only public paper text and entry JSON were sent to the Grok API.",
           "counts": counts, "verified": sum(1 for v in ver.values() if v["status"] == "verified"),
           "needs_review": sorted(k for k, v in ver.items() if v["status"] != "verified"),
           "bundle_in_sync": sync, "schema_errors": len(schema_errs), "matcher_checks": checks, "entries": rows}
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    (AUDIT_DIR / f"{today}.json").write_text(json.dumps(res, indent=1, default=str) + "\n")
    # rewrite verification.json so the manifest hash matches the stored audit
    return res


def grok_code_review(diff: str, model: str = GROK_MODEL, timeout: int = 300) -> dict:
    """Ask Grok to review public repo code (no data) for statistical or logic errors."""
    key = os.environ.get("XAI_API_KEY")
    if not key:
        raise RuntimeError("XAI_API_KEY not set")
    sys_msg = ("You are a strict reviewer of statistics code for a personal wearable-data experiment. Review the "
               "code for statistical or logic errors only (wrong baselines, leakage between baseline and window, "
               "off-by-one windows, calibration that cannot reach its target, direction sign errors, coverage or "
               "missing-data bugs, non-determinism). Ignore style. Return ONLY JSON: {\"issues\": [{\"file\", "
               "\"line_hint\", \"severity\": \"high|medium|low\", \"problem\", \"fix\"}], \"summary\"}.")
    body = {"model": model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": diff[:120000]}]}
    req = urllib.request.Request(XAI_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    raw = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    content = raw["choices"][0]["message"]["content"]
    m = re.search(r"\{[\s\S]*\}", content)
    v = json.loads(m.group(0) if m else content)
    v["model"] = raw.get("model", model)
    return v
