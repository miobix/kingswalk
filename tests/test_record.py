import json

import pytest
from fastapi.testclient import TestClient

from kingswalk import app as api
from kingswalk import record
from kingswalk.rieth import write_once
from test_app import TRIAGE, client  # noqa: F401 (fixture)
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
    tags = [s["tag"] for s in get("/plant")[1]["signals"]]
    assert set(run["series"]) == set(tags) and len(tags) == len(api.SIGNAL_TAGS)
    assert run["samples"][0] == max(1, first["onset"] - record.TREND_BEFORE)
    assert all(len(v) == len(run["samples"]) for v in run["series"].values())
    live = get(f"/plants/p1/trend?run=r1&start={run['samples'][0]}&end={run['samples'][-1]}&signals={tags[0]}")[1]
    assert run["series"][tags[0]] == [round(x, record.DECIMALS) for x in live["series"][tags[0]]]
    for t in first["signals"]:  # an alarm signal's own procedure, in whichever direction exists
        assert f"ARR-{t}-HI" in rec["procedures"] or f"ARR-{t}-LO" in rec["procedures"]
        assert t in rec["graph"]
    ts = [e["t"] for e in rec["events"]]
    assert ts == sorted(ts) and ts[0] == 0 and {e["event"] for e in rec["events"]} == {"alarm", "triage"}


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
