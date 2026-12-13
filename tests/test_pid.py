from kingswalk import pid

GRAPH = pid.load_graph()
DRAWING = pid.DRAWIO.read_text(encoding="utf-8")


def test_committed_drawing_says_what_the_graph_says():
    assert pid.check(DRAWING, GRAPH) == []


def test_check_notices_a_rewired_dropped_or_misplaced_element():
    rewired = DRAWING.replace('source="XMEAS(9)" target="CTRL18"', 'source="XMEAS(9)" target="CTRL17"', 1)
    assert pid.check(rewired, GRAPH) == ["signal:XMEAS(9)>CTRL18 connects XMEAS(9) -> CTRL17"]
    dropped = DRAWING.replace('id="pipe:REACTOR&gt;CONDENSER"', 'id="pipe:GONE"', 1)
    assert "edge missing: pipe:REACTOR>CONDENSER" in pid.check(dropped, GRAPH)
    i = DRAWING.index('<mxCell id="XMV(10)"')
    moved = DRAWING[:i] + DRAWING[i:].replace('parent="L-valves"', 'parent="L-signals"', 1)
    assert pid.check(moved, GRAPH) == ["XMV(10) is not on layer valves"]


def test_isa_letters_come_from_the_graph():
    node = {n["id"]: n for n in GRAPH["nodes"]}
    assert pid.isa(node["XMEAS(9)"], GRAPH) == ("TI", "9")
    assert pid.isa(node["XMEAS(20)"], GRAPH) == ("JI", "20")
    assert pid.isa(node["CTRL6"], GRAPH) == ("FIC", "6")  # reads XMEAS(10); its cascade input is CTRL19
    assert pid.isa(node["CTRL18"], GRAPH) == ("TIC", "18")
