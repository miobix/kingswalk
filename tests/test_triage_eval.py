import psycopg

from kingswalk import db, triage_eval


def test_explanations_count_per_priority_and_time_from_first_specialist_row(db_url):
    db.connect(db_url).close()
    with psycopg.connect(db_url, autocommit=True) as c:
        for aid, pri in (("h", "high"), ("m", "medium"), ("q", "medium")):
            c.execute("INSERT INTO alarm (alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, "
                      "signals, statistic, threshold, shelved) VALUES (%s, 'p', 'T', 'x', 1, 1, %s, '{}', 0, 0, false)",
                      (aid, pri))
        rows = [("h", "specialist", 10, "s", 1), ("h", "specialist", 20, "s", 4), ("h", "llm", 10, "why", 3.5),
                ("m", "specialist", 10, "s", 2), ("m", "llm", 10, "[names IDV(3), not the specialist's IDV(1)] x", 9),
                ("q", "specialist", 10, "s", 2), ("q", "shed", 10, "shed: queue full; s", 2.5)]
        for aid, path, w, text, sec in rows:
            c.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, "
                      "anchor_sample, window_end_sample, stored_at) VALUES (%s, %s, %s, 1, 1, %s, 1, 10, "
                      "'2026-01-01 00:00:00+00'::timestamptz + make_interval(secs => %s))", (aid, path, w, text, sec))
        with psycopg.connect(db_url) as conn:
            e = triage_eval.explanations(conn, "T")
            assert triage_eval.explanations(conn, "none") is None
    assert e["high"]["explained"] == 1 and e["high"]["llm_ms"]["p50"] == 2500 and e["high"]["shed"] == {}
    assert e["medium"]["explained"] == 1 and e["medium"]["contradicted"] == 1
    assert e["medium"]["shed"] == {"queue full": 1} and e["medium"]["llm_ms"]["p50"] == 7000
