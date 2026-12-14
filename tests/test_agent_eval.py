import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
from langchain_core.messages import AIMessage

from kingswalk import agent, agent_eval, alarms, db, graph, retrieval
from test_agent import Scripted
from test_retrieval import FAULT_AT, signals

IDS = agent_eval.known_ids()
GOLD = agent_eval.gold()


def case(fault, run=1, apart=None, split="tune"):
    return {"fault": fault, "run": run, "apart": fault >= 16 if apart is None else apart,
            "alarm_id": agent_eval.alarm_id(split, fault, run)}


def built_of(cases):
    return {"split": "tune", "_sha256": "x", "n": len(cases), "cases": cases}


def phrasings(fault, records, unit, alarm):
    r = sorted(records)
    prose = f"Alarm {alarm} points at {r[0]}."
    return [f"{prose}\nFault: {fault}\nRecords: {', '.join(r)}\nUnit: {unit}",
            f"{prose}\n\n**Fault:** IDV {fault}\n**Records:** {' '.join(r)}\n**Unit:** `{unit}`",
            f"{prose}\nFault: IDV({fault}) ({'unknown' if fault >= 16 else 'named'})\nRecords: {r[0]}\nUnit: {unit} (root)",
            f"- Fault: {fault}.\n- Records: {'; '.join(r)}.\n- Unit: {unit}."]


def test_reader_probes_score_the_gold_as_right():
    cases, preds = [], []
    for f, g in sorted(GOLD.items()):
        for i, unit in enumerate(sorted(g["units"])):
            for j in range(4):
                c = case(f, run=100 * i + j + 1)
                text = phrasings(f, g["records"], unit, c["alarm_id"])[j]
                cases.append(c)
                preds.append({"alarm_id": c["alarm_id"], **agent.parse(text), "text": text, "status": "final",
                              "evidence": f"Alarm {c['alarm_id']} was raised.\n" + json.dumps(sorted(g["records"])),
                              "seconds": 1.0})
    rows = agent_eval.per_case(built_of(cases), preds, IDS)
    assert len(rows) >= 4 * len(GOLD)
    bad = [(c["fault"], r) for c, r in zip(cases, rows) if not (r["top1"] and r["proc3"] and r["unit"] and r["cites"])]
    assert bad == []


def test_citations_must_exist_and_have_been_shown():
    ev = 'Alarm case-0123456789ab was raised.\n[{"record":"ARR-XMEAS(1)-LO","signals":["XMEAS(10)","CTRL10"]}]'
    ok = "ARR-XMEAS(1)-LO fits, see XMEAS(10) and CTRL10 on case-0123456789ab.\nUnit: FEED-A"
    assert agent_eval.citations_valid(ok, ev, IDS) is True  # Unit line is scored apart
    assert agent_eval.citations_valid("XMEAS(1) is low.", ev, IDS) is True  # a record's signal
    for bad in ("ARR-XMEAS(99)-HI applies.",  # invented record
                "ARR-XMV(3)-HI applies.",  # real record, never shown
                "XMEAS(9) moved.",  # never shown
                "CTRL1 acted.", "The REACTOR tripped.", "case-ffffffffffff"):
        valid = agent_eval.citations_valid(bad, ev, IDS)
        assert valid is False, bad
    assert agent_eval.citations_valid("No ids here.\nUnit: REACTOR", ev, IDS) is None


def test_unit_answer_may_be_a_signal_on_the_gold_unit():
    assert agent_eval.unit_ok("FEED-A", {"FEED-A"}) and agent_eval.unit_ok("XMEAS(1)", {"FEED-A"})
    assert not agent_eval.unit_ok("XMEAS(9)", {"FEED-A"}) and not agent_eval.unit_ok(None, {"FEED-A"})


def test_paired_bootstrap_and_the_rule():
    same = agent_eval.paired_boot(np.ones(50), np.ones(50))
    assert (same["diff"], same["lo"], same["hi"]) == (0.0, 0.0, 0.0)
    better = agent_eval.paired_boot(np.r_[np.ones(30), np.zeros(20)], np.zeros(50))
    assert better["lo"] > 0 and round(better["diff"], 2) == 0.6

    def rows(top1, proc3, unit, cites=True):
        return [{"fault": 1 + i % 14, "apart": False, "top1": t, "proc3": p, "unit": u, "cites": cites}
                for i, (t, p, u) in enumerate(zip(top1, proc3, unit))]

    ones, zeros = [True] * 60, [False] * 60
    r = agent_eval.decide({"agent": rows(ones, ones, ones), "pipeline": rows([True] * 50 + [False] * 10, zeros, ones),
                           "oneshot": rows(ones, ones, zeros, cites=False)})
    assert r["fault_class_vs_pipeline"]["claim"] == "accuracy" and r["fault_class_vs_pipeline"]["wins"] == 10
    assert r["procedure@3_vs_pipeline"]["agent_better"] and not r["root_unit_vs_pipeline"]["agent_better"]
    assert r["root_unit_vs_oneshot"]["agent_better"] and not r["top1_vs_oneshot"]["agent_worse"]
    assert r["agent_cites_validly"] is True


def test_alarm_ids_are_opaque_and_stable():
    a = agent_eval.alarm_id("tune", 6, 3)
    assert a == agent_eval.alarm_id("tune", 6, 3) != agent_eval.alarm_id("confirm", 6, 3)
    assert a.startswith("case-") and "6" not in a[:5] and len(a) == 17


@pytest.fixture
def stored(db_url, monkeypatch):
    (first,) = retrieval.first_alarms(alarms.Model.load(), signals(), FAULT_AT + 1)
    c = {**case(6), **{k: first[k] for k in ("onset", "raised", "signals")}}
    monkeypatch.setattr(agent_eval, "split_runs", lambda *a: (np.array([1]), signals()))
    with db.connect(db_url) as conn:
        graph.load(conn, json.loads(graph.GRAPH.read_text(encoding="utf-8")))
        assert agent_eval.load(conn, built_of([c]), Path(".")) == 1
        assert agent_eval.load(conn, built_of([c]), Path(".")) == 1  # idempotent
        yield conn, c


def test_load_stores_the_run_only_up_to_the_first_answer(stored):
    conn, c = stored
    n, last = conn.execute("SELECT count(*), max(sample) FROM event_log WHERE run_id = %s", (c["alarm_id"],)).fetchone()
    assert (n, last) == (c["onset"] + agent_eval.W - 1, c["onset"] + agent_eval.W - 1)
    (src, onset) = conn.execute("SELECT source, onset_sample FROM alarm WHERE alarm_id = %s", (c["alarm_id"],)).fetchone()
    assert (src, onset) == ("detector", c["onset"])


def test_pipeline_and_oneshot_arms_on_a_stored_case(stored, db_url):
    conn, c = stored
    from kingswalk import specialist
    labeller = specialist.Exported.load()
    p = agent_eval.pipeline(conn, labeller, c)
    assert p["fault"] == agent_eval.tools.specialist_label(conn, labeller, c["alarm_id"])["fault_class"]
    assert p["records"] == [r["record"] for r in agent_eval.tools.procedure_search(conn, c["alarm_id"])]
    assert p["unit"] == retrieval.unit_of(p["records"][0])

    reply = AIMessage(f"{p['records'][0]} on {c['alarm_id']}.\nFault: 6\nRecords: {p['records'][0]}\nUnit: FEED-A",
                      usage_metadata={"input_tokens": 1500, "output_tokens": 40, "total_tokens": 0})
    model = Scripted(messages=iter([reply]), seen=[])
    o = asyncio.run(agent_eval.oneshot(model, conn, labeller, c))
    (system, human) = model.seen[0]
    assert system.content == agent_eval.ONESHOT_SYSTEM and "Start your answer with exactly these three lines, once" in system.content
    assert "End with" not in system.content and "Unit must be one of" in system.content
    assert human.content == o["evidence"] and c["alarm_id"] in o["evidence"]
    assert "specialist: " in o["evidence"] and '"window_samples":10' in o["evidence"]  # the first answer's window
    assert (o["fault"], o["records"], o["prompt_tokens"]) == (6, p["records"][:1], 1500)
    rows = agent_eval.per_case(built_of([c]), [o], IDS)
    assert rows[0]["cites"] is True and rows[0]["top1"]


def test_procedure_match_counts_only_the_first_three_records():
    gold6 = sorted(GOLD[6]["records"])
    c = case(6)
    wrong = ["ARR-XMEAS(30)-HI", "ARR-XMEAS(31)-HI", "ARR-XMEAS(32)-HI"]
    preds = [{"alarm_id": c["alarm_id"], "fault": 6, "records": [*wrong, gold6[0]], "unit": None, "text": ""}]
    assert agent_eval.per_case(built_of([c]), preds, IDS)[0]["proc3"] is False
    preds[0]["records"] = [wrong[0], gold6[0]]
    assert agent_eval.per_case(built_of([c]), preds, IDS)[0]["proc3"] is True


def test_a_gain_whose_interval_reaches_zero_is_not_better():
    rows = lambda hits: [{"fault": 1, "apart": False, "top1": True, "proc3": h, "unit": h, "cites": None}  # noqa: E731
                         for h in hits]
    one_case = [True] + [False] * 59
    r = agent_eval.decide({"agent": rows(one_case), "pipeline": rows([False] * 60), "oneshot": rows([False] * 60)})
    assert r["procedure@3_vs_pipeline"]["diff"] > 0 and r["procedure@3_vs_pipeline"]["lo"] == 0
    assert not r["procedure@3_vs_pipeline"]["agent_better"] and r["agent_cites_validly"] is False


def test_a_missing_or_unparsed_answer_is_wrong():
    c, d = case(6), case(7)
    rows = agent_eval.per_case(built_of([c, d]), [{"alarm_id": c["alarm_id"], **agent.parse("no closing lines"),
                                                   "text": "no closing lines", "status": "step cap"}], IDS)
    assert [(r["top1"], r["no_answer"], r["proc3"], r["unit"]) for r in rows] == [(False, True, False, False)] * 2
    assert [r["status"] for r in rows] == ["step cap", "missing"]


def test_held_out_keeps_the_first_20_cases_of_each_fault(tmp_path):
    cases = [{"fault": f, "run": r, "apart": False} for f in (1, 2) for r in range(500, 400, -1)]
    cases += [{"fault": 3, "run": r, "apart": False} for r in (450, 401)]
    (tmp_path / "retrieval-cases-held_out.json").write_text(json.dumps({"split": "held_out", "cases": cases}))
    got = agent_eval.read_cases("held_out", tmp_path)["cases"]
    assert sorted((c["fault"], c["run"]) for c in got) == [(f, r) for f in (1, 2) for r in range(401, 421)] + [
        (3, 401), (3, 450)]
    (tmp_path / "retrieval-cases-tune.json").write_text(json.dumps({"split": "tune", "cases": cases}))
    assert len(agent_eval.read_cases("tune", tmp_path)["cases"]) == len(cases)


def test_the_rule_without_the_oneshot_arm():
    rows = lambda hits: [{"fault": 1, "apart": False, "top1": True, "proc3": h, "unit": h, "cites": True}  # noqa: E731
                         for h in hits]
    r = agent_eval.decide({"agent": rows([True] * 60), "pipeline": rows([False] * 60)})
    assert r["procedure@3_vs_pipeline"]["agent_better"] and not any("oneshot" in k for k in r)
