"""Streaming alarms per plant on sensor.samples: the fused detector (MEDIUM) and pre-trip limits on the shutdown
variables (HIGH), raised to the alarms topic, with repeats suppressed and shelving held in Redis."""

import argparse
import hashlib
import io
import json
import logging
import os
import signal
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import redis
from confluent_kafka import TIMESTAMP_NOT_AVAILABLE, Consumer, KafkaException

from kingswalk import ingest, metrics, sim, stream
from kingswalk.detect import ALPHA, BURN_IN, CONSECUTIVE, NAIVE_H, first_alarm, p_values
from kingswalk.g1 import SIGNAL_TAGS
from kingswalk.rieth import write_once
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.sensor_pb2 import SensorSample

log = logging.getLogger("kingswalk.alarms")

TOPIC = "alarms"
MODEL_FILE = Path(__file__).resolve().parent.parent / "data" / "detector.npz"
MODEL_SHA256 = "98a435db4c9f2823a574d67fc89f582f3d0381b7a016297ecdd6035d8f2f952a"
HEARTBEAT = Path("/tmp/detector.alive")
TOP = 3
CLEAR = 20  # samples without a qualifying run before the same source may raise a new alarm for a plant
KEY_TTL_S = 24 * 3600
IDLE_S = 24 * 3600  # plants silent this long leave memory; the same reset as a partition revoke
PRETRIP_T: float | None = 0.45  # tuned: results/pretrip-tune.json, criterion in DECISIONS
T_GRID = tuple(round(0.30 + 0.05 * i, 2) for i in range(14))
WARNING = 10  # samples (30 min) the pre-trip alarm must precede a trip
TUNE_SEEDS, CONFIRM_SEEDS = range(1, 21), range(21, 41)


def _level(m3: float, zero: float, span: float) -> float:
    return (m3 * 35.3145 - zero) / span * 100


# XMEAS index (0-based) -> (low, high) shutdown limit in measured units: sim/teprob.f:702-710, levels via 686-693
LIMITS = {6: (None, 3000.0), 7: (_level(2, 84.6, 666.7), _level(24, 84.6, 666.7)), 8: (None, 175.0),
          11: (_level(1, 27.5, 290.0), _level(12, 27.5, 290.0)), 14: (_level(1, 78.25, 156.5), _level(8, 78.25, 156.5))}


def margin_used(xmeas: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Fraction of the normal-to-limit margin used, per shutdown variable (last axis, LIMITS order)."""
    out = []
    for i, (lo, hi) in LIMITS.items():
        d = xmeas[..., i] - normal[i]
        out.append(np.maximum(d / (hi - normal[i]) if hi is not None else 0 * d,
                              d / (lo - normal[i]) if lo is not None else 0 * d))
    return np.stack(out, axis=-1)


class Model:
    def __init__(self, a):
        self.mu, self.sd, self.inv, self.mean_r, self.inv_r = a["mu"], a["sd"], a["inv"], a["mean_r"], a["inv_r"]
        self.first_md, self.first_naive, self.fused = a["first_md"], a["first_naive"], a["fused"]
        n = len(self.fused)
        self.threshold = float(np.sort(self.fused)[n - int(ALPHA * (n + 1) - 1) - 1])  # alarm iff statistic above

    @classmethod
    def load(cls, path: Path = MODEL_FILE) -> "Model":
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
            raise ValueError(f"{path} is not the pinned detector; rebuild with python -m kingswalk.detect --export")
        return cls(np.load(io.BytesIO(data)))

    def score(self, z: np.ndarray, back: np.ndarray | None) -> tuple[float, float, np.ndarray]:
        """Fused p-value and statistic for one standardized sample, and the louder detector's signal contributions."""
        c_md = z * (self.inv @ z)
        lp_md = -np.log(p_values(self.first_md, np.array([c_md.sum()]))[0])
        c, lp = c_md, lp_md
        if back is not None:
            d = z - back - self.mean_r
            c_nv = d * (self.inv_r @ d)
            lp_nv = -np.log(p_values(self.first_naive, np.array([c_nv.sum()]))[0])
            if lp_nv > lp_md:
                c, lp = c_nv, lp_nv
        return float(p_values(self.fused, np.array([lp]))[0]), float(lp), c


@dataclass
class Plant:
    run_id: str
    last: int = 0
    hist: deque = field(default_factory=lambda: deque(maxlen=NAIVE_H + 1))
    streak: dict = field(default_factory=lambda: {"detector": 0, "pretrip": 0})
    detector_onset: int = 0
    seen: float = 0.0


class Alarmer:
    """Per-plant state in memory; what must survive a restart or a rebalance (the last sample of each qualifying run,
    and shelving) lives in Redis. Without Redis it keeps raising alarms, and repeats may be raised again."""

    def __init__(self, model: Model, store, pretrip_t: float | None = PRETRIP_T,
                 clock: Callable[[], float] = time.monotonic):
        self.model, self.store, self.t, self.clock = model, store, pretrip_t, clock
        self.plants: dict[str, Plant] = {}
        self.counts = metrics.Counts("detector", "samples", "raised", "repeats", "shelved", "duplicates", "evicted")
        self.store_down_until = 0.0

    def _redis(self, call: Callable, default=None):
        if time.monotonic() < self.store_down_until:
            return default
        try:
            v = call()
        except redis.RedisError as e:
            if not self.store_down_until:
                log.warning("redis unavailable, repeats may be raised again: %s", e)
            self.store_down_until = time.monotonic() + 5
            return default
        if self.store_down_until:
            log.info("redis back")
            self.store_down_until = 0.0
        return v

    def on_sample(self, s: SensorSample) -> list[Alarm]:
        p = self.plants.get(s.plant_id)
        if p is None or p.run_id != s.run_id:
            p = self.plants[s.plant_id] = Plant(s.run_id)
        p.seen = self.clock()
        if s.sample <= p.last:
            self.counts["duplicates"] += 1
            return []
        if s.sample != p.last + 1:
            p.hist.clear()
            p.streak = dict.fromkeys(p.streak, 0)
        p.last = s.sample
        self.counts["samples"] += 1
        x = np.array([*s.xmeas, *s.xmv])
        z = (x - self.model.mu) / self.model.sd
        p.hist.append(z)
        pv, stat, contrib = self.model.score(z, p.hist[0] if len(p.hist) == NAIVE_H + 1 else None)
        live = s.sample > BURN_IN
        out = [self._step(p, s, "detector", live and pv <= ALPHA, lambda a: self._detector(a, stat, contrib))]
        if self.t is not None:
            used = margin_used(x, self.model.mu)
            out.append(self._step(p, s, "pretrip", live and used.max() >= self.t, lambda a: self._pretrip(a, used)))
        return [a for a in out if a is not None]

    def evict(self, idle_s: float = IDLE_S) -> int:
        cutoff = self.clock() - idle_s
        gone = [k for k, p in self.plants.items() if p.seen < cutoff]
        for k in gone:
            del self.plants[k]
        self.counts["evicted"] += len(gone)
        return len(gone)

    def _step(self, p: Plant, s: SensorSample, source: str, over: bool, fill: Callable) -> Alarm | None:
        n = p.streak[source] = p.streak[source] + 1 if over else 0
        if n < CONSECUTIVE:
            return None
        key = f"kingswalk:active:{s.plant_id}:{s.run_id}:{source}"
        # One atomic SET ... GET: two replicas briefly owning a plant (rebalance) cannot both see "no previous run".
        prev = self._redis(lambda: self.store.set(key, s.sample, ex=KEY_TTL_S, get=n == CONSECUTIVE))
        prev = prev if n == CONSECUTIVE else None
        if n > CONSECUTIVE:
            return None
        onset = s.sample - CONSECUTIVE + 1
        if prev is not None and onset - int(prev) <= CLEAR:
            self.counts["repeats"] += 1
            return None
        shelved = bool(self._redis(lambda: self.store.exists(f"kingswalk:shelved:{s.plant_id}"), 0))
        a = Alarm(alarm_id=f"{s.plant_id}/{s.run_id}/{onset}/{source}", plant_id=s.plant_id, run_id=s.run_id,
                  onset_sample=onset, raised_sample=s.sample, shelved=shelved, source=source)
        fill(a)
        if source == "detector":
            p.detector_onset = onset
        else:
            a.detector_onset_sample = p.detector_onset
        self.counts["shelved" if shelved else "raised"] += 1
        return a

    def _detector(self, a: Alarm, stat: float, contrib: np.ndarray) -> None:
        a.priority = Alarm.PRIORITY_MEDIUM
        a.signals.extend(SIGNAL_TAGS[i] for i in np.argsort(-contrib)[:TOP])
        a.statistic, a.threshold = stat, self.model.threshold

    def _pretrip(self, a: Alarm, used: np.ndarray) -> None:
        a.priority = Alarm.PRIORITY_HIGH
        tags = [SIGNAL_TAGS[i] for i in LIMITS]
        a.signals.extend(tags[j] for j in np.argsort(-used) if used[j] >= self.t)
        a.statistic, a.threshold = float(used.max()), self.t


def redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://127.0.0.1:6380/0")


def connect_redis(url: str | None = None) -> redis.Redis:
    return redis.Redis.from_url(url or redis_url(), decode_responses=True, socket_timeout=0.5,
                                socket_connect_timeout=0.5)


def run(bootstrap: str, store=None, source: str = stream.TOPIC, topic: str = TOPIC, group: str = "detector",
        idle_s: float = 0, stop: Callable[[], bool] = lambda: False, heartbeat: Path | None = None,
        model: Model | None = None) -> dict:
    """Consumes until stop() or, if idle_s > 0, until nothing arrived for idle_s after partitions were assigned.
    Alarms are flushed to Kafka before the offsets that raised them are committed."""
    stream.ensure_topic(bootstrap, source)
    stream.ensure_topic(bootstrap, topic)
    a = Alarmer(model or Model.load(), store if store is not None else connect_redis())
    producer = stream.Producer(bootstrap, topic)
    c = Consumer({"bootstrap.servers": bootstrap, "group.id": group, "auto.offset.reset": "earliest",
                  "enable.auto.commit": False})
    assigned_at: list[float] = []
    def assigned(_c, parts):
        assigned_at.append(time.monotonic())
        log.info("assigned partitions %s", sorted(p.partition for p in parts))

    c.subscribe([source], on_assign=assigned, on_revoke=lambda *_: a.plants.clear())
    last = report = time.monotonic()
    try:
        while not stop():
            if heartbeat:
                heartbeat.touch()
            if time.monotonic() - report > 60:
                a.evict()
                log.info("counts %s", a.counts)
                report = time.monotonic()
            msgs = c.consume(500, 1.0)
            if not msgs:
                since = max([last, *assigned_at[-1:]])
                if idle_s and time.monotonic() - since > (idle_s if assigned_at else 30):
                    break
                continue
            last = time.monotonic()
            for m in msgs:
                if m.error():
                    raise KafkaException(m.error())
                try:
                    s = ingest.sample(m.value())
                except ingest.Poison as e:  # ingest dead-letters the same message
                    log.warning("skipped: %s", e)
                    continue
                for alarm in a.on_sample(s):
                    kind, ts = m.timestamp()
                    if kind != TIMESTAMP_NOT_AVAILABLE:
                        metrics.ALARM_DELAY.labels(alarm.source).observe(max(0.0, time.time() - ts / 1000))
                    producer.send(alarm.plant_id.encode(), alarm.SerializeToString())
            producer.flush()
            try:
                c.commit(asynchronous=False)
            except KafkaException as e:
                log.warning("offset commit failed, samples will be redelivered: %s", e)
    finally:
        c.close()
    log.info("stopped, counts %s", a.counts)
    return a.counts


def pretrip_survey(seeds: range, normal: np.ndarray, grid: tuple = T_GRID, samples: int = 960, onset: int = 160) -> dict:
    """Pre-trip alarms on our simulator (faults 0-20 x seeds, 48 h): fault-free alarms, and for runs that reach a
    shutdown limit, how many sound at least WARNING samples before it, per T."""
    used, trip, faults = [], [], []
    for f in range(21):
        for seed in seeds:
            x = np.array([r["xmeas"] for r in sim.records(seed, samples, [(f, onset)] if f else [])])
            u = margin_used(x, normal).max(axis=-1)
            used.append(u)
            trip.append(int(np.argmax(u >= 1)) + 1 if (u >= 1).any() else 0)
            faults.append(f)
    used, trip, faults = np.array(used), np.array(trip), np.array(faults)
    tripping = trip > 0
    rows = {}
    for t in grid:
        raised = first_alarm(used >= t, BURN_IN + 1)
        raised = np.where(raised > 0, raised + CONSECUTIVE - 1, 0)
        ok = tripping & (raised > 0) & (trip - raised >= WARNING)
        warn = (trip - raised)[tripping & (raised > 0)] * sim.SAMPLE_S / 3600
        rows[str(t)] = {
            "fault_free_alarms": int(((faults == 0) & (raised > 0)).sum()),
            "tripping_runs": int(tripping.sum()), "warned_in_time": int(ok.sum()),
            "warned_fraction": float(ok.sum() / max(tripping.sum(), 1)),
            "min_warning_h": float(warn.min()) if len(warn) else None,
            "median_warning_h": float(np.median(warn)) if len(warn) else None,
            "alarmed_without_trip": {int(f): int(((faults == f) & ~tripping & (raised > 0)).sum())
                                     for f in range(1, 21) if ((faults == f) & ~tripping & (raised > 0)).any()},
        }
    trips = {int(f): int(((faults == f) & tripping).sum()) for f in range(21) if ((faults == f) & tripping).any()}
    return {"seeds": [seeds.start, seeds.stop - 1], "samples": samples, "onset": onset, "warning_samples": WARNING,
            "consecutive": CONSECUTIVE, "burn_in": BURN_IN, "detector_sha256": MODEL_SHA256,
            "trips_per_fault": trips, "by_t": rows}


def passes(row: dict) -> bool:
    return row["fault_free_alarms"] == 0 and row["warned_fraction"] >= 0.95


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.alarms", description=__doc__)
    p.add_argument("command", choices=["run", "shelve", "unshelve", "pretrip"])
    p.add_argument("plant", nargs="?", help="shelve/unshelve: plant id")
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--idle", type=float, default=0, help="run: stop after this many idle seconds (0 = never)")
    p.add_argument("--minutes", type=float, default=60, help="shelve: how long")
    p.add_argument("--half", choices=["tune", "confirm"], default="tune",
                   help="pretrip: tune picks T; confirm checks PRETRIP_T once (log the read in DECISIONS)")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if a.command in ("shelve", "unshelve"):
        if not a.plant:
            p.error("plant id required")
        key = f"kingswalk:shelved:{a.plant}"
        r = connect_redis()
        r.set(key, 1, ex=int(a.minutes * 60)) if a.command == "shelve" else r.delete(key)
        return
    if a.command == "pretrip":
        if a.half == "confirm" and PRETRIP_T is None:
            p.error("commit PRETRIP_T from the tune half first")
        res = (pretrip_survey(TUNE_SEEDS, Model.load().mu) if a.half == "tune"
               else pretrip_survey(CONFIRM_SEEDS, Model.load().mu, (PRETRIP_T,)))
        if a.half == "tune":
            ok = [float(t) for t, row in res["by_t"].items() if passes(row)]
            res["chosen_t"] = max(ok) if ok else None
        else:
            res["t"], res["passed"] = PRETRIP_T, passes(res["by_t"][str(PRETRIP_T)])
        out = Path(f"results/pretrip-{a.half}.json")
        print(json.dumps({k: v for k, v in res.items() if k != "by_t"}),
              f"sha256 {write_once(out, (json.dumps(res, indent=1) + chr(10)).encode())[:12]}")
        return
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    metrics.serve()
    run(a.bootstrap, stop=lambda: bool(stopping), heartbeat=HEARTBEAT)


if __name__ == "__main__":
    main()
