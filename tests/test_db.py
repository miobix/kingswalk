import datetime as dt

import psycopg
import pytest

from kingswalk import db, ingest, stream
from conftest import record

TODAY = dt.date(2026, 12, 6)


def days(conn):
    return sorted(db.partitions(conn))


def test_fresh_schema_has_a_partition_per_day_from_keep_days_back_to_two_ahead(db_url):
    with db.connect(db_url) as conn:
        assert db.is_partitioned(conn)
        db.add_partitions(conn, TODAY)
        got = [d for d in days(conn) if d >= TODAY - dt.timedelta(days=db.KEEP_DAYS)]
        assert got[0] == TODAY - dt.timedelta(days=db.KEEP_DAYS) and TODAY + dt.timedelta(days=db.AHEAD) in got
        assert db.add_partitions(conn, TODAY) == []


def test_retention_drops_whole_days_older_than_keep_days_and_nothing_else(db_url):
    with db.connect(db_url) as conn:
        conn.execute("DELETE FROM event_log")
        for name in db.partitions(conn).values():
            conn.execute(f"DROP TABLE {name}")
        db.add_partitions(conn, TODAY, keep_days=3)
        old, kept = TODAY - dt.timedelta(days=4), TODAY - dt.timedelta(days=3)
        db.add_partitions(conn, old, keep_days=0)
        for d in (old, kept):
            conn.execute(ingest.INSERT, ingest.to_row(stream.encode(record()))[:-1] + (d,))
        assert db.drop_partitions(conn, TODAY, keep_days=3) == [f"event_log_{old:%Y%m%d}"]
        assert [d for (d,) in conn.execute("SELECT day FROM event_log")] == [kept]


def test_a_day_without_a_partition_is_refused_not_lost(db_url):
    with db.connect(db_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(ingest.INSERT, ingest.to_row(stream.encode(record()))[:-1] + (dt.date(2000, 1, 1),))


def test_a_plain_event_log_from_before_partitions_gains_the_day_column_and_is_left_alone(db_url):
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("CREATE TABLE event_log (plant_id text NOT NULL, run_id text NOT NULL, sample bigint NOT NULL, "
                     "time_ms bigint NOT NULL, xmeas double precision[] NOT NULL, xmv double precision[] NOT NULL, "
                     "active_faults integer[] NOT NULL, ingested_at timestamptz NOT NULL DEFAULT now(), "
                     "PRIMARY KEY (plant_id, run_id, sample))")
    with db.connect(db_url) as conn:
        assert not db.is_partitioned(conn) and db.partitions(conn) == {}
        row = ingest.to_row(stream.encode(record()))
        conn.execute(ingest.INSERT, row)
        conn.execute(ingest.INSERT, row[:-1] + (row[-1] + dt.timedelta(days=1),))
        assert conn.execute("SELECT count(*) FROM event_log").fetchone()[0] == 1
        assert db.add_partitions(conn) == [] and db.drop_partitions(conn) == []
