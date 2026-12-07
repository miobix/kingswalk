"""Unit 9's eval read (tune; held_out at cycle ends only): one half's Rieth runs replayed through the running stack at
a fixed pace, then each run's first detector alarm after the fault's onset scored at W 10, 20 and 40 beside the batch
labels on the same model, with latency in plant samples and wall time from the moment an answer was possible to its
stored row; with the LLM on, explanations and shed answers are counted too."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import psycopg

from kingswalk import alarms, db, evalset, sim, specialist, stream
from kingswalk.detect import UNOBSERVABLE, first_alarm
from kingswalk.rieth import split_id, split_runs, write_once
from kingswalk.v1.sensor_pb2 import SensorSample

HALVES = ("tune", "held_out")
ONSET = evalset.SPLITS["tune"][1]  # the fault is active from ONSET + 1
assert all(evalset.SPLITS[h][1] == ONSET for h in HALVES)
SAMPLES = 960


def plant(fault: int, run: int) -> str:
    return f"rieth-f{fault:02d}-r{run:03d}"


def half_runs(rieth: Path, half: str) -> list[tuple[int, int, np.ndarray]]:
    """(fault, run, samples x 52) for every run of the half: fault-free (fault 0) and faults 1-20."""
    out = []
    for f in range(21):
        runs, x = split_runs(half, "faultfree_testing" if f == 0 else "faulty_testing", rieth, f or None)
        out += [(f, int(r), xr) for r, xr in zip(runs, x)]
    return out


def replay(rieth: Path, bootstrap: str, tag: str, speed: float, half: str = "tune", faults: list[int] | None = None,
           samples: int = SAMPLES) -> int:
    """The half's runs (optionally some faults only) as concurrent plants, sample by sample up to samples, paced at
    speed times real time; run id = tag."""
    runs = [r for r in half_runs(rieth, half) if faults is None or r[0] in faults]
    p = stream.Producer(bootstrap)
    start, n = time.monotonic(), 0
    for i in range(samples):
        time.sleep(max(0.0, start + i * sim.SAMPLE_S / speed - time.monotonic()))
        for f, r, x in runs:
            p.send(plant(f, r).encode(), SensorSample(
                plant_id=plant(f, r), run_id=tag, sample=i + 1, time_ms=(i + 1) * sim.SAMPLE_S * 1000,
                xmeas=list(x[i, :41]), xmv=list(x[i, 41:]), active_faults=[f] if f and i + 1 > ONSET else []
            ).SerializeToString())
            n += 1
        if i % 100 == 0:
            print(f"sample {i + 1}/{samples}, {n} sent", flush=True)
    p.flush()
    return n


def pct(v: list[float]) -> dict:
    a = np.array(v, float)
    return {"n": len(a)} | ({k: float(np.percentile(a, q)) for k, q in (("p50", 50), ("p95", 95))} | {"max": float(a.max())}
                            if len(a) else {})


def explanations(conn, tag: str) -> dict | None:
    """Per priority: explained, shed by reason, explanations naming another fault, and explanation latency (stored
    minus the alarm's first specialist row); None when the run has no LLM or shed rows (LLM off)."""
    rows = conn.execute(
        "SELECT a.priority, t.path, t.explanation, extract(epoch FROM t.stored_at - f.first) * 1000 FROM triage t "
        "JOIN alarm a USING (alarm_id) JOIN (SELECT alarm_id, min(stored_at) AS first FROM triage "
        "WHERE path = 'specialist' GROUP BY alarm_id) f USING (alarm_id) "
        "WHERE a.run_id = %s AND t.path IN ('llm', 'shed')", (tag,)).fetchall()
    if not rows:
        return None
    out: dict[str, dict] = {}
    for priority, path, text, ms in rows:
        o = out.setdefault(priority, {"explained": 0, "contradicted": 0, "shed": {}, "llm_ms": []})
        if path == "llm":
            o["explained"] += 1
            o["contradicted"] += text.startswith("[names ")
            o["llm_ms"].append(ms)
        else:
            reason = text.removeprefix("shed: ").split(";")[0]
            o["shed"][reason] = o["shed"].get(reason, 0) + 1
    for o in out.values():
        o["llm_ms"] = pct(o["llm_ms"])
    return dict(sorted(out.items()))


def score(rieth: Path, tag: str, speed: float, url: str | None = None, half: str = "tune") -> dict:
    model = specialist.Exported.load()
    det, cal = evalset.fitted(rieth)
    runs = half_runs(rieth, half)
    with psycopg.connect(url or db.database_url()) as conn:
        rows = conn.execute(
            "SELECT a.plant_id, a.source, a.onset_sample, a.raised_sample, a.shelved, t.window_samples, "
            "t.anchor_sample, t.fault_class FROM alarm a LEFT JOIN triage t ON t.alarm_id = a.alarm_id "
            "AND t.path = 'specialist' WHERE a.run_id = %s",
            (tag,)).fetchall()
        lat = conn.execute(
            "SELECT a.source, t.window_samples, extract(epoch FROM t.stored_at - e.ingested_at) * 1000, "
            "(SELECT count(*) FROM event_log l WHERE l.plant_id = a.plant_id AND l.run_id = a.run_id "
            " AND l.sample > e.sample AND l.ingested_at <= t.stored_at) "
            "FROM triage t JOIN alarm a USING (alarm_id) JOIN event_log e ON e.plant_id = a.plant_id "
            "AND e.run_id = a.run_id AND e.sample = greatest(t.window_end_sample, a.raised_sample) "
            "WHERE a.run_id = %s AND t.path = 'specialist'", (tag,)).fetchall()
        expl = explanations(conn, tag)
    if not rows:
        raise SystemExit(f"no alarms for run id {tag}: replay first, and wait until the stack is idle")
    by_plant: dict[str, list] = {}
    for r in rows:
        by_plant.setdefault(r[0], []).append(r[1:])

    ws = model.ws
    per_w = {w: {"n": 0, "correct": 0, "matched": 0, "equal": 0, "batch_n": 0, "batch_correct": 0} for w in ws}
    counts = {"runs": len(runs), "no_post_onset_alarm": 0, "onset_differs": 0, "pre_onset_detector_alarms": 0,
              "fault_free_alarms": 0, "apart_alarms": 0, "missing_rows": 0}
    incomplete: list[list] = []  # alarms without all windows: plant, source, onset, windows stored
    pretrip = {g: {w: {"n": 0, "correct": 0} for w in ws} for g in ("anchored", "own_onset")}
    pretrip_alarms = {"total": 0, "anchored": 0, "own_onset": 0}
    for f, run, x in runs:
        mine = by_plant.get(plant(f, run), [])
        alarms_seen = {(src, onset, raised, shelved) for src, onset, raised, shelved, *_ in mine}
        counts["missing_rows"] += sum(1 for a in alarms_seen if not a[3]) * len(ws) - sum(
            1 for m in mine if m[4] is not None)
        for src, onset, raised, shelved in alarms_seen:
            have = sum(1 for m in mine if m[:2] == (src, onset) and m[4] is not None)
            if not shelved and have < len(ws):
                incomplete.append([plant(f, run), src, onset, have])
        if f == 0:
            counts["fault_free_alarms"] += len(alarms_seen)
            continue
        if f in UNOBSERVABLE:
            counts["apart_alarms"] += len(alarms_seen)
            continue
        counts["pre_onset_detector_alarms"] += sum(1 for a in alarms_seen if a[0] == "detector" and a[1] <= ONSET)
        for src, onset, raised, shelved, w, anchor, label in mine:
            if src == "pretrip" and w is not None:
                g = "anchored" if anchor != onset else "own_onset"
                pretrip[g][w]["n"] += 1
                pretrip[g][w]["correct"] += int(label == f)
        pretrip_alarms["total"] += sum(1 for al in alarms_seen if al[0] == "pretrip")

        a = int(first_alarm(cal.alarms(det.scores(x[None]))[evalset.ALARM], ONSET + 1)[0])
        posts = sorted(o for s, o, *_ in alarms_seen if s == "detector" and o > ONSET)
        stream_onset = posts[0] if posts else 0
        counts["no_post_onset_alarm"] += not stream_onset
        counts["onset_differs"] += bool(stream_onset) and stream_onset != a
        got = {w: label for src, onset, raised, shelved, w, anchor, label in mine
               if src == "detector" and onset == stream_onset and w is not None}
        for w in ws:
            batch = model.label(x[a - 1:a - 1 + w])[0] if a and a - 1 + w <= SAMPLES else None
            if batch is not None:
                per_w[w]["batch_n"] += 1
                per_w[w]["batch_correct"] += int(batch == f)
            if w in got:
                per_w[w]["n"] += 1
                per_w[w]["correct"] += int(got[w] == f)
                if stream_onset == a and batch is not None:
                    per_w[w]["matched"] += 1
                    per_w[w]["equal"] += int(got[w] == batch)

    for g in ("anchored", "own_onset"):  # triaged ones, counted at the smallest window
        pretrip_alarms[g] = pretrip[g][ws[0]]["n"]
    reference = json.loads(Path(f"results/specialist-{half}.json").read_text())["configs"]
    by_w = {}
    for w, v in per_w.items():
        by_w[f"w{w}"] = {
            "n": v["n"], "top1": v["correct"] / v["n"] if v["n"] else None,
            "batch_n": v["batch_n"], "batch_top1": v["batch_correct"] / v["batch_n"] if v["batch_n"] else None,
            f"specialist_{half}_top1": reference[f"alarm-w{w}"]["top1"],
            "matched_onsets": v["matched"], "equal_to_batch": v["equal"],
            "wall_ms": pct([r[2] for r in lat if r[1] == w and r[0] == "detector"]),
            "lag_samples": pct([r[3] for r in lat if r[1] == w and r[0] == "detector"]),
            "pretrip_wall_ms": pct([r[2] for r in lat if r[1] == w and r[0] == "pretrip"]),
        }
    res = {"half": half, "split_id": split_id(), "run_id": tag, "speed": speed, "sample_s": sim.SAMPLE_S,
            "specialist_sha256": specialist.MODEL_SHA256, "detector_sha256": alarms.MODEL_SHA256,
            "scored": "first detector alarm after onset, observable faults; latency from max(window end, raised)",
            "counts": counts, "incomplete": incomplete, "by_w": by_w, "pretrip_alarms": pretrip_alarms,
            "pretrip_top1": {g: {f"w{w}": v["correct"] / v["n"] if v["n"] else None for w, v in d.items()}
                             for g, d in pretrip.items()}}
    if expl:
        res["explanations"] = expl
    return res


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.triage_eval", description=__doc__)
    p.add_argument("command", choices=["replay", "score"])
    p.add_argument("--tag", required=True, help="run id for this read; never reuse one (Redis and event_log key on it)")
    p.add_argument("--speed", type=float, default=100, help="times real time (recorded with the score)")
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    p.add_argument("--half", choices=HALVES, default="tune", help="held_out: cycle ends only, a logged read")
    p.add_argument("--out", type=Path, help="score: default results/triage-<half>.json; smoke runs elsewhere")
    a = p.parse_args(argv)
    if a.command == "replay":
        print(f"published {replay(a.rieth, a.bootstrap, a.tag, a.speed, a.half)} samples as run {a.tag}")
        return
    res = score(a.rieth, a.tag, a.speed, half=a.half)
    digest = write_once(a.out or Path(f"results/triage-{a.half}.json"), (json.dumps(res, indent=1) + "\n").encode())
    print(json.dumps({k: res.get(k) for k in ("counts", "incomplete", "pretrip_alarms", "pretrip_top1",
                                              "explanations")}), f"sha256 {digest[:12]}")
    for w, v in res["by_w"].items():
        print(w, {k: v[k] for k in ("n", "top1", "batch_top1", f"specialist_{a.half}_top1", "matched_onsets",
                                     "equal_to_batch")}, "wall", v["wall_ms"], "lag", v["lag_samples"])


if __name__ == "__main__":
    main()
