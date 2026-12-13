import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import httpx
import numpy as np
import psycopg
import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from kingswalk import alarms, db, graph, ingest, retrieval, specialist, tools
from test_retrieval import FAULT_AT, rows, signals

GOLD_6 = {"ARR-XMEAS(1)-LO", "ARR-XMV(3)-HI", "ARR-XMEAS(7)-HI"}


@pytest.fixture(scope="module")
def first():
    (g,) = retrieval.first_alarms(alarms.Model.load(), signals(), FAULT_AT + 1)
    return g


def add_alarm(conn, alarm_id, source, onset, raised, sigs):
    conn.execute(ingest.ALARM_INSERT, (alarm_id, "p1", "r1", source, onset, raised, "medium", sigs, 1.0, 0.5, False))


@pytest.fixture
def conn(db_url, first):
    with db.connect(db_url) as c:
        graph.load(c, json.loads(graph.GRAPH.read_text(encoding="utf-8")))
        c.cursor().executemany(ingest.INSERT, [("p1", "r1", r["sample"], r["time_ms"], r["xmeas"], r["xmv"], [],
                                                db.utc_today()) for r in rows()])
        add_alarm(c, "det-1", "detector", first["onset"], first["raised"], first["signals"])
        yield c


def test_trace_returns_hops_and_explains_unknown_nodes(conn):
    got = tools.trace(conn, "XMV(10)", kinds=["signal"])
    assert got["nodes"] == [{"id": "CTRL10", "hops": 1}, {"id": "CTRL18", "hops": 2}, {"id": "XMEAS(21)", "hops": 2},
                            {"id": "XMEAS(9)", "hops": 3}]
    assert got["truncated"] == 0
    with pytest.raises(ToolError, match="no node 'NOPE'"):
        tools.trace(conn, "NOPE")


def test_trace_keeps_the_nearest_nodes_and_counts_the_rest(conn, monkeypatch):
    monkeypatch.setattr(tools, "MAX_TRACE_NODES", 2)
    got = tools.trace(conn, "XMV(10)", kinds=["signal"])
    assert got["nodes"] == [{"id": "CTRL10", "hops": 1}, {"id": "CTRL18", "hops": 2}]
    assert got["truncated"] == 2


def test_alarm_lookup_returns_the_row_and_its_latest_triage(conn, first):
    a = tools.alarm_lookup(conn, "det-1")
    assert (a["source"], a["onset_sample"], a["signals"]) == ("detector", first["onset"], first["signals"])
    assert "triage" not in a
    conn.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, "
                 "anchor_sample, window_end_sample) VALUES ('det-1', 'specialist', 20, 6, 0.9, '', 1, 20)")
    assert tools.alarm_lookup(conn, "det-1")["triage"] == {"path": "specialist", "fault_class": 6,
                                                           "confidence": 0.9, "window_samples": 20}
    with pytest.raises(ToolError, match="no alarm 'nope'"):
        tools.alarm_lookup(conn, "nope")


def test_procedure_search_is_the_scored_rule_on_the_stored_window(conn, first):
    got = tools.procedure_search(conn, "det-1", k=5)
    want = retrieval.ranked(first["mean_z"], retrieval.candidates(conn, first["signals"]))[:5]
    assert [r["record"] for r in got] == want
    assert GOLD_6 & {r["record"] for r in got[:3]}  # fault 6 (A feed loss) finds its gold record
    assert all(r["title"] and r["actions"] for r in got)
    assert [r["record"] for r in tools.procedure_search(conn, "det-1")] == want[:3]  # default k is the scored @3
    deep = {r["record"] for r in tools.procedure_search(conn, "det-1", k=20)}
    outlets = {"ARR-XMV(6)-HI", "ARR-XMEAS(22)-LO", "ARR-XMEAS(33)-HI"}  # in the no-graph top 20 on this run
    assert outlets <= set(retrieval.ranked(first["mean_z"])[:20]) and not outlets & deep
    with pytest.raises(ToolError, match="k must be"):
        tools.procedure_search(conn, "det-1", k=0)


def test_procedure_search_refuses_a_window_with_a_gap(conn, first):
    conn.execute("DELETE FROM event_log WHERE sample = %s", (first["onset"] + 1,))
    with pytest.raises(ToolError, match="not all stored"):
        tools.procedure_search(conn, "det-1")


def test_specialist_label_equals_the_model_on_the_largest_stored_window(conn, first):
    model = specialist.Exported.load()
    x = signals()[0, first["onset"] - 1:first["onset"] - 1 + max(model.ws)]
    f, p, w = model.label(x)
    got = tools.specialist_label(conn, model, "det-1")
    assert (got["fault_class"], got["window_samples"], got["anchor_sample"]) == (f, w, first["onset"])
    assert got["probability"] == round(p, 3)


def test_specialist_label_anchors_a_pretrip_alarm_on_the_detector_alarm_and_stops_at_a_gap(conn, first):
    model = specialist.Exported.load()
    add_alarm(conn, "pre-1", "pretrip", first["onset"] + 30, first["onset"] + 30, ["XMEAS(7)"])
    assert tools.specialist_label(conn, model, "pre-1")["anchor_sample"] == first["onset"]
    conn.execute("DELETE FROM event_log WHERE sample = %s", (first["onset"] + 15,))
    assert tools.specialist_label(conn, model, "det-1")["window_samples"] == 10
    conn.execute("DELETE FROM event_log WHERE sample = %s", (first["onset"] + 5,))
    with pytest.raises(ToolError, match="smallest trained window is 10"):
        tools.specialist_label(conn, model, "det-1")


def test_trend_summary_in_normal_operation_units(conn):
    m, x = alarms.Model.load(), signals()[0]
    (got,) = tools.trend_summary(conn, "p1", "r1", 101, 150, ["XMEAS(1)"])
    v = x[100:150, 0]
    assert (got["first"], got["last"], got["min"], got["max"]) == (v[0], v[-1], v.min(), v.max())
    assert got["mean_z"] == round((v.mean() - m.mu[0]) / m.sd[0], 2)
    assert got["change_z"] == round((v[-1] - v[0]) / m.sd[0], 2)
    assert len(tools.trend_summary(conn, "p1", "r1", 101, 150, [f"XMEAS({i})" for i in range(1, 9)])) == 8
    nine = [f"XMEAS({i})" for i in range(1, 10)]
    for bad in [dict(tags=["XMEAS(99)"]), dict(tags=[]), dict(tags=nine), dict(start=1, end=501),
                dict(start=150, end=101)]:
        args = {"start": 101, "end": 150, "tags": ["XMEAS(1)"], **bad}
        with pytest.raises(ToolError):
            tools.trend_summary(conn, "p1", "r1", args["start"], args["end"], args["tags"])
    with pytest.raises(ToolError, match="not all stored"):
        tools.trend_summary(conn, "p1", "r1", 190, 210, ["XMEAS(1)"])


def test_served_over_mcp(conn, db_url):
    async def run():
        async with Client(tools.build_server(db_url)) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            ok = await client.call_tool("procedure_search", {"alarm_id": "det-1", "k": 3})
            bad = await client.call_tool("alarm_lookup", {"alarm_id": "nope"})
        return names, ok, bad

    names, ok, bad = asyncio.run(run())
    assert names == {"trace", "alarm_lookup", "procedure_search", "specialist_label", "trend_summary"}
    assert not ok.is_error and len(ok.structured_content["result"]) == 3
    assert bad.is_error and "no alarm 'nope'" in bad.content[0].text
    assert np.isfinite(ok.structured_content["result"][0]["mean_z"])


def test_tool_calls_take_no_schema_locks(conn, db_url, monkeypatch):
    monkeypatch.setenv("PGOPTIONS", "-c lock_timeout=2000")  # a schema DDL would wait on the reader below, then fail

    async def run():
        async with Client(tools.build_server(db_url)) as client:
            return await asyncio.gather(*[client.call_tool("alarm_lookup", {"alarm_id": "det-1"}) for _ in range(4)])

    with psycopg.connect(db_url) as reader:  # a transaction left open on the view, like another tool's read
        reader.execute("SELECT * FROM triage_current").fetchall()
        got = asyncio.run(run())
    assert [r.is_error for r in got] == [False] * 4


CALLS = [("trace", {"node": "XMEAS(7)", "kinds": ["pipe", "signal"]}), ("alarm_lookup", {"alarm_id": "det-1"}),
         ("procedure_search", {"alarm_id": "det-1", "k": 5}), ("specialist_label", {"alarm_id": "det-1"}),
         ("trend_summary", {"plant_id": "p1", "run_id": "r1", "start": 1, "end": 120,
                            "signals": ["XMEAS(1)", "XMV(3)"]}),
         ("alarm_lookup", {"alarm_id": "nope"})]


async def transcript(server) -> list[str]:
    async with Client(server) as client:
        out = [(await client.list_tools()).model_dump_json()]
        for name, args in CALLS:
            out.append((await client.call_tool(name, args)).model_dump_json())
    return out


@pytest.fixture
def http_tools(conn, db_url):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "kingswalk.tools", "--http", "--port", str(port)])
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            assert proc.poll() is None and time.monotonic() < deadline, "tools server did not become healthy"
            time.sleep(0.3)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        proc.terminate()
        proc.wait(10)


def test_http_answers_byte_identical_to_stdio(http_tools):
    stdio = StdioServerParameters(command=sys.executable, args=["-m", "kingswalk.tools"], env=dict(os.environ))
    via_stdio, via_http = asyncio.run(transcript(stdio)), asyncio.run(transcript(http_tools))
    assert via_http == via_stdio
    assert [json.loads(t)["is_error"] for t in via_http[1:]] == [False] * 5 + [True]  # only the unknown alarm


def test_http_health_says_when_the_database_is_down(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x:y@127.0.0.1:1/none")
    from starlette.testclient import TestClient
    app = tools.build_server().streamable_http_app(stateless_http=True)
    assert TestClient(app).get("/health").status_code == 503


def test_call_series_passes_on_a_live_server_and_counts_lost_calls(http_tools):
    from kingswalk import tools_series
    ok = asyncio.run(tools_series.series(http_tools, 8, fresh=False, pause_s=0))
    assert (ok["failed"], ok["changed"]) == (0, 0)
    lost = asyncio.run(tools_series.series("http://127.0.0.1:1/mcp", 3, fresh=True, pause_s=0))
    assert lost["failed"] == 3 and lost["failures"][0]["call"] == 0


def test_call_series_reports_a_session_that_dies():
    from kingswalk import tools_series
    out = asyncio.run(tools_series.series("http://127.0.0.1:1/mcp", 3, fresh=False, pause_s=0))
    assert out["crashed"] and out["failed"] == 0
