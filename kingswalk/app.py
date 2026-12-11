"""HTTP API for the alarm console: alarms, triage, citations from the tools server, live alarms (SSE), trends."""

import asyncio
import datetime as dt
import json
import os
from typing import Annotated

import psycopg
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent
from mcp import Client
from prometheus_client import make_asgi_app
from psycopg.rows import dict_row

from kingswalk import tools
from kingswalk.db import database_url
from kingswalk.g1 import SIGNAL_TAGS
from kingswalk.metrics import Counts

TOOLS_URL = os.environ.get("KINGSWALK_TOOLS_URL", "http://127.0.0.1:8022/mcp")
POLL_S = 1.0
LAG_S = 5.0  # rows commit after their stored_at; re-read this far back, drop what was already sent
MAX_TREND_SAMPLES = 2000
TREND_CONTEXT = 30  # samples either side of the alarm window in a trend citation
ALARM_COLS = "alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, signals, statistic, " \
             "threshold, shelved, stored_at"
TRIAGE_COLS = "alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, " \
              "window_end_sample, config, stored_at"

app = FastAPI(title="KingsWalk")
app.mount("/metrics", make_asgi_app())
counts = Counts("api", "citations_error")


def tools_target():
    return TOOLS_URL


def connect() -> psycopg.Connection:
    return psycopg.connect(database_url(), connect_timeout=3, autocommit=True, row_factory=dict_row)


@app.get("/health")
def health():
    try:
        with psycopg.connect(database_url(), connect_timeout=3) as conn:
            version = conn.execute("SHOW server_version").fetchone()[0]
    except psycopg.OperationalError:
        raise HTTPException(503, "database unreachable")
    return {"status": "ok", "postgres": version}


@app.get("/alarms")
def list_alarms(plant: str | None = None, since: dt.datetime | None = None,
                limit: Annotated[int, Query(ge=1, le=1000)] = 200):
    """Newest first, each with its latest triage (largest window) if any."""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {', '.join('a.' + c.strip() for c in ALARM_COLS.split(','))}, t.path AS triage_path, "
            "t.fault_class, t.confidence, t.window_samples FROM alarm a LEFT JOIN triage_current t USING (alarm_id) "
            "WHERE (%(plant)s::text IS NULL OR a.plant_id = %(plant)s) "
            "AND (%(since)s::timestamptz IS NULL OR a.stored_at > %(since)s) "
            "ORDER BY a.stored_at DESC, a.alarm_id LIMIT %(limit)s",
            {"plant": plant, "since": since, "limit": limit}).fetchall()
    return rows


async def citations(alarm: dict) -> list[dict]:
    """Procedure records from the tools server's procedure search, the graph node each record is about, and that
    signal's trend over the alarm window; each with an href that resolves it."""
    async with Client(tools_target()) as client:
        r = await client.call_tool("procedure_search", {"alarm_id": alarm["alarm_id"], "k": 3})
    if r.is_error:
        raise RuntimeError(r.content[0].text)
    out, tags = [], []
    for p in r.structured_content["result"]:
        out.append({"kind": "procedure", "ref": p["record"], "title": p["title"], "href": f"/procedures/{p['record']}"})
        tag = p["record"][len("ARR-"):].rsplit("-", 1)[0]
        if tag not in tags:
            tags.append(tag)
    for tag in tags:
        out.append({"kind": "graph", "ref": tag, "href": f"/graph/{tag}"})
    start, end = max(1, alarm["onset_sample"] - TREND_CONTEXT), alarm["raised_sample"] + TREND_CONTEXT
    span = f"run={alarm['run_id']}&start={start}&end={end}"
    for tag in tags:
        out.append({"kind": "trend", "ref": tag, "href": f"/plants/{alarm['plant_id']}/trend?{span}&signals={tag}"})
    return out


@app.get("/alarms/{alarm_id:path}")  # live ids hold slashes: plant/run/sample/source
async def get_alarm(alarm_id: str):
    def read():
        with connect() as conn:
            a = conn.execute(f"SELECT {ALARM_COLS} FROM alarm WHERE alarm_id = %s", (alarm_id,)).fetchone()
            t = conn.execute(f"SELECT {TRIAGE_COLS} FROM triage WHERE alarm_id = %s ORDER BY window_samples, path",
                             (alarm_id,)).fetchall()
        return a, t

    a, t = await run_in_threadpool(read)
    if a is None:
        raise HTTPException(404, f"no alarm {alarm_id!r}")
    out = {**a, "triage": t, "citations": [], "citations_error": None}
    try:
        out["citations"] = await citations(a)
    except Exception as e:  # the alarm and its triage still show when the tools server is down or refuses
        counts["citations_error"] += 1
        out["citations_error"] = f"{type(e).__name__}: {e}"
    return out


@app.get("/procedures/{record_id}")
def get_procedure(record_id: str):
    r = tools.records().get(record_id)
    if r is None:
        raise HTTPException(404, f"no record {record_id!r}")
    return r


@app.get("/graph/{node_id}")
async def get_graph_node(node_id: str):
    """A node's neighbourhood from the tools server's trace: upstream along process and control lines, downstream
    along what it reads (sense) and the control lines it feeds (signal)."""
    async with Client(tools_target()) as client:
        up = await client.call_tool("trace", {"node": node_id, "direction": "up", "kinds": ["pipe", "signal"]})
        down = await client.call_tool("trace", {"node": node_id, "direction": "down", "kinds": ["sense", "signal"]})
    if up.is_error:
        raise HTTPException(404, up.content[0].text)
    return {"node": node_id, "up": up.structured_content, "down": down.structured_content}


@app.get("/plants/{plant_id}/trend")
def trend(plant_id: str, run: str, start: int, end: int, signals: str):
    """Raw values per signal over samples start..end of one run, for charts; signals comma separated."""
    tags = signals.split(",")
    bad = [s for s in tags if s not in SIGNAL_TAGS]
    if bad or not 0 <= end - start < MAX_TREND_SAMPLES:
        raise HTTPException(422, f"unknown signals {bad}" if bad else f"give 1 to {MAX_TREND_SAMPLES} samples")
    with connect() as conn:
        rows = conn.execute("SELECT sample, xmeas || xmv AS x FROM event_log WHERE plant_id = %s AND run_id = %s "
                            "AND sample BETWEEN %s AND %s ORDER BY sample", (plant_id, run, start, end)).fetchall()
    if not rows:
        raise HTTPException(404, f"no samples for {plant_id}/{run} in {start}-{end}")
    idx = [SIGNAL_TAGS.index(s) for s in tags]
    return {"plant_id": plant_id, "run_id": run, "samples": [r["sample"] for r in rows],
            "series": {s: [r["x"][i] for r in rows] for s, i in zip(tags, idx, strict=True)}}


def poll(conn, cursor: dt.datetime, floor: dt.datetime, sent: dict) -> tuple[list[ServerSentEvent], dt.datetime]:
    """Alarms and triage rows stored after max(cursor - LAG_S, floor) and not sent yet; the new cursor is the db's
    now(), also each event's id, so a reconnect resumes from it."""
    now = conn.execute("SELECT now() AS t").fetchone()["t"]
    lo = max(cursor - dt.timedelta(seconds=LAG_S), floor)
    events = []
    for table, cols, key in (("alarm", ALARM_COLS, ("alarm_id",)),
                             ("triage", TRIAGE_COLS, ("alarm_id", "path", "window_samples"))):
        for row in conn.execute(f"SELECT {cols} FROM {table} WHERE stored_at > %s AND stored_at <= %s "
                                "ORDER BY stored_at", (lo, now)).fetchall():
            k = (table, *(row[c] for c in key))
            if k not in sent:
                sent[k] = row["stored_at"]
                events.append(ServerSentEvent(event=table, raw_data=json.dumps(row, default=str), id=now.isoformat()))
    for k in [k for k, t in sent.items() if t <= lo]:
        del sent[k]
    return events, now


@app.get("/stream/alarms", response_class=EventSourceResponse)
async def stream_alarms(since: dt.datetime | None = None, last_event_id: Annotated[str | None, Header()] = None):
    """Live alarms and triage rows as server-sent events (alarm, triage): from now, from since=, or on reconnect from
    the browser's Last-Event-ID. A row can arrive twice across a reconnect; clients key alarms by alarm_id and triage
    by (alarm_id, path, window_samples)."""
    conn = await run_in_threadpool(connect)
    try:
        if last_event_id:
            cursor = dt.datetime.fromisoformat(last_event_id)
            floor = cursor - dt.timedelta(seconds=LAG_S)
        else:
            cursor = floor = since or await run_in_threadpool(lambda: conn.execute("SELECT now() AS t").fetchone()["t"])
        sent: dict = {}
        while True:
            events, cursor = await run_in_threadpool(poll, conn, cursor, floor, sent)
            for e in events:
                yield e
            await asyncio.sleep(POLL_S)
    finally:
        await run_in_threadpool(conn.close)
