"""Postgres: connection and schema."""

import os

import psycopg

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
    PRIMARY KEY (plant_id, run_id, sample)
);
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
CREATE OR REPLACE VIEW triage_current AS
    SELECT DISTINCT ON (alarm_id) * FROM triage
    ORDER BY alarm_id, window_samples DESC, path = 'llm' DESC, path = 'specialist' DESC, stored_at DESC;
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
    return conn
