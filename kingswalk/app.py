"""HTTP API for the alarm console: alarms, triage, citations from the tools server, live alarms (SSE), trends."""

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import urllib.request
from collections import defaultdict
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from mcp import Client
from prometheus_client import make_asgi_app
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, model_validator

from kingswalk import db, tools
from kingswalk.db import database_url
from kingswalk.g1 import FAULTS, SIGNAL_NAMES, SIGNAL_TAGS
from kingswalk.graph import GRAPH
from kingswalk.metrics import Counts

TOOLS_URL = os.environ.get("KINGSWALK_TOOLS_URL", "http://127.0.0.1:8022/mcp")
INJECT = os.environ.get("KINGSWALK_INJECT") == "1"  # local only: starts simulator processes
KAFKA = os.environ.get("KINGSWALK_KAFKA", "127.0.0.1:19092")
INJECT_PLANT = "injected"
MAX_INJECT = 2
AGENT_LLM = os.environ.get("KINGSWALK_AGENT_LLM", "http://127.0.0.1:8021/v1")  # vLLM's OpenAI base
EVAL_PLANT = "eval"  # agent_eval.PLANT, not imported: that module pulls in the LLM stack
WEB = Path(os.environ.get("KINGSWALK_WEB", "web/dist"))
POLL_S = 1.0
LAG_S = 5.0  # rows commit after their stored_at; re-read this far back, drop what was already sent
MAX_TREND_SAMPLES = 2000
TREND_CONTEXT = 30  # samples either side of the alarm window in a trend citation
ALARM_COLS = "alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, signals, statistic, " \
             "threshold, shelved, stored_at"
TRIAGE_COLS = "alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, " \
              "window_end_sample, config, citations, stored_at"

log = logging.getLogger("kingswalk.app")


@asynccontextmanager
async def lifespan(_):
    """The schema is applied here too: the API's own connections never run it, so new columns would wait on other
    services' restarts."""
    try:
        await run_in_threadpool(lambda: db.connect().close())
    except psycopg.OperationalError as e:
        log.warning("schema not applied, database unreachable: %s", str(e).splitlines()[0])
    yield
    for r in injected.values():
        if r["proc"].poll() is None:
            r["proc"].terminate()


app = FastAPI(title="KingsWalk", lifespan=lifespan)
app.mount("/metrics", make_asgi_app())
counts = Counts("api", "citations_error")
agent_lock = asyncio.Lock()  # one agent at a time: one GPU


def tools_target():
    return TOOLS_URL


def plant_code(plant_id: str, run_id: str, n: int = 4) -> str:
    """What the console shows for a plant (n=4; 8 in alarm URLs): raw ids can spell the fault (rieth-f04-r416)."""
    return hashlib.sha256(f"{plant_id}/{run_id}".encode()).hexdigest()[:n].upper()


def coded(row: dict) -> dict:
    url = plant_code(row["plant_id"], row["run_id"], 8)
    return {**row, "plant_code": url[:4], "public_id": f"{url}-{row['raised_sample']}-{row['source'][0].upper()}"}


SHORT_ID = re.compile(r"([0-9A-F]{8})-(\d+)-([A-Z])")


def alarm_key(conn, ref: str) -> str:
    """The stored alarm_id for what the console puts in a URL (plant code, raised sample, source letter); any other
    reference is returned as it came."""
    m = SHORT_ID.fullmatch(ref)
    if not m:
        return ref
    rows = conn.execute("SELECT alarm_id, plant_id, run_id FROM alarm WHERE raised_sample = %s "
                        "AND upper(left(source, 1)) = %s", (int(m[2]), m[3])).fetchall()
    hits = [r["alarm_id"] for r in rows if plant_code(r["plant_id"], r["run_id"], 8) == m[1]]
    if len(hits) > 1:
        raise HTTPException(409, f"{ref} names {len(hits)} alarms")
    return hits[0] if hits else ref


@cache
def units() -> dict[str, str | None]:
    """Each signal's unit: the nearest equipment over pipe and sense lines; a valve belongs to the vessel it drains
    (upstream first at the first hop), a line to where it flows (downstream first after that)."""
    g = json.loads(GRAPH.read_text(encoding="utf-8"))
    kind = {n["id"]: n["kind"] for n in g["nodes"]}
    up, down = defaultdict(list), defaultdict(list)
    for e in g["edges"]:
        if e["kind"] in ("pipe", "sense"):
            up[e["target"]].append(e["source"])
            down[e["source"]].append(e["target"])

    def nearest(start: str) -> str | None:
        seen, frontier = {start}, [start]
        while frontier:
            nxt = [m for n in frontier for m in (up[n] + down[n] if n == start else down[n] + up[n]) if m not in seen]
            for m in nxt:
                if kind[m] == "equipment":
                    return m
            seen.update(nxt)
            frontier = list(dict.fromkeys(nxt))
        return None

    return {t: nearest(t) for t in SIGNAL_TAGS}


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
                limit: Annotated[int, Query(ge=1, le=1000)] = 200, eval_cases: bool = False):
    """Newest first, each with its latest triage (largest window) if any. Agent-eval cases (plant `eval`) only
    with eval_cases=true: they are replays, not plants."""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT {', '.join('a.' + c.strip() for c in ALARM_COLS.split(','))}, t.path AS triage_path, "
            "t.fault_class, t.confidence, t.window_samples FROM alarm a LEFT JOIN triage_current t USING (alarm_id) "
            "WHERE (%(plant)s::text IS NULL OR a.plant_id = %(plant)s) "
            "AND (%(since)s::timestamptz IS NULL OR a.stored_at > %(since)s) "
            "AND (%(eval)s OR a.plant_id <> %(eval_plant)s) "
            "ORDER BY a.stored_at DESC, a.alarm_id LIMIT %(limit)s",
            {"plant": plant, "since": since, "limit": limit, "eval": eval_cases or plant == EVAL_PLANT,
             "eval_plant": EVAL_PLANT}).fetchall()
    return [coded(r) for r in rows]


@app.get("/plant")
def plant():
    """What the console needs about the plant: each signal's name, unit and normal-operation mean and sd (the
    detector's), and the fault names."""
    m, u = tools.detector(), units()
    return {"signals": [{"tag": t, "name": n, "unit": u[t], "mu": float(m.mu[i]), "sd": float(m.sd[i])}
                        for i, (t, n) in enumerate(zip(SIGNAL_TAGS, SIGNAL_NAMES, strict=True))],
            "faults": {str(k): v for k, v in FAULTS.items()}}


async def citations(alarm: dict) -> list[dict]:
    """Procedure records from the tools server's procedure search, the graph node each record is about, and that
    signal's trend over the alarm window; each with an href that resolves it."""
    async with Client(tools_target()) as client:
        r = await client.call_tool("procedure_search", {"alarm_id": alarm["alarm_id"], "k": 3})
    if r.is_error:
        raise RuntimeError(r.content[0].text)
    out, tags = [], []
    for p in r.structured_content["result"]:
        out.append({"kind": "procedure", "ref": p["record"], "title": p["title"], "href": f"/procedures/{p['record']}",
                    "mean_z": p["mean_z"], "pipe_hops": p["pipe_hops"], "actions": p["actions"], "causes": p["causes"]})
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
            key = alarm_key(conn, alarm_id)
            a = conn.execute(f"SELECT {ALARM_COLS} FROM alarm WHERE alarm_id = %s", (key,)).fetchone()
            t = conn.execute(f"SELECT {TRIAGE_COLS} FROM triage WHERE alarm_id = %s ORDER BY window_samples, path",
                             (key,)).fetchall()
        return a, t

    a, t = await run_in_threadpool(read)
    if a is None:
        raise HTTPException(404, f"no alarm {alarm_id!r}")
    out = {**coded(a), "triage": t, "citations": [], "citations_error": None}
    try:
        out["citations"] = await citations(a)
    except Exception as e:  # the alarm and its triage still show when the tools server is down or refuses
        counts["citations_error"] += 1
        out["citations_error"] = tools.leaves(e)
    return out


def llm_up() -> bool:
    try:
        with urllib.request.urlopen(f"{AGENT_LLM}/models", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


@app.get("/agent")
async def agent_status():
    return {"available": await run_in_threadpool(llm_up), "busy": agent_lock.locked()}


async def run_agent(alarm_id: str) -> dict:
    from kingswalk import agent  # the LLM stack loads only when the agent is asked

    (r,) = await agent.run([alarm_id], agent.chat_model(AGENT_LLM), tools_target())
    return r


@cache
def agent_units() -> set[str]:
    """agent.UNITS without loading the LLM stack: what the agent may name as the unit where a fault starts."""
    g = json.loads(GRAPH.read_text(encoding="utf-8"))
    return {n["id"] for n in g["nodes"] if n.get("kind") in ("equipment", "connector", "inline")}


def agent_row(a: dict, r: dict) -> tuple:
    """The agent's answer as a triage row: window and anchor from its own specialist_label call (else the alarm
    window), fault 0 when it cannot tell, confidence 0 (it gives none), its records and unit as citations."""
    label = None
    for c in r["tool_calls"]:
        if c["tool"] == "specialist_label" and str(c.get("result", "")).startswith("{"):
            label = json.loads(c["result"])
    anchor, w = ((label["anchor_sample"], label["window_samples"]) if label
                 else (a["onset_sample"], a["raised_sample"] - a["onset_sample"] + 1))
    cites = [{"kind": "procedure", "ref": x} for x in dict.fromkeys(r["records"])]
    if r["unit"] and r["unit"] in agent_units():
        cites.append({"kind": "graph", "ref": r["unit"]})
    text = r["text"] if r["status"] == "final" else f"The agent did not finish ({r['status']}). {r['text']}".strip()
    return (a["alarm_id"], "agent", w, r["fault"] or 0, 0.0, text, anchor, anchor + w - 1, "agent", json.dumps(cites))


STORE_AGENT = ("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, "
               "window_end_sample, config, citations) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
               "ON CONFLICT (alarm_id, path, window_samples) DO UPDATE SET fault_class = EXCLUDED.fault_class, "
               "explanation = EXCLUDED.explanation, anchor_sample = EXCLUDED.anchor_sample, "
               "window_end_sample = EXCLUDED.window_end_sample, citations = EXCLUDED.citations, stored_at = now() "
               f"RETURNING {TRIAGE_COLS}")


@app.post("/alarms/{alarm_id:path}/agent")
async def ask_agent(alarm_id: str):
    """Run the agent on one alarm over the tools server and store its answer (path agent); asking again at the
    same window replaces it."""
    def read():
        with connect() as conn:
            return conn.execute(f"SELECT {ALARM_COLS} FROM alarm WHERE alarm_id = %s",
                                (alarm_key(conn, alarm_id),)).fetchone()

    a = await run_in_threadpool(read)
    if a is None:
        raise HTTPException(404, f"no alarm {alarm_id!r}")
    if agent_lock.locked():
        raise HTTPException(409, "the agent is busy with another alarm")
    async with agent_lock:
        if not await run_in_threadpool(llm_up):
            raise HTTPException(503, "the language model is not running")
        r = await run_agent(a["alarm_id"])

        def store():
            with connect() as conn:
                return conn.execute(STORE_AGENT, agent_row(a, r)).fetchone()

        return await run_in_threadpool(store)


class Injection(BaseModel):
    fault: int = Field(ge=1, le=20, description="IDV number")
    onset: int = Field(ge=0, default=160, description="the fault is on after this sample")
    seed: int = Field(ge=0, le=2**31 - 1, default_factory=lambda: secrets.randbelow(2**31))
    samples: int = Field(ge=20, le=960, default=480, description="180 s each; 480 = 24 h")
    speed: float = Field(ge=1, le=1000, default=100, description="times real time")

    @model_validator(mode="after")
    def onset_inside(self):
        if self.onset >= self.samples:
            raise ValueError("onset must be before the last sample")
        return self


injected: dict[str, dict] = {}  # run_id -> injection and its simulator process; this API process only
inject_lock = threading.Lock()


def injection_view(run_id: str, r: dict) -> dict:
    code = r["proc"].poll()
    return {"plant_id": INJECT_PLANT, "run_id": run_id, "plant_code": plant_code(INJECT_PLANT, run_id),
            **r["body"], "started_at": r["started_at"],
            "status": "running" if code is None else "done" if code == 0 else f"failed ({code})"}


@app.get("/plants")
def list_injections():
    return {"enabled": INJECT, "max_running": MAX_INJECT,
            "plants": [injection_view(k, r) for k, r in reversed(injected.items())]}


@app.post("/plants", status_code=201)
def inject(body: Injection):
    """Start a simulated plant with one fault, streamed to Kafka like any other; off unless KINGSWALK_INJECT=1.
    The run id is random, so neither it nor the plant code gives the fault away."""
    if not INJECT:
        raise HTTPException(403, "fault injection is off (KINGSWALK_INJECT=1 turns it on, local only)")
    with inject_lock:
        if sum(r["proc"].poll() is None for r in injected.values()) >= MAX_INJECT:
            raise HTTPException(409, f"{MAX_INJECT} injected plants are already running")
        run_id = secrets.token_hex(4)
        proc = subprocess.Popen([sys.executable, "-m", "kingswalk.sim", "--seed", str(body.seed), "--samples",
                                 str(body.samples), "--fault", f"{body.fault}:{body.onset}", "--speed",
                                 str(body.speed), "--plant-id", INJECT_PLANT, "--run-id", run_id, "--kafka", KAFKA],
                                stdin=subprocess.DEVNULL)
        injected[run_id] = {"body": body.model_dump(), "proc": proc,
                            "started_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds")}
    return injection_view(run_id, injected[run_id])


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
                row = coded(row) if table == "alarm" else row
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
        yield ServerSentEvent(comment="open")  # flushes headers through buffering proxies
        while True:
            events, cursor = await run_in_threadpool(poll, conn, cursor, floor, sent)
            for e in events:
                yield e
            await asyncio.sleep(POLL_S)
    finally:
        await run_in_threadpool(conn.close)


if (WEB / "index.html").is_file():  # the built console (web/); absent in tests and API-only runs
    app.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    @app.get("/about", include_in_schema=False)
    @app.get("/alarm/{alarm_id:path}", include_in_schema=False)
    def console(alarm_id: str = ""):
        return FileResponse(WEB / "index.html")
