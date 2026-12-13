"""Walks the console's API for one plant the way the console does: its alarms, each alarm's triage and citations,
every citation's link, and the console page for the alarm. Exits non-zero naming the first thing that fails."""

import argparse
import sys
import urllib.parse
from collections.abc import Callable

import httpx

Get = Callable[[str], httpx.Response]


def check(get: Get, plant: str, alarms: int) -> list[str]:
    """Problems found; empty when the console can show every alarm of the plant with its sources."""
    r = get(f"/alarms?plant={urllib.parse.quote(plant)}")
    if r.status_code != 200:
        return [f"/alarms: {r.status_code}"]
    listed = r.json()
    problems = [] if len(listed) == alarms else [f"{len(listed)} alarms for {plant}, expected {alarms}"]
    for a in listed:
        path = "/".join(urllib.parse.quote(p, safe="") for p in a["alarm_id"].split("/"))
        d = get(f"/alarms/{path}")
        if d.status_code != 200:
            problems.append(f"{a['alarm_id']}: {d.status_code}")
            continue
        d = d.json()
        if not any(t["path"] == "specialist" for t in d["triage"]):
            problems.append(f"{a['alarm_id']}: no classifier answer")
        if d["citations_error"] or not any(c["kind"] == "procedure" for c in d["citations"]):
            problems.append(f"{a['alarm_id']}: citations {d['citations_error'] or 'without a procedure'}")
        for c in d["citations"]:
            s = get(c["href"])
            if s.status_code != 200 or not s.content:
                problems.append(f"{a['alarm_id']}: {c['kind']} {c['href']} -> {s.status_code}")
        page = get(f"/alarm/{path}")
        if page.status_code != 200 or '<div id="root">' not in page.text:
            problems.append(f"{a['alarm_id']}: console page {page.status_code}")
    return problems


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m kingswalk.console_check")
    ap.add_argument("--api", default="http://127.0.0.1:8020")
    ap.add_argument("--plant", required=True)
    ap.add_argument("--alarms", type=int, required=True, help="how many alarms the plant must have")
    a = ap.parse_args(argv)
    with httpx.Client(base_url=a.api, timeout=30) as client:
        problems = check(client.get, a.plant, a.alarms)
    for p in problems:
        print(p, file=sys.stderr)
    if problems:
        sys.exit(1)
    print(f"console ok: {a.alarms} alarms of {a.plant}, every citation opens")


if __name__ == "__main__":
    main()
