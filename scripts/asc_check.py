#!/usr/bin/env python3
"""App Store Connect end-to-end check for one uploaded build (run in the TestFlight workflow).

Checks: build found for the bundle id and build number; processingState VALID (polls); internal beta state
IN_BETA_TESTING (polls); export compliance not missing; tester access (an internal group that gets every
build, or a group with this build, has testers; optional expected tester email); no ITMS warnings in the
upload log. Exit 1 on any failure. Prints no secrets; tester emails are masked.
Needs: pip install pyjwt cryptography. Env: ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY_PATH.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.appstoreconnect.apple.com"


def token() -> str:
    import jwt
    key = open(os.environ["ASC_KEY_PATH"]).read()
    now = int(time.time())
    return jwt.encode({"iss": os.environ["ASC_ISSUER_ID"], "iat": now, "exp": now + 900, "aud": "appstoreconnect-v1"},
                      key, algorithm="ES256", headers={"kid": os.environ["ASC_KEY_ID"], "typ": "JWT"})


def get(path: str, _optional: bool = False, **params) -> dict:
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token()})
    for k in range(4):
        try:
            return json.loads(urllib.request.urlopen(req, timeout=60).read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and k < 3:
                time.sleep(10 * (k + 1))
                continue
            if _optional and e.code in (403, 404):
                return {"_unavailable": e.code}
            raise SystemExit(f"ASC API {e.code} on {path}")
    return {}


def mask(email: str) -> str:
    user, _, dom = (email or "").partition("@")
    return (user[:1] + "***@" + dom) if dom else "***"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--bundle-id", required=True)
    p.add_argument("--build", required=True)
    p.add_argument("--upload-log", default=None)
    p.add_argument("--tester-email", default=os.environ.get("ASC_TESTER_EMAIL") or None)
    p.add_argument("--timeout-min", type=int, default=45)
    a = p.parse_args()
    fails, notes = [], []

    app = get("/v1/apps", **{"filter[bundleId]": a.bundle_id})["data"]
    if not app:
        print("FAIL app not found")
        return 1
    app_id = app[0]["id"]

    deadline = time.time() + a.timeout_min * 60
    build = None
    while time.time() < deadline:
        d = get("/v1/builds", **{"filter[app]": app_id, "filter[version]": a.build, "include": "buildBetaDetail",
                                 "limit": 5})
        if d.get("data"):
            build = d["data"][0]
            state = build["attributes"].get("processingState")
            if state in ("VALID", "INVALID", "FAILED"):
                break
        time.sleep(30)
    if build is None:
        print(f"FAIL build {a.build} not found within {a.timeout_min} min")
        return 1
    attrs = build["attributes"]
    print(f"build {a.build}: processingState {attrs.get('processingState')}, expired {attrs.get('expired')}, "
          f"minOsVersion {attrs.get('minOsVersion')}, usesNonExemptEncryption {attrs.get('usesNonExemptEncryption')}")
    if attrs.get("processingState") != "VALID":
        fails.append(f"processingState {attrs.get('processingState')}")
    if attrs.get("expired"):
        fails.append("build expired")

    internal = external = None
    while time.time() < deadline:
        det = get(f"/v1/builds/{build['id']}/buildBetaDetail")["data"]["attributes"]
        internal, external = det.get("internalBuildState"), det.get("externalBuildState")
        if internal in ("IN_BETA_TESTING", "MISSING_EXPORT_COMPLIANCE", "PROCESSING_EXCEPTION", "EXPIRED",
                        "BETA_REJECTED"):
            break
        time.sleep(30)
    print(f"beta: internal {internal}, external {external}")
    if internal != "IN_BETA_TESTING":
        fails.append(f"internal beta state {internal}")
    if internal == "MISSING_EXPORT_COMPLIANCE" or external == "MISSING_EXPORT_COMPLIANCE":
        fails.append("export compliance missing")

    groups = get(f"/v1/apps/{app_id}/betaGroups", limit=50)["data"]
    # The build->betaGroups relationship needs a higher key role; fall back to each group's build list.
    rel = get(f"/v1/builds/{build['id']}/betaGroups", _optional=True, limit=50)
    if "_unavailable" not in rel:
        with_build = {g["id"] for g in rel.get("data", [])}
    else:
        with_build = set()
        for g in groups:
            if g["attributes"].get("hasAccessToAllBuilds"):
                continue
            gb = get(f"/v1/betaGroups/{g['id']}/relationships/builds", _optional=True, limit=200)
            if "_unavailable" in gb:
                notes.append(f"build list of group {g['attributes'].get('name')} not readable ({gb['_unavailable']})")
            elif build["id"] in {b["id"] for b in gb.get("data", [])}:
                with_build.add(g["id"])
    access, emails = [], []
    for g in groups:
        ga = g["attributes"]
        if (ga.get("isInternalGroup") and ga.get("hasAccessToAllBuilds")) or g["id"] in with_build:
            testers = get(f"/v1/betaGroups/{g['id']}/betaTesters", limit=200)["data"]
            access.append((ga.get("name"), bool(ga.get("isInternalGroup")), len(testers)))
            emails += [t["attributes"].get("email") or "" for t in testers]
    print("groups with this build: " + "; ".join(f"{n} ({'internal' if i else 'external'}, {k} testers)" for n, i, k in access))
    if not any(k for _, _, k in access):
        fails.append("no tester has access to this build")
    if a.tester_email:
        ok = a.tester_email.lower() in {e.lower() for e in emails}
        print(f"expected tester {mask(a.tester_email)}: {'has access' if ok else 'NOT FOUND'}")
        if not ok:
            fails.append("expected tester lacks access")
    else:
        print("testers: " + ", ".join(sorted({mask(e) for e in emails})))

    if a.upload_log and os.path.exists(a.upload_log):
        text = open(a.upload_log, errors="replace").read()
        warns = sorted(set(re.findall(r"(ITMS-\d+)", text)))
        print(f"upload log: {len(warns)} ITMS codes {warns}")
        if warns:
            fails.append("upload warnings " + ",".join(warns))
    else:
        notes.append("no upload log")

    for n in notes:
        print("NOTE", n)
    if fails:
        print("FAIL " + "; ".join(fails))
        return 1
    print("PASS App Store Connect end-to-end check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
