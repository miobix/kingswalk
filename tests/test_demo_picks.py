from kingswalk.demo_picks import pick


def row(fault, run, win=True, pipe=True, top1=True, proc3=None, priority="MEDIUM", cites: bool | None = True):
    p = win if proc3 is None else proc3
    return {"fault": fault, "run": run, "alarm_id": f"c{fault}-{run}", "priority": priority, "top1": top1, "proc3": p,
            "unit": True, "cites": cites, "pipe_proc3": pipe}


def test_rule():
    faults = [1, 2, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 16, 17, 18, 19, 20]
    rows = [row(f, r, win=(r >= 3 and f != 2 and f != 1), proc3=(False if f == 1 else None)) for f in faults for r in (1, 2, 3)]
    rows += [row(1, 4, win=False, proc3=False), row(18, 1, win=False, pipe=False, proc3=True)]
    rows += [row(2, 1, win=True, cites=None)]
    s = {x["slot"]: x for x in pick(rows)}
    assert (s[1]["fault"], s[1]["run"], s[1]["moved"]) == (2, 1, False)  # cites None counts as valid, lowest run wins
    assert (s[2]["fault"], s[2]["run"]) == (4, 3)
    assert s[8]["fault"] is None and s[8]["qualified"] == 0  # no HIGH in pool: empty, not filled
    assert (s[9]["fault"], s[9]["run"]) == (18, 1)
    assert (s[10]["fault"], s[10]["run"]) == (1, 1)  # fault 1, lowest run with top1 right and proc3 missed
    assert len({x["fault"] for x in s.values() if x["slot"] <= 7}) == 7
    rows2 = [r for r in rows if r["fault"] != 13]
    assert {x["slot"]: x for x in pick(rows2)}[5]["fault"] == 14 and {x["slot"]: x for x in pick(rows2)}[5]["moved"]
