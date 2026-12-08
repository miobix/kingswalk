import datetime as dt

import psycopg
import pytest
from confluent_kafka import Consumer

from conftest import BOOTSTRAP, record
from kingswalk import db, ingest, stream
from kingswalk.v1.alarm_pb2 import Alarm

BACKOFF_S = 1.5
FAST = (BACKOFF_S,) * 3


def test_valid_sample_becomes_a_row_on_its_record_day():
    r = record("p2", 5, [4])
    just_before_midnight = int(dt.datetime(2026, 12, 6, 23, 59, 59, 999000, dt.UTC).timestamp() * 1000)
    assert ingest.to_row(stream.encode(r), just_before_midnight) == (
        "p2", "r1", 5, 900_000, r["xmeas"], r["xmv"], [4], dt.date(2026, 12, 6))


class Record:
    def __init__(self, value, ts_ms):
        self._value, self._ts = value, ts_ms

    def value(self):
        return self._value

    def timestamp(self):
        return 1, self._ts  # TIMESTAMP_CREATE_TIME

    def topic(self):
        return stream.TOPIC


def test_the_consumer_stores_each_sample_on_its_record_day(db_url):
    yesterday = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    ingest.Ingest(BOOTSTRAP, db_url).process([Record(stream.encode(record()), int(yesterday.timestamp() * 1000))])
    with psycopg.connect(db_url) as conn:
        assert conn.execute("SELECT day FROM event_log").fetchall() == [(yesterday.date(),)]


def test_a_redelivery_after_midnight_is_still_one_row(db_url):
    ts = int(dt.datetime.now(dt.UTC).replace(hour=23, minute=59, second=59).timestamp() * 1000)
    with db.connect(db_url) as conn:
        for _ in range(2):  # same record (same producer timestamp), consumed again on any later day
            conn.execute(ingest.INSERT, ingest.to_row(stream.encode(record()), ts))
    assert rows(db_url) == 1


@pytest.mark.parametrize("value", [b"\xff\xff\xff", stream.encode({**record(), "xmeas": [1.0] * 40}),
                                   stream.encode({**record(), "plant_id": ""}), stream.encode({**record(), "sample": 0})])
def test_poison_is_refused(value):
    with pytest.raises(ingest.Poison):
        ingest.to_row(value)


def test_store_waits_out_a_database_outage(db_url, monkeypatch):
    real, calls = db.connect, []

    def flaky(url=None):
        calls.append(1)
        if len(calls) < 3:
            raise psycopg.OperationalError("connection refused")
        return real(url)

    monkeypatch.setattr(db, "connect", flaky)
    monkeypatch.setattr(ingest.time, "sleep", lambda s: None)
    i = ingest.Ingest(BOOTSTRAP, db_url)
    assert i.store([(None, ingest.to_row(stream.encode(record())))]) == []
    assert len(calls) == 3 and rows(db_url) == 1


def rows(url, table="event_log"):
    with psycopg.connect(url) as c:
        return c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def publish(topic, values):
    p = stream.Producer(BOOTSTRAP, topic)
    for key, value in values:
        p.send(key, value)
    p.flush()


def read_all(topic):
    """(headers, value, timestamp ms) of every message in a topic, read by a throwaway group."""
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": f"peek-{topic}", "auto.offset.reset": "earliest"})
    c.subscribe([topic])
    out = []
    while (m := c.poll(5)) is not None:
        out.append((ingest.headers(m), m.value(), m.timestamp()[1]))
    c.close()
    return out


def run(topic, db_url, group="ingest"):  # per-test group: never joins a running ingest service
    return ingest.Ingest(BOOTSTRAP, db_url, topic, f"{topic}.{group}", FAST).run(idle_s=3)


def test_duplicates_and_redelivery_are_harmless(topic, db_url):
    samples = [stream.encode(record(pl, n)) for n in range(1, 21) for pl in ("p1", "p2")]
    publish(topic, [(b"k", v) for v in samples + samples])
    assert run(topic, db_url) == {"stored": 80, "retried": 0, "dead": 0}
    assert rows(db_url) == 40
    assert run(topic, db_url, group="as-if-offsets-were-lost")["retried"] == 0
    assert rows(db_url) == 40


def test_poison_goes_straight_to_the_dlq(topic, db_url):
    bad = [b"\xff\xff\xff", stream.encode({**record(), "xmv": [0.0]})]
    publish(topic, [(b"k", v) for v in [*bad, stream.encode(record())]])
    counts = run(topic, db_url)
    assert rows(db_url) == 1 and counts["dead"] == 2 and counts["retried"] == 0
    dead = read_all(ingest.topics(topic)[1])
    assert [v for _, v, _ in dead] == bad
    assert all(h["x-attempt"] == "1" and h["x-origin"] == topic for h, _, _ in dead)
    assert "undecodable" in dead[0][0]["x-error"] and "xmv=1" in dead[1][0]["x-error"]

    # Replay would only dead-letter them again: it stops before the first, twice (not committed past it), until the
    # operator skips them on purpose; skipped ones are recorded, never sent back.
    assert len(read_all(topic)) == 3  # the peek group is now at the end of the source topic
    for _ in range(2):
        with pytest.raises(ingest.StoppedAtInvalid, match=r"offset 0 is still invalid \(undecodable"):
            ingest.replay_dlq(BOOTSTRAP, db_url, topic, by="test", idle_s=3)
    assert rows(db_url, "dlq_replay") == 0
    assert ingest.replay_dlq(BOOTSTRAP, db_url, topic, by="test", idle_s=3, skip_invalid=True) == 0
    assert ingest.replay_dlq(BOOTSTRAP, db_url, topic, by="test", idle_s=3) == 0
    assert read_all(topic) == []  # nothing sent back
    with db.connect(db_url) as c:
        assert c.execute("SELECT to_topic, count(*) FROM dlq_replay GROUP BY 1").fetchall() == [("skipped", 2)]


def test_refused_rows_retry_then_dead_letter_then_replay_after_the_fix(topic, db_url):
    with db.connect(db_url) as c:
        c.execute("ALTER TABLE event_log ADD CONSTRAINT bug CHECK (plant_id <> 'flaky')")
    publish(topic, [(b"k", stream.encode(record(pl, n))) for n in range(1, 4) for pl in ("flaky", "ok")])

    counts = run(topic, db_url)
    assert rows(db_url) == 3 and counts["retried"] == 9 and counts["dead"] == 3
    retry, dlq = ingest.topics(topic)
    hops = [{v: ts for _, v, ts in read_all(t)} for t in retry]
    dead = read_all(dlq)
    assert [len(h) for h in hops] == [3, 3, 3]
    for v, _ in hops[0].items():  # each hop waited out its backoff
        assert hops[1][v] - hops[0][v] >= BACKOFF_S * 1000 and hops[2][v] - hops[1][v] >= BACKOFF_S * 1000
    assert {h["x-attempt"] for h, _, _ in dead} == {"4"} and all("CheckViolation" in h["x-error"] for h, _, _ in dead)

    with db.connect(db_url) as c:
        c.execute("ALTER TABLE event_log DROP CONSTRAINT bug")
    assert ingest.replay_dlq(BOOTSTRAP, db_url, topic, by="test", idle_s=3) == 3
    assert ingest.replay_dlq(BOOTSTRAP, db_url, topic, by="test", idle_s=3) == 0
    run(topic, db_url)
    assert rows(db_url) == 6 and rows(db_url, "dlq_replay") == 3


def alarm(onset=61, source="detector"):
    return Alarm(alarm_id=f"p1/r1/{onset}/{source}", plant_id="p1", run_id="r1", onset_sample=onset,
                 raised_sample=onset + 2, priority=Alarm.PRIORITY_MEDIUM, signals=["XMEAS(7)"], statistic=9.5,
                 threshold=4.6, source=source).SerializeToString()


@pytest.mark.parametrize("value", [b"\xff\xff\xff", Alarm(alarm_id="x", plant_id="p1", run_id="r1", onset_sample=3,
                                                          source="detector").SerializeToString()])
def test_invalid_alarm_is_refused(value):
    with pytest.raises(ingest.Poison):
        ingest.alarm_row(value)


def test_alarm_projection_keeps_one_row_per_alarm(topic, db_url):
    publish(topic, [(b"p1", v) for v in [alarm(), alarm(), alarm(source="pretrip"), b"\xff"]])
    counts = ingest.Ingest(BOOTSTRAP, db_url, topic, f"{topic}.proj", FAST, sink="alarms").run(idle_s=3)
    assert counts["dead"] == 1 and rows(db_url, "alarm") == 2
    with psycopg.connect(db_url) as c:
        assert c.execute("SELECT priority, signals FROM alarm WHERE source = 'detector'").fetchone() == (
            "medium", ["XMEAS(7)"])
