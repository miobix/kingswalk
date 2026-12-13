"""Writes data/plant.drawio: the TEP reference P&ID in the Downs and Vogel arrangement, one bubble per reading.
Run from the repo root: python scripts/plant_layout.py, then python -m kingswalk.pid export."""
import html
import sys
from pathlib import Path

sys.path.insert(0, ".")
from kingswalk import pid  # noqa: E402

G = pid.load_graph()
N = {n["id"]: n for n in G["nodes"]}
q = lambda s: html.escape(s, quote=True)

LBL = "fontSize=11;fontStyle=1;labelBorderColor=#000000;labelBackgroundColor=#ffffff;spacingLeft=3;spacingRight=3;"
PIPE = "edgeStyle=none;html=1;rounded=0;strokeWidth=2;jumpStyle=arc;jumpSize=10;" + LBL
UTIL = "edgeStyle=none;html=1;rounded=0;strokeWidth=1.5;jumpStyle=arc;jumpSize=8;" + LBL
SENSE = "edgeStyle=none;html=1;rounded=0;strokeWidth=1;endArrow=none;jumpStyle=arc;jumpSize=6;"
SIG = "edgeStyle=none;html=1;rounded=0;strokeWidth=1;dashed=1;dashPattern=6 4;endArrow=none;jumpStyle=arc;jumpSize=6;"
ARROW, NOARROW = "endArrow=block;endFill=1;endSize=7;", "endArrow=none;"
BUB = "html=1;perimeter=ellipsePerimeter;fontSize=10;verticalAlign=middle;align=center;spacing=0;"
SC = "shape=mxgraph.pid2inst.sharedCont;mounting=room;" + BUB
DI = "shape=mxgraph.pid2inst.discInst;mounting=room;" + BUB
SHAPE = "html=1;"
CONN = "shape=offPageConnector;html=1;fontSize=10;whiteSpace=wrap;spacing=2;"
DIRS = {"right": "direction=north;", "left": "direction=south;", "up": "flipV=1;"}
TAG = "text;html=1;fontSize=13;fontStyle=1;spacing=0;"
J = "ellipse;fillColor=#000000;aspect=fixed;html=1;"
B = 44


def bubble_label(top, bottom):
    return (f'<table cellpadding="0" cellspacing="0" style="width:100%;height:100%;font-size:10px">'
            f'<tr><td style="text-align:center;vertical-align:bottom;height:50%">{top}</td></tr>'
            f'<tr><td style="text-align:center;vertical-align:top;height:50%">{bottom}</td></tr></table>')


cells = ['<mxCell id="0"/>'] + [f'<mxCell id="L-{n}" value="{n}" parent="0"/>' for n in pid.LAYERS]
done = set()


def v(i, style, x, y, w, h, val="", layer="annotations"):
    cells.append(f'<mxCell id="{q(i)}" value="{q(val)}" style="{style}" vertex="1" parent="L-{layer}">'
                 f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')


def e(i, s, t, style, pts=(), ex=None, en=None, val="", layer="annotations", off=None):
    if ex:
        style += f"exitX={ex[0]};exitY={ex[1]};exitDx=0;exitDy=0;exitPerimeter=0;"
    if en:
        style += f"entryX={en[0]};entryY={en[1]};entryDx=0;entryDy=0;entryPerimeter=0;"
    p = ('<Array as="points">' + "".join(f'<mxPoint x="{a}" y="{b}"/>' for a, b in pts) + "</Array>") if pts else ""
    if off:
        p += f'<mxPoint x="{off[0]}" y="{off[1]}" as="offset"/>'
    cells.append(f'<mxCell id="{q(i)}" value="{q(val)}" style="{style}" edge="1" parent="L-{layer}" '
                 f'source="{q(s)}" target="{q(t)}"><mxGeometry relative="1" as="geometry">{p}</mxGeometry></mxCell>')


def node(i, style, cx, cy, w, h, val=""):
    v(i, style, cx - w / 2, cy - h / 2, w, h, val, pid.layer(N[i], G))


def edge(kind, s, t, style, pts=(), ex=None, en=None, val="", off=None):
    k = f"{kind}:{s}>{t}"
    assert k not in done, k
    done.add(k)
    e(k, s, t, style, pts, ex, en, val, pid.layer({"kind": kind, "source": s, "target": t}, G), off)


def pipe(s, t, pts=(), ex=None, en=None, arrow=True, util=False, label="", off=(0, -14)):
    edge("pipe", s, t, (UTIL if util else PIPE) + (ARROW if arrow else NOARROW), pts, ex, en, label,
         off if label else None)


def sense(s, t, pts=(), ex=None, en=None):
    edge("sense", s, t, SENSE, pts, ex, en)


def signal(s, t, pts=(), ex=None, en=None):
    edge("signal", s, t, SIG, pts, ex, en)


def inst(i, x, y):
    letters, num = pid.isa(N[i], G)
    if i == "CTRL6-OVERRIDE":
        letters, num = "PIC", "6B"
    v(i, DI if i.startswith("CTRL") else SC, x - B / 2, y - B / 2, B, B, bubble_label(letters, num), pid.layer(N[i], G))


def tag(text, x, y, align="left"):
    w = 70
    v(f"note:tag-{text}", TAG + f"align={align};", x - (w if align == "right" else 0), y, w, 16, text, "equipment")


# ---------------------------------------------------------------- equipment
RX, RY, RW, RH = 600, 560, 140, 300  # reactor box
node("REACTOR", SHAPE + "shape=mxgraph.pid.vessels.pressurized_vessel;fillColor=none;", RX + RW / 2, RY + RH / 2, RW, RH)
v("note:agitator", "shape=mxgraph.pid.vessels.turbine_agitator;html=1;", 645, 470, 50, 270, layer="equipment")
v("note:agitator-tag", "text;html=1;fontSize=9;align=right;", 520, 478, 120, 28, "M<br>AGITATOR XMV(12), FIXED", "equipment")
tag("R-100", 690, 870)
node("CONDENSER", SHAPE + "shape=mxgraph.pid.heat_exchangers.condenser;", 900, 420, 70, 70)
tag("E-100", 862, 378, "right")
node("SEPARATOR", SHAPE + "shape=mxgraph.pid.vessels.knock-out_drum;", 1150, 620, 90, 200)
tag("V-100", 1100, 725, "right")
node("COMPRESSOR", SHAPE + "shape=mxgraph.pid.compressors_-_iso.compressor_(centrifugal);", 1450, 420, 60, 60)
tag("K-100", 1486, 382)
node("STRIPPER", SHAPE + "shape=mxgraph.pid2misc.column;columnType=tray;", 1750, 820, 80, 400)
tag("C-100", 1796, 596)

# ---------------------------------------------------------------- off-page connectors


TIP = 0.25  # tip length as a fraction of the connector's length


def conn_style(d, w, h):
    """Off-page connector whose label centres on the body only: the tip's length is padded on the tip side."""
    tip = TIP * (h if d == "up" else w)
    pad = {"right": f"spacingRight={tip};", "left": f"spacingLeft={tip};", "up": f"spacingRight={tip};"}[d]
    return CONN + DIRS[d] + f"size={TIP};" + pad + ("horizontal=0;" if d == "up" else "")


def conn(i, cx, cy, d, text, w=130):
    h = 32
    if d == "up":
        w, h = 32, 100
    node(i, conn_style(d, w, h), cx, cy, w, h, text)


conn("FEED-A", 90, 160, "right", "A FEED<br>(STREAM 1)")
conn("FEED-D", 90, 350, "right", "D FEED<br>(STREAM 2)")
conn("FEED-E", 90, 540, "right", "E FEED<br>(STREAM 3)")
conn("FEED-AC", 2300, 700, "left", "A + C FEED<br>(STREAM 4)")
conn("STEAM", 2300, 940, "left", "STRIPPER<br>STEAM")
conn("PURGE", 2300, 300, "right", "PURGE<br>(STREAM 9)")
conn("PRODUCT", 2300, 1080, "right", "PRODUCT<br>(STREAM 11)")
conn("CWS-REACTOR", 630, 1000, "up", "CWS")
conn("CWR-REACTOR", 1050, 835, "right", "CWR", 100)
conn("CWS-CONDENSER", 900, 530, "up", "CWS")
conn("CWR-CONDENSER", 1075, 330, "right", "CWR", 100)

for i, (x, y) in {"FEED-HEADER": (460, 700), "PURGE-TEE": (1150, 420), "SPILLBACK-TEE": (1650, 420),
                  "RECYCLE-LINE": (800, 60)}.items():
    node(i, J, x, y, 8, 8)

# ---------------------------------------------------------------- valves: pid2 body sits at 0.75 of the box height
VS = "html=1;verticalLabelPosition=bottom;verticalAlign=top;fontSize=10;shape=mxgraph.pid2valves.valve;valveType=globe;actuator=diaph;"
VW, VH, BODY = 40, 40, 0.75
VALVES = {"XMV(3)": (300, 160), "XMV(1)": (300, 350), "XMV(2)": (300, 540), "XMV(4)": (2050, 700),
          "XMV(5)": (1550, 360), "XMV(6)": (1420, 300), "XMV(7)": (1350, 780), "XMV(8)": (2100, 1080),
          "XMV(9)": (2060, 940), "XMV(10)": (900, 835), "XMV(11)": (960, 330)}
for i, (x, y) in VALVES.items():
    v(i, VS, x - VW / 2, y - BODY * VH, VW, VH, i, "valves")
IN, OUT = (0, BODY), (1, BODY)


def ry(y):  # reactor wall fraction for an absolute y
    return round((y - RY) / RH, 4)


# ---------------------------------------------------------------- process lines
for f, val, y, ln in (("FEED-A", "XMV(3)", 160, "1"), ("FEED-D", "XMV(1)", 350, "2"), ("FEED-E", "XMV(2)", 540, "3")):
    pipe(f, val, en=IN, arrow=False, label=ln)
    pipe(val, "FEED-HEADER", [(460, y)], ex=OUT, arrow=False)
pipe("RECYCLE-LINE", "FEED-HEADER", [(460, 60)], arrow=False)
pipe("FEED-HEADER", "REACTOR", en=(0, ry(700)), label="6", off=(-30, -14))
pipe("REACTOR", "CONDENSER", [(720, 420)], ex=(round((720 - RX) / RW, 4), 0), en=(0, 0.5), label="7", off=(40, -14))
pipe("CONDENSER", "SEPARATOR", [(1060, 420), (1060, 600)], ex=(1, 0.5), en=(0, 0.4))
pipe("SEPARATOR", "PURGE-TEE", ex=(0.5, 0), arrow=False)
pipe("PURGE-TEE", "COMPRESSOR", en=(0, 0.5), label="8", off=(-40, -14))
pipe("COMPRESSOR", "SPILLBACK-TEE", ex=(1, 0.5), arrow=False)
pipe("SPILLBACK-TEE", "RECYCLE-LINE", [(1690, 420), (1690, 60)], arrow=False)
pipe("SPILLBACK-TEE", "XMV(5)", [(1650, 360)], en=OUT, arrow=False)
pipe("XMV(5)", "COMPRESSOR", [(1380, 360), (1380, 420)], ex=IN, en=(0, 0.5))
pipe("PURGE-TEE", "XMV(6)", [(1150, 300)], en=IN, arrow=False)
pipe("XMV(6)", "PURGE", ex=OUT, label="9", off=(-60, -14))
pipe("SEPARATOR", "XMV(7)", [(1150, 780)], ex=(0.5, 1), en=IN, arrow=False, label="10", off=(10, -14))
pipe("XMV(7)", "STRIPPER", ex=OUT, en=(0, 0.4))
pipe("FEED-AC", "XMV(4)", en=OUT, arrow=False, label="4", off=(30, -14))
pipe("XMV(4)", "STRIPPER", ex=IN, en=(1, 0.2))
pipe("STRIPPER", "FEED-HEADER", [(1750, 470), (460, 470)], ex=(0.5, 0), arrow=False, label="5", off=(200, -14))
pipe("STRIPPER", "XMV(8)", [(1750, 1080)], ex=(0.5, 1), en=IN, arrow=False, label="11", off=(60, -14))
pipe("XMV(8)", "PRODUCT", ex=OUT)
pipe("STEAM", "XMV(9)", en=OUT, arrow=False, util=True)
pipe("XMV(9)", "STRIPPER", ex=IN, en=(1, 0.8), util=True)
# reactor cooling water: in through the bottom head, a short internal coil below the impeller, out the right wall
coil = [(630, 838)] + [(642 + k * 11, 826 if k % 2 else 846) for k in range(8)] + [(730, 835)]
pipe("CWS-REACTOR", "REACTOR", coil, ex=(0.5, 0), en=(1, ry(835)), util=True, arrow=False)
pipe("REACTOR", "XMV(10)", ex=(1, ry(835)), en=IN, util=True, arrow=False)
pipe("XMV(10)", "CWR-REACTOR", ex=OUT, util=True, label="12", off=(0, -14))
pipe("CWS-CONDENSER", "CONDENSER", ex=(0.5, 0), en=(0.5, 1), util=True)
pipe("CONDENSER", "XMV(11)", [(900, 330)], ex=(0.5, 0), en=IN, util=True, arrow=False)
pipe("XMV(11)", "CWR-CONDENSER", ex=OUT, util=True, label="13", off=(12, -14))

# ---------------------------------------------------------------- instruments
# feed flow loops: FI below the line (taps upstream of the valve), FIC above the actuator
for fi, c, val, y in (("XMEAS(1)", "CTRL3", "XMV(3)", 160), ("XMEAS(2)", "CTRL1", "XMV(1)", 350),
                      ("XMEAS(3)", "CTRL2", "XMV(2)", 540)):
    inst(fi, 220, y + 60)
    sense(fi, val, [(220, y)], ex=(0.5, 0), en=IN)
    inst(c, 300, y - 60)
    signal(c, val, ex=(0.5, 1), en=(0.5, 0))
    signal(fi, c, [(180, y + 60), (180, y - 60)], ex=(0, 0.5), en=(0, 0.5))

inst("XMEAS(4)", 1980, 770)
sense("XMEAS(4)", "XMV(4)", [(1980, 700)], ex=(0.5, 0), en=IN)
inst("CTRL4", 2050, 630)
signal("CTRL4", "XMV(4)", ex=(0.5, 1), en=(0.5, 0))
signal("XMEAS(4)", "CTRL4", [(2020, 770), (2020, 745), (2110, 745), (2110, 630)], ex=(1, 0.5), en=(1, 0.5))

inst("XMEAS(5)", 800, 130)
sense("XMEAS(5)", "RECYCLE-LINE", ex=(0.5, 0))
inst("CTRL5", 1550, 280)
signal("CTRL5", "XMV(5)", ex=(0.5, 1), en=(0.5, 0))
signal("XMEAS(5)", "CTRL5", [(860, 130), (860, 150), (1550, 150)], ex=(1, 0.5), en=(0.5, 0))


inst("XMEAS(6)", 520, 620)
sense("XMEAS(6)", "FEED-HEADER", [(520, 700)], ex=(0.5, 1))

for i, y in (("XMEAS(7)", 600), ("XMEAS(8)", 670), ("XMEAS(9)", 740)):
    inst(i, 800, y)
    sense(i, "REACTOR", ex=(0, 0.5), en=(1, ry(y)))
inst("CTRL17", 880, 670)
signal("XMEAS(8)", "CTRL17", ex=(1, 0.5), en=(0, 0.5))
inst("CTRL18", 880, 740)
signal("XMEAS(9)", "CTRL18", ex=(1, 0.5), en=(0, 0.5))
inst("XMEAS(21)", 840, 900)
sense("XMEAS(21)", "XMV(10)", [(840, 835)], ex=(0.5, 0), en=IN)
inst("CTRL10", 960, 760)
signal("CTRL10", "XMV(10)", [(960, 800), (900, 800)], ex=(0.5, 1), en=(0.5, 0))
signal("XMEAS(21)", "CTRL10", [(1000, 900), (1000, 760)], ex=(1, 0.5), en=(1, 0.5))
signal("CTRL18", "CTRL10", [(920, 740), (920, 760)], ex=(1, 0.5), en=(0, 0.5))
signal("CTRL17", "CTRL4", [(880, 600), (1020, 600), (1020, 503), (1920, 503), (1920, 630)], ex=(0.5, 0), en=(0, 0.5))

inst("XMEAS(22)", 1040, 250)
sense("XMEAS(22)", "XMV(11)", [(1010, 250), (1010, 330)], ex=(0, 0.5), en=OUT)
inst("CTRL11", 960, 250)
signal("CTRL11", "XMV(11)", ex=(0.5, 1), en=(0.5, 0))

for i, y in (("XMEAS(11)", 595), ("XMEAS(12)", 655), ("XMEAS(13)", 715)):
    inst(i, 1260, y)
    sense(i, "SEPARATOR", ex=(0, 0.5), en=(1, round((y - 520) / 200, 4)))
inst("CTRL7", 1350, 700)
signal("XMEAS(12)", "CTRL7", [(1350, 655)], ex=(1, 0.5), en=(0.5, 0))
signal("CTRL7", "XMV(7)", ex=(0.5, 1), en=(0.5, 0))
inst("XMEAS(14)", 1290, 850)
sense("XMEAS(14)", "XMV(7)", [(1290, 780)], ex=(0.5, 0), en=IN)

inst("XMEAS(10)", 1340, 365)
sense("XMEAS(10)", "XMV(6)", [(1340, 300)], ex=(0.5, 0), en=IN)
inst("CTRL6", 1420, 225)
signal("CTRL6", "XMV(6)", ex=(0.5, 1), en=(0.5, 0))
signal("XMEAS(10)", "CTRL6", [(1295, 365), (1295, 225)], ex=(0, 0.5), en=(0, 0.5))
inst("CTRL6-OVERRIDE", 1500, 120)
signal("XMEAS(13)", "CTRL6-OVERRIDE", [(1305, 715), (1305, 485), (1600, 485), (1600, 120)], ex=(1, 0.5), en=(1, 0.5))
signal("CTRL6-OVERRIDE", "XMV(6)", [(1500, 262), (1425, 262)], ex=(0.5, 1), en=(0.5, 0))

inst("XMEAS(20)", 1450, 535)
sense("XMEAS(20)", "COMPRESSOR", ex=(0.5, 0), en=(0.5, 1))

inst("XMEAS(16)", 1640, 660)
sense("XMEAS(16)", "STRIPPER", ex=(1, 0.5), en=(0, 0.1))
inst("XMEAS(15)", 1640, 980)
sense("XMEAS(15)", "STRIPPER", ex=(1, 0.5), en=(0, 0.9))
inst("CTRL8", 2100, 1010)
signal("CTRL8", "XMV(8)", ex=(0.5, 1), en=(0.5, 0))
signal("XMEAS(15)", "CTRL8", [(1640, 1040), (2050, 1040), (2050, 1010)], ex=(0.5, 1), en=(0, 0.5))
inst("XMEAS(18)", 1880, 860)
sense("XMEAS(18)", "STRIPPER", ex=(0, 0.5), en=(1, 0.6))
inst("CTRL16", 1960, 860)
signal("XMEAS(18)", "CTRL16", ex=(1, 0.5), en=(0, 0.5))
inst("CTRL9", 2140, 870)
signal("CTRL9", "XMV(9)", [(2140, 905), (2060, 905)], ex=(0.5, 1), en=(0.5, 0))
signal("CTRL16", "CTRL9", ex=(1, 0.5), en=(0, 0.5))
inst("XMEAS(19)", 2180, 1000)
sense("XMEAS(19)", "XMV(9)", [(2180, 940)], ex=(0.5, 0), en=OUT)
signal("XMEAS(19)", "CTRL9", [(2220, 1000), (2220, 870)], ex=(1, 0.5), en=(1, 0.5))
inst("XMEAS(17)", 1990, 1010)
sense("XMEAS(17)", "XMV(8)", [(1990, 1080)], ex=(0.5, 1), en=IN)
signal("XMEAS(17)", "CTRL11", [(1950, 1010), (1950, 1030), (1215, 1030), (1215, 180), (960, 180)], ex=(0, 0.5),
       en=(0.5, 0))

# ---------------------------------------------------------------- analyzers, one bubble per reading


def analyzers(ids, tap, header_y, x0, y, step, sensed, below, title):
    tx, ty = tap
    v(f"note:tap-{sensed}", J, tx - 4, ty - 4, 8, 8, "", "analyzers")
    xs = [x0 + k * step for k in range(len(ids))]
    for i, x in zip(ids, xs):
        inst(i, x, y)
        v(f"note:comp-{i}", "text;html=1;fontSize=9;align=left;", x + 22, y - 30, 14, 12,
          N[i]["name"].split()[-1], "analyzers")
        sense(i, sensed, [(x, header_y), (tx, header_y), (tx, ty)], ex=(0.5, 0 if below else 1),
              en=OUT if sensed.startswith("XMV") else None)
    v(f"note:an-{sensed}", "text;html=1;fontSize=10;align=left;fontStyle=2;", min(xs[0], tx) + 10,
      header_y + (-20 if below else 6), 330, 16, title, "analyzers")
    return dict(zip(ids, xs))


ax = {}
ax |= analyzers([f"XMEAS({k})" for k in range(23, 29)], (560, 700), 790, 110, 860, 70, "FEED-HEADER", True,
                "REACTOR FEED ANALYZER, LINE 6 (MOL%)")
ax |= analyzers([f"XMEAS({k})" for k in range(29, 37)], (1760, 300), 230, 1760, 160, 64, "XMV(6)", False,
                "PURGE GAS ANALYZER, LINE 9 (MOL%)")
ax |= analyzers([f"XMEAS({k})" for k in range(37, 42)], (2180, 1080), 1160, 1900, 1240, 64, "XMV(8)", True,
                "PRODUCT ANALYZER, LINE 11 (MOL%)")

for c, m, fic, lane, low in (("CTRL13", "XMEAS(23)", "CTRL3", -40, 1050), ("CTRL14", "XMEAS(26)", "CTRL1", -28, 1060),
                             ("CTRL15", "XMEAS(27)", "CTRL2", -16, 1070)):
    x = ax[m]
    inst(c, x, 990)
    signal(m, c, ex=(0.5, 1), en=(0.5, 0))
    fy = {"CTRL3": 100, "CTRL1": 290, "CTRL2": 480}[fic]
    signal(c, fic, [(x, low), (lane, low), (lane, fy - 38), (300, fy - 38)], ex=(0.5, 1), en=(0.5, 0))
inst("CTRL19", ax["XMEAS(30)"], 60)
signal("XMEAS(30)", "CTRL19", ex=(0.5, 0), en=(0.5, 1))
signal("CTRL19", "CTRL6", [(ax["XMEAS(30)"], 25), (1440, 25), (1440, 160), (1420, 160)], ex=(0.5, 0), en=(0.5, 0))
inst("CTRL20", 1964, 1330)
signal("XMEAS(38)", "CTRL20", ex=(0.5, 1), en=(0.5, 0))
signal("CTRL20", "CTRL16", [(1860, 1330), (1860, 905), (1960, 905)], ex=(0, 0.5), en=(0.5, 1))

# ---------------------------------------------------------------- equipment strip and title block
EQUIP = [("R-100", "REACTOR"), ("E-100", "CONDENSER"), ("V-100", "VAPOUR-LIQUID SEPARATOR"),
         ("K-100", "RECYCLE COMPRESSOR"), ("C-100", "PRODUCT STRIPPER")]
for k, (t, name) in enumerate(EQUIP):
    v(f"note:eq-{t}", "text;html=1;fontSize=11;align=center;verticalAlign=top;spacing=2;",
      400 + k * 250, 1290, 230, 40, f"<b style='font-size:13px'>{t}</b><br>{name}", "equipment")
v("note:eq-rule", "line;strokeWidth=1;html=1;", 400, 1282, 1240, 4, "", "equipment")
v("note:title", "text;html=1;fontSize=11;align=left;verticalAlign=top;strokeColor=#000000;spacing=8;", 40, 1270, 330, 100,
  "<b style='font-size:14px'>TENNESSEE EASTMAN PROCESS</b><br>Piping and instrumentation diagram<br>"
  "From data/plant_graph.json; Downs and Vogel (1993) arrangement<br>KingsWalk. Not for construction.", "equipment")

missing = [pid.edge_id(x) for x in G["edges"] if pid.edge_id(x) not in done]
# ---------------------------------------------------------------- thumbnail: each unit at its overall position
# Unit cells are t:<graph id> (data-cell-id in the SVG, for colouring outlines); zones are zone:<name>.
T = ['<mxCell id="t0"/>', '<mxCell id="t1" parent="t0"/>']


def tv(i, style, cx, cy, w, h, val=""):
    T.append(f'<mxCell id="{q(i)}" value="{q(val)}" style="{style}" vertex="1" parent="t1">'
             f'<mxGeometry x="{cx - w / 2}" y="{cy - h / 2}" width="{w}" height="{h}" as="geometry"/></mxCell>')


def te(i, s, t, pts=(), ex=None, en=None, arrow=True):
    style = "edgeStyle=none;html=1;rounded=0;strokeWidth=3;jumpStyle=arc;jumpSize=12;" + (ARROW if arrow else NOARROW)
    if ex:
        style += f"exitX={ex[0]};exitY={ex[1]};exitDx=0;exitDy=0;exitPerimeter=0;"
    if en:
        style += f"entryX={en[0]};entryY={en[1]};entryDx=0;entryDy=0;entryPerimeter=0;"
    p = ('<Array as="points">' + "".join(f'<mxPoint x="{a}" y="{b}"/>' for a, b in pts) + "</Array>") if pts else ""
    T.append(f'<mxCell id="{q(i)}" style="{style}" edge="1" parent="t1" source="{q(s)}" target="{q(t)}">'
             f'<mxGeometry relative="1" as="geometry">{p}</mxGeometry></mxCell>')


ZONE = ("rounded=1;arcSize=8;dashed=1;dashPattern=8 5;fillColor=none;strokeColor=#8A9196;strokeWidth=1.5;html=1;"
        "align=left;spacingLeft=6;spacingTop=2;spacingBottom=2;fontSize=11;fontColor=#4F585E;fontStyle=1;")
for z, (x0, y0, x1, y1), name, va in (("feeds", (12, 285, 215, 375), "FEEDS", "bottom"),
                                      ("reaction", (232, 222, 368, 448), "REACTION", "bottom"),
                                      ("separation", (380, 98, 600, 412), "CONDENSING AND<br>SEPARATION", "top"),
                                      ("recycle", (618, 22, 775, 212), "RECYCLE", "top"),
                                      ("stripping", (778, 222, 900, 488), "STRIPPING", "bottom")):
    tv(f"zone:{z}", ZONE + f"verticalAlign={va};" + ("align=right;spacingRight=6;" if z == "stripping" else ""), (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, name)
UNIT = "html=1;fillColor=none;strokeWidth=2;"
TXT = "text;html=1;fontSize=12;fontStyle=1;spacing=0;"
tv("t:REACTOR", UNIT + "shape=mxgraph.pid.vessels.pressurized_vessel;", 300, 330, 80, 140)
tv("t:agitator", "shape=mxgraph.pid.vessels.turbine_agitator;html=1;", 300, 300, 30, 160)
tv("t:CONDENSER", UNIT + "shape=mxgraph.pid.heat_exchangers.condenser;", 420, 180, 46, 46)
tv("t:SEPARATOR", UNIT + "shape=mxgraph.pid.vessels.knock-out_drum;", 540, 300, 50, 110)
tv("t:COMPRESSOR", UNIT + "shape=mxgraph.pid.compressors_-_iso.compressor_(centrifugal);", 680, 180, 44, 44)
tv("t:STRIPPER", UNIT + "shape=mxgraph.pid2misc.column;columnType=tray;", 820, 360, 46, 200)
tv("t:mix", J, 190, 330, 9, 9)
tv("t:tee", J, 540, 180, 9, 9)
for i, (x, y, d, text) in {"t:FEEDS": (80, 330, "right", "FEEDS A, D, E"), "t:PURGE": (950, 110, "right", "PURGE"),
                           "t:FEED-AC": (955, 300, "left", "FEED A + C"), "t:PRODUCT": (950, 500, "right", "PRODUCT")}.items():
    tv(i, conn_style(d, 116, 30) + "fontSize=11;", x, y, 116, 30, text)
for i, (x, y, w, align) in {"REACTOR": (300, 418, 90, "center"), "CONDENSER": (420, 210, 90, "center"),
                            "SEPARATOR": (510, 372, 90, "right"), "COMPRESSOR": (680, 145, 100, "center"),
                            "STRIPPER": (790, 452, 90, "right")}.items():
    tv(f"t:label:{i}", TXT + f"align={align};", x - (w / 2 if align == "right" else 0), y, w, 16, i)
te("t:l1", "t:FEEDS", "t:mix", arrow=False)
te("t:l6", "t:mix", "t:REACTOR", en=(0, 0.5))
te("t:l7", "t:REACTOR", "t:CONDENSER", [(320, 180)], ex=(0.75, 0), en=(0, 0.5))
te("t:l7b", "t:CONDENSER", "t:SEPARATOR", [(500, 180), (500, 290)], ex=(1, 0.5), en=(0, 0.4))
te("t:l8", "t:SEPARATOR", "t:COMPRESSOR", [(540, 180)], ex=(0.5, 0), en=(0, 0.5))
te("t:l9", "t:tee", "t:PURGE", [(540, 110)])
te("t:recycle", "t:COMPRESSOR", "t:mix", [(745, 180), (745, 50), (190, 50)], ex=(1, 0.5), arrow=False)
te("t:l5", "t:STRIPPER", "t:mix", [(820, 235), (190, 235)], ex=(0.5, 0), arrow=False)
te("t:l10", "t:SEPARATOR", "t:STRIPPER", [(540, 425)], ex=(0.5, 1), en=(0, 0.825))
te("t:l4", "t:FEED-AC", "t:STRIPPER", en=(1, 0.2))
te("t:l11", "t:STRIPPER", "t:PRODUCT", [(820, 500)], ex=(0.5, 1))
thumb = (f'<diagram id="thumbnail" name="thumbnail"><mxGraphModel grid="1" gridSize="10"><root>{"".join(T)}'
         f'</root></mxGraphModel></diagram>')
text = (f'<mxfile><diagram id="reference" name="reference"><mxGraphModel grid="1" gridSize="10" page="1" '
        f'pageWidth="2400" pageHeight="1400"><root>{"".join(cells)}</root></mxGraphModel></diagram>{thumb}</mxfile>\n')
problems = [f"edge not drawn: {m}" for m in missing] + pid.check(text, G)
if problems:
    sys.exit("\n".join(problems))
pid.DRAWIO.write_text(text, encoding="utf-8", newline="\n")
print(pid.DRAWIO)
