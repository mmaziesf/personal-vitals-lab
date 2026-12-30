"""Weekly flow: watch -> human review of candidates -> add to evidence.yaml -> python -m analysis.evidence audit
(promoted entries must pass L1-L4; failures stay needs_review and are left out of the matchers and the app).

Weekly research watch: list new public papers on wearable early-illness signals for manual review.

Public data only (PubMed E-utilities, optionally Europe PMC). No personal data is read or sent.
Writes analysis/evidence/candidates/<date>.md. Candidates are NEVER merged into evidence.yaml
automatically: promoting one means reading the abstract or full text, checking the DOI/PMID, and
adding a graded entry by hand (see README, "Evidence layer").

  python -m analysis.evidence.research_watch --days 7
  python -m analysis.evidence.research_watch --verify          # re-check every entry's PMID/DOI/title
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .schema import HERE, known_refs, load_evidence

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
EUROPEPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
TOOL = "personal-vitals-lab-research-watch"
MIN_INTERVAL = 0.4  # NCBI allows 3 requests/s without an API key

WEARABLE = ['wearable*[tiab]', 'smartwatch*[tiab]', '"smart watch"[tiab]', '"Apple Watch"[tiab]', 'Fitbit[tiab]',
            'Oura[tiab]', 'WHOOP[tiab]', '"consumer wearable"[tiab]', '"wrist-worn"[tiab]', '"smart ring"[tiab]']
SIGNAL = ['"resting heart rate"[tiab]', '"heart rate variability"[tiab]', '"respiratory rate"[tiab]',
          '"skin temperature"[tiab]', '"wrist temperature"[tiab]', '"body temperature"[tiab]', 'sleep[tiab]',
          '"heart rate"[tiab]', '"step count"[tiab]', '"daily steps"[tiab]', '"oxygen saturation"[tiab]', 'SpO2[tiab]',
          '"rest-activity"[tiab]', '"circadian rhythm"[tiab]', '"sleep regularity"[tiab]', 'VO2max[tiab]',
          '"cardiorespiratory fitness"[tiab]']
OUTCOME = ['infection*[tiab]', 'illness[tiab]', 'flare*[tiab]', '"early detection"[tiab]', 'presymptomatic[tiab]',
           'pre-symptomatic[tiab]', 'influenza[tiab]', 'COVID-19[tiab]', 'vaccin*[tiab]', 'alcohol[tiab]',
           'overtraining[tiab]', 'inflammat*[tiab]', 'sepsis[tiab]', '"C-reactive protein"[tiab]', 'interleukin-6[tiab]',
           '"rheumatoid arthritis"[tiab]', 'lupus[tiab]', '"multiple sclerosis"[tiab]', '"inflammatory bowel"[tiab]',
           '"long COVID"[tiab]', 'post-COVID[tiab]', '"chronic fatigue"[tiab]', '"myalgic encephalomyelitis"[tiab]',
           'overreaching[tiab]', '"training load"[tiab]', '"sleep apnea"[tiab]', '"sleep apnoea"[tiab]',
           '"sleep-disordered breathing"[tiab]', 'diabetes[tiab]', '"insulin resistance"[tiab]', 'prediabetes[tiab]',
           'depress*[tiab]', '"mood disorder*"[tiab]', '"atrial fibrillation"[tiab]', '"cardiovascular disease"[tiab]',
           'hypertension[tiab]']
EXCLUDE = '(menstrua*[tiab] OR ovulation[tiab] OR pregnan*[tiab])'

KEY = re.compile(r"(AUC|AUROC|area under|sensitivity|specificity|recall|precision|bpm|beats|ms\b|breaths|"
                 r"°C|degrees|days? (before|prior|earlier)|hours? (before|prior)|odds ratio|hazard ratio|"
                 r"\bn\s*=|participants|individuals|subjects)", re.I)
SIG_WORDS = re.compile(r"resting heart rate|heart rate variability|HRV|respiratory rate|temperature|sleep|steps|"
                       r"oxygen saturation|SpO2|rest-activity|circadian|VO2|fitness", re.I)
OUT_WORDS = re.compile(r"infection|illness|flare|COVID|influenza|vaccin|alcohol|overtrain|overreach|inflamm|sepsis|"
                       r"presymptomatic|pre-symptomatic|C-reactive|interleukin|arthritis|lupus|sclerosis|bowel|"
                       r"fatigue|encephalomyelitis|apnea|apnoea|diabet|insulin|depress|mood|atrial fibrillation|"
                       r"cardiovascular|hypertension", re.I)


def build_query() -> str:
    return f"({' OR '.join(WEARABLE)}) AND ({' OR '.join(SIGNAL)}) AND ({' OR '.join(OUTCOME)}) NOT {EXCLUDE}"


class Http:
    def __init__(self, email: str | None = None):
        self.last = 0.0
        self.email = email

    def get(self, url: str, tries: int = 3) -> bytes:
        for k in range(tries):
            wait = MIN_INTERVAL - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": TOOL})
                return urllib.request.urlopen(req, timeout=60).read()
            except Exception:
                if k == tries - 1:
                    raise
                time.sleep(2 * (k + 1))
        return b""

    def eutil(self, name: str, **params) -> bytes:
        params.setdefault("tool", TOOL)
        if self.email:
            params.setdefault("email", self.email)
        return self.get(EUTILS + name + ".fcgi?" + urllib.parse.urlencode(params))


def esearch(http: Http, query: str, days: int, retmax: int) -> list[str]:
    today = dt.date.today()
    start = today - dt.timedelta(days=days)
    raw = http.eutil("esearch", db="pubmed", term=query, retmode="json", retmax=retmax, datetype="pdat",
                     mindate=start.strftime("%Y/%m/%d"), maxdate=today.strftime("%Y/%m/%d"), sort="relevance")
    return json.loads(raw)["esearchresult"]["idlist"]


def efetch(http: Http, pmids: list[str]) -> list[dict]:
    out: list[dict] = []
    for i in range(0, len(pmids), 100):
        xml = http.eutil("efetch", db="pubmed", retmode="xml", id=",".join(pmids[i:i + 100]))
        out += parse_pubmed_xml(xml)
    return out


def _text(el) -> str:
    return "".join(el.itertext()).strip() if el is not None else ""


def parse_pubmed_xml(xml: bytes | str) -> list[dict]:
    """Parse an efetch PubmedArticleSet into small dicts. Pure function (no network)."""
    root = ET.fromstring(xml if isinstance(xml, (bytes, bytearray)) else xml.encode())
    recs = []
    for a in root.iter("PubmedArticle"):
        pmid = a.findtext(".//MedlineCitation/PMID") or ""
        art = a.find(".//Article")
        title = _text(art.find("ArticleTitle")) if art is not None else ""
        parts = []
        for ab in a.findall(".//Abstract/AbstractText"):
            label = ab.get("Label")
            parts.append((f"{label}: " if label else "") + _text(ab))
        abstract = " ".join(p for p in parts if p)
        doi = ""
        for aid in a.findall(".//PubmedData/ArticleIdList/ArticleId"):
            if aid.get("IdType") == "doi":
                doi = (aid.text or "").strip()
        if not doi:
            for el in a.findall(".//Article/ELocationID"):
                if el.get("EIdType") == "doi":
                    doi = (el.text or "").strip()
        year = a.findtext(".//Article/Journal/JournalIssue/PubDate/Year") or \
            (a.findtext(".//Article/Journal/JournalIssue/PubDate/MedlineDate") or "")[:4]
        authors = []
        for au in a.findall(".//AuthorList/Author"):
            ln, ini = au.findtext("LastName"), au.findtext("Initials")
            if ln:
                authors.append(f"{ln} {ini or ''}".strip())
            elif au.findtext("CollectiveName"):
                authors.append(au.findtext("CollectiveName"))
        ptypes = [_text(p) for p in a.findall(".//PublicationTypeList/PublicationType")]
        recs.append({"pmid": pmid, "doi": doi, "title": title, "abstract": abstract,
                     "journal": a.findtext(".//Journal/ISOAbbreviation") or a.findtext(".//Journal/Title") or "",
                     "year": int(year) if year.isdigit() else None, "authors": authors, "pub_types": ptypes})
    return recs


def key_numbers(abstract: str, limit: int = 4) -> list[str]:
    sents = re.split(r"(?<=[.;])\s+(?=[A-Z(])", abstract)
    hits = [s.strip() for s in sents if re.search(r"\d", s) and KEY.search(s)]
    return [h[:300] for h in hits[:limit]]


EXCLUDE_WORDS = re.compile(r"menstrua|ovulat|pregnan|pediatric|neonat|infant", re.I)


def relevance(rec: dict) -> int:
    """Rough ranking for review order: primary studies with signal + outcome words and numbers first."""
    text = f"{rec['title']} {rec['abstract']}"
    if EXCLUDE_WORDS.search(rec["title"]):
        return -10
    score = len(set(m.lower() for m in SIG_WORDS.findall(text))) + len(set(m.lower() for m in OUT_WORDS.findall(text)))
    if OUT_WORDS.search(rec["title"]):
        score += 2
    if key_numbers(rec["abstract"]):
        score += 1
    if any(p.lower().startswith(("review", "systematic review", "meta-analysis", "preprint")) for p in rec["pub_types"]):
        score -= 1
    if not rec["abstract"]:
        score -= 3
    return score


def dedupe(recs: list[dict], known: set[str]) -> list[dict]:
    out, seen = [], set()
    for r in recs:
        keys = {k.lower() for k in (r.get("pmid"), r.get("doi")) if k}
        if keys & known or keys & seen:
            continue
        seen |= keys
        out.append(r)
    return out


def europepmc(http: Http, days: int, limit: int) -> list[dict]:
    start = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    q = ('(wearable OR smartwatch OR "Apple Watch" OR Fitbit OR Oura OR WHOOP) AND ("resting heart rate" OR '
         '"heart rate variability" OR "respiratory rate" OR "skin temperature" OR "oxygen saturation" OR steps OR '
         '"sleep regularity" OR "rest-activity") AND (infection OR illness OR flare OR "early detection" OR '
         '"C-reactive protein" OR "long COVID" OR "sleep apnea" OR diabetes OR depression OR overtraining OR '
         f'"atrial fibrillation" OR "cardiovascular disease") AND FIRST_PDATE:[{start} TO {dt.date.today().isoformat()}] AND SRC:MED')
    url = EUROPEPMC + "?" + urllib.parse.urlencode({"query": q, "format": "json", "resultType": "core", "pageSize": limit})
    data = json.loads(http.get(url))
    recs = []
    for r in data.get("resultList", {}).get("result", []):
        recs.append({"pmid": r.get("pmid", ""), "doi": r.get("doi", ""), "title": r.get("title", ""),
                     "abstract": re.sub(r"<[^>]+>", " ", r.get("abstractText", "") or ""),
                     "journal": (r.get("journalInfo") or {}).get("journal", {}).get("isoabbreviation", ""),
                     "year": int(r["pubYear"]) if str(r.get("pubYear", "")).isdigit() else None,
                     "authors": [a.strip() for a in (r.get("authorString") or "").split(",") if a.strip()][:6],
                     "pub_types": (r.get("pubTypeList") or {}).get("pubType", [])})
    return recs


def render(recs: list[dict], days: int, query: str, n_found: int, n_known: int) -> str:
    today = dt.date.today().isoformat()
    L = [f"# Research watch candidates, {today}",
         "",
         "Public papers only. These are UNVERIFIED candidates for manual review. They are never merged into",
         "evidence.yaml automatically. To promote one: open the abstract or full text, confirm the DOI/PMID",
         "resolves, copy only numbers you read, grade it (A/B/C), and add an entry. Personal experiment, not",
         "medical advice.",
         "",
         f"- Window: last {days} days (PubMed publication date). Found {n_found}; {n_known} duplicates or already in the table;"
         f" {len(recs)} listed.",
         f"- PubMed query: `{query}`",
         ""]
    for i, r in enumerate(recs, 1):
        au = ", ".join(r["authors"][:3]) + (" et al." if len(r["authors"]) > 3 else "")
        L.append(f"## {i}. {r['title']}")
        L.append(f"- {au} ({r.get('year') or '?'}), *{r['journal']}*. PMID {r.get('pmid') or '-'}, "
                 f"DOI {r.get('doi') or '-'}. Relevance {r['relevance']}. Types: {', '.join(r['pub_types'][:3])}")
        if r.get("pmid"):
            L.append(f"- https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/")
        for k in key_numbers(r["abstract"]):
            L.append(f"  - {k}")
        L.append("")
    return "\n".join(L) + "\n"


def run_watch(days: int, out_dir: Path, retmax: int = 200, use_europepmc: bool = False, email: str | None = None,
              min_relevance: int = 5, http: Http | None = None) -> dict:
    http = http or Http(email)
    known = known_refs(load_evidence())
    q = build_query()
    ids = esearch(http, q, days, retmax)
    recs = efetch(http, ids) if ids else []
    if use_europepmc:
        try:
            recs += europepmc(http, days, 100)
        except Exception as exc:  # optional source; never fail the run on it
            print(f"europepmc skipped: {type(exc).__name__}", file=sys.stderr)
    n_found = len(recs)
    fresh = dedupe(recs, known)
    n_known = n_found - len(fresh)
    for r in fresh:
        r["relevance"] = relevance(r)
    keep = sorted([r for r in fresh if r["relevance"] >= min_relevance], key=lambda r: -r["relevance"])
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{dt.date.today().isoformat()}.md"
    path.write_text(render(keep, days, q, n_found, n_known))
    return {"path": str(path), "found": n_found, "already_known": n_known, "listed": len(keep)}


def verify_entries(http: Http | None = None) -> list[str]:
    """Resolve every entry's PMID and compare DOI, year and title with PubMed."""
    http = http or Http()
    entries = load_evidence()
    pmids = [str(e["citation"]["pmid"]) for e in entries if e["citation"].get("pmid")]
    recs = {r["pmid"]: r for r in efetch(http, pmids)}
    problems = []
    norm = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
    for e in entries:
        c = e["citation"]
        r = recs.get(str(c.get("pmid")))
        if r is None:
            problems.append(f"{e['id']}: PMID {c.get('pmid')} did not resolve")
            continue
        if c.get("doi") and r["doi"] and c["doi"].lower() != r["doi"].lower():
            problems.append(f"{e['id']}: DOI {c['doi']} != PubMed {r['doi']}")
        if norm(c["title"]) != norm(r["title"]):
            problems.append(f"{e['id']}: title differs from PubMed: {r['title']}")
        if r["year"] and abs(int(c["year"]) - r["year"]) > 1:
            problems.append(f"{e['id']}: year {c['year']} vs PubMed {r['year']}")
        first = (r["authors"] or [""])[0].split(" ")[0]
        if first and first.lower() not in str(c["authors"]).lower():
            problems.append(f"{e['id']}: first author {first} not in citation")
    return problems


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--retmax", type=int, default=200)
    p.add_argument("--out-dir", type=Path, default=HERE / "candidates")
    p.add_argument("--europepmc", action="store_true", help="Also query Europe PMC")
    p.add_argument("--email", default=None, help="Optional contact email sent to NCBI (their etiquette)")
    p.add_argument("--min-relevance", type=int, default=5)
    p.add_argument("--verify", action="store_true", help="Check every evidence entry against PubMed and exit")
    a = p.parse_args(argv)
    if a.verify:
        probs = verify_entries(Http(a.email))
        for x in probs:
            print("MISMATCH", x)
        print(f"verify: {len(probs)} problems")
        return 1 if probs else 0
    res = run_watch(a.days, a.out_dir, a.retmax, a.europepmc, a.email, a.min_relevance)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
