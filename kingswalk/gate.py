"""Unit 15's rollout gate: the build under test runs as a shadow while a fixed subset of Rieth tune runs is replayed
through the cluster; per plant, both builds' answers at W 40 on the first detector alarm after onset are paired and
the build is held if it is worse (exact one-sided binomial on the discordant pairs), below a fixed accuracy floor, or
the read is inconclusive.
Then, at the canary step, the canary's share of live alarms shows traffic reached it."""

import argparse
import json
import re
import sys
import time
from math import comb
from pathlib import Path

import psycopg

from kingswalk import db, evalset, triage
from kingswalk.load import K3D_URL
from kingswalk.rieth import write_once
from kingswalk.triage_eval import ONSET, plant, replay

RUNS = range(1, 21)  # tune runs; DECISIONS 2026-12-07 (amended before any gate run)
SAMPLES = 320
SPEED = 100
W = 40
MIN_ANSWERED = 227
MAX_UNREACHED = 17
ALPHA = 0.05
FLOOR = 0.949  # unit 9's live tune read at W 40 on these 340 plants (0.9794) minus 3 points
QUIET_S = triage.follow_deadline_s(SPEED) + 10
SHARE = (0.10, 0.45)
SHARE_MIN_ALARMS = 20
SHARE_ENOUGH = 40  # stop reading early once this many; a fresh flood raises almost nothing for ~4 min
PLANT = re.compile(r"rieth-f(\d+)-r(\d+)$")


def run_id(build: str) -> str:
    return f"gate-{build}"


def plants() -> list[tuple[str, int]]:
    return [(plant(f, r), f) for f in evalset.OBSERVABLE for r in RUNS]


def tail_p(b: int, c: int) -> float:
    """P(X >= b) for X ~ Binomial(b + c, 0.5)."""
    n = b + c
    return sum(comb(n, k) for k in range(b, n + 1)) / 2 ** n if n else 1.0


def decide(cases: list[tuple[int, int | None, int | None, str | None]]) -> dict:
    """cases: (fault, stable class, canary class, canary failure status) per plant; None = no W 40 answer."""
    n = {"plants": len(cases), "unreached": 0, "neither": 0, "stable_answered": 0, "canary_answered": 0,
         "stable_correct": 0, "canary_correct": 0, "b": 0, "c": 0}
    for fault, s, k, failure in cases:
        if k is None and failure == "UNAVAILABLE":
            n["unreached"] += 1
            continue
        if s is None and k is None:
            n["neither"] += 1
            continue
        n["stable_answered"] += s is not None
        n["canary_answered"] += k is not None
        s_ok, k_ok = s == fault, k == fault
        n["stable_correct"] += s_ok
        n["canary_correct"] += k_ok
        n["b"] += s_ok and not k_ok
        n["c"] += k_ok and not s_ok
    p = tail_p(n["b"], n["c"])
    paired = n["plants"] - n["unreached"] - n["neither"]
    acc = n["canary_correct"] / paired if paired else 0.0
    reasons = ([f"inconclusive: {n['stable_answered']} stable answers < {MIN_ANSWERED}"]
               if n["stable_answered"] < MIN_ANSWERED else [])
    reasons += [f"inconclusive: {n['unreached']} plants never reached the shadow > {MAX_UNREACHED}"] * (
        n["unreached"] > MAX_UNREACHED)
    reasons += [f"worse: b {n['b']} > c {n['c']}, p {p:.4f} <= {ALPHA}"] * (n["b"] > n["c"] and p <= ALPHA)
    reasons += [f"below the floor: canary accuracy {acc:.4f} < {FLOOR}"] * (paired > 0 and acc < FLOOR)
    return {"verdict": "hold" if reasons else "pass", "reasons": reasons, "p": p, "canary_accuracy": acc,
            "stable_accuracy": n["stable_correct"] / paired if paired else 0.0, "counts": n}


def cases(conn: psycopg.Connection, tag: str) -> list[tuple[int, int | None, int | None, str | None]]:
    first = dict(conn.execute(
        "SELECT DISTINCT ON (plant_id) plant_id, alarm_id FROM alarm WHERE run_id = %s AND source = 'detector' "
        "AND onset_sample > %s ORDER BY plant_id, onset_sample", (tag, ONSET)).fetchall())
    ids = list(first.values())

    def answers(table: str) -> dict:
        return dict(conn.execute(f"SELECT alarm_id, fault_class FROM {table} WHERE path = 'specialist' "
                                 "AND window_samples = %s AND alarm_id = ANY(%s)", (W, ids)).fetchall())
    stable, canary = answers("triage"), answers("triage_shadow")
    failed = dict(conn.execute("SELECT alarm_id, explanation FROM triage_shadow WHERE path = 'failed' "
                               "AND alarm_id = ANY(%s)", (ids,)).fetchall())
    out = []
    for p, f in plants():
        a = first.get(p)
        out.append((f, stable.get(a), canary.get(a), failed.get(a)))
    return out


def report(conn: psycopg.Connection, build: str) -> dict:
    tag = run_id(build)
    res = decide(cases(conn, tag)) | {"build": build, "run_id": tag, "w": W, "samples": SAMPLES, "speed": SPEED}
    res["disagreement"] = {str(w): {"pairs": n, "disagree": d, "rate": d / n if n else None} for w, n, d in conn.execute(
        "SELECT window_samples, count(*), sum(disagree::int) FROM triage_disagreement JOIN alarm USING (alarm_id) "
        "WHERE run_id = %s GROUP BY 1 ORDER BY 1", (tag,)).fetchall()}
    res["shadow_failures"] = dict(conn.execute(
        "SELECT explanation, count(*) FROM triage_shadow JOIN alarm USING (alarm_id) WHERE run_id = %s "
        "AND path = 'failed' GROUP BY 1", (tag,)).fetchall())
    return res


def check(build: str, url: str | None = None, timeout_s: float = 2400, poll_s: float = 15) -> dict:
    """Waits until the replay has landed and none of its alarms got a row for QUIET_S, then decides; no replay =
    hold."""
    tag, deadline = run_id(build), time.monotonic() + timeout_s
    with psycopg.connect(url or db.database_url(), autocommit=True) as conn:
        while time.monotonic() < deadline:
            landed, idle = conn.execute(
                "SELECT (SELECT count(*) FROM event_log WHERE plant_id = ANY(%s) AND run_id = %s AND sample = %s), "
                "(SELECT extract(epoch FROM now() - max(t.stored_at)) FROM (SELECT alarm_id, stored_at FROM triage "
                " UNION ALL SELECT alarm_id, stored_at FROM triage_shadow) t JOIN alarm a USING (alarm_id) "
                " WHERE a.run_id = %s)", ([p for p, _ in plants()], tag, SAMPLES, tag)).fetchone()
            print(f"landed {landed}/{len(plants())}, rows idle {idle or 0:.0f} s", flush=True)
            if landed == len(plants()) and idle is not None and idle > QUIET_S:
                return report(conn, build)
            time.sleep(poll_s)
    return {"verdict": "hold", "reasons": [f"inconclusive: run {tag} did not land within {timeout_s:.0f} s"],
            "build": build, "run_id": tag}


def share(build: str, url: str | None = None, warmup_s: float = 40, max_s: float = 600, poll_s: float = 15) -> dict:
    """Canary's share of the alarms first answered after a warm-up (for the dispatcher to reconnect), read until
    SHARE_ENOUGH of them or max_s."""
    time.sleep(warmup_s)
    with psycopg.connect(url or db.database_url(), autocommit=True) as conn:
        since = conn.execute("SELECT now()").fetchone()[0]
        end = time.monotonic() + max_s
        while True:
            rows = conn.execute(
                "SELECT config FROM (SELECT DISTINCT ON (alarm_id) alarm_id, config, stored_at FROM triage "
                "WHERE path = 'specialist' ORDER BY alarm_id, stored_at) t WHERE stored_at >= %s", (since,)).fetchall()
            print(f"{len(rows)} alarms answered since {since:%H:%M:%S}", flush=True)
            if len(rows) >= SHARE_ENOUGH or time.monotonic() > end:
                break
            time.sleep(poll_s)
    n, mine = len(rows), sum(1 for (c,) in rows if c.startswith(f"{build}/"))
    s = mine / n if n else 0.0
    ok = n >= SHARE_MIN_ALARMS and SHARE[0] <= s <= SHARE[1]
    return {"verdict": "pass" if ok else "abort", "alarms": n, "canary": mine, "share": s, "build": build}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.gate", description=__doc__)
    p.add_argument("command", choices=["replay", "check", "score", "share"],
                   help="replay and score run on the host against the k3d cluster; check and share are its Jobs")
    p.add_argument("--build", required=True, help="the build under test (its image tag; KINGSWALK_BUILD)")
    p.add_argument("--bootstrap", default="127.0.0.1:19093", help="replay: the cluster's Kafka from the host")
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    a = p.parse_args(argv)
    if a.command == "replay":
        n = replay(a.rieth, a.bootstrap, run_id(a.build), SPEED, faults=evalset.OBSERVABLE, samples=SAMPLES)
        print(f"published {n} samples as run {run_id(a.build)}")
        return
    if a.command == "score":
        with psycopg.connect(K3D_URL) as conn:
            res = report(conn, a.build)
        digest = write_once(Path(f"results/gate-{a.build}.json"), (json.dumps(res, indent=1) + "\n").encode())
        print(json.dumps(res), f"sha256 {digest[:12]}")
        return
    res = check(a.build) if a.command == "check" else share(a.build)
    print(json.dumps(res), flush=True)
    sys.exit(res["verdict"] != "pass")


if __name__ == "__main__":
    main()
