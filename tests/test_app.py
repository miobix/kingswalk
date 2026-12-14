import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from kingswalk import app as api
from kingswalk import db, ingest
from test_retrieval import rows
from test_tools import add_alarm, conn, first, http_tools  # noqa: F401 (fixtures)

TRIAGE = ("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, "
          "window_end_sample) VALUES (%s, 'specialist', %s, 6, 0.9, '', 100, 120)")


@pytest.fixture
def client(conn, http_tools, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api, "tools_target", lambda: http_tools)
    conn.execute(TRIAGE, ("det-1", 10))
    return TestClient(api.app)


def test_every_citation_resolves_to_its_source(client, first):  # noqa: F811
    a = client.get("/alarms/det-1").json()
    assert a["citations_error"] is None and [t["window_samples"] for t in a["triage"]] == [10]
    cites = a["citations"]
    assert [c["kind"] for c in cites if c["kind"] == "procedure"] == ["procedure"] * 3
    tags = {c["ref"] for c in cites if c["kind"] == "graph"}
    assert tags and tags == {c["ref"] for c in cites if c["kind"] == "trend"}
    for c in cites:
        r = client.get(c["href"])
        assert r.status_code == 200, (c, r.text)
        body = r.json()
        if c["kind"] == "procedure":
            assert body["id"] == c["ref"] and body["title"] == c["title"] and body["operator_action"]
            assert body["operator_action"][0] == c["actions"][0] and isinstance(c["pipe_hops"], int)
        elif c["kind"] == "graph":
            assert body["node"] == c["ref"] and body["up"]["nodes"] + body["down"]["nodes"]
        else:
            assert body["samples"][0] == first["onset"] - api.TREND_CONTEXT
            assert body["samples"][-1] == min(first["raised"] + api.TREND_CONTEXT, len(rows()))
            assert len(body["series"][c["ref"]]) == len(body["samples"])


def test_alarm_list_carries_the_latest_triage(client):
    with db.connect() as c:
        c.execute(TRIAGE, ("det-1", 40))
    (a,) = client.get("/alarms", params={"plant": "p1"}).json()
    assert (a["alarm_id"], a["fault_class"], a["window_samples"]) == ("det-1", 6, 40)
    assert client.get("/alarms", params={"plant": "nope"}).json() == []


def test_alarm_list_leaves_out_eval_cases_unless_asked(client, conn):  # noqa: F811
    from kingswalk import agent_eval
    assert api.EVAL_PLANT == agent_eval.PLANT
    conn.execute("UPDATE alarm SET plant_id = %s WHERE alarm_id = 'det-1'", (api.EVAL_PLANT,))
    assert "det-1" not in {a["alarm_id"] for a in client.get("/alarms").json()}
    assert "det-1" in {a["alarm_id"] for a in client.get("/alarms", params={"eval_cases": True}).json()}
    assert [a["alarm_id"] for a in client.get("/alarms", params={"plant": api.EVAL_PLANT}).json()] == ["det-1"]


def test_plant_codes_are_short_stable_and_differ_per_run(client):
    a = client.get("/alarms/det-1").json()
    assert a["plant_code"] == api.plant_code(a["plant_id"], a["run_id"]) and len(a["plant_code"]) == 4
    assert a["plant_id"] not in a["plant_code"] and api.plant_code("eval", "c1") != api.plant_code("eval", "c2")
    (row,) = client.get("/alarms", params={"plant": "p1"}).json()
    assert row["plant_code"] == a["plant_code"]


def test_plant_lists_every_signal_with_its_unit_and_normal_range():
    p = TestClient(api.app).get("/plant").json()
    sig = {s["tag"]: s for s in p["signals"]}
    assert len(sig) == 52 and all(s["unit"] and s["sd"] > 0 for s in sig.values())
    assert sig["XMV(10)"]["unit"] == "REACTOR" and sig["XMV(7)"]["unit"] == "SEPARATOR"
    assert sig["XMV(8)"]["unit"] == "STRIPPER" and sig["XMEAS(22)"]["unit"] == "CONDENSER"
    assert abs(sig["XMEAS(9)"]["mu"] - 120.4) < 0.1
    assert p["faults"]["12"] and "3" not in p["faults"]


def test_citations_degrade_when_the_tools_server_is_down(conn, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api, "tools_target", lambda: "http://127.0.0.1:1/mcp")
    before = api.counts["citations_error"]
    a = TestClient(api.app).get("/alarms/det-1").json()
    assert a["alarm_id"] == "det-1" and a["citations"] == [] and a["citations_error"]
    assert api.counts["citations_error"] == before + 1


def test_live_alarm_ids_with_slashes_resolve(conn, first):  # noqa: F811
    add_alarm(conn, "p1/r1/120/detector", "detector", first["onset"], first["raised"], first["signals"])
    r = TestClient(api.app).get("/alarms/p1/r1/120/detector")
    assert r.status_code == 200 and r.json()["alarm_id"] == "p1/r1/120/detector"


def test_unknown_ids_and_bad_trend_requests_are_refused(conn):  # noqa: F811
    c = TestClient(api.app)
    assert c.get("/alarms/nope").status_code == 404
    assert c.get("/procedures/ARR-nope").status_code == 404
    q = {"run": "r1", "start": 1, "end": 10}
    assert c.get("/plants/p1/trend", params={**q, "signals": "XMEAS(99)"}).status_code == 422
    assert c.get("/plants/p1/trend", params={**q, "end": 5000, "signals": "XMEAS(1)"}).status_code == 422
    assert c.get("/plants/p9/trend", params={**q, "signals": "XMEAS(1)"}).status_code == 404
    assert "kingswalk_events_total" in c.get("/metrics/").text


def test_poll_sends_each_row_once_and_nothing_below_the_floor(conn, first):  # noqa: F811
    with api.connect() as c:
        t0 = c.execute("SELECT now() AS t").fetchone()["t"]
        sent: dict = {}
        events, cur = api.poll(c, t0 - dt.timedelta(minutes=1), t0 - dt.timedelta(minutes=1), sent)
        assert [(e.event, json.loads(e.raw_data)["alarm_id"]) for e in events] == [("alarm", "det-1")]
        assert api.poll(c, cur, t0 - dt.timedelta(minutes=1), sent)[0] == []  # re-read inside LAG_S, not resent
        add_alarm(conn, "det-2", "detector", first["onset"], first["raised"], first["signals"])
        conn.execute(TRIAGE, ("det-2", 10))
        events, cur = api.poll(c, cur, t0 - dt.timedelta(minutes=1), sent)
        assert [e.event for e in events] == ["alarm", "triage"] and events[0].id == cur.isoformat()
        floor = c.execute("SELECT now() AS t").fetchone()["t"]
        assert api.poll(c, floor, floor, {})[0] == []  # a fresh stream from now sees none of the older rows


def test_stream_delivers_alarms_as_server_sent_events(conn):  # noqa: F811
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)).isoformat()
    with TestClient(api.app).stream("GET", "/stream/alarms", params={"since": since}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        lines = []
        for line in r.iter_lines():
            lines.append(line)
            if line.startswith("data:"):
                break
    assert "event: alarm" in lines and json.loads(lines[-1][len("data: "):])["alarm_id"] == "det-1"


def fake_agent(fault: int | None = 4, records=("ARR-XMV(10)-HI",), unit="REACTOR", label=True, status="final"):
    calls = [{"tool": "specialist_label", "args": {}, "result": json.dumps(
        {"fault_class": 4, "probability": 0.9, "window_samples": 10, "anchor_sample": 101})}] if label else []
    return {"fault": fault, "records": list(records), "unit": unit, "text": "Cooling water.\nFault: 4",
            "status": status, "tool_calls": calls}


def test_agent_answer_is_stored_with_citations_and_stays_out_of_the_list(client, monkeypatch):
    async def run(alarm_id):
        return answers.pop(0)

    answers = [fake_agent(), fake_agent(fault=None, unit="XMEAS(9)")]
    monkeypatch.setattr(api, "llm_up", lambda: True)
    monkeypatch.setattr(api, "run_agent", run)
    row = client.post("/alarms/det-1/agent").json()
    assert (row["path"], row["fault_class"], row["window_samples"], row["anchor_sample"], row["window_end_sample"]) == \
        ("agent", 4, 10, 101, 110)
    assert row["citations"] == [{"kind": "procedure", "ref": "ARR-XMV(10)-HI"}, {"kind": "graph", "ref": "REACTOR"}]
    (listed,) = client.get("/alarms", params={"plant": "p1"}).json()
    assert listed["triage_path"] == "specialist" and listed["fault_class"] == 6
    again = client.post("/alarms/det-1/agent").json()  # same window: replaced; no fault is 0; a sensor is not a unit
    assert again["fault_class"] == 0 and len(again["citations"]) == 1
    agent_rows = [t for t in client.get("/alarms/det-1").json()["triage"] if t["path"] == "agent"]
    assert len(agent_rows) == 1 and agent_rows[0]["citations"] == again["citations"]


def test_agent_without_a_label_uses_the_alarm_window_and_says_when_it_did_not_finish(client, first, monkeypatch):  # noqa: F811
    async def run(alarm_id):
        return fake_agent(label=False, status="step cap")

    monkeypatch.setattr(api, "llm_up", lambda: True)
    monkeypatch.setattr(api, "run_agent", run)
    row = client.post("/alarms/det-1/agent").json()
    assert (row["anchor_sample"], row["window_samples"]) == (first["onset"], first["raised"] - first["onset"] + 1)
    assert row["explanation"].startswith("The agent did not finish (step cap).")


def test_agent_is_refused_when_busy_down_or_unknown(client, monkeypatch):
    monkeypatch.setattr(api, "llm_up", lambda: False)
    assert client.get("/agent").json() == {"available": False, "busy": False}
    assert client.post("/alarms/det-1/agent").status_code == 503
    assert client.post("/alarms/nope/agent").status_code == 404
    monkeypatch.setattr(api.agent_lock, "locked", lambda: True)
    assert client.post("/alarms/det-1/agent").status_code == 409


def test_agent_units_match_the_agents_own_list():
    from kingswalk import agent
    assert api.agent_units() == set(agent.UNITS)


def test_startup_applies_the_schema(conn):  # noqa: F811
    conn.execute("ALTER TABLE triage DROP COLUMN citations CASCADE")
    with TestClient(api.app):
        pass
    assert conn.execute("SELECT citations FROM triage_current LIMIT 1").fetchall() is not None


class FakeSim:
    def __init__(self, args, **_):
        self.args, self.code = args, None
        launched.append(self)

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15


launched: list[FakeSim] = []


@pytest.fixture
def inject(monkeypatch):
    launched.clear()
    monkeypatch.setattr(api, "INJECT", True)
    monkeypatch.setattr(api, "injected", {})
    monkeypatch.setattr(api.subprocess, "Popen", FakeSim)
    return TestClient(api.app)


def test_injection_is_off_unless_turned_on(monkeypatch):
    monkeypatch.setattr(api, "INJECT", False)
    c = TestClient(api.app)
    assert c.post("/plants", json={"fault": 4}).status_code == 403
    assert c.get("/plants").json()["enabled"] is False


def test_injection_starts_the_simulator_at_most_twice_at_once(inject):
    r = inject.post("/plants", json={"fault": 4, "onset": 100, "seed": 7, "samples": 300, "speed": 50})
    assert r.status_code == 201, r.text
    p = r.json()
    assert (p["plant_id"], p["fault"], p["status"]) == (api.INJECT_PLANT, 4, "running")
    args = launched[0].args
    assert args[1:3] == ["-m", "kingswalk.sim"] and "4:100" in args and args[args.index("--run-id") + 1] == p["run_id"]
    assert args[args.index("--seed") + 1] == "7" and args[args.index("--kafka") + 1] == api.KAFKA
    assert p["plant_code"] == api.plant_code("injected", p["run_id"])
    assert inject.post("/plants", json={"fault": 6}).status_code == 201
    assert inject.post("/plants", json={"fault": 1}).status_code == 409
    launched[0].code = 0
    assert inject.post("/plants", json={"fault": 1}).status_code == 201
    listed = inject.get("/plants").json()["plants"]
    assert [x["status"] for x in listed] == ["running", "running", "done"] and listed[-1]["run_id"] == p["run_id"]


def test_injection_refuses_bad_requests(inject):
    for body in ({"fault": 0}, {"fault": 21}, {"fault": 4, "onset": 480}, {"fault": 4, "samples": 5000},
                 {"fault": 4, "speed": 0.5}):
        assert inject.post("/plants", json=body).status_code == 422, body
    assert launched == []


def test_console_check_walks_every_alarm_and_citation(client, monkeypatch):
    from kingswalk import console_check
    import httpx

    def get(path):  # web/dist exists only where the console was built
        if path.startswith("/alarm/"):
            return httpx.Response(200, text='<div id="root"></div>')
        return client.get(path)

    seen = []
    assert console_check.check(lambda p: seen.append(p) or get(p), "p1", 1) == []
    assert sum(p.startswith(("/procedures/", "/graph/", "/plants/")) for p in seen) >= 3
    assert console_check.check(get, "p1", 2) == ["1 alarms for p1, expected 2"]
    monkeypatch.setattr(api, "tools_target", lambda: "http://127.0.0.1:1/mcp")
    (problem,) = console_check.check(get, "p1", 1)
    assert problem.startswith("det-1: citations ConnectError")


def test_urls_use_plant_code_sample_and_source_letter(client, conn, first, monkeypatch):  # noqa: F811
    add_alarm(conn, "det-2", "pretrip", first["onset"], first["raised"], first["signals"])
    a, b = client.get("/alarms/det-1").json(), client.get("/alarms/det-2").json()
    url = api.plant_code("p1", "r1", 8)
    assert url[:4] == a["plant_code"] and a["public_id"] == f"{url}-{first['raised']}-D" and b["public_id"] == f"{url}-{first['raised']}-P"
    assert "p1" not in a["public_id"].lower() and "r1" not in a["public_id"].lower() and "/" not in a["public_id"]
    assert {x["public_id"] for x in client.get("/alarms", params={"plant": "p1"}).json()} == {a["public_id"], b["public_id"]}
    for x in (a, b):
        assert client.get(f"/alarms/{x['public_id']}").json()["alarm_id"] == x["alarm_id"]
    seen = []

    async def run(alarm_id):
        seen.append(alarm_id)
        return fake_agent()

    monkeypatch.setattr(api, "llm_up", lambda: True)
    monkeypatch.setattr(api, "run_agent", run)
    assert client.post(f"/alarms/{b['public_id']}/agent").status_code == 200 and seen == ["det-2"]


def test_a_short_id_that_names_nothing_or_two_alarms_is_refused(client, conn, first):  # noqa: F811
    code = api.plant_code("p1", "r1", 8)
    assert client.get(f"/alarms/{code}-9999-D").status_code == 404
    assert client.get(f"/alarms/00000000-{first['raised']}-D").status_code == 404
    add_alarm(conn, "det-3", "detector", first["onset"] + 1, first["raised"], first["signals"])
    r = client.get(f"/alarms/{code}-{first['raised']}-D")
    assert r.status_code == 409


def test_runs_sharing_the_shown_plant_code_keep_separate_urls(client, conn, first):  # noqa: F811
    seen = {}
    for i in range(10**5):
        other = seen.setdefault(api.plant_code("p1", f"r{i}"), f"r{i}")
        if other != f"r{i}":
            break
    for alarm_id, run in (("x-1", other), ("x-2", f"r{i}")):
        conn.execute(ingest.ALARM_INSERT, (alarm_id, "p1", run, "detector", 1, 5, "medium", ["XMEAS(1)"], 1.0, 0.5, False))
    a, b = client.get("/alarms/x-1").json(), client.get("/alarms/x-2").json()
    assert a["plant_code"] == b["plant_code"] and a["public_id"] != b["public_id"]
    assert [client.get(f"/alarms/{x['public_id']}").json()["alarm_id"] for x in (a, b)] == ["x-1", "x-2"]
