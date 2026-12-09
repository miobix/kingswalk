import builtins
import inspect
import io
import re
from pathlib import Path

import numpy as np
import pytest

from kingswalk import query
from kingswalk.g1 import SIGNAL_TAGS
from test_records import ALARMS, BANNED

BRIEF = Path(__file__).resolve().parent.parent / "procedures" / "brief.md"
TAG = re.compile(r"XM(EAS|V)\s*\(?\d")


def z_with(**cols: list[float]) -> np.ndarray:
    n = len(next(iter(cols.values())))
    z = np.zeros((n, len(SIGNAL_TAGS)))
    for tag, v in cols.items():
        z[:, SIGNAL_TAGS.index(tag.replace("_", "(") + ")")] = v
    return z


def test_detector_direction_is_the_sign_of_the_mean_not_the_last_sample():
    z = z_with(XMEAS_9=[3.0, 2.0, -1.0], XMV_10=[-2.0, -2.0, 0.5])
    q = query.make(["XMEAS(9)", "XMV(10)"], "detector", z)
    assert [(i.tag, i.direction) for i in q.items] == [("XMEAS(9)", "HI"), ("XMV(10)", "LO")]


def test_pretrip_direction_is_the_side_at_the_raising_sample():
    z = z_with(XMEAS_12=[-3.0, -3.0, 0.4])
    assert query.make(["XMEAS(12)"], "pretrip", z).items[0].direction == "HI"
    assert query.make(["XMEAS(12)"], "detector", z).items[0].direction == "LO"


def test_zero_mean_counts_as_high_and_repeats_collapse_in_order():
    q = query.make(["XMEAS(7)", "XMEAS(1)", "XMEAS(7)"], "detector", np.zeros((2, len(SIGNAL_TAGS))))
    assert query.lookup(q) == ["ARR-XMEAS(7)-HI", "ARR-XMEAS(1)-HI"]


def test_unknown_source_and_tag_are_refused():
    z = np.zeros((1, len(SIGNAL_TAGS)))
    with pytest.raises(ValueError):
        query.make(["XMEAS(9)"], "manual", z)
    with pytest.raises(ValueError):
        query.make(["XMEAS(99)"], "detector", z)


def test_every_signal_has_a_unit_and_spot_checks_hold():
    nodes, units = query.graph()
    assert set(units) == set(SIGNAL_TAGS)
    assert all(nodes[u]["kind"] in query.UNIT_KINDS for u in units.values())
    assert {t: units[t] for t in ["XMEAS(9)", "XMV(10)", "XMEAS(21)", "XMV(3)", "XMEAS(23)", "XMEAS(14)", "XMV(9)",
                                  "XMEAS(37)", "XMEAS(29)", "XMV(11)"]} == {
        "XMEAS(9)": "REACTOR", "XMV(10)": "REACTOR", "XMEAS(21)": "REACTOR", "XMV(3)": "FEED-A",
        "XMEAS(23)": "FEED-HEADER", "XMEAS(14)": "SEPARATOR", "XMV(9)": "STRIPPER", "XMEAS(37)": "STRIPPER",
        "XMEAS(29)": "PURGE-TEE", "XMV(11)": "CONDENSER"}


def test_lookup_ids_are_record_ids():
    ids = {r["id"] for r in ALARMS}
    z = np.random.default_rng(18).normal(size=(5, len(SIGNAL_TAGS)))
    for t in SIGNAL_TAGS:
        for src in ("detector", "pretrip"):
            assert set(query.lookup(query.make([t], src, z))) <= ids


def test_signal_names_are_the_briefs():
    brief = dict(re.findall(r"^\| (XM\w+\(\d+\)) \| ([^|]+?) \|", BRIEF.read_text(encoding="utf-8"), re.M))
    nodes = query.graph()[0]
    plain = {t: query._plain(nodes[t]["name"]) for t in SIGNAL_TAGS}
    assert {t: p.lower() for t, p in plain.items()} == {t: brief[t].lower() for t in SIGNAL_TAGS}
    assert not any(re.search(r"\b[a-h]\b", p) for p in plain.values())
    assert plain["XMEAS(1)"] == "A feed flow" and plain["XMEAS(23)"] == "reactor feed analysis A"
    assert plain["XMV(4)"] == "A and C feed valve" and query._plain(nodes["FEED-A"]["name"]) == "A feed"


def test_text_has_no_tags_only_known_words_and_no_test_set_wording():
    nodes, units = query.graph()
    vocab = {"high", "low", "at", "the"}
    for n in list(SIGNAL_TAGS) + list(set(units.values())):
        vocab |= set(re.findall(r"[A-Za-z]+", query._plain(nodes[n]["name"])))
    rng = np.random.default_rng(18)
    for _ in range(200):
        tags = list(rng.choice(SIGNAL_TAGS, 3, replace=False))
        t = query.text(query.make(tags, "detector", rng.normal(size=(4, len(SIGNAL_TAGS)))))
        assert not TAG.search(t) and not BANNED.search(t), t
        assert set(re.findall(r"[A-Za-z]+", t)) <= vocab, t
    assert query.text(query.make(["XMEAS(9)", "XMV(10)"], "detector", z_with(XMEAS_9=[1.0], XMV_10=[-1.0]))) == \
        "reactor temperature high at the reactor; reactor cooling water valve low at the reactor"


def test_same_input_same_query():
    z = np.random.default_rng(3).normal(size=(6, len(SIGNAL_TAGS)))
    a = query.make(["XMEAS(9)", "XMEAS(21)", "XMV(10)"], "detector", z)
    assert a == query.make(["XMEAS(9)", "XMEAS(21)", "XMV(10)"], "detector", z.copy())
    assert query.text(a) == query.text(a)


def test_never_reads_procedure_text(monkeypatch):
    src = inspect.getsource(query)
    assert "procedures" not in src
    opened = []
    real_open, real_io_open = builtins.open, io.open

    def spy(f, *a, **k):
        opened.append(str(f))
        return real_open(f, *a, **k)

    def spy_io(f, *a, **k):
        opened.append(str(f))
        return real_io_open(f, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy_io)
    query.graph.cache_clear()
    try:
        rng = np.random.default_rng(1)
        for t in SIGNAL_TAGS:
            query.text(query.make([t], "detector", rng.normal(size=(3, len(SIGNAL_TAGS)))))
    finally:
        query.graph.cache_clear()
    assert opened and all("procedures" not in p for p in opened), opened
    assert {Path(p).name for p in opened} == {"plant_graph.json"}
