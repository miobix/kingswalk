"""Ingest consumer: sensor samples into the Postgres event log, with retry topics, a dead-letter topic and replay."""

import argparse
import datetime as dt
import getpass
import logging
import signal
import time
from collections.abc import Callable
from pathlib import Path

import psycopg
from confluent_kafka import TIMESTAMP_NOT_AVAILABLE, Consumer, KafkaException, Message, TopicPartition
from google.protobuf.message import DecodeError

from kingswalk import db, metrics, stream
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.sensor_pb2 import SensorSample

log = logging.getLogger("kingswalk.ingest")

DELAYS_S = (5.0, 30.0, 120.0)
DAY_MS = 24 * 3600 * 1000
HEARTBEAT = Path("/tmp/ingest.alive")  # compose healthcheck: touched every loop, at most ~1 s apart while healthy
INSERT = ("INSERT INTO event_log (plant_id, run_id, sample, time_ms, xmeas, xmv, active_faults, day) "
          "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING")
DB_DOWN = (psycopg.OperationalError, psycopg.InterfaceError)


class Poison(ValueError):
    """A message no retry can fix: it goes straight to the dead-letter topic."""


class StoppedAtInvalid(RuntimeError):
    """Replay reached a dead-lettered message that still fails validation; skipping it is the operator's call."""


def sample(value: bytes) -> SensorSample:
    try:
        s = stream.decode(value)
    except DecodeError as e:
        raise Poison(f"undecodable: {e}") from None
    if not s.plant_id or not s.run_id or s.sample < 1 or len(s.xmeas) != 41 or len(s.xmv) != 11:
        raise Poison(f"invalid sample: plant={s.plant_id!r} run={s.run_id!r} sample={s.sample} "
                     f"xmeas={len(s.xmeas)} xmv={len(s.xmv)}")
    return s


def record_day(ts_ms: int | None) -> dt.date:
    """The partition day of a Kafka record: set once by the producer, so a redelivery lands on the same day."""
    return db.utc_today() if ts_ms is None else dt.datetime.fromtimestamp(ts_ms / 1000, dt.UTC).date()


def to_row(value: bytes, ts_ms: int | None = None) -> tuple:
    s = sample(value)
    return (s.plant_id, s.run_id, s.sample, s.time_ms, list(s.xmeas), list(s.xmv), list(s.active_faults),
            record_day(ts_ms))


def alarm_row(value: bytes, ts_ms: int | None = None) -> tuple:
    try:
        a = Alarm.FromString(value)
    except DecodeError as e:
        raise Poison(f"undecodable: {e}") from None
    if not a.alarm_id or not a.plant_id or not a.run_id or not a.source or a.onset_sample < 1 or not a.priority:
        raise Poison(f"invalid alarm: id={a.alarm_id!r} source={a.source!r} priority={a.priority}")
    return (a.alarm_id, a.plant_id, a.run_id, a.source, a.onset_sample, a.raised_sample,
            Alarm.Priority.Name(a.priority).removeprefix("PRIORITY_").lower(), list(a.signals), a.statistic,
            a.threshold, a.shelved)


ALARM_INSERT = ("INSERT INTO alarm (alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, "
                "signals, statistic, threshold, shelved) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT DO NOTHING")
SINKS = {stream.TOPIC: (to_row, INSERT), "alarms": (alarm_row, ALARM_INSERT)}
GROUPS = {stream.TOPIC: "ingest", "alarms": "alarm-projection"}


def topics(base: str = stream.TOPIC) -> tuple[list[str], str]:
    return [f"{base}.retry.{n}" for n in range(1, len(DELAYS_S) + 1)], f"{base}.dlq"


def ensure_topics(bootstrap: str, base: str = stream.TOPIC) -> None:
    retry, dlq = topics(base)
    stream.ensure_topic(bootstrap, base)
    for t in retry:  # one partition: retry volume is small and due order then equals offset order
        stream.ensure_topic(bootstrap, t, 1, DAY_MS)
    stream.ensure_topic(bootstrap, dlq, 1, 30 * DAY_MS)


def headers(msg: Message) -> dict[str, str]:
    return {k: v.decode() for k, v in msg.headers() or []}


class Ingest:
    def __init__(self, bootstrap: str, url: str | None = None, base: str = stream.TOPIC, group: str = "ingest",
                 delays: tuple[float, ...] = DELAYS_S, sink: str = stream.TOPIC):
        self.bootstrap, self.url, self.base, self.group, self.delays = bootstrap, url, base, group, delays
        self.to_row, self.insert = SINKS[sink]
        self.retry, self.dlq = topics(base)
        self.producer = stream.Producer(bootstrap)
        self.conn: psycopg.Connection | None = None
        self.counts = metrics.Counts(group, "stored", "retried", "dead")

    def attempt(self, msg: Message) -> int:
        return 0 if msg.topic() == self.base else int(headers(msg)["x-attempt"])

    def wait_s(self, msg: Message) -> float:
        n = self.attempt(msg)
        return 0.0 if n == 0 else msg.timestamp()[1] / 1000 + self.delays[n - 1] - time.time()

    def route(self, msg: Message, error: str, permanent: bool) -> None:
        n = self.attempt(msg) + 1
        to = self.dlq if permanent or n > len(self.delays) else self.retry[n - 1]
        self.producer.send(msg.key(), msg.value(), to, {"x-error": error[:1000], "x-attempt": str(n),
                                                        "x-origin": self.base})
        self.counts["dead" if to == self.dlq else "retried"] += 1
        log.warning("%s -> %s (attempt %d): %s", msg.topic(), to, n, error)

    def db(self) -> psycopg.Connection:
        if self.conn is None or self.conn.closed:
            self.conn = db.connect(self.url)
        return self.conn

    def store(self, rows: list[tuple[Message, tuple]]) -> list[tuple[Message, str]]:
        """Writes rows; returns the ones Postgres refused. Blocks with backoff while the database is down."""
        delay = 1.0
        while True:
            try:
                conn = self.db()
                try:
                    with conn.transaction():
                        conn.cursor().executemany(self.insert, [r for _, r in rows])
                    return []
                except DB_DOWN:
                    raise
                except psycopg.Error:
                    return self.store_each(conn, rows)
            except DB_DOWN as e:
                log.warning("database unavailable, retrying in %.0f s: %s", delay, str(e).splitlines()[0])
                if self.conn is not None:
                    self.conn.close()
                self.conn = None
                time.sleep(delay)
                delay = min(delay * 2, 30.0)

    def store_each(self, conn: psycopg.Connection, rows: list[tuple[Message, tuple]]) -> list[tuple[Message, str]]:
        failed = []
        with conn.transaction():
            for msg, r in rows:
                try:
                    with conn.transaction():
                        conn.execute(self.insert, r)
                except DB_DOWN:
                    raise
                except psycopg.Error as e:
                    failed.append((msg, f"{type(e).__name__}: {str(e).splitlines()[0]}"))
        return failed

    def process(self, msgs: list[Message]) -> None:
        rows = []
        for m in msgs:
            try:
                kind, ts = m.timestamp()
                rows.append((m, self.to_row(m.value(), None if kind == TIMESTAMP_NOT_AVAILABLE else ts)))
            except Poison as e:
                self.route(m, str(e), permanent=True)
        if rows:
            failed = self.store(rows)
            for m, err in failed:
                self.route(m, err, permanent=False)
            self.counts["stored"] += len(rows) - len(failed)
        self.producer.flush()  # routed copies are durable before the source offsets are committed

    def run(self, idle_s: float = 0, stop: Callable[[], bool] = lambda: False, heartbeat: Path | None = None) -> dict:
        """Consumes until stop() or, if idle_s > 0, until nothing arrived for idle_s after partitions were assigned
        (30 s if none ever are) and no retry is pending. Touches heartbeat once per loop."""
        ensure_topics(self.bootstrap, self.base)
        c = Consumer({"bootstrap.servers": self.bootstrap, "group.id": self.group,
                      "auto.offset.reset": "earliest", "enable.auto.commit": False})
        assigned_at: list[float] = []
        c.subscribe([self.base, *self.retry], on_assign=lambda _c, parts: assigned_at.append(time.monotonic()))
        paused: dict[tuple[str, int], float] = {}
        last = report = time.monotonic()
        try:
            while not stop():
                now = time.monotonic()
                if heartbeat:
                    heartbeat.touch()
                for key in [k for k, t in paused.items() if t <= now]:
                    del paused[key]
                    try:
                        c.resume([TopicPartition(*key)])
                    except KafkaException:
                        pass  # revoked by a rebalance meanwhile
                if now - report > 60:
                    log.info("counts %s", self.counts)
                    report = now
                msgs = c.consume(500, 1.0)
                if not msgs:
                    since = max([last, *assigned_at[-1:]])
                    if idle_s and not paused and time.monotonic() - since > (idle_s if assigned_at else 30):
                        break
                    continue
                last = time.monotonic()
                ready, held = [], set()
                for m in msgs:
                    if m.error():
                        raise KafkaException(m.error())
                    key = (m.topic(), m.partition())
                    if key in held:
                        continue
                    wait = self.wait_s(m)
                    if wait > 0:  # not due: rewind and pause this partition until it is
                        tp = TopicPartition(m.topic(), m.partition(), m.offset())
                        c.pause([tp])
                        c.seek(tp)
                        paused[key] = time.monotonic() + wait
                        held.add(key)
                        continue
                    ready.append(m)
                if ready:
                    self.process(ready)
                    try:
                        c.commit(asynchronous=False, offsets=[
                            TopicPartition(m.topic(), m.partition(), m.offset() + 1) for m in ready])
                    except KafkaException as e:  # lost the partitions meanwhile: redelivery is harmless
                        log.warning("offset commit failed, messages will be redelivered: %s", e)
        finally:
            c.close()
            if self.conn is not None:
                self.conn.close()
        log.info("stopped, counts %s", self.counts)
        return self.counts


def replay_dlq(bootstrap: str, url: str | None = None, base: str = stream.TOPIC, by: str | None = None,
               idle_s: float = 5, sink: str = stream.TOPIC, skip_invalid: bool = False) -> int:
    """Sends every dead-lettered message back to its source topic as a fresh message, and records each replay. A
    message that still fails validation would only dead-letter again: replay stops before it (StoppedAtInvalid, not
    committed), unless skip_invalid, which records it as `skipped` and moves past it."""
    _, dlq = topics(base)
    by = by or getpass.getuser()
    to_row = SINKS[sink][0]
    c = Consumer({"bootstrap.servers": bootstrap, "group.id": f"{base}.dlq-replay",
                  "auto.offset.reset": "earliest", "enable.auto.commit": False})
    c.subscribe([dlq])
    producer, conn, n, skipped = stream.Producer(bootstrap), db.connect(url), 0, 0
    try:
        while (m := c.poll(idle_s)) is not None:
            if m.error():
                raise KafkaException(m.error())
            h = headers(m)
            to = h.get("x-origin", base)
            try:
                to_row(m.value())
            except Poison as e:
                if not skip_invalid:
                    raise StoppedAtInvalid(f"{dlq} partition {m.partition()} offset {m.offset()} is still invalid "
                                           f"({e}); {n} replayed before it. Inspect it, then rerun with "
                                           "--skip-invalid to skip it on purpose") from None
                to, skipped = "skipped", skipped + 1
            else:
                producer.send(m.key(), m.value(), to)
                producer.flush()
                n += 1
            conn.execute("INSERT INTO dlq_replay (source_partition, source_offset, to_topic, error, replayed_by) "
                         "VALUES (%s, %s, %s, %s, %s)", (m.partition(), m.offset(), to, h.get("x-error"), by))
            c.commit(m, asynchronous=False)
    finally:
        c.close()
        conn.close()
    log.info("replayed %d and skipped %d invalid messages from %s", n, skipped, dlq)
    return n


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.ingest", description=__doc__)
    p.add_argument("command", choices=["run", "replay"])
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--idle", type=float, default=0, help="run: stop after this many idle seconds (0 = never)")
    p.add_argument("--by", help="replay: who replays (recorded); default the OS user")
    p.add_argument("--source", choices=sorted(SINKS), default=stream.TOPIC, help="topic to store (and replay)")
    p.add_argument("--skip-invalid", action="store_true",
                   help="replay: record still-invalid messages as skipped instead of stopping at the first one")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if a.command == "replay":
        try:
            replay_dlq(a.bootstrap, base=a.source, by=a.by, sink=a.source, skip_invalid=a.skip_invalid)
        except StoppedAtInvalid as e:
            raise SystemExit(str(e)) from None
        return
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    metrics.serve()
    Ingest(a.bootstrap, base=a.source, group=GROUPS[a.source], sink=a.source).run(a.idle, stop=lambda: bool(stopping), heartbeat=HEARTBEAT)


if __name__ == "__main__":
    main()
