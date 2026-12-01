import os
from uuid import uuid4

import psycopg
import pytest
from confluent_kafka.admin import AdminClient
from psycopg.conninfo import make_conninfo

from kingswalk import stream

# Any database on this server works; each test creates and drops its own.
ADMIN_URL = os.getenv("TEST_DATABASE_URL", "postgresql://kingswalk:kingswalk@127.0.0.1:5436/postgres")
BOOTSTRAP = os.getenv("KINGSWALK_KAFKA", "127.0.0.1:19092")


def record(plant="p1", sample=1, faults=()):
    return {"plant_id": plant, "run_id": "r1", "sample": sample, "time_ms": sample * 180_000,
            "xmeas": [0.1 * i + sample for i in range(41)], "xmv": [-1.5 * i for i in range(11)],
            "active_faults": list(faults)}


@pytest.fixture
def db_url(monkeypatch):
    name = f"kingswalk_test_{uuid4().hex[:12]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
    url = make_conninfo(ADMIN_URL, dbname=name)
    monkeypatch.setenv("DATABASE_URL", url)
    yield url
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def topic():
    """A fresh base topic name; it and any retry/dead-letter topics named after it are deleted afterwards."""
    try:
        AdminClient({"bootstrap.servers": BOOTSTRAP}).list_topics(timeout=3)
    except Exception:
        if os.getenv("CI"):
            pytest.fail(f"no Kafka at {BOOTSTRAP} in CI")
        pytest.skip(f"no Kafka at {BOOTSTRAP}")
    name = f"test.samples.{uuid4().hex[:8]}"
    stream.ensure_topic(BOOTSTRAP, name)
    yield name
    admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
    existing = admin.list_topics(timeout=5).topics
    admin.delete_topics([t for t in existing if t == name or t.startswith(name + ".")])
