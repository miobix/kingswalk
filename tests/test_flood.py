import psycopg

from kingswalk import db, flood


def test_scenarios_are_fixed_three_distinct_faults_with_fault_6_on_every_4th_plant():
    sc = flood.scenarios()
    assert [s for s, _ in sc] == list(flood.SEEDS) and sc == flood.scenarios()
    for i, (_, faults) in enumerate(sc):
        fs = [f for f, _ in faults]
        assert len(set(fs)) == 3 and all(1 <= f <= 20 for f in fs) and [o for _, o in faults] == list(flood.ONSETS)
        assert fs[0] == 6 or i % 4


def test_score_counts_latency_shed_contradictions_and_losses(db_url, monkeypatch):
    monkeypatch.setattr(flood, "SEEDS", range(101, 103))
    monkeypatch.setattr(flood, "SAMPLES", 3)
    db.connect(db_url).close()
    with psycopg.connect(db_url, autocommit=True) as c:
        for plant, n in (("flood-101", 3), ("flood-102", 2)):  # one sample of flood-102 never arrived
            for s in range(1, n + 1):
                c.execute("INSERT INTO event_log (plant_id, run_id, sample, time_ms, xmeas, xmv, active_faults, "
                          "ingested_at) VALUES (%s, 'T', %s, 0, '{}', '{}', '{}', '2026-01-01 00:00:00+00')",
                          (plant, s))
        for aid, plant, pri in (("h1", "flood-101", "high"), ("m1", "flood-102", "medium"),
                                ("m2", "flood-102", "medium")):
            c.execute("INSERT INTO alarm (alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, "
                      "signals, statistic, threshold, shelved) VALUES (%s, %s, 'T', 'x', 1, 1, %s, '{}', 0, 0, false)",
                      (aid, plant, pri))
        rows = [("h1", "specialist", 2, "s", 2), ("h1", "llm", 2, "[names IDV(14), not the specialist's IDV(6)] x", 5),
                ("m1", "specialist", 2, "s", 1), ("m1", "shed", 2, "shed: queue full; s", 1.5)]
        for aid, path, w, text, sec in rows:
            c.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, "
                      "anchor_sample, window_end_sample, stored_at) VALUES (%s, %s, %s, 6, 1, %s, 1, 2, "
                      "'2026-01-01 00:00:00+00'::timestamptz + make_interval(secs => %s))", (aid, path, w, text, sec))
    r = flood.score("T", 100, db_url)
    assert r["high"]["first_ms"]["p50"] == 2000 and r["high"]["llm_ms"]["p50"] == 3000
    assert r["high"]["from_alarm_ms"]["p50"] == 2000  # raised at sample 1, ingested at t0 like every sample here
    assert r["shed"] == {"high": {}, "medium": {"queue full": 1}}
    assert r["counts"]["contradicted"] == 1 and r["counts"]["high_alarms_fault6_plants"] == 1
    assert r["lost"] == {"samples": 1, "plants_short": ["flood-102"], "alarms_without_triage": 1}
    assert r["slo"] == {"high_first_p95_under_10s": True, "high_llm_p95_under_30s": True, "nothing_lost": False}
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("DELETE FROM triage WHERE path = 'llm'")
    assert flood.score("T", 100, db_url)["slo"]["high_llm_p95_under_30s"] is None  # not measured, not passed
