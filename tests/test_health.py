import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from kingswalk.app import app

# Any database on this server works; each test creates and drops its own.
ADMIN_URL = os.getenv("TEST_DATABASE_URL", "postgresql://kingswalk:kingswalk@127.0.0.1:5436/postgres")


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


def test_health_reports_postgres(db_url):
    r = TestClient(app).get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["postgres"]


def test_health_503_without_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:9/none?connect_timeout=1")
    r = TestClient(app).get("/health")
    assert r.status_code == 503
