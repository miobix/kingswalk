"""Unit 21: records what the console reads from a running API into static JSON for the demo page (no API behind it)."""

import argparse
import datetime as dt
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

import httpx

from kingswalk.rieth import write_once

Get = Callable[[str], tuple[int, object]]
CITED = re.compile(r"XM(?:EAS|V)\(\d+\)")  # the console's own pattern for tags named in text (web/src/names.ts)
DECIMALS = 4  # trend values are rounded to this: about a third of the bytes, same chart
TREND_BEFORE, TREND_AFTER = 30, 60  # the console's span around an alarm (web/src/Alarms.tsx)
LIST_LIMIT = 1000


def default_view(rows: list[dict], high: int, medium: int) -> list[str]:
    """The first `high` HIGH and `medium` MEDIUM alarms by raise time, as public ids, in that time order."""
    by_time = sorted(rows, key=lambda r: r["stored_at"])
    keep = [r for p, n in (("high", high), ("medium", medium)) for r in [x for x in by_time if x["priority"] == p][:n]]
    return [r["public_id"] for r in sorted(keep, key=lambda r: r["stored_at"])]


def ok(get: Get, path: str):
    status, body = get(path)
    return body if status == 200 else None


def record(get: Get, name: str, title: str, kind: str, plant: str | None = None, prefix: str | None = None,
           since: str | None = None, alarm_ids: list[str] | None = None, high: int = 4, medium: int = 6) -> dict:
    """One scenario: its alarms (as /alarms lists them), each alarm's detail, every trend, graph node and procedure
    the console asks for around them, and for a flood the alarm and triage events in stored order."""
    q = f"/alarms?limit={LIST_LIMIT}&eval_cases=true" + (f"&plant={plant}" if plant else "") + (f"&since={since}" if since else "")
    listed = ok(get, q)
    if listed is None:
        raise RuntimeError(f"{q} failed")
    if len(listed) >= LIST_LIMIT:
        raise RuntimeError(f"{q} hit the list limit: the oldest alarms would be missing")
    rows =[r for r in listed if (not prefix or r["plant_id"].startswith(prefix))
            and (not alarm_ids or r["alarm_id"] in alarm_ids or r["public_id"] in alarm_ids)]
    if not rows:
        raise RuntimeError(f"no alarms for {name}")
    rows.sort(key=lambda r: r["stored_at"])
    details, trends, graph, procedures = {}, {}, {}, {}
    for r in rows:
        d = details[r["public_id"]] = ok(get, f"/alarms/{r['public_id']}")
        if d is None:
            raise RuntimeError(f"no detail for {r['public_id']}")
        run = trends.setdefault(f"{r['plant_id']}/{r['run_id']}", {"plant_id": r["plant_id"], "run_id": r["run_id"], "span": [10**9, 0], "tags": set()})
        run["tags"] |= set(r["signals"]) | set(CITED.findall(" ".join(t["explanation"] for t in d["triage"])))  # what the console draws
        run["span"] =[min(run["span"][0], max(1, r["onset_sample"] - TREND_BEFORE)), max(run["span"][1], r["raised_sample"] + TREND_AFTER)]
        for c in d["citations"]:
            if c["kind"] == "procedure":
                procedures[c["ref"]] = ok(get, c["href"])
        for t in r["signals"]:
            for direction in ("HI", "LO"):
                p = ok(get, f"/procedures/ARR-{t}-{direction}")
                if p:
                    procedures[p["id"]] = p
        for node in [*r["signals"], *(c["ref"] for c in d["citations"] if c["kind"] == "graph")]:
            g = graph[node] = graph.get(node) or ok(get, f"/graph/{node}")
            if g and not g["up"]["nodes"]:  # a sensor: the console traces its vessel too
                vessel = next((n["id"] for n in g["down"]["nodes"] if n["hops"] == 1), None)
                if vessel:
                    graph[vessel] = graph.get(vessel) or ok(get, f"/graph/{vessel}")
    tags = [s["tag"] for s in ok(get, "/plant")["signals"]]
    for t in trends.values():
        lo, hi = t["span"]
        keep = [g for g in tags if g in t["tags"]]
        tr = ok(get, f"/plants/{t['plant_id']}/trend?run={t['run_id']}&start={lo}&end={hi}&signals={','.join(keep)}")
        t.update(samples=tr["samples"] if tr else [], series={k: [round(x, DECIMALS) for x in v] for k, v in tr["series"].items()} if tr else {})
        del t["span"], t["tags"]
    out = {"name": name, "title": title, "kind": kind, "alarms": rows, "details": details, "trends": trends,
           "graph": {k: v for k, v in graph.items() if v}, "procedures": {k: v for k, v in procedures.items() if v}}
    if kind == "flood":
        t0 = _seconds(rows[0]["stored_at"])  # rows are in stored order; the page reads only when each alarm arrives
        out["events"] = [{"t": round(_seconds(r["stored_at"]) - t0, 3), "public_id": r["public_id"]} for r in rows]
        out["default"] = default_view(rows, high, medium)
    else:
        out["default"] = [r["public_id"] for r in rows]
    return scrub(out, pseudonyms(rows))


def pseudonyms(rows: list[dict]) -> dict[str, str]:
    """A stable stand-in for each plant and run id: raw run ids can spell the fault (rieth-f04-r416)."""
    return {r[k]: f"{p}-{hashlib.sha256(r[k].encode()).hexdigest()[:8]}" for r in rows for k, p in (("plant_id", "p"), ("run_id", "r"))}


def scrub(x, names: dict[str, str]):
    """x with every id in `names` replaced as a whole token, in text, keys and hrefs alike."""
    pattern = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")(?![\w-])")
    def walk(v):
        if isinstance(v, str):
            return pattern.sub(lambda m: names[m.group(0)], v)
        if isinstance(v, list):
            return [walk(i) for i in v]
        if isinstance(v, dict):
            return {walk(k): walk(i) for k, i in v.items()}
        return v
    return walk(x)


def _seconds(ts: str) -> float:
    return dt.datetime.fromisoformat(ts).timestamp()


def index(directory: Path) -> dict:
    """What the page lists: every recorded scenario, in the order of the recordings' names."""
    return {"scenarios": [{"name": s["name"], "title": s["title"], "kind": s["kind"], "alarms": len(s["alarms"]),
                           "default": s["default"]}
                          for s in (json.loads(f.read_text(encoding="utf-8")) for f in sorted(directory.glob("*.json")))
                          if "alarms" in s]}


def dump(obj: object) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode() + b"\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m kingswalk.record")
    ap.add_argument("--api", default="http://127.0.0.1:8020")
    ap.add_argument("--out", type=Path, default=Path("web/public-demo/demo"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("scenario")
    r.add_argument("name")
    r.add_argument("--title", required=True)
    r.add_argument("--kind", choices=("flood", "pick"), required=True)
    r.add_argument("--plant")
    r.add_argument("--prefix", help="keep only plants whose id starts with this")
    r.add_argument("--since", help="stored after this timestamp")
    r.add_argument("--alarm", action="append", help="alarm id or public id (repeat); default all that match")
    r.add_argument("--high", type=int, default=4)
    r.add_argument("--medium", type=int, default=6)
    sub.add_parser("plant")
    sub.add_parser("index")
    a = ap.parse_args(argv)
    if a.cmd == "index":
        data = dump(index(a.out))
        (a.out / "index.json").write_bytes(data)
        print(f"index.json: {len(json.loads(data)['scenarios'])} scenarios")
        return
    with httpx.Client(base_url=a.api, timeout=60) as c:
        def get(path: str):
            r = c.get(path)
            return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text)

        if a.cmd == "plant":
            data, path = dump(ok(get, "/plant")), a.out / "plant.json"
        else:
            rec = record(get, a.name, a.title, a.kind, a.plant, a.prefix, a.since, a.alarm, a.high, a.medium)
            data, path = dump(rec), a.out / f"{a.name}.json"
    print(f"{path.name}: {len(data) / 1024:.0f} KiB, sha256 {write_once(path, data)[:12]}")


if __name__ == "__main__":
    main()
