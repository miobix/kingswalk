"""Postgres: connection and schema."""

import argparse
import datetime as dt
import json
import os

import psycopg

KEEP_DAYS = 7  # Kafka keeps sensor.samples 7 days; older rows cannot be redelivered
AHEAD = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS event_log (
    plant_id text NOT NULL,
    run_id text NOT NULL,
    sample bigint NOT NULL,
    time_ms bigint NOT NULL,
    xmeas double precision[] NOT NULL,
    xmv double precision[] NOT NULL,
    active_faults integer[] NOT NULL,
    ingested_at timestamptz NOT NULL DEFAULT now(),
    day date NOT NULL DEFAULT (now() AT TIME ZONE 'UTC')::date,
    PRIMARY KEY (plant_id, run_id, sample, day)
) PARTITION BY RANGE (day);
ALTER TABLE event_log ADD COLUMN IF NOT EXISTS day date NOT NULL DEFAULT (now() AT TIME ZONE 'UTC')::date;
CREATE TABLE IF NOT EXISTS alarm (
    alarm_id text PRIMARY KEY,
    plant_id text NOT NULL,
    run_id text NOT NULL,
    source text NOT NULL,
    onset_sample bigint NOT NULL,
    raised_sample bigint NOT NULL,
    priority text NOT NULL,
    signals text[] NOT NULL,
    statistic double precision NOT NULL,
    threshold double precision NOT NULL,
    shelved boolean NOT NULL,
    stored_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS triage (
    alarm_id text NOT NULL,
    path text NOT NULL,
    window_samples integer NOT NULL,
    fault_class integer NOT NULL,
    confidence double precision NOT NULL,
    explanation text NOT NULL,
    anchor_sample bigint NOT NULL,
    window_end_sample bigint NOT NULL,
    stored_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (alarm_id, path, window_samples)
);
ALTER TABLE triage ADD COLUMN IF NOT EXISTS config text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS triage_shadow (LIKE triage INCLUDING ALL);
CREATE OR REPLACE VIEW triage_disagreement AS
    SELECT alarm_id, window_samples, t.config AS stable_config, s.config AS shadow_config,
           t.fault_class AS stable_class, s.fault_class AS shadow_class, t.fault_class <> s.fault_class AS disagree
    FROM triage t JOIN triage_shadow s USING (alarm_id, path, window_samples) WHERE path = 'specialist';
ALTER TABLE triage ADD COLUMN IF NOT EXISTS citations jsonb NOT NULL DEFAULT '[]';
CREATE OR REPLACE VIEW triage_current AS
    SELECT DISTINCT ON (alarm_id) * FROM triage WHERE path <> 'agent'
    ORDER BY alarm_id, window_samples DESC, path = 'llm' DESC, path = 'specialist' DESC, stored_at DESC;
CREATE TABLE IF NOT EXISTS node (
    id text PRIMARY KEY,
    tag text UNIQUE,
    kind text NOT NULL CHECK (kind IN ('equipment', 'instrument', 'inline', 'connector', 'point')),
    class text NOT NULL,
    name text NOT NULL
);
CREATE TABLE IF NOT EXISTS edge (
    source text NOT NULL REFERENCES node ON DELETE CASCADE,
    target text NOT NULL REFERENCES node ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('pipe', 'signal', 'sense')),
    line text,
    PRIMARY KEY (source, target, kind)
);
CREATE INDEX IF NOT EXISTS edge_target ON edge (target);
CREATE TABLE IF NOT EXISTS graph_version (
    id boolean PRIMARY KEY DEFAULT true CHECK (id),
    sha256 text NOT NULL,
    nodes integer NOT NULL,
    edges integer NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dlq_replay (
    id bigserial PRIMARY KEY,
    source_partition integer NOT NULL,
    source_offset bigint NOT NULL,
    to_topic text NOT NULL,
    error text,
    replayed_by text NOT NULL,
    replayed_at timestamptz NOT NULL DEFAULT now()
);
"""


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "postgresql://kingswalk:kingswalk@127.0.0.1:5436/kingswalk")


def connect(url: str | None = None) -> psycopg.Connection:
    conn = psycopg.connect(url or database_url(), connect_timeout=5, autocommit=True)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(6020)")  # replicas starting together would race on CREATE
        conn.execute(SCHEMA)
        add_partitions(conn)
    return conn


def utc_today() -> dt.date:
    return dt.datetime.now(dt.UTC).date()


def partitions(conn: psycopg.Connection) -> dict[dt.date, str]:
    """Daily event_log partitions by first day; empty when event_log is a plain table (created before unit 12)."""
    names = conn.execute("SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                         "WHERE i.inhparent = 'event_log'::regclass").fetchall()
    return {dt.datetime.strptime(n[-8:], "%Y%m%d").date(): n for (n,) in names}


def is_partitioned(conn: psycopg.Connection) -> bool:
    return conn.execute("SELECT relkind = 'p' FROM pg_class WHERE oid = 'event_log'::regclass").fetchone()[0]


def add_partitions(conn: psycopg.Connection, today: dt.date | None = None, keep_days: int = KEEP_DAYS) -> list[str]:
    """Creates the missing days from keep_days back (consumer lag after a stop) to AHEAD days on."""
    if not is_partitioned(conn):
        return []
    today, have, made = today or utc_today(), partitions(conn), []
    for n in range(-keep_days, AHEAD + 1):
        d = today + dt.timedelta(days=n)
        if d not in have:
            name = f"event_log_{d:%Y%m%d}"
            conn.execute(f"CREATE TABLE IF NOT EXISTS {name} PARTITION OF event_log "
                         f"FOR VALUES FROM ('{d}') TO ('{d + dt.timedelta(days=1)}')")
            made.append(name)
    return made


def drop_partitions(conn: psycopg.Connection, today: dt.date | None = None, keep_days: int = KEEP_DAYS) -> list[str]:
    """Drops whole days older than keep_days: no row-by-row delete, no bloat."""
    cutoff = (today or utc_today()) - dt.timedelta(days=keep_days)
    gone = [name for d, name in sorted(partitions(conn).items()) if d < cutoff]
    for name in gone:
        conn.execute(f"DROP TABLE {name}")
    return gone


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.db")
    p.add_argument("command", choices=["retention"])
    p.add_argument("--keep-days", type=int, default=KEEP_DAYS)
    a = p.parse_args(argv)
    with connect() as conn:
        with conn.transaction():
            print(json.dumps({"added": add_partitions(conn, keep_days=a.keep_days),
                              "dropped": drop_partitions(conn, keep_days=a.keep_days)}))


if __name__ == "__main__":
    main()
