"""Load test: simulator runs generated once, replayed from memory at a fixed pace under fresh plant and run ids, then
scored from Postgres (ingest lag against the schedule, detection to alarm, first triage) with Kafka group lag and
container CPU sampled during the run. Runs on the host against the compose stack."""

import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import psycopg
from confluent_kafka import Consumer, TopicPartition

from kingswalk import db, sim, stream
from kingswalk.evalset import W_GRID
from kingswalk.rieth import write_once

SEEDS = range(201, 221)  # fault = seed - 200; unused by the pre-trip T (1-40) and the flood (101-200)
ONSET = 60
BASE_SAMPLES = 240
CACHE = Path("data/local/load")
GROUPS = {"ingest": stream.TOPIC, "detector": stream.TOPIC, "alarm-projection": "alarms", "triage-dispatch": "alarms"}
LAG_P99_S, LAST_S, ALARM_P95_S, SLIP_P99_S = 30, 30, 5, 1
POLL_S = 5
K3D_BOOTSTRAP, K3D_URL = "127.0.0.1:19093", "postgresql://kingswalk:kingswalk@127.0.0.1:5437/kingswalk"


def base_runs() -> dict[int, list[dict]]:
    """One fault-k run per seed 200+k, from the image's simulator (record runs come from the image), cached."""
    out = {}
    for seed in SEEDS:
        path = CACHE / f"seed-{seed}-{BASE_SAMPLES}.jsonl"
        if not path.exists():
            text = subprocess.run(["docker", "compose", "run", "--rm", "-T", "app", "python", "-m", "kingswalk.sim",
                                   "--seed", str(seed), "--samples", str(BASE_SAMPLES), "--fault",
                                   f"{seed - 200}:{ONSET}"], check=True, capture_output=True, text=True).stdout
            write_once(path, text.encode())
        out[seed] = [json.loads(line) for line in path.read_text().splitlines()]
    return out


def interval(speed: float) -> float:
    return sim.SAMPLE_S / speed


def scheduled(t0: float, i: int, plants: int, sample: int, speed: float) -> float:
    """Wall time sample n (from 1) of plant i is due: starts staggered evenly over one sample interval."""
    return t0 + (i / plants + sample - 1) * interval(speed)


def plant(i: int) -> str:
    return f"load-{i}"


def offset(i: int, plants: int, late: int, late_at: int) -> int:
    """Samples plant i starts late: the last `late` plants (the step) start at sample late_at of the others."""
    return late_at - 1 if late and i >= plants - late else 0


def generate(bootstrap: str, tag: str, plants: int, samples: int, speed: float, runs: dict, late: int = 0,
             late_at: int = 1) -> dict:
    stream.ensure_topic(bootstrap)
    p = stream.Producer(bootstrap)
    seeds = list(SEEDS)
    t0 = time.time() + 2
    slips = []
    for tick in range(1, samples + offset(plants - 1, plants, late, late_at) + 1):
        for i in range(plants):
            n = tick - offset(i, plants, late, late_at)
            if not 1 <= n <= samples:
                continue
            due = scheduled(t0, i, plants, tick, speed)
            wait = due - time.time()
            if wait > 0:
                time.sleep(wait)
            r = runs[seeds[i % len(seeds)]][n - 1] | {"plant_id": plant(i), "run_id": tag}
            p.send(r["plant_id"].encode(), stream.encode(r))
            slips.append(time.time() - due)
    p.flush()
    slips.sort()
    return {"t0": t0, "produced": plants * samples, "slip_p99_s": slips[int(0.99 * (len(slips) - 1))],
            "slip_max_s": slips[-1]}


def group_lag(consumers: dict[str, Consumer], watcher: Consumer) -> dict[str, int]:
    out = {}
    for g, c in consumers.items():
        topic = GROUPS[g]
        parts = [TopicPartition(topic, k) for k in watcher.list_topics(topic, timeout=10).topics[topic].partitions]
        lag = 0
        for tp in c.committed(parts, timeout=10):
            high = watcher.get_watermark_offsets(tp, timeout=10)[1]
            lag += high - tp.offset if tp.offset >= 0 else high
        out[g] = lag
    return out


def docker_cpu() -> dict[str, list[float]]:
    """CPU % (100 = one core) and memory MiB per compose service."""
    text = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
                          capture_output=True, text=True).stdout
    out = {}
    for line in text.splitlines():
        name, cpu, mem = line.split("\t")
        if name.startswith("kingswalk-"):
            used = mem.split("/")[0].strip()
            mib = float(used[:-3]) * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[used[-3:]]
            out[name.removeprefix("kingswalk-").rsplit("-", 1)[0]] = [float(cpu.rstrip("%")), round(mib)]
    return out


def k3d_cpu() -> dict[str, list[float]]:
    """The same per pod from metrics-server (k3s scrapes every 15 s, so 5 s polls repeat values); {} until ready."""
    text = subprocess.run(["kubectl", "--context", "k3d-kingswalk", "-n", "kingswalk", "top", "pods", "--no-headers"],
                          capture_output=True, text=True).stdout
    return {name: [int(cpu.rstrip("m")) / 10, int(mem.rstrip("Mi"))]
            for name, cpu, mem in (line.split() for line in text.splitlines())}


class DetectorWatch:
    """Per poll: detector replicas; across polls, every partition-assignment log line (a pod's lines are read while
    it lives, so a pod removed by scale-down keeps the lines already seen)."""

    def __init__(self):
        self.assignments: set[str] = set()

    def __call__(self) -> dict:
        k = ["kubectl", "--context", "k3d-kingswalk", "-n", "kingswalk"]
        out = subprocess.run(k + ["get", "deployment", "detector", "-o", "jsonpath={.status.readyReplicas}"],
                             capture_output=True, text=True).stdout
        logs = subprocess.run(k + ["logs", "-l", "app=detector", "--prefix", "--timestamps", "--tail=-1",
                                   "--max-log-requests", "12"], capture_output=True, text=True).stdout
        self.assignments |= {line for line in logs.splitlines() if "assigned partitions" in line}
        return {"replicas": int(out or 0)}


class Monitor(threading.Thread):
    def __init__(self, bootstrap: str, cpu=docker_cpu, watch=None):
        super().__init__(daemon=True)
        self.cpu, self.watch = cpu, watch
        self.consumers = {g: Consumer({"bootstrap.servers": bootstrap, "group.id": g}) for g in GROUPS}
        self.watcher = Consumer({"bootstrap.servers": bootstrap, "group.id": "load-monitor"})
        self.series: list[dict] = []
        self.stop = threading.Event()

    def sample(self) -> dict:
        s = {"t": time.time(), "lag": group_lag(self.consumers, self.watcher), "cpu": self.cpu(), **(self.watch() if self.watch else {})}
        self.series.append(s)
        return s

    def run(self):
        while not self.stop.wait(POLL_S):
            self.sample()


def pg_skew_s(url: str) -> float:
    """Postgres clock minus host clock (the Docker VM's clock can drift from Windows')."""
    with psycopg.connect(url) as conn:
        a = time.time()
        pg = conn.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0]
        b = time.time()
    return float(pg) - (a + b) / 2


def pct_sql(expr: str) -> str:
    return ", ".join(f"percentile_cont({q}) WITHIN GROUP (ORDER BY {expr})" for q in (0.5, 0.95, 0.99)) + f", max({expr})"


def score(url: str, tag: str, t0: float, plants: int, samples: int, speed: float, skew: float, late: int = 0,
          late_at: int = 1) -> dict:
    """Seconds; lag = ingested_at (on the host clock) minus the sample's scheduled send time."""
    iv = interval(speed)
    off = f"CASE WHEN substr(e.plant_id, 6)::int >= {plants - late} THEN {offset(plants - 1, plants, late, late_at)} ELSE 0 END"
    lag = (f"extract(epoch FROM e.ingested_at) - {skew} - ({t0} + (substr(e.plant_id, 6)::int / {plants}::float "
           f"+ e.sample + {off} - 1) * {iv})")
    with psycopg.connect(url) as conn:
        q = lambda sql: conn.execute(sql, (tag,)).fetchone()
        stored = q("SELECT count(*) FROM event_log e WHERE run_id = %s")[0]
        ingest = q(f"SELECT {pct_sql(lag)} FROM event_log e WHERE run_id = %s")
        last = q(f"SELECT max({lag}) FROM event_log e WHERE run_id = %s AND sample = {samples}")[0]
        alarm = q(f"SELECT count(*), {pct_sql('extract(epoch FROM a.stored_at - e.ingested_at)')} FROM alarm a "
                  "JOIN event_log e ON e.plant_id = a.plant_id AND e.run_id = a.run_id AND e.sample = a.raised_sample "
                  "WHERE a.run_id = %s")
        first = conn.execute(
            f"SELECT count(*), {pct_sql('ms')} FROM (SELECT min(extract(epoch FROM t.stored_at - e.ingested_at)) ms "
            "FROM triage t JOIN alarm a USING (alarm_id) JOIN event_log e ON e.plant_id = a.plant_id "
            "AND e.run_id = a.run_id AND e.sample = greatest(t.window_end_sample, a.raised_sample) "
            "WHERE a.run_id = %s AND t.path = 'specialist' GROUP BY t.alarm_id) f", (tag,)).fetchone()
        room = f"onset_sample + {min(W_GRID) - 1} <= {samples}"  # else the run ends before the smallest window fills
        unshelved, too_late = q(f"SELECT count(*) FILTER (WHERE {room}), count(*) FILTER (WHERE NOT ({room})) "
                                "FROM alarm WHERE run_id = %s AND NOT shelved")
        triaged = q(f"SELECT count(*) FROM alarm a WHERE run_id = %s AND NOT shelved AND {room} AND EXISTS "
                    "(SELECT 1 FROM triage t WHERE t.alarm_id = a.alarm_id AND t.path = 'specialist')")[0]
    keys = ("p50", "p95", "p99", "max")
    return {"stored": stored, "ingest_lag_s": dict(zip(keys, ingest)), "last_sample_lag_s": last,
            "alarms": alarm[0], "alarm_s": dict(zip(keys, alarm[1:])), "unshelved_alarms": unshelved,
            "triaged_alarms": triaged, "alarms_too_late_for_a_window": too_late,
            "first_triage_s": dict(zip(keys, first[1:]))}


def verdict(cell: dict) -> dict:
    """The knee rule, fixed before any run (docs/DECISIONS, unit 11): pass, fail, or void (the generator lagged)."""
    if cell["slip_p99_s"] > SLIP_P99_S:
        return {"result": "void", "why": [f"generator slip p99 {cell['slip_p99_s']:.2f} s"]}
    why = []
    if (cell["ingest_lag_s"]["p99"] or 0) >= LAG_P99_S:
        why.append(f"ingest lag p99 {cell['ingest_lag_s']['p99']:.1f} s")
    if cell["last_sample_lag_s"] is None or cell["last_sample_lag_s"] >= LAST_S:
        why.append(f"last sample lag {cell['last_sample_lag_s']} s")
    if cell["alarms"] and cell["alarm_s"]["p95"] >= ALARM_P95_S:
        why.append(f"detection to alarm p95 {cell['alarm_s']['p95']:.1f} s")
    if cell["stored"] != cell["produced"] or cell["triaged_alarms"] != cell["unshelved_alarms"]:
        why.append(f"lost: stored {cell['stored']}/{cell['produced']}, triaged {cell['triaged_alarms']}/"
                   f"{cell['unshelved_alarms']}")
    return {"result": "fail" if why else "pass", "why": why}


def recovery_s(series: list[dict], t_step: float, t_end: float, ceiling: float) -> float | None:
    """Seconds from the step until detector lag stays under `ceiling` messages to the end of sending; None if never."""
    window = [s for s in series if t_step <= s["t"] <= t_end]
    over = [s["t"] for s in window if s["lag"]["detector"] >= ceiling]
    if not over:
        return 0.0
    after = [s["t"] for s in window if s["t"] > over[-1]]
    return round(after[0] - t_step, 1) if after else None


def replica_minutes(series: list[dict], t0: float, t_end: float) -> float:
    window = [s for s in series if t0 <= s["t"] <= t_end]
    return round(sum(a["replicas"] * (b["t"] - a["t"]) for a, b in zip(window, window[1:])) / 60, 2)


def step_score(url: str, cell: dict, late_at: int, ref: str | None) -> dict:
    """The unit 14 autoscaler metrics (rule fixed 2026-12-06): post-step alarm delay, lag recovery, replica-minutes,
    assignments, and alarm agreement with a reference run of the same profile."""
    iv, tag = interval(cell["speed"]), cell["run_id"]
    t_step = cell["t0"] + (late_at - 1) * iv
    t_end = cell["t0"] + (cell["samples_per_plant"] + late_at - 1) * iv
    rate = cell["plants"] * cell["speed"] / sim.SAMPLE_S
    with psycopg.connect(url) as conn:
        post = conn.execute(f"SELECT count(*), {pct_sql('extract(epoch FROM a.stored_at - e.ingested_at)')} FROM alarm a "
                            "JOIN event_log e ON e.plant_id = a.plant_id AND e.run_id = a.run_id AND e.sample = "
                            "a.raised_sample WHERE a.run_id = %s AND extract(epoch FROM e.ingested_at) - %s >= %s",
                            (tag, cell["pg_skew_s"], t_step)).fetchone()
        keys = lambda run: set(conn.execute("SELECT plant_id, onset_sample, source FROM alarm WHERE run_id = %s",
                                            (run,)).fetchall())
        mine, theirs = keys(tag), keys(ref) if ref else None
    out = {"t_step": t_step, "post_step_alarms": post[0],
           "post_step_alarm_s": dict(zip(("p50", "p95", "p99", "max"), post[1:])),
           "lag_recovery_s": recovery_s(cell["series"], t_step, t_end, LAG_P99_S * rate),
           "replica_minutes": replica_minutes(cell["series"], cell["t0"], t_end), "reference": ref}
    if theirs is not None:
        out |= {"agreement": round(len(mine & theirs) / max(1, len(theirs)), 4), "extra_alarms": len(mine - theirs),
                "reference_alarms": len(theirs)}
    return out


def worst(runs: list[dict]) -> dict:
    """An autoscaler judged by its worse runs: lowest agreement, highest post-step alarm p95 and replica-minutes."""
    return {"agreement": min(r["agreement"] for r in runs),
            "p95": max(r["post_step_alarm_s"]["p95"] or 0 for r in runs),
            "replica_minutes": max(r["replica_minutes"] for r in runs)}


def winner(a: list[dict], b: list[dict], names=("hpa", "keda")) -> tuple[str, str]:
    """The unit 14 rule, fixed before any run (DECISIONS 2026-12-06): agreement (> 1 point), then the 5 s alarm SLO,
    then p95 (> 20% gap), then replica-minutes. Returns (winner, the step that decided)."""
    x, y = worst(a), worst(b)
    if abs(x["agreement"] - y["agreement"]) > 0.01:
        return names[x["agreement"] < y["agreement"]], "agreement"
    if (x["p95"] < ALARM_P95_S) != (y["p95"] < ALARM_P95_S):
        return names[x["p95"] >= ALARM_P95_S], "alarm SLO"
    if abs(x["p95"] - y["p95"]) > 0.2 * max(x["p95"], y["p95"]):
        return names[x["p95"] > y["p95"]], "alarm p95"
    return names[x["replica_minutes"] > y["replica_minutes"]], "replica-minutes"


def summarize(series: list[dict]) -> dict:
    """Per group: max lag and lag at the end; per service: max and mean CPU %, max memory."""
    lag = {g: {"max": max(s["lag"][g] for s in series), "end": series[-1]["lag"][g]} for g in GROUPS}
    names = {n for s in series for n in s["cpu"]}
    cpu = {}
    for n in sorted(names):
        v = [s["cpu"][n] for s in series if n in s["cpu"]]
        cpu[n] = {"cpu_max": max(c for c, _ in v), "cpu_mean": round(sum(c for c, _ in v) / len(v), 1),
                  "mem_max_mib": max(m for _, m in v)}
    return {"group_lag": lag, "services": cpu}


def run(bootstrap: str, tag: str, plants: int, samples: int, speed: float, note: str, drain_s: float,
        url: str | None = None, cpu=docker_cpu, watch=None, late: int = 0, late_at: int = 1) -> dict:
    url = url or db.database_url()
    runs = base_runs()
    with psycopg.connect(url) as conn:
        size0 = conn.execute("SELECT pg_total_relation_size('event_log'), count(*) FROM event_log").fetchone()
    skew = pg_skew_s(url)
    mon = Monitor(bootstrap, cpu, watch)
    mon.sample()
    mon.start()
    gen = generate(bootstrap, tag, plants, samples, speed, runs, late, late_at)
    sent_at = time.time()
    while time.time() - sent_at < drain_s:  # drained: every group caught up and the dispatcher's streams ended
        time.sleep(POLL_S)
        if mon.series and not any(mon.series[-1]["lag"].values()):
            break
    mon.stop.set()
    mon.join()
    drained = not any(mon.sample()["lag"].values())
    with psycopg.connect(url) as conn:
        size1 = conn.execute("SELECT pg_total_relation_size('event_log'), count(*) FROM event_log").fetchone()
    cell = {"run_id": tag, "note": note, "speed": speed, "plants": plants, "samples_per_plant": samples,
            "rate_samples_per_s": round(plants * speed / sim.SAMPLE_S, 1), "onset": ONSET, "seeds": [SEEDS[0], SEEDS[-1]],
            "pg_skew_s": round(skew, 3), **gen, "drained": drained, "drain_s": round(time.time() - sent_at),
            "late_plants": late, "late_at": late_at, **score(url, tag, gen["t0"], plants, samples, speed, skew, late, late_at),
            "event_log_bytes_per_row": round((size1[0] - size0[0]) / max(1, size1[1] - size0[1])),
            **summarize(mon.series), "series": mon.series}
    cell["verdict"] = verdict(cell)
    return cell


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.load", description=__doc__)
    p.add_argument("command", choices=["prepare", "run"])
    p.add_argument("--tag", help="run id for this cell; never reuse one")
    p.add_argument("--plants", type=int, default=10)
    p.add_argument("--samples", type=int, default=BASE_SAMPLES)
    p.add_argument("--speed", type=float, default=100, help="times real time; the dispatcher must run at the same pace")
    p.add_argument("--note", default="", help="what else ran on the machine")
    p.add_argument("--drain", type=float, default=900, help="seconds to wait for the stack to catch up")
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--k3d", action="store_true", help="against the k3d cluster (Kafka 19093, Postgres 5437)")
    p.add_argument("--late", type=int, default=0, help="step profile: this many of the plants start late")
    p.add_argument("--late-at", type=int, default=60, help="sample of the others at which the late plants start")
    p.add_argument("--reference", help="run id of the same profile at fixed replicas, for alarm agreement")
    a = p.parse_args(argv)
    if a.command == "prepare":
        print(f"{sum(map(len, base_runs().values()))} base samples cached in {CACHE}", file=sys.stderr)
        return
    if not a.tag or not 1 <= a.samples <= BASE_SAMPLES:
        raise SystemExit(f"--tag is required and --samples must be 1-{BASE_SAMPLES}")
    watch = DetectorWatch() if a.k3d else None
    bootstrap, url, cpu = (K3D_BOOTSTRAP, K3D_URL, k3d_cpu) if a.k3d else (a.bootstrap, db.database_url(), docker_cpu)
    late_at = a.late_at if a.late else 1
    cell = run(bootstrap, a.tag, a.plants, a.samples, a.speed, a.note, a.drain, url, cpu, watch, a.late, late_at)
    cell["target"] = "k3d" if a.k3d else "compose"
    if watch:
        cell["detector_assignments"] = sorted(watch.assignments)
    if a.late:
        cell["step"] = step_score(url, cell, late_at, a.reference)
    digest = write_once(Path(f"results/load-{a.tag}.json"), (json.dumps(cell, indent=1, default=str) + "\n").encode())
    print(json.dumps({k: v for k, v in cell.items() if k != "series"}, indent=1, default=str), f"\nsha256 {digest[:12]}")


if __name__ == "__main__":
    main()
