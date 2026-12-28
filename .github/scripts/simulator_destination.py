#!/usr/bin/env python3
"""Print an xcodebuild -destination for the newest available iPhone or Apple Watch simulator."""

import json
import re
import subprocess
import sys


def runtime_version(key: str):
    match = re.search(r"\.(iOS|watchOS)-(\d+)-(\d+)", key)
    if not match:
        return None
    return match.group(1), int(match.group(2)), int(match.group(3))


def main() -> None:
    kind = sys.argv[1]
    payload = json.loads(subprocess.check_output(["xcrun", "simctl", "list", "devices", "available", "-j"]))
    candidates = []
    for runtime, devices in payload.get("devices", {}).items():
        parsed = runtime_version(runtime)
        if parsed is None:
            continue
        platform, major, minor = parsed
        for device in devices:
            if not device.get("isAvailable", True):
                continue
            name = device.get("name", "")
            if kind == "iphone" and platform == "iOS" and name.startswith("iPhone"):
                candidates.append(((major, minor), name, device["udid"], "iOS"))
            if kind == "watch" and platform == "watchOS" and "Watch" in name:
                candidates.append(((major, minor), name, device["udid"], "watchOS"))
    if not candidates:
        raise SystemExit(f"No available {kind} simulator")
    newest = max(item[0] for item in candidates)
    pool = [item for item in candidates if item[0] == newest]
    if kind == "iphone":
        plain = [item for item in pool if re.fullmatch(r"iPhone \d+", item[1])]
        chosen = sorted(plain or pool, key=lambda item: item[1])[0]
    else:
        series = [item for item in pool if "Series" in item[1]]
        chosen = sorted(series or pool, key=lambda item: item[1])[-1]
    _, name, udid, platform = chosen
    print(f"platform={platform} Simulator,id={udid}", end="")
    print(f"selected {name} ({udid})", file=sys.stderr)


if __name__ == "__main__":
    main()
