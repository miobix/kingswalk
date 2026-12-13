"""The plant diagrams: data/plant.drawio (written by scripts/plant_layout.py) checked against data/plant_graph.json
and exported by the draw.io desktop CLI. Symbols are draw.io's process-engineering stencils."""
import argparse
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

GRAPH = Path("data/plant_graph.json")
DRAWIO = Path("data/plant.drawio")
OUT = Path("docs/img")
EXE = os.environ.get("KINGSWALK_DRAWIO", str(Path.home() / "AppData/Local/Programs/draw.io/draw.io.exe"))
SOURCES = [Path("sim/teprob.f"), Path("sim/temain_mod.f")]

PAGES = ["reference", "thumbnail"]
# Reference page layers, bottom to top. The simplified diagram is the reference without the analyzers layer.
LAYERS = ["piping", "equipment", "valves", "instruments", "signals", "analyzers", "annotations"]
SIMPLIFIED = ["piping", "equipment", "valves", "instruments", "signals"]
LAYER_OF = {"equipment": "equipment", "connector": "equipment", "point": "piping", "inline": "valves",
            "instrument": "instruments", "pipe": "piping", "sense": "signals", "signal": "signals"}

LETTER = [("ANALYSIS", "A"), ("TEMPERATURE", "T"), ("PRESSURE", "P"), ("LEVEL", "L"), ("WORK", "J"),
          ("FLOW", "F"), ("RATE", "F")]


def load_graph(path: Path = GRAPH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def edge_id(e: dict) -> str:
    return f"{e['kind']}:{e['source']}>{e['target']}"


def isa(node: dict, graph: dict) -> tuple[str, str]:
    """ISA-5.1 letters and loop number, derived from the graph: sensors by measured variable, controllers by
    the sensor they read."""
    if node["id"].startswith("XMEAS"):
        letter = next(v for k, v in LETTER if k in node["name"])
        return letter + "I", node["id"][6:-1]
    (src,) = [e["source"] for e in graph["edges"]
              if e["kind"] == "signal" and e["target"] == node["id"] and e["source"].startswith("XMEAS")]
    letter, _ = isa(next(n for n in graph["nodes"] if n["id"] == src), graph)
    return letter[0] + "IC", node["id"].removeprefix("CTRL")


def is_analyzer(node_id: str, graph: dict) -> bool:
    """Composition readings and the controllers that act on them."""
    n = next(n for n in graph["nodes"] if n["id"] == node_id)
    if n["kind"] != "instrument":
        return False
    return "ANALYSIS" in n["name"] if node_id.startswith("XMEAS") else isa(n, graph)[0] == "AIC"


def layer(item: dict, graph: dict) -> str:
    """Layer of a graph node or edge; anything touching an analyzer goes on the analyzers layer."""
    ends = [item["source"], item["target"]] if "source" in item else [item["id"]]
    return "analyzers" if any(is_analyzer(i, graph) for i in ends) else LAYER_OF[item["kind"]]


def check(text: str, graph: dict) -> list[str]:
    """Problems with the reference page against the graph: missing or extra nodes and edges, wrong ends,
    wrong layer, layers out of order. Empty means the drawing says what the graph says."""
    root = ET.fromstring(text)
    pages = {d.get("name"): d for d in root.iter("diagram")}
    if list(pages) != PAGES:
        return [f"pages are {list(pages)}, want {PAGES}"]
    cells = {}
    for c in pages["reference"].iter("mxCell"):
        cells[c.get("id")] = c
    layers = [c.get("value") for c in cells.values() if c.get("parent") == "0"]
    problems = [] if layers == LAYERS else [f"layers are {layers}, want {LAYERS}"]
    layer_id = {c.get("value"): i for i, c in cells.items() if c.get("parent") == "0"}

    def on(cell, item, what):
        if cell.get("parent") != layer_id.get(layer(item, graph)):
            problems.append(f"{what} is not on layer {layer(item, graph)}")

    want_nodes = {n["id"]: n for n in graph["nodes"]}
    want_edges = {edge_id(e): e for e in graph["edges"]}
    have_nodes = {i for i, c in cells.items() if c.get("vertex") == "1" and not i.startswith("note:")}
    have_edges = {i for i, c in cells.items() if c.get("edge") == "1"}
    problems += [f"node missing: {i}" for i in sorted(want_nodes.keys() - have_nodes)]
    problems += [f"node not in the graph: {i}" for i in sorted(have_nodes - want_nodes.keys())]
    problems += [f"edge missing: {i}" for i in sorted(want_edges.keys() - have_edges)]
    problems += [f"edge not in the graph: {i}" for i in sorted(have_edges - want_edges.keys())]
    for i in sorted(have_nodes & want_nodes.keys()):
        on(cells[i], want_nodes[i], i)
    for i in sorted(have_edges & want_edges.keys()):
        e, c = want_edges[i], cells[i]
        if (c.get("source"), c.get("target")) != (e["source"], e["target"]):
            problems.append(f"{i} connects {c.get('source')} -> {c.get('target')}")
        on(c, e, i)
    thumb = {c.get("id") for c in pages["thumbnail"].iter("mxCell")}
    problems += [f"thumbnail lacks t:{n['id']}" for n in graph["nodes"]
                 if n["kind"] == "equipment" and f"t:{n['id']}" not in thumb]
    return problems


def evidence(node_id: str, graph: dict) -> str:
    """The graph's edges at a node and every source line that names it, as file:line, for proof."""
    out = [f"{e['kind']:6} {e['source']} -> {e['target']}" + (f"  (line {e['line']})" if "line" in e else "")
           for e in graph["edges"] if node_id in (e["source"], e["target"])]
    m = re.fullmatch(r"(XMEAS|XMV)\((\d+)\)|CTRL(\d+).*", node_id)
    tokens = []
    if m and m[1]:
        tokens = [rf"\b{m[1]}\({m[2]}\)"] + ([rf"\bVPOS\({m[2]}\)"] if m[1] == "XMV" else [])
    elif m:
        tokens = [rf"\bCONTRL{m[3]}\b", rf"\bERR{m[3]}\b"]
    for path in SOURCES:
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if tokens and any(re.search(t, line) for t in tokens):
                out.append(f"{path}:{no}: {line.strip()}")
    return "\n".join(out) or f"{node_id}: no edges and no source lines"


def export(src: Path = DRAWIO, out: Path = OUT) -> list[Path]:
    """Reference (SVG + 2x PNG), simplified (same bounds, detail layers hidden), thumbnail (SVG, cell ids kept as
    data-cell-id for colouring)."""
    simple = ",".join(str(LAYERS.index(n)) for n in SIMPLIFIED)
    jobs = [("plant-reference.svg", ["-p", "1"]), ("plant-reference.png", ["-p", "1", "-s", "2"]),
            ("plant-simplified.svg", ["-p", "1", "-l", simple, "--all-layers-bounds"]),
            ("plant-simplified.png", ["-p", "1", "-s", "2", "-l", simple, "--all-layers-bounds"]),
            ("plant-thumbnail.svg", ["-p", "2"]), ("plant-thumbnail.png", ["-p", "2", "-s", "2"])]
    done = []
    for name, args in jobs:
        target = out / name
        subprocess.run([EXE, "-x", "-f", target.suffix[1:], "-b", "20", *args, "-o", str(target), str(src)],
                       check=True, capture_output=True)
        done.append(target)
    return done


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.pid")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="compare data/plant.drawio with the graph")
    sub.add_parser("export", help="draw.io CLI -> docs/img/plant-{reference,simplified,thumbnail}.*")
    e = sub.add_parser("evidence", help="graph edges and source lines for a node")
    e.add_argument("node")
    a = p.parse_args(argv)
    graph = load_graph()
    if a.cmd == "check":
        problems = check(DRAWIO.read_text(encoding="utf-8"), graph)
        print("\n".join(problems) or "ok: drawing matches the graph")
        sys.exit(1 if problems else 0)
    elif a.cmd == "export":
        problems = check(DRAWIO.read_text(encoding="utf-8"), graph)
        if problems:
            sys.exit("check failed; not exporting:\n" + "\n".join(problems))
        for f in export():
            print(f)
    else:
        print(evidence(a.node, graph))


if __name__ == "__main__":
    main()
