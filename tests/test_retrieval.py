import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from kingswalk import alarms, retrieval
from kingswalk.detect import BURN_IN, CONSECUTIVE, NAIVE_H
from kingswalk.v1.sensor_pb2 import SensorSample
from test_alarms import FakeStore

# The CI run (ci.yml): kingswalk.sim --seed 3 --samples 200 --fault 6:100, generated once from the image.
RUN = Path(__file__).resolve().parent / "data" / "sim-seed3-fault6-100.jsonl"
RUN_SHA256 = "0b4272e4541d124a"
FAULT_AT = 100


def rows() -> list[dict]:
    return [json.loads(line) for line in RUN.read_text(encoding="utf-8").splitlines()]


def signals() -> np.ndarray:
    return np.array([[*r["xmeas"], *r["xmv"]] for r in rows()])[None]


def streamed() -> list:
    a = alarms.Alarmer(alarms.Model.load(), FakeStore(), pretrip_t=None)
    return [al for r in rows() for al in a.on_sample(SensorSample(
        plant_id=r["plant_id"], run_id=r["run_id"], sample=r["sample"], xmeas=r["xmeas"], xmv=r["xmv"]))]


def test_fixture_is_the_ci_run():
    assert hashlib.sha256(RUN.read_bytes()).hexdigest().startswith(RUN_SHA256)
    assert [r["sample"] for r in rows()] == list(range(1, 201))


def test_batch_scores_equal_the_streaming_detector_on_every_sample():
    model = alarms.Model.load()
    x = signals()
    z, pv, c = retrieval.score_all(model, x)
    for t in range(x.shape[1]):
        back = z[0, t - NAIVE_H] if t >= NAIVE_H else None
        p1, _, c1 = model.score(z[0, t], back)
        assert np.isclose(pv[0, t], p1, rtol=1e-12, atol=0), t
        assert np.abs(c[0, t] - c1).max() <= 1e-9 * np.abs(c1).max(), t  # summation order only
        assert list(np.argsort(-c[0, t])[:3]) == list(np.argsort(-c1)[:3]), t


def test_batch_alarm_and_contributors_equal_the_streaming_alarm():
    live = [a for a in streamed() if a.source == "detector"]
    assert len(live) == 1
    (got,) = retrieval.first_alarms(alarms.Model.load(), signals(), BURN_IN + 1)
    a = live[0]
    assert (got["onset"], got["raised"]) == (a.onset_sample, a.raised_sample)
    assert got["onset"] > FAULT_AT and got["raised"] == got["onset"] + CONSECUTIVE - 1
    assert got["signals"] == list(a.signals)
    assert [i[0] for i in got["items"]] == list(a.signals)
    assert got["lookup"] == [f"ARR-{t}-{d}" for t, d, _ in got["items"]]


def test_start_skips_earlier_alarms_and_a_quiet_run_has_no_case():
    model = alarms.Model.load()
    x = signals()
    (first,) = retrieval.first_alarms(model, x, BURN_IN + 1)
    (later,) = retrieval.first_alarms(model, x, first["onset"] + 1)
    assert later is None or later["onset"] > first["onset"]
    quiet = np.broadcast_to(model.mu, (1, 200, 52)).copy()
    assert retrieval.first_alarms(model, quiet, BURN_IN + 1) == [None]


def test_direction_comes_from_onset_to_raising_not_the_last_sample(monkeypatch):
    n, k = 100, 8  # XMEAS(9)
    pv, c, z = np.ones((1, n)), np.zeros((1, n, 52)), np.zeros((1, n, 52))
    pv[0, 59:] = 0.001
    c[0, :, k] = 5.0
    z[0, 59:62, k] = [3.0, 3.0, -1.0]  # onset 60, raised 62: mean high, raising sample low
    monkeypatch.setattr(retrieval, "score_all", lambda model, x: (z, pv, c))
    (got,) = retrieval.first_alarms(None, np.zeros((1, n, 52)), BURN_IN + 1)
    assert (got["onset"], got["raised"]) == (60, 62)
    assert got["items"][0][:2] == ["XMEAS(9)", "HI"] and got["lookup"][0] == "ARR-XMEAS(9)-HI"


def test_live_check_counts_cases_equal_to_the_streaming_alarm_and_flags_others(monkeypatch):
    x = signals()
    monkeypatch.setitem(retrieval.SPLITS, "tune", ("faulty_testing", FAULT_AT))
    monkeypatch.setattr(retrieval, "OBSERVABLE", [6])
    monkeypatch.setattr(retrieval, "split_runs", lambda split, name, d, f: (np.array([1]), x))
    (g,) = retrieval.first_alarms(alarms.Model.load(), x, FAULT_AT + 1)
    built = {"split": "tune", "n": 1, "cases": [{"fault": 6, "run": 1, **g}]}
    assert retrieval.live_check(Path("."), built) == {"split": "tune", "cases": 1, "equal": 1, "differ": []}
    built["cases"][0]["signals"] = g["signals"][::-1]
    res = retrieval.live_check(Path("."), built)
    assert res["equal"] == 0 and res["differ"][0]["live"] == (g["onset"], g["signals"])


def test_live_check_exits_1_when_a_case_differs(tmp_path, monkeypatch):
    (tmp_path / "retrieval-cases-tune.json").write_text(json.dumps({"n": 1}), encoding="utf-8")
    differ = {"split": "tune", "cases": 1, "equal": 0, "differ": [{"fault": 6, "run": 1, "batch": None, "live": None}]}
    monkeypatch.setattr(retrieval, "live_check", lambda d, built: differ)
    with pytest.raises(SystemExit) as e:
        retrieval.main(["live-check", "--split", "tune", "--out", str(tmp_path)])
    assert e.value.code == 1 and (tmp_path / "retrieval-live-check-tune.json").exists()


def test_recall_and_the_most_common_floor():
    gold = [{"A", "B"}, {"B"}, {"C"}]
    assert retrieval.recall([["X", "A"], ["B"], ["X", "Y", "Z"]], gold, 1) == pytest.approx(1 / 3)
    assert retrieval.recall([["X", "A"], ["B"], ["X", "Y", "Z"]], gold, 3) == pytest.approx(2 / 3)
    assert retrieval.most_common(gold, 2) == ["B", "A"]


def test_score_splits_faults_16_20_apart(tmp_path):
    gf = tmp_path / "gold.json"
    gf.write_text(json.dumps({"faults": {"6": {"records": ["ARR-XMEAS(7)-HI"]}, "17": {"records": ["R9"]}}}))
    built = {"split": "tune", "priority": "MEDIUM", "cases": [
        {"fault": 6, "apart": False, "lookup": ["ARR-XMEAS(1)-LO", "ARR-XMEAS(7)-HI"]},
        {"fault": 6, "apart": False, "lookup": ["ARR-XMEAS(2)-LO"]},
        {"fault": 17, "apart": True, "lookup": ["R9"]}]}
    res = retrieval.score(built, gf)
    assert res["main"]["n"] == 2 and res["apart_16_20"]["n"] == 1
    assert res["main"]["lookup"] == {"recall@1": 0.0, "recall@3": 0.5, "recall@5": 0.5}
    assert res["main"]["most_common"]["recall@1"] == 1.0 and res["apart_16_20"]["lookup"]["recall@1"] == 1.0


def test_corpus_has_every_record_distractor_and_brief_section():
    docs = retrieval.corpus()
    ids = [d for d, _ in docs]
    assert len(ids) == len(set(ids)) == 104 + 104 + 5
    assert sum(i.startswith("ARR-") for i in ids) == 104 and sum(i.startswith("DIS-") for i in ids) == 104
    assert all(t.strip() for _, t in docs)


def test_bm25_ranks_by_rare_shared_terms_and_keeps_order_on_ties():
    docs = [("a", "reactor pressure high"), ("b", "reactor level low"), ("c", "stripper steam valve"),
            ("d", "unrelated words here"), ("e", "unrelated words here")]
    idx = retrieval.BM25(docs)
    assert idx.rank("stripper steam", 1) == ["c"]
    assert idx.rank("reactor pressure", 2) == ["a", "b"]
    assert idx.rank("nothing matches", 5) == ["a", "b", "c", "d", "e"]
    s = idx.scores("pressure")
    assert s[0] > 0 and (s[1:] == 0).all()
    # Robertson idf with +1 inside the log stays positive; standard k1 and b
    n, df = 5, 1
    tf, dl, avg = 1, 3, 3
    want = np.log(1 + (n - df + 0.5) / (df + 0.5)) * tf * 2.2 / (tf + 1.2 * (1 - 0.75 + 0.75 * dl / avg))
    assert s[0] == pytest.approx(want)


def test_component_letters_are_their_own_tokens_and_the_article_is_not():
    assert retrieval.tokens("A feed flow low at the A feed") == ["compa", "feed", "flow", "low", "at", "the", "compa",
                                                                 "feed"]
    assert retrieval.tokens("a level transmitter, G and H, 3D -> 2F") == ["a", "level", "transmitter", "compg", "and",
                                                                          "comph", "3d", "2f"]
    docs = [("x", "A feed valve stuck"), ("y", "a valve on a line"), ("z", "D feed valve stuck")]
    assert retrieval.BM25(docs).rank("A feed valve", 1) == ["x"]


@pytest.fixture
def conn(db_url):
    from kingswalk import db, graph
    with db.connect(db_url) as c:
        graph.load(c, json.loads(graph.GRAPH.read_text(encoding="utf-8")))
        yield c


def test_candidates_carry_the_fewest_pipe_hops_and_loop_crossings(conn):
    # hand-traced on data/plant_graph.json: XMEAS(9) -> CTRL18 -> CTRL10 -> XMV(10) crosses two controllers
    got = retrieval.candidates(conn, ["XMEAS(9)"])
    assert {t: got[t] for t in ("XMEAS(9)", "XMEAS(7)", "XMV(10)", "XMEAS(21)", "XMEAS(23)", "XMV(3)", "XMEAS(1)",
                                "XMEAS(15)", "XMEAS(5)")} == {
        "XMEAS(9)": (0, 0), "XMEAS(7)": (0, 0), "XMV(10)": (0, 2), "XMEAS(21)": (0, 2), "XMEAS(23)": (1, 0),
        "XMV(3)": (2, 0), "XMEAS(1)": (2, 0), "XMEAS(15)": (2, 0), "XMEAS(5)": (2, 0)}
    assert "XMV(6)" not in got and "XMEAS(10)" not in got


def test_candidate_sets_on_tune_match_the_count_logged_before_any_score(conn):
    # DECISIONS 2026-12-09 "candidate count before any score": a separate pure-Python walk over the graph file
    cases = json.loads((retrieval.RESULTS / "retrieval-cases-tune.json").read_text(encoding="utf-8"))["cases"]
    pools = [retrieval.candidates(conn, c["signals"]) for c in cases]
    sizes = sorted(len(p) for p in pools)
    assert (sizes[0], float(np.median(sizes)), sizes[-1]) == (31, 40.0, 50)
    left = {}
    for p in pools:
        for t in set(retrieval.SIGNAL_TAGS) - set(p):
            left[t] = left.get(t, 0) + 1
    assert left == {**dict.fromkeys(["XMV(6)", "XMEAS(10)", *[f"XMEAS({i})" for i in range(29, 37)]], 322),
                    "XMV(10)": 277, "XMEAS(21)": 277, "XMV(11)": 186, "XMEAS(22)": 186,
                    **dict.fromkeys(["XMV(8)", "XMEAS(17)", *[f"XMEAS({i})" for i in range(37, 42)]], 12)}


def test_rank_by_mean_z_then_hops_then_crossings_and_the_no_graph_floor_takes_all_signals():
    z = [0.0] * 52
    i = retrieval.SIGNAL_TAGS.index
    z[i("XMEAS(1)")], z[i("XMEAS(9)")], z[i("XMV(10)")], z[i("XMEAS(12)")] = -2.0, 1.0, 1.0, 5.0
    pool = {"XMV(10)": (0, 2), "XMEAS(1)": (2, 0), "XMEAS(9)": (0, 0)}
    assert retrieval.ranked(z, pool) == ["ARR-XMEAS(1)-LO", "ARR-XMEAS(9)-HI", "ARR-XMV(10)-HI"]
    # equal |z|: fewer hops, then fewer crossings, beat tag order
    tie = [1.0] * 52
    assert retrieval.ranked(tie, {"XMEAS(2)": (3, 0), "XMEAS(30)": (1, 4), "XMV(1)": (1, 0)}) == [
        "ARR-XMV(1)-HI", "ARR-XMEAS(30)-HI", "ARR-XMEAS(2)-HI"]
    floor = retrieval.ranked(z)
    assert len(floor) == 52 and floor[:4] == ["ARR-XMEAS(12)-HI", "ARR-XMEAS(1)-LO", "ARR-XMEAS(9)-HI",
                                              "ARR-XMV(10)-HI"]
    assert floor[4] == "ARR-XMEAS(2)-HI"  # zero counts as high, ties in tag order


def test_window_means_refuse_a_case_the_detector_no_longer_raises(monkeypatch):
    x = signals()
    monkeypatch.setitem(retrieval.SPLITS, "tune", ("faulty_testing", FAULT_AT))
    monkeypatch.setattr(retrieval, "split_runs", lambda split, name, d, f: (np.array([1]), x))
    (g,) = retrieval.first_alarms(alarms.Model.load(), x, FAULT_AT + 1)
    case = {"fault": 6, "run": 1, **{k: v for k, v in g.items() if k != "mean_z"}}
    got = retrieval.window_means(Path("."), {"split": "tune", "cases": [case]})
    model = alarms.Model.load()
    want = ((x[0, g["onset"] - 1:g["raised"]] - model.mu) / model.sd).mean(axis=0)
    assert np.allclose(got[6, 1], want, rtol=1e-12, atol=0)
    case["signals"] = g["signals"][::-1]
    with pytest.raises(SystemExit):
        retrieval.window_means(Path("."), {"split": "tune", "cases": [case]})


def test_score_reports_root_unit_match_for_every_arm_with_extra_arms(tmp_path):
    gf = tmp_path / "gold.json"
    gf.write_text(json.dumps({"faults": {"6": {"records": ["ARR-XMEAS(1)-LO"], "units": ["FEED-A"]}}}))
    built = {"split": "tune", "priority": "MEDIUM", "cases": [
        {"fault": 6, "apart": False, "lookup": ["ARR-XMEAS(7)-HI"]}]}
    res = retrieval.score(built, gf, extra={"trace": [["ARR-XMEAS(1)-LO"]]})
    assert res["main"]["trace"]["recall@1"] == 1.0 and res["main"]["lookup"]["recall@1"] == 0.0
    assert res["main"]["root_unit"] == {"lookup": 0.0, "most_common": 1.0, "trace": 1.0}  # XMEAS(1) sits on FEED-A
