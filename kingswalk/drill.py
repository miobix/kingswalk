"""Alert drills on the k3d cluster: break one thing, wait for its alerts in Alertmanager, apply the runbook's fix, wait
until every alert the drill raised has cleared, and record when each fired and cleared (results/drill-TAG.json).

ingest: ingest scaled to 0 while 70 plants publish (33,600 samples): ServiceDown and ConsumerLagHigh; fix = scale to 1.
dlq: a bad-migration stand-in (a check constraint on today's event_log partition rejecting one drill plant), then one
valid sample from that plant: retried 3 times, then dead-lettered: DLQMessage; fix = drop the constraint, then
`ingest replay` (the row lands)."""

import argparse
import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from kingswalk.rieth import write_once

KUBECTL = ["kubectl", "--context", "k3d-kingswalk", "-n", "kingswalk"]
POLL_S = 5
LOAD_PLANTS, LOAD_SAMPLES = 70, 480
WATCH = {
    "ingest": {"ServiceDown": {"job": "ingest"}, "ConsumerLagHigh": {"consumergroup": "ingest"}},
    "dlq": {"DLQMessage": {"topic": "sensor.samples.dlq"}},
}
DRILL_PLANT = "drill-dlq"
ONE_SAMPLE = f"""
from kingswalk import stream
p = stream.Producer("kafka:9092")
p.send(b"{DRILL_PLANT}", stream.encode(dict(plant_id="{DRILL_PLANT}", run_id="{{tag}}", sample=1, time_ms=0,
                                            xmeas=[0.0] * 41, xmv=[0.0] * 11)))
p.flush()
"""


def kubectl(*args: str) -> str:
    return subprocess.run([*KUBECTL, *args], check=True, capture_output=True, text=True).stdout


def active() -> list[dict]:
    """Label sets of Alertmanager's active alerts, read inside its pod (no port-forward)."""
    out = kubectl("exec", "deploy/alertmanager", "--", "wget", "-qO-",
                  "http://127.0.0.1:9093/api/v2/alerts?active=true&silenced=false&inhibited=false")
    return [a["labels"] for a in json.loads(out)]


def prom(query: str) -> float | None:
    out = kubectl("exec", "deploy/prometheus", "--", "wget", "-qO-",
                  "http://127.0.0.1:9090/api/v1/query?query=" + query.replace(" ", "%20"))
    r = json.loads(out)["data"]["result"]
    return float(r[0]["value"][1]) if r else None


class Timeline:
    """When each watched alert first fired and later cleared, plus any other alert the drill raised."""

    def __init__(self, watch: dict[str, dict], baseline: list[dict]):
        self.watch, self.fired, self.cleared = watch, {}, {}
        self.before = {a["alertname"] for a in baseline}
        self.others: dict[str, float] = {}

    def see(self, alerts: list[dict], t: float) -> None:
        names = {a["alertname"] for a in alerts}
        for name, want in self.watch.items():
            on = any(a["alertname"] == name and all(a.get(k) == v for k, v in want.items()) for a in alerts)
            if on:
                self.fired.setdefault(name, t)
                self.cleared.pop(name, None)
            elif name in self.fired:
                self.cleared.setdefault(name, t)
        for name in names - self.before - set(self.watch):
            self.others.setdefault(name, t)
        for name in list(self.others):
            if name not in names:
                self.cleared.setdefault(name, t)

    def all_fired(self) -> bool:
        return set(self.fired) == set(self.watch)

    def all_cleared(self) -> bool:
        return set(self.cleared) >= set(self.fired) | set(self.others)


def wait(tl: Timeline, done: Callable[[], bool], t0: float, timeout_s: float) -> bool:
    end = time.time() + timeout_s
    while time.time() < end:
        tl.see(active(), round(time.time() - t0))
        if done():
            return True
        time.sleep(POLL_S)
    return False


def psql(sql: str) -> str:
    return kubectl("exec", "db-0", "--", "psql", "-U", "kingswalk", "-v", "ON_ERROR_STOP=1", "-tAc", sql).strip()


def today_partition() -> str:
    return psql("SELECT 'event_log_' || to_char(now() AT TIME ZONE 'UTC', 'YYYYMMDD')")


def run(kind: str, tag: str) -> dict:
    watch = WATCH[kind]
    baseline = active()
    if busy := [a for a in baseline if a["alertname"] in watch]:
        raise SystemExit(f"already firing before the drill: {busy}")
    tl, t0 = Timeline(watch, baseline), time.time()
    res: dict = {"tag": tag, "drill": kind}
    part = ""
    if kind == "ingest":
        kubectl("scale", "deployment/ingest", "--replicas=0")
        loop = (f"for i in $(seq {LOAD_PLANTS}); do python -m kingswalk.sim --seed $i --samples {LOAD_SAMPLES} "
                f"--plant-id drill-$i --run-id {tag}-$i --kafka kafka:9092 >/dev/null || exit 1; done")
        kubectl("run", f"drill-load-{tag}", "--image=kingswalk:k3d", "--image-pull-policy=Never", "--restart=Never",
                "--command", "--", "sh", "-c", loop)
        res["load_samples"] = LOAD_PLANTS * LOAD_SAMPLES
    else:
        part = res["partition"] = today_partition()
        psql(f"ALTER TABLE {part} ADD CONSTRAINT drill_reject CHECK (plant_id <> '{DRILL_PLANT}') NOT VALID")
        kubectl("run", f"drill-dlq-{tag}", "--rm", "-i", "--quiet", "--image=kingswalk:k3d",
                "--image-pull-policy=Never", "--restart=Never", "--command", "--",
                "python", "-c", ONE_SAMPLE.format(tag=tag))
    try:
        ok = wait(tl, tl.all_fired, t0, 900)
    finally:  # the fix runs whatever happened, so a failed drill never leaves the stack broken
        res["fix_at_s"] = round(time.time() - t0)
        if kind == "ingest":
            res["fix"] = "kubectl scale deployment/ingest --replicas=1"
            kubectl("scale", "deployment/ingest", "--replicas=1")
        else:
            res["fix"] = "drop the constraint, then replay from the ingest pod (it has the database secret)"
            psql(f"ALTER TABLE {part} DROP CONSTRAINT IF EXISTS drill_reject")
            kubectl("exec", "deploy/ingest", "--", "python", "-m", "kingswalk.ingest", "replay",
                    "--bootstrap", "kafka:9092", "--by", f"drill-{tag}")
    ok = wait(tl, tl.all_cleared, t0, 1200) and ok
    if kind == "ingest":
        kubectl("delete", "pod", f"drill-load-{tag}", "--wait=false")
        res["peak_lag"] = prom('max_over_time(sum(kafka_consumergroup_lag{consumergroup="ingest",'
                               'topic="sensor.samples"})[30m:15s])')
    else:
        res["replayed_error"] = psql(f"SELECT error FROM dlq_replay WHERE replayed_by = 'drill-{tag}' "
                                     "ORDER BY replayed_at DESC LIMIT 1")
        res["row_stored_after_replay"] = psql(f"SELECT count(*) FROM event_log WHERE plant_id = '{DRILL_PLANT}' "
                                              f"AND run_id = '{tag}'") == "1"
    res |= {"fired_s": tl.fired, "cleared_s": tl.cleared, "also_fired_s": tl.others, "complete": ok}
    return res


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.drill", description=__doc__)
    p.add_argument("kind", choices=sorted(WATCH))
    p.add_argument("--tag", required=True, help="fresh per drill: names the pods, the runs and the results file")
    a = p.parse_args(argv)
    res = run(a.kind, a.tag)
    print(json.dumps(res))
    write_once(Path(f"results/drill-{a.tag}.json"), (json.dumps(res, indent=1) + "\n").encode())
    if not res["complete"]:
        raise SystemExit("drill incomplete: an alert did not fire or did not clear in time")


if __name__ == "__main__":
    main()
