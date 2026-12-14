import datetime as dt
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kingswalk import app as api
from kingswalk import db, ingest, record
from kingswalk.rieth import write_once
from test_app import TRIAGE, client  # noqa: F401 (fixture)
from test_retrieval import rows as sample_rows
from test_tools import add_alarm, conn, first, http_tools  # noqa: F401 (fixtures)


def getter(client):
    def get(path):
        r = client.get(path)
        return r.status_code, r.json() if r.headers["content-type"].startswith("application/json") else r.text
    return get


def row(public_id, priority, stored_at):
    return {"public_id": public_id, "priority": priority, "stored_at": stored_at}


def test_default_view_takes_the_first_of_each_priority_in_time_order():
    rows = [row("m1", "medium", "2026-01-01T00:00:01Z"), row("h1", "high", "2026-01-01T00:00:02Z"),
            row("m2", "medium", "2026-01-01T00:00:03Z"), row("h2", "high", "2026-01-01T00:00:04Z"),
            row("h3", "high", "2026-01-01T00:00:00Z"), row("m3", "medium", "2026-01-01T00:00:05Z")]
    assert record.default_view(rows, 2, 2) == ["h3", "m1", "h1", "m2"]
    assert record.default_view(rows, 0, 9) == ["m1", "m2", "m3"]


def test_a_recorded_scenario_holds_everything_the_console_reads(client, conn, first):  # noqa: F811
    add_alarm(conn, "det-2", "pretrip", first["onset"], first["raised"] + 3, first["signals"])
    conn.execute(TRIAGE, ("det-2", 10))
    get = getter(client)
    rec = json.loads(record.dump(record.record(get, "t", "T", "flood", plant="p1", high=1, medium=2)))
    pids = [a["public_id"] for a in rec["alarms"]]
    assert len(pids) == 2 and set(rec["details"]) == set(pids) and rec["default"] == pids
    for d in rec["details"].values():
        for c in d["citations"]:
            body = rec["procedures"].get(c["ref"]) if c["kind"] == "procedure" else rec["graph"].get(c["ref"]) if c["kind"] == "graph" else True
            assert body, c
    (run,) = rec["trends"].values()
    tags = list(first["signals"])  # only what the console can draw: the alarms' own signals, no explanation names others
    assert set(run["series"]) == set(tags) and len(get("/plant")[1]["signals"]) == len(api.SIGNAL_TAGS)
    assert run["samples"][0] == max(1, first["onset"] - record.TREND_BEFORE)
    assert all(len(v) == len(run["samples"]) for v in run["series"].values())
    live = get(f"/plants/p1/trend?run=r1&start={run['samples'][0]}&end={run['samples'][-1]}&signals={tags[0]}")[1]
    assert run["series"][tags[0]] == [round(x, record.DECIMALS) for x in live["series"][tags[0]]]
    for t in first["signals"]:  # an alarm signal's own procedure, in whichever direction exists
        assert f"ARR-{t}-HI" in rec["procedures"] or f"ARR-{t}-LO" in rec["procedures"]
        assert t in rec["graph"]
    ts = [e["t"] for e in rec["events"]]
    assert ts == sorted(ts) and ts[0] == 0 and [e["public_id"] for e in rec["events"]] == pids
    assert all(set(e) == {"t", "public_id"} for e in rec["events"])


def test_trends_also_hold_the_signals_an_explanation_names(client, conn, first):  # noqa: F811
    conn.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, window_end_sample) "
                 "VALUES ('det-1', 'llm', 10, 6, 0.9, 'Reactor pressure XMEAS(7) rose; XMV(3) opened and XMEAS(99) is no signal.', 100, 120)")
    (run,) = record.record(getter(client), "t", "T", "pick", plant="p1")["trends"].values()
    assert set(run["series"]) == set(first["signals"]) | {"XMEAS(7)"}


def test_a_pick_scenario_has_no_events_and_keeps_only_the_named_alarms(client, conn, first):  # noqa: F811
    add_alarm(conn, "det-2", "pretrip", first["onset"], first["raised"] + 3, first["signals"])
    rec = record.record(getter(client), "p", "P", "pick", plant="p1", alarm_ids=["det-2"])
    assert [a["alarm_id"] for a in rec["alarms"]] == ["det-2"] and "events" not in rec
    assert rec["default"] == [rec["alarms"][0]["public_id"]]
    with pytest.raises(RuntimeError):
        record.record(getter(client), "p", "P", "pick", plant="p1", alarm_ids=["nope"])


def test_a_recording_is_not_overwritten_by_a_different_one(tmp_path):
    p = tmp_path / "x.json"
    write_once(p, record.dump({"a": 1}))
    write_once(p, record.dump({"a": 1}))
    with pytest.raises(FileExistsError):
        write_once(p, record.dump({"a": 2}))


def test_index_lists_scenarios_and_skips_other_files(tmp_path):
    for n in ("b", "a"):
        (tmp_path / f"{n}.json").write_bytes(record.dump({"name": n, "title": n.upper(), "kind": "pick", "alarms": [1, 2], "default": ["x"]}))
    (tmp_path / "plant.json").write_bytes(record.dump({"signals": []}))
    assert [s["name"] for s in record.index(tmp_path)["scenarios"]] == ["a", "b"]


def test_raw_plant_and_run_ids_are_not_in_a_recording(client, conn, first):  # noqa: F811
    rec = record.record(getter(client), "t", "T", "flood", plant="p1")
    text = json.dumps(rec)
    assert '"p1"' not in text and '"r1"' not in text and "/plants/p1/" not in text and "run=r1" not in text
    (a, *_) = rec["alarms"]
    assert a["plant_code"] == api.plant_code("p1", "r1") and a["plant_id"].startswith("p-") and a["run_id"].startswith("r-")
    assert list(rec["trends"]) == [f"{a['plant_id']}/{a['run_id']}"]
    trend_ref = next(c["href"] for c in rec["details"][a["public_id"]]["citations"] if c["kind"] == "trend")
    assert trend_ref.startswith(f"/plants/{a['plant_id']}/trend?run={a['run_id']}&")


FIXTURE = Path(__file__).parent.parent / "web" / "test" / "fixture"
T0 = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def seed_fixture(conn, first):
    """A flood of three alarms on one plant (one HIGH) and two hand-picked alarms on another, at fixed times."""
    conn.cursor().executemany(ingest.INSERT, [("p2", "r2", r["sample"], r["time_ms"], r["xmeas"], r["xmv"], [], db.utc_today())
                                              for r in sample_rows()])
    add_alarm(conn, "det-2", "pretrip", first["onset"], first["raised"] + 3, first["signals"])
    add_alarm(conn, "det-3", "detector", first["onset"] + 5, first["raised"] + 8, first["signals"])
    for a, plant, run, source, raised in (("pick-1", "p2", "r2", "detector", first["raised"]), ("pick-2", "p2", "r2", "pretrip", first["raised"] + 4)):
        conn.execute(ingest.ALARM_INSERT, (a, plant, run, source, first["onset"], raised, "medium", first["signals"], 1.0, 0.5, False))
    conn.execute("UPDATE alarm SET priority = 'high' WHERE alarm_id IN ('det-2', 'pick-2')")
    for a in ("det-2", "det-3", "pick-1"):
        conn.execute(TRIAGE, (a, 10))
    conn.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, window_end_sample) "
                 "VALUES ('pick-1', 'llm', 10, 6, 0.9, 'Feed A flow XMEAS(1) fell while the A feed valve (XMV(3)) opened and reactor pressure XMEAS(7) rose.', 100, 120)")
    conn.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, window_end_sample) "
                 "VALUES ('det-3', 'shed', 10, 6, 0.9, 'shed: queue full; specialist: IDV(6) with p 0.90 on 10 samples from sample 100', 100, 109)")
    conn.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, window_end_sample, "
                 "config, citations) VALUES ('pick-2', 'agent', 10, 6, 0, 'The A feed flow fell while its valve opened: loss of A supply.', 100, 109, 'agent', "
                 "'[{\"kind\": \"procedure\", \"ref\": \"ARR-XMEAS(1)-LO\"}, {\"kind\": \"graph\", \"ref\": \"REACTOR\"}]')")
    at = {"det-1": 0, "det-2": 30, "det-3": 90, "pick-1": 10, "pick-2": 20}
    for a, sec in at.items():
        conn.execute("UPDATE alarm SET stored_at = %s WHERE alarm_id = %s", (T0 + dt.timedelta(seconds=sec), a))
        conn.execute("UPDATE triage SET stored_at = %s WHERE alarm_id = %s", (T0 + dt.timedelta(seconds=sec + 2), a))


def make_fixture(client, conn, first):
    seed_fixture(conn, first)
    get = getter(client)
    flood = record.record(get, "flood", "Flood", "flood", plant="p1", high=1, medium=1)
    picks = record.record(get, "picks", "Hand-picked cases", "pick", plant="p2")
    return {"plant.json": get("/plant")[1], "flood.json": flood, "picks.json": picks}


def test_the_web_fixture_has_the_recorders_shape(client, conn, first):  # noqa: F811
    made = make_fixture(client, conn, first)
    if os.environ.get("KINGSWALK_WRITE_FIXTURE"):
        FIXTURE.mkdir(parents=True, exist_ok=True)
        for name, body in made.items():
            (FIXTURE / name).write_bytes(record.dump(body))
        (FIXTURE / "index.json").write_bytes(record.dump(record.index(FIXTURE)))

    def shape(x):
        return {k: shape(v) if isinstance(v, dict) and k not in ("details", "trends", "graph", "procedures", "series") else None
                for k, v in x.items()} if isinstance(x, dict) else None

    for name in ("flood.json", "picks.json"):
        kept = json.loads((FIXTURE / name).read_text(encoding="utf-8"))
        assert shape(kept) == shape(json.loads(record.dump(made[name]))), name
        assert set(kept["alarms"][0]) == set(made[name]["alarms"][0]) and set(next(iter(kept["details"].values()))) == set(
            next(iter(made[name]["details"].values())))
    flood = json.loads((FIXTURE / "flood.json").read_text(encoding="utf-8"))
    assert [e["t"] for e in flood["events"]] == [0, 30, 90]

