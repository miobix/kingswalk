"""Plant graph: load data/plant_graph.json into node/edge and trace it with a recursive CTE (from EulerWalk)."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import psycopg

from kingswalk import db

GRAPH = Path("data/plant_graph.json")


LOAD_LOCK = 6021


def digest(graph: dict) -> str:
    """sha256 of the graph's content (key order and formatting do not count)."""
    return hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()


def loaded_sha(conn) -> str | None:
    row = conn.execute("SELECT sha256 FROM graph_version").fetchone()
    return row[0] if row else None


def load(conn: psycopg.Connection, graph: dict) -> tuple[int, int]:
    """Replaces the whole graph and its recorded sha in one transaction; returns (nodes, edges). Loads run one at a
    time: a second DELETE started during the first would miss its rows and then hit duplicate keys."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (LOAD_LOCK,))
        cur.execute("DELETE FROM node")  # edges go with it (ON DELETE CASCADE)
        cur.executemany("INSERT INTO node (id, tag, kind, class, name) VALUES (%s, %s, %s, %s, %s)",
                        [(n["id"], n.get("tag"), n["kind"], n["class"], n["name"]) for n in graph["nodes"]])
        cur.executemany("INSERT INTO edge (source, target, kind, line) VALUES (%s, %s, %s, %s)",
                        [(e["source"], e["target"], e["kind"], e.get("line")) for e in graph["edges"]])
        cur.execute("INSERT INTO graph_version (sha256, nodes, edges) VALUES (%s, %s, %s) ON CONFLICT (id) DO UPDATE "
                    "SET sha256 = excluded.sha256, nodes = excluded.nodes, edges = excluded.edges, loaded_at = now()",
                    (digest(graph), len(graph["nodes"]), len(graph["edges"])))
    return len(graph["nodes"]), len(graph["edges"])


def ensure(conn: psycopg.Connection, path: Path = GRAPH) -> bool:
    """Loads the graph file unless the database already holds the same content; True if it loaded."""
    graph = json.loads(path.read_text(encoding="utf-8"))
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOAD_LOCK,))  # replicas starting together load once
        if loaded_sha(conn) == digest(graph):
            return False
        load(conn, graph)
    return True


TRACE_SQL = """
WITH RECURSIVE walk(id, kind, hops) AS (
    SELECT id, kind, 0 FROM node WHERE id = %(start)s
    UNION
    SELECT n.id, n.kind, walk.hops + 1
    FROM walk
    JOIN edge e ON walk.id = CASE WHEN %(up)s THEN e.target ELSE e.source END
    JOIN node n ON n.id = CASE WHEN %(up)s THEN e.source ELSE e.target END
    WHERE e.kind = ANY(%(kinds)s) AND (walk.hops = 0 OR walk.kind <> ALL(%(stop)s))
      AND walk.hops < (SELECT count(*) FROM node)
)
SELECT node.id, node.tag, node.kind, node.class, node.name, min(walk.hops)
FROM walk JOIN node USING (id) WHERE id <> %(start)s GROUP BY node.id ORDER BY node.id
"""


def trace_nodes(conn, start: str, direction: str = "up", kinds=("pipe",), stop_at=()) -> list[dict]:
    """Every node upstream (or downstream) of start, following edges of the given kinds.

    Nodes of a kind in stop_at are reached but not walked past. hops is the fewest edges from start; the walk is cut
    at the node count (no shortest path is longer), so recycles terminate.
    """
    if direction not in ("up", "down"):
        raise ValueError(f"direction must be 'up' or 'down', not {direction!r}")
    if conn.execute("SELECT 1 FROM node WHERE id = %s", (start,)).fetchone() is None:
        raise KeyError(f"no node {start!r}")
    cur = conn.execute(TRACE_SQL, {"start": start, "up": direction == "up", "kinds": list(kinds),
                                   "stop": list(stop_at)})
    return [dict(zip(("id", "tag", "kind", "class", "name", "hops"), r, strict=True)) for r in cur]


def trace(conn, start: str, direction: str = "up", kinds=("pipe",), stop_at=()) -> set[str]:
    return {n["id"] for n in trace_nodes(conn, start, direction, kinds, stop_at)}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.graph")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("load")
    t = sub.add_parser("trace")
    t.add_argument("start")
    t.add_argument("--down", action="store_true")
    t.add_argument("--kinds", default="pipe", help="comma-separated: pipe,signal,sense")
    t.add_argument("--stop-at", default="", help="comma-separated node kinds not walked past")
    a = p.parse_args(argv)
    with db.connect() as conn:
        if a.command == "load":
            nodes, edges = load(conn, json.loads(GRAPH.read_text(encoding="utf-8")))
            print(f"{GRAPH}: {nodes} nodes, {edges} edges")
        else:
            stop = [s for s in a.stop_at.split(",") if s]
            for n in trace_nodes(conn, a.start, "down" if a.down else "up", a.kinds.split(","), stop):
                print(f"{n['id']:16} {n['hops']:3} {n['kind']:10} {n['name']}")


if __name__ == "__main__":
    main(sys.argv[1:])
