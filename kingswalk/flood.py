"""Flood scenario: many simulator plants with three faults each, all started together and streamed at a fixed pace,
then scored from Postgres: high-priority triage latency, LLM explanation latency, what was shed and why, explanations
that name another fault, and anything lost on the way."""

import argparse
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import psycopg

from kingswalk import db, sim, stream
from kingswalk.rieth import write_once

SEEDS = range(101, 201)  # the pre-trip T used simulator seeds 1-40
SAMPLES = 480
ONSETS = (160, 200, 240)
SLO_FIRST_P95_MS, SLO_LLM_P95_MS = 10_000, 30_000


def scenarios() -> list[tuple[int, list[tuple[int, int]]]]:
    """(seed, [(fault, onset)] x 3) per plant; every 4th plant starts with fault 6 (A feed loss), which trips."""
    out = []
    for i, seed in enumerate(SEEDS):
        rng = random.Random(seed)
        faults = [6] + [f for f in rng.sample(range(1, 21), 3) if f != 6][:2] if i % 4 == 0 else rng.sample(range(1, 21), 3)
        out.append((seed, list(zip(faults, ONSETS))))
    return out


def plant(seed: int) -> str:
    return f"flood-{seed}"


def run(bootstrap: str, tag: str, speed: float) -> int:
    """All plants at once, each its own simulator process, one shared producer; run id = tag."""
    stream.ensure_topic(bootstrap)
    p = stream.Producer(bootstrap)

    def one(sc):
        seed, faults = sc
        return stream.publish(sim.records(seed, SAMPLES, faults, speed, plant(seed), tag), p.send)

    with ThreadPoolExecutor(len(SEEDS)) as pool:
        n = sum(pool.map(one, scenarios()))
    p.flush()
    return n


def pct(v: list[float]) -> dict:
    a = np.array(v, float)
    return {"n": len(a)} | ({f"p{q}": float(np.percentile(a, q)) for q in (50, 95, 99)} | {"max": float(a.max())}
                            if len(a) else {})


def score(tag: str, speed: float, url: str | None = None) -> dict:
    with psycopg.connect(url or db.database_url()) as conn:
        alarms = conn.execute("SELECT alarm_id, plant_id, priority, shelved FROM alarm WHERE run_id = %s",
                              (tag,)).fetchall()
        rows = conn.execute(
            "SELECT t.alarm_id, t.path, t.window_samples, t.explanation, t.stored_at, "
            "extract(epoch FROM t.stored_at - e.ingested_at) * 1000 FROM triage t JOIN alarm a USING (alarm_id) "
            "LEFT JOIN event_log e ON e.plant_id = a.plant_id AND e.run_id = a.run_id "
            "AND e.sample = greatest(t.window_end_sample, a.raised_sample) WHERE a.run_id = %s", (tag,)).fetchall()
        raised = dict(conn.execute(
            "SELECT a.alarm_id, extract(epoch FROM min(t.stored_at) - e.ingested_at) * 1000 FROM alarm a "
            "JOIN triage t USING (alarm_id) JOIN event_log e ON e.plant_id = a.plant_id AND e.run_id = a.run_id "
            "AND e.sample = a.raised_sample WHERE a.run_id = %s GROUP BY a.alarm_id, e.ingested_at", (tag,)).fetchall())
        stored = dict(conn.execute("SELECT plant_id, count(*) FROM event_log WHERE run_id = %s GROUP BY plant_id",
                                   (tag,)).fetchall())
    if not alarms:
        raise SystemExit(f"no alarms for run id {tag}: run the flood first, and wait until the stack is idle")
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r[0], []).append(r[1:])
    trips = {plant(s) for s, fs in scenarios() if fs[0][0] == 6}
    out = {p: {"first_ms": [], "from_alarm_ms": [], "llm_ms": []} for p in ("high", "medium")}
    shed: dict[str, dict[str, int]] = {"high": {}, "medium": {}}
    counts = {"alarms": len(alarms), "shelved": 0, "no_triage": 0, "unexplained": 0, "explained": 0,
              "contradicted": 0, "high_alarms_fault6_plants": 0, "high_alarms_other_plants": 0}
    for alarm_id, plant_id, priority, shelved in alarms:
        if priority == "high":
            counts["high_alarms_fault6_plants" if plant_id in trips else "high_alarms_other_plants"] += 1
        if shelved:
            counts["shelved"] += 1
            continue
        mine = by.get(alarm_id, [])
        specs = sorted((w, at, ms) for path, w, text, at, ms in mine if path == "specialist")
        if not specs:
            counts["no_triage"] += 1
            continue
        lane = out.get(priority)
        if lane is None:
            continue
        lane["first_ms"].append(specs[0][2])
        if alarm_id in raised:
            lane["from_alarm_ms"].append(raised[alarm_id])
        extra = [(path, text, at) for path, w, text, at, ms in mine if path in ("llm", "shed")]
        if not extra:
            counts["unexplained"] += 1  # the stream ended before an explanation or a shed answer
            continue
        path, text, at = extra[0]
        if path == "llm":
            counts["explained"] += 1
            counts["contradicted"] += text.startswith("[names ")
            lane["llm_ms"].append((at - specs[0][1]).total_seconds() * 1000)
        else:
            reason = text.removeprefix("shed: ").split(";")[0]
            shed[priority][reason] = shed[priority].get(reason, 0) + 1
    produced = len(SEEDS) * SAMPLES
    lost_samples = produced - sum(stored.values())
    res = {"run_id": tag, "speed": speed, "plants": len(SEEDS), "samples_per_plant": SAMPLES, "onsets": ONSETS,
           "latency": "first: stored minus ingest of max(window end, raised), the system's own delay; from_alarm: first "
                      "stored row minus ingest of the raising sample, includes waiting for the window; llm: stored "
                      "minus first specialist row",
           "counts": counts, "shed": shed,
           "high": {k: pct(v) for k, v in out["high"].items()}, "medium": {k: pct(v) for k, v in out["medium"].items()},
           "lost": {"samples": lost_samples, "plants_short": sorted(p for p in map(plant, SEEDS) if stored.get(p, 0) != SAMPLES),
                    "alarms_without_triage": counts["no_triage"]}}
    hi = res["high"]
    res["slo"] = {"high_first_p95_under_10s": hi["first_ms"]["p95"] < SLO_FIRST_P95_MS if hi["first_ms"]["n"] else None,
                  "high_llm_p95_under_30s": hi["llm_ms"]["p95"] < SLO_LLM_P95_MS if hi["llm_ms"]["n"] else None,
                  "nothing_lost": lost_samples == 0 and counts["no_triage"] == 0}
    return res


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.flood", description=__doc__)
    p.add_argument("command", choices=["run", "score"])
    p.add_argument("--tag", required=True, help="run id for this flood; never reuse one")
    p.add_argument("--speed", type=float, default=100, help="times real time")
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--out", type=Path, default=Path("results/flood.json"), help="score: smoke runs elsewhere")
    a = p.parse_args(argv)
    if a.command == "run":
        print(f"published {run(a.bootstrap, a.tag, a.speed)} samples as run {a.tag}", file=sys.stderr)
        return
    res = score(a.tag, a.speed)
    digest = write_once(a.out, (json.dumps(res, indent=1, default=str) + "\n").encode())
    print(json.dumps({k: res[k] for k in ("counts", "shed", "high", "medium", "lost", "slo")}, indent=1),
          f"\nsha256 {digest[:12]}")


if __name__ == "__main__":
    main()
