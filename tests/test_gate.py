import psycopg

from kingswalk import db, gate


def same(n: int, fault: int = 1) -> list:
    return [(fault, fault, fault, None)] * n


def test_tail_p_is_the_exact_one_sided_binomial():
    assert gate.tail_p(5, 0) == 1 / 32 and gate.tail_p(6, 1) == 8 / 128 and gate.tail_p(0, 0) == 1.0


def test_identical_builds_pass_and_a_worse_one_is_held_at_the_preregistered_edge():
    assert gate.decide(same(340))["verdict"] == "pass"
    worse5 = same(335) + [(1, 1, 2, None)] * 5
    assert gate.decide(worse5)["verdict"] == "hold" and gate.decide(worse5)["counts"]["b"] == 5
    edge = same(333) + [(1, 1, 2, None)] * 6 + [(1, 2, 1, None)]
    assert gate.decide(edge)["verdict"] == "pass"  # b 6, c 1: p 0.0625
    assert gate.decide(same(330) + [(1, 2, 1, None)] * 10)["verdict"] == "pass"  # better


def test_a_missing_canary_answer_is_wrong_unless_the_shadow_was_never_reached():
    slow = same(334) + [(1, 1, None, "DEADLINE_EXCEEDED")] * 5 + [(1, 1, None, None)]
    assert gate.decide(slow)["verdict"] == "hold" and gate.decide(slow)["counts"]["b"] == 6
    unreached = gate.decide(same(323) + [(1, 1, None, "UNAVAILABLE")] * 17)
    assert unreached["verdict"] == "pass" and unreached["counts"]["unreached"] == 17
    assert gate.decide(same(322) + [(1, 1, None, "UNAVAILABLE")] * 18)["verdict"] == "hold"


def test_too_few_stable_answers_is_inconclusive():
    assert gate.decide(same(227) + [(1, None, None, None)] * 113)["verdict"] == "pass"
    held = gate.decide(same(226) + [(1, None, None, None)] * 114)
    assert held["verdict"] == "hold" and held["counts"]["neither"] == 114


def test_cases_pair_the_first_post_onset_detector_alarm_at_w40(db_url):
    db.connect(db_url).close()
    tag = gate.run_id("t1")
    p6 = gate.plant(6, 1)
    with psycopg.connect(db_url, autocommit=True) as conn:
        for aid, src, onset in ((f"{p6}/a", "detector", 150), (f"{p6}/b", "detector", 170),
                                (f"{p6}/c", "detector", 190), (f"{p6}/d", "pretrip", 165)):
            conn.execute("INSERT INTO alarm (alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority,"
                         " signals, statistic, threshold, shelved) VALUES (%s, %s, %s, %s, %s, %s, 'medium', '{}', 0,"
                         " 0, false)", (aid, p6, tag, src, onset, onset + 2))
        row = ("INSERT INTO {} (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, "
               "window_end_sample) VALUES (%s, %s, %s, %s, 1, %s, 0, 0)")
        conn.execute(row.format("triage"), (f"{p6}/b", "specialist", 40, 6, ""))
        conn.execute(row.format("triage"), (f"{p6}/c", "specialist", 40, 9, ""))
        conn.execute(row.format("triage_shadow"), (f"{p6}/b", "specialist", 20, 6, ""))
        conn.execute(row.format("triage_shadow"), (f"{p6}/b", "failed", 0, 0, "DEADLINE_EXCEEDED"))
        got = dict(zip([p for p, _ in gate.plants()], gate.cases(conn, tag)))
    assert got[p6] == (6, 6, None, "DEADLINE_EXCEEDED")
    assert got[gate.plant(1, 1)] == (1, None, None, None) and len(got) == 340


def test_a_build_below_the_fixed_floor_is_held_even_when_no_worse_than_stable():
    both_wrong = [(1, 2, 2, None)]
    assert gate.decide(same(323) + both_wrong * 17)["verdict"] == "pass"  # 0.95
    held = gate.decide(same(322) + both_wrong * 18)  # 0.947: b = c = 0
    assert held["verdict"] == "hold" and held["reasons"] == ["below the floor: canary accuracy 0.9471 < 0.949"]
