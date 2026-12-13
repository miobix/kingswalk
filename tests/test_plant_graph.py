import json
import re
import threading
import time
from pathlib import Path

import psycopg
import pytest

from kingswalk import db, graph

GRAPH = json.loads(Path("data/plant_graph.json").read_text(encoding="utf-8"))
FORTRAN = Path("sim/temain_mod.f").read_text(encoding="utf-8")
SIGNALS = [f"XMEAS({i})" for i in range(1, 42)] + [f"XMV({i})" for i in range(1, 12)]


def edges(kind):
    return {(e["source"], e["target"]) for e in GRAPH["edges"] if e["kind"] == kind}


def test_ids_unique_and_edges_resolve():
    ids = [n["id"] for n in GRAPH["nodes"]]
    assert len(ids) == len(set(ids))
    assert all(e["source"] in ids and e["target"] in ids for e in GRAPH["edges"])
    assert len({(e["source"], e["target"], e["kind"]) for e in GRAPH["edges"]}) == len(GRAPH["edges"])


def test_every_signal_has_one_node_and_every_sensor_senses_one_place():
    tags = [n.get("tag") for n in GRAPH["nodes"] if n.get("tag")]
    assert sorted(tags) == sorted(SIGNALS)
    sensed = [s for s, _ in edges("sense")]
    assert sorted(sensed) == sorted(SIGNALS[:41])


def test_control_loops_equal_the_simulator_code():
    code = "\n".join(line for line in FORTRAN.splitlines() if line[:1] not in "Cc")
    called = {int(n) for n in re.findall(r"\bCALL CONTRL(\d+)\b", code)}
    want = set()
    for n in called:
        body = FORTRAN.split(f"SUBROUTINE CONTRL{n}\n")[1].split("\n      END")[0]
        (m,) = re.findall(rf"ERR{n} = \(SETPT\(\d+\) - XMEAS\((\d+)\)\)", body)
        out = re.findall(r"^\s+(XMV|SETPT)\((\d+)\) = \1\(\2\) \+ DXMV", body, re.M)
        assert len(out) == 1, n
        kind, k = out[0]
        want |= {(f"XMEAS({m})", f"CTRL{n}"), (f"CTRL{n}", f"XMV({k})" if kind == "XMV" else f"CTRL{k}")}
    want |= {("XMEAS(13)", "CTRL6-OVERRIDE"), ("CTRL6-OVERRIDE", "XMV(6)")}  # CONTRL6's pressure branch
    assert len(called) == 19
    assert edges("signal") == want


def test_every_valve_sits_on_a_line_and_the_recycle_loop_closes():
    pipes = edges("pipe")
    for v in SIGNALS[41:]:
        assert any(t == v for _, t in pipes) and any(s == v for s, _ in pipes), v
    for a, b in [("FEED-HEADER", "REACTOR"), ("REACTOR", "CONDENSER"), ("CONDENSER", "SEPARATOR"),
                 ("STRIPPER", "FEED-HEADER"), ("RECYCLE-LINE", "FEED-HEADER")]:
        assert (a, b) in pipes


MODEL = re.sub(r"\n {5}\S", "", Path("sim/teprob.f").read_text(encoding="utf-8")).replace(" ", "")
# Each process connection, with the teprob.f statements (Downs and Vogel's own model) that make it.
STREAMS = [
    ("FEED-D", "XMV(1)", "FEED-HEADER", ["FTM(1)=VPOS(1)", "XMEAS(2)=FTM(1)"]),
    ("FEED-E", "XMV(2)", "FEED-HEADER", ["FTM(2)=VPOS(2)", "XMEAS(3)=FTM(2)"]),
    ("FEED-A", "XMV(3)", "FEED-HEADER", ["FTM(3)=VPOS(3)", "XMEAS(1)=FTM(3)"]),
    ("FEED-AC", "XMV(4)", "STRIPPER", ["FTM(4)=VPOS(4)", "FIN(I)=FIN(I)+FCM(I,4)"]),
    ("STRIPPER", None, "FEED-HEADER", ["FCM(I,5)=SFR(I)*FIN(I)"]),
    ("FEED-HEADER", None, "REACTOR", ["YP(I+27)=FCM(I,1)+FCM(I,2)+FCM(I,3)+FCM(I,5)+FCM(I,9)-FCM(I,6)",
                                      "FTM(7)=FTM(6)"]),
    ("REACTOR", None, "SEPARATOR", ["YP(I)=FCM(I,7)-FCM(I,8)+CRXR(I)"]),
    ("SEPARATOR", None, "FEED-HEADER", ["YP(I+9)=FCM(I,8)-FCM(I,9)-FCM(I,10)-FCM(I,11)"]),
    ("SEPARATOR", "XMV(5)", "FEED-HEADER", ["FLMS=FLMS-VPOS(5)*53.349D0*DSQRT(DLP)", "FTM(9)=FLMS/XMWS(9)"]),
    ("SEPARATOR", "XMV(6)", "PURGE", ["FLMS=VPOS(6)*0.151169D0*DSQRT(DLP)", "FTM(10)=FLMS/XMWS(10)"]),
    ("SEPARATOR", "XMV(7)", "STRIPPER", ["FTM(11)=VPOS(7)", "FIN(I)=FIN(I)+FCM(I,11)"]),
    ("STRIPPER", "XMV(8)", "PRODUCT", ["FTM(13)=VPOS(8)", "YP(I+18)=FCM(I,12)-FCM(I,13)"]),
]
# Flow sensors: XMEAS(k) reads model stream FTM(j) (STREAMS ties j to its valve); j=9 is net of the spillback.
FLOWS = {1: (3, "XMV(3)"), 2: (1, "XMV(1)"), 3: (2, "XMV(2)"), 4: (4, "XMV(4)"), 5: (9, "RECYCLE-LINE"),
         6: (6, "FEED-HEADER"), 10: (10, "XMV(6)"), 14: (11, "XMV(7)"), 17: (13, "XMV(8)")}


def contracted_process_pipes():
    """Pipe edges of streams 1-11 with junctions, compressor and condenser folded (not volumes in teprob.f)."""
    fold = {"PURGE-TEE", "SPILLBACK-TEE", "RECYCLE-LINE", "COMPRESSOR", "CONDENSER"}
    nxt = {}
    for e in GRAPH["edges"]:
        if e["kind"] == "pipe" and e["line"] in {str(i) for i in range(1, 12)}:
            nxt.setdefault(e["source"], set()).add(e["target"])
    out = set()
    for a in set(nxt) - fold:
        stack, seen = list(nxt[a]), set()
        while stack:
            b = stack.pop()
            if b not in seen:
                seen.add(b)
                if b in fold:
                    stack += nxt.get(b, ())
                elif b != a:
                    out.add((a, b))
    return out


def test_process_streams_equal_the_downs_and_vogel_model():
    want = set()
    for src, valve, dst, statements in STREAMS:
        for s in statements:
            assert s in MODEL, s
        want |= {(src, valve), (valve, dst)} if valve else {(src, dst)}
    assert contracted_process_pipes() == want


def test_flow_sensors_sit_where_the_model_measures_them():
    sense = dict(edges("sense"))
    for k, (j, place) in FLOWS.items():
        assert re.search(rf"XMEAS\({k}\)=FTM\({j}\)\D", MODEL), k
        assert sense[f"XMEAS({k})"] == place, k


# Expected sets below were traced by hand on Fig. 1 of McAvoy and Ye 1994 (the Downs and Vogel flowsheet),
# not produced by the code under test.
FEEDS = {"FEED-A", "FEED-D", "FEED-E", "XMV(1)", "XMV(2)", "XMV(3)"}


@pytest.fixture
def conn(db_url):
    with db.connect(db_url) as c:
        graph.load(c, GRAPH)
        yield c


def test_load_replaces_the_graph_and_counts_match(conn):
    assert graph.load(conn, GRAPH) == (len(GRAPH["nodes"]), len(GRAPH["edges"]))
    assert conn.execute("SELECT count(*) FROM node").fetchone()[0] == len(GRAPH["nodes"])
    assert conn.execute("SELECT count(*) FROM edge").fetchone()[0] == len(GRAPH["edges"])


def test_ensure_loads_an_empty_database_then_leaves_it(db_url):
    with db.connect(db_url) as c:
        assert graph.loaded_sha(c) is None and graph.ensure(c)
        assert graph.loaded_sha(c) == graph.digest(GRAPH)
        assert c.execute("SELECT count(*) FROM node").fetchone()[0] == len(GRAPH["nodes"])
        first = c.execute("SELECT loaded_at FROM graph_version").fetchone()[0]
        assert not graph.ensure(c)
        assert c.execute("SELECT loaded_at FROM graph_version").fetchone()[0] == first


def test_two_loads_at_once_both_succeed(conn, db_url):
    errors = []

    def second():
        try:
            with psycopg.connect(db_url, autocommit=True) as c2:  # no schema DDL, which would wait anyway
                graph.load(c2, GRAPH)
        except Exception as e:
            errors.append(e)

    with conn.transaction():  # the first load stays open while the second starts
        graph.load(conn, GRAPH)
        t = threading.Thread(target=second)
        t.start()
        time.sleep(1)
    t.join(30)
    assert not t.is_alive() and errors == []
    assert conn.execute("SELECT count(*) FROM node").fetchone()[0] == len(GRAPH["nodes"])


def test_a_changed_file_is_reloaded_and_health_refuses_until_it_is(conn, tmp_path, db_url):
    from starlette.testclient import TestClient

    from kingswalk import tools
    changed = {**GRAPH, "edges": GRAPH["edges"][:-1]}
    path = tmp_path / "plant_graph.json"
    path.write_text(json.dumps(changed), encoding="utf-8")
    health = TestClient(tools.build_server(db_url, graph_file=path).streamable_http_app(stateless_http=True))
    r = health.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "graph mismatch"
    assert graph.ensure(conn, path)
    assert conn.execute("SELECT count(*) FROM edge").fetchone()[0] == len(GRAPH["edges"]) - 1
    assert health.get("/health").json() == {"status": "ok", "graph": graph.digest(changed)}


def test_upstream_of_the_reactor_to_the_next_units(conn):
    assert graph.trace(conn, "REACTOR", stop_at=["equipment"]) == FEEDS | {
        "FEED-HEADER", "STRIPPER", "RECYCLE-LINE", "SPILLBACK-TEE", "COMPRESSOR", "CWS-REACTOR"}


def test_upstream_of_the_reactor_through_the_recycle_reaches_everything_but_the_outlets(conn):
    pipe_nodes = {n["id"] for n in GRAPH["nodes"] if n["kind"] not in ("instrument",)}
    outlets = {"REACTOR", "PURGE", "XMV(6)", "PRODUCT", "XMV(8)", "XMV(10)", "CWR-REACTOR", "XMV(11)", "CWR-CONDENSER"}
    assert graph.trace(conn, "REACTOR") == pipe_nodes - outlets


def test_hops_are_the_fewest_edges_even_where_the_recycle_offers_a_longer_way(conn):
    hops = {n["id"]: n["hops"] for n in graph.trace_nodes(conn, "REACTOR")}
    # separator: 4 through the stripper, 6 round the recycle
    assert {k: hops[k] for k in ("FEED-HEADER", "CWS-REACTOR", "STRIPPER", "XMV(4)", "SEPARATOR", "COMPRESSOR",
                                 "CONDENSER", "CWS-CONDENSER")} == {
        "FEED-HEADER": 1, "CWS-REACTOR": 1, "STRIPPER": 2, "XMV(4)": 3, "SEPARATOR": 4, "COMPRESSOR": 4,
        "CONDENSER": 5, "CWS-CONDENSER": 6}
    assert {n["id"]: n["hops"] for n in graph.trace_nodes(conn, "XMV(10)", kinds=["signal"])} == {
        "CTRL10": 1, "XMEAS(21)": 2, "CTRL18": 2, "XMEAS(9)": 3}


def test_downstream_of_the_a_and_c_feed(conn):
    assert graph.trace(conn, "FEED-AC", "down") == {
        "XMV(4)", "STRIPPER", "XMV(8)", "PRODUCT", "FEED-HEADER", "REACTOR", "CONDENSER", "SEPARATOR",
        "XMV(7)", "PURGE-TEE", "XMV(6)", "PURGE", "COMPRESSOR", "SPILLBACK-TEE", "RECYCLE-LINE", "XMV(5)",
        "XMV(10)", "CWR-REACTOR", "XMV(11)", "CWR-CONDENSER"}


def test_downstream_of_the_separator_to_the_next_units(conn):
    assert graph.trace(conn, "SEPARATOR", "down", stop_at=["equipment"]) == {
        "PURGE-TEE", "XMV(6)", "PURGE", "COMPRESSOR", "XMV(7)", "STRIPPER"}


def test_upstream_of_the_product(conn):
    assert graph.trace(conn, "PRODUCT", stop_at=["equipment"]) == {"XMV(8)", "STRIPPER"}


def test_downstream_of_the_reactor_the_cooling_water_valve_is_on_the_return(conn):
    assert graph.trace(conn, "REACTOR", "down", stop_at=["equipment"]) == {"CONDENSER", "XMV(10)", "CWR-REACTOR"}


def test_the_reactor_cooling_water_valve_is_moved_by_the_temperature_cascade(conn):
    assert graph.trace(conn, "XMV(10)", kinds=["signal"]) == {"CTRL10", "XMEAS(21)", "CTRL18", "XMEAS(9)"}


def test_upstream_of_the_a_and_c_valve_by_signal_is_the_reactor_level_cascade(conn):
    assert graph.trace(conn, "XMV(4)", kinds=["signal"]) == {"CTRL4", "XMEAS(4)", "CTRL17", "XMEAS(8)"}


def test_bad_direction_and_unknown_node_are_refused(conn):
    with pytest.raises(ValueError):
        graph.trace(conn, "REACTOR", "sideways")
    with pytest.raises(KeyError):
        graph.trace(conn, "NOPE")
