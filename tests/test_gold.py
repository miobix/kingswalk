import json
import re
from pathlib import Path

from kingswalk import evalset

GOLD = json.loads(Path("data/gold_faults.json").read_text(encoding="utf-8"))["faults"]
GRAPH = json.loads(Path("data/plant_graph.json").read_text(encoding="utf-8"))
NODES = {n["id"] for n in GRAPH["nodes"]}
FORWARD = {(e["source"], e["target"]) for e in GRAPH["edges"]}
PIPES = {(e["source"], e["target"]) for e in GRAPH["edges"] if e["kind"] == "pipe"}
RECORD = re.compile(r"ARR-(XMEAS\(([1-9]|[1-3]\d|4[01])\)|XMV\(([1-9]|1[01])\))-(HI|LO)")


def test_one_entry_per_observable_fault():
    assert sorted(map(int, GOLD)) == sorted(evalset.OBSERVABLE)


def test_records_follow_the_id_scheme_and_units_exist():
    for g in GOLD.values():
        assert g["records"] and all(RECORD.fullmatch(r) for r in g["records"])
        assert len(set(g["records"])) == len(g["records"])
        assert set(g["units"]) <= NODES


def test_paths_walk_graph_edges_and_mark_every_step_against_flow():
    for f, g in GOLD.items():
        against = []
        for path in g["paths"]:
            for a, b in zip(path, path[1:]):
                assert (a, b) in FORWARD or (b, a) in FORWARD, (f, a, b)
                if (b, a) in PIPES:
                    against.append([a, b])
        assert against == g.get("against_flow", []), f
