from fastapi.testclient import TestClient

from kingswalk.app import app


def test_health_reports_postgres(db_url):
    r = TestClient(app).get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["postgres"]


def test_health_503_without_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:9/none?connect_timeout=1")
    r = TestClient(app).get("/health")
    assert r.status_code == 503
