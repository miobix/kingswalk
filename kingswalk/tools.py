"""Agent tools over Postgres (plant graph trace, alarm lookup, procedure search, specialist label, trend summary) and
the MCP server that serves them."""

import argparse
import json
import sys
from functools import cache
from pathlib import Path
from typing import Any, Literal

import numpy as np
import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from kingswalk import db, graph, retrieval, specialist
from kingswalk.alarms import Model
from kingswalk.g1 import SIGNAL_TAGS

HTTP_PORT = 8022
MAX_SAMPLES = 500
MAX_TRACE_NODES = 40
MAX_TREND_SIGNALS = 8
ALARM_COLS = ("alarm_id", "plant_id", "run_id", "source", "onset_sample", "raised_sample", "priority", "signals",
              "shelved")


detector = cache(Model.load)


def leaves(e: BaseException) -> str:
    """The innermost errors of an exception group, which is all a task group reports."""
    if isinstance(e, BaseExceptionGroup):
        return "; ".join(leaves(x) for x in e.exceptions)
    return f"{type(e).__name__}: {e}"


@cache
def records() -> dict[str, dict]:
    path = retrieval.PROCEDURES / "records.jsonl"
    return {r["id"]: r for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())}


def window(conn, plant_id: str, run_id: str, start: int, end: int) -> np.ndarray:
    """Samples start..end (inclusive) of one run, xmeas then xmv; refuses a gap or a missing end."""
    rows = conn.execute("SELECT sample, xmeas || xmv FROM event_log WHERE plant_id = %s AND run_id = %s "
                        "AND sample BETWEEN %s AND %s ORDER BY sample", (plant_id, run_id, start, end)).fetchall()
    if [n for n, _ in rows] != list(range(start, end + 1)):
        raise ToolError(f"{plant_id}/{run_id} samples {start}-{end} are not all stored ({len(rows)} found)")
    return np.array([x for _, x in rows], dtype=float)


def trace(conn, node: str, direction: str = "up", kinds=("pipe",), stop_at_equipment: bool = False) -> dict:
    try:
        nodes = graph.trace_nodes(conn, node, direction, kinds, ("equipment",) if stop_at_equipment else ())
    except (KeyError, ValueError) as e:
        raise ToolError(e.args[0]) from None
    nodes.sort(key=lambda n: (n["hops"], n["id"]))
    return {"start": node, "direction": direction, "kinds": list(kinds),
            "nodes": [{"id": n["id"], "hops": n["hops"]} for n in nodes[:MAX_TRACE_NODES]],
            "truncated": max(0, len(nodes) - MAX_TRACE_NODES)}


def alarm_lookup(conn, alarm_id: str) -> dict:
    row = conn.execute(f"SELECT {', '.join(ALARM_COLS)} FROM alarm WHERE alarm_id = %s", (alarm_id,)).fetchone()
    if row is None:
        raise ToolError(f"no alarm {alarm_id!r}")
    out: dict[str, Any] = dict(zip(ALARM_COLS, row, strict=True))
    t = conn.execute("SELECT path, fault_class, confidence, window_samples FROM triage_current WHERE alarm_id = %s",
                     (alarm_id,)).fetchone()
    if t:
        out["triage"] = dict(zip(("path", "fault_class", "confidence", "window_samples"), t, strict=True))
    return out


def procedure_search(conn, alarm_id: str, k: int = 3) -> list[dict]:
    """Alarm response records for the alarm by the rule in DECISIONS 2026-12-09 (trace + rank): signals upstream of
    its contributors, ranked by |mean z| over onset to raising sample. Scored on detector (MEDIUM) alarms only;
    on pre-trip alarms it runs unscored (no HIGH retrieval cases)."""
    if not 1 <= k <= 20:
        raise ToolError("k must be between 1 and 20")
    a = alarm_lookup(conn, alarm_id)
    x = window(conn, a["plant_id"], a["run_id"], a["onset_sample"], a["raised_sample"])
    m = detector()
    mean_z = ((x - m.mu) / m.sd).mean(axis=0)
    pool = retrieval.candidates(conn, list(a["signals"]))
    out = []
    for rid in retrieval.ranked(mean_z.tolist(), pool)[:k]:
        r, tag = records()[rid], rid[len("ARR-"):].rsplit("-", 1)[0]
        out.append({"record": rid, "title": r["title"], "mean_z": round(float(mean_z[SIGNAL_TAGS.index(tag)]), 2),
                    "pipe_hops": pool[tag][0], "loop_crossings": pool[tag][1], "causes": r["cause_candidates"],
                    "consequence": r["consequence"], "actions": r["operator_action"]})
    return out


def specialist_label(conn, model: specialist.Exported, alarm_id: str) -> dict:
    """The specialist's fault class on the largest trained window stored after the alarm's anchor (a pre-trip alarm
    anchors on the run's latest detector alarm, as triage does)."""
    a = alarm_lookup(conn, alarm_id)
    anchor = a["onset_sample"]
    if a["source"] == "pretrip":
        (d,) = conn.execute("SELECT max(onset_sample) FROM alarm WHERE plant_id = %s AND run_id = %s "
                            "AND source = 'detector' AND onset_sample <= %s",
                            (a["plant_id"], a["run_id"], anchor)).fetchone()
        anchor = d or anchor
    rows = conn.execute("SELECT sample, xmeas || xmv FROM event_log WHERE plant_id = %s AND run_id = %s "
                        "AND sample >= %s AND sample < %s ORDER BY sample",
                        (a["plant_id"], a["run_id"], anchor, anchor + max(model.ws))).fetchall()
    n = next((i for i, (s, _) in enumerate(rows) if s != anchor + i), len(rows))  # stop at the first gap
    f, p, w = model.label(np.array([x for _, x in rows[:n]], dtype=float).reshape(-1, 52))
    if not w:
        raise ToolError(f"{n} samples stored from the anchor {anchor}; the smallest trained window is {model.ws[0]}")
    return {"alarm_id": alarm_id, "fault_class": f, "probability": round(p, 3), "window_samples": w,
            "anchor_sample": anchor}


def trend_summary(conn, plant_id: str, run_id: str, start: int, end: int, tags: list[str]) -> list[dict]:
    """Per signal over samples start..end: first, last, min, max, and mean and last-minus-first in normal-operation
    standard deviations (the detector's mu and sd)."""
    bad = [t for t in tags if t not in SIGNAL_TAGS]
    if bad or not tags:
        raise ToolError(f"unknown signals {bad}; use XMEAS(1)-XMEAS(41) or XMV(1)-XMV(11)")
    if len(tags) > MAX_TREND_SIGNALS:
        raise ToolError(f"give at most {MAX_TREND_SIGNALS} signals per call")
    if not 1 <= end - start + 1 <= MAX_SAMPLES:
        raise ToolError(f"give 1 to {MAX_SAMPLES} samples, start <= end")
    x, m = window(conn, plant_id, run_id, start, end), detector()
    out = []
    for t in tags:
        i = SIGNAL_TAGS.index(t)
        v, sd = x[:, i], m.sd[i]
        out.append({"signal": t, "first": float(v[0]), "last": float(v[-1]), "min": float(v.min()),
                    "max": float(v.max()), "mean_z": round(float((v.mean() - m.mu[i]) / sd), 2),
                    "change_z": round(float((v[-1] - v[0]) / sd), 2)})
    return out


INSTRUCTIONS = ("Tools over one Tennessee Eastman plant: its graph (equipment, valves XMV(n), sensors XMEAS(n), "
                "controllers CTRLn), alarms raised on simulated runs, alarm response records and the stored samples. "
                "Cite records by id (ARR-<signal>-<HI|LO>), graph nodes by id and alarms by alarm_id.")


def build_server(url: str | None = None, model: specialist.Exported | None = None,
                 graph_file: Path = graph.GRAPH) -> MCPServer:
    server = MCPServer("kingswalk", instructions=INSTRUCTIONS)
    labeller = model or specialist.Exported.load()
    expected = graph.digest(json.loads(graph_file.read_text(encoding="utf-8")))

    def connect():  # read only: db.connect's schema DDL would deadlock against parallel tool calls
        return psycopg.connect(url or db.database_url(), connect_timeout=5, autocommit=True)

    @server.tool(name="trace")
    def _trace(node: str, direction: Literal["up", "down"] = "up",
               kinds: list[Literal["pipe", "signal", "sense"]] = ["pipe"],  # noqa: B006 (schema default, never mutated)
               stop_at_equipment: bool = False) -> dict[str, Any]:
        """Graph nodes upstream (up) or downstream (down) of a node id along edges of the given kinds, nearest first,
        with the fewest hops to each (at most 40; truncated counts the rest): pipe for process flow, signal for
        control lines, sense for what an instrument reads."""
        with connect() as conn:
            return trace(conn, node, direction, kinds, stop_at_equipment)

    @server.tool(name="alarm_lookup")
    def _alarm_lookup(alarm_id: str) -> dict[str, Any]:
        """An alarm: plant, run, source (detector or pretrip), onset and raising sample, priority, contributing
        signals, and its latest stored triage if any."""
        with connect() as conn:
            return alarm_lookup(conn, alarm_id)

    @server.tool(name="procedure_search")
    def _procedure_search(alarm_id: str, k: int = 3) -> list[dict]:
        """The alarm response records most likely to apply to an alarm: signals upstream of its contributors in the
        plant graph, ranked by how far each moved in the alarm window, with causes, consequence and actions.
        Measured on detector alarms; on pretrip alarms the window is short, so treat the ranking as weaker."""
        with connect() as conn:
            return procedure_search(conn, alarm_id, k)

    @server.tool(name="specialist_label")
    def _specialist_label(alarm_id: str) -> dict[str, Any]:
        """The fault specialist's class (Tennessee Eastman IDV number) and probability for an alarm."""
        with connect() as conn:
            return specialist_label(conn, labeller, alarm_id)

    @server.tool(name="trend_summary")
    def _trend_summary(plant_id: str, run_id: str, start: int, end: int, signals: list[str]) -> list[dict]:
        """How up to 8 signals moved over samples start..end of a run (at most 500): first, last, min, max, mean
        and change in normal-operation standard deviations."""
        with connect() as conn:
            return trend_summary(conn, plant_id, run_id, start, end, signals)

    @server.custom_route("/health", methods=["GET"])
    async def _health(request: Request) -> Response:
        try:
            with psycopg.connect(url or db.database_url(), connect_timeout=3) as conn:
                loaded = graph.loaded_sha(conn)
        except psycopg.errors.UndefinedTable:
            loaded = None
        except psycopg.OperationalError:
            return JSONResponse({"status": "database unreachable"}, status_code=503)
        if loaded != expected:  # traces would answer from another graph than this server's file
            return JSONResponse({"status": "graph mismatch", "loaded": loaded, "expected": expected}, status_code=503)
        return JSONResponse({"status": "ok", "graph": expected})

    return server


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m kingswalk.tools", description="MCP tools server (stdio by default)")
    ap.add_argument("--http", action="store_true", help="serve MCP streamable HTTP at /mcp, stateless, and /health")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=HTTP_PORT)
    a = ap.parse_args(argv)
    with db.connect() as conn:
        if graph.ensure(conn):
            print(f"loaded {graph.GRAPH} sha256 {graph.loaded_sha(conn)}", file=sys.stderr, flush=True)
    if a.http:  # stateless: any replica answers any call, no session affinity
        build_server().run("streamable-http", host=a.host, port=a.port, stateless_http=True, json_response=True)
    else:
        build_server().run()


if __name__ == "__main__":
    main()
