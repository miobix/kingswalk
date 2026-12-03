import psycopg
import pytest

from kingswalk import db, load


def test_schedule_staggers_plants_over_one_interval_and_starts_at_sample_1():
    assert load.scheduled(1000, 0, 4, 1, 100) == 1000
    assert load.scheduled(1000, 2, 4, 1, 100) == pytest.approx(1000.9)  # half of 1.8 s
    assert load.scheduled(1000, 3, 4, 3, 10) == pytest.approx(1000 + (0.75 + 2) * 18)


def cell(**kw):
    c = {"slip_p99_s": 0.01, "ingest_lag_s": {"p99": 1.0}, "last_sample_lag_s": 0.5, "alarms": 3,
         "alarm_s": {"p95": 1.0}, "stored": 10, "produced": 10, "triaged_alarms": 3, "unshelved_alarms": 3}
    return c | kw


@pytest.mark.parametrize("kw, result", [
    ({}, "pass"),
    ({"slip_p99_s": 1.5, "ingest_lag_s": {"p99": 99}}, "void"),
    ({"ingest_lag_s": {"p99": 30.0}}, "fail"),
    ({"last_sample_lag_s": 31}, "fail"),
    ({"last_sample_lag_s": None}, "fail"),
    ({"alarm_s": {"p95": 5.0}}, "fail"),
    ({"stored": 9}, "fail"),
    ({"triaged_alarms": 2}, "fail"),
])
def test_knee_rule(kw, result):
    assert load.verdict(cell(**kw))["result"] == result


def test_score_measures_lag_against_the_schedule_and_alarm_and_triage_delays(db_url):
    db.connect(db_url).close()
    t0, speed, plants = 1_767_225_600.0, 100, 2  # 2026-01-01 00:00 UTC; interval 1.8 s, plant 1 starts 0.9 s late
    with psycopg.connect(db_url, autocommit=True) as c:
        for i in range(plants):
            for n in range(1, 13):
                late = 4.0 if (i, n) == (1, 12) else 0.5 if i == 0 else 1.0
                c.execute("INSERT INTO event_log (plant_id, run_id, sample, time_ms, xmeas, xmv, active_faults, "
                          "ingested_at) VALUES (%s, 'T', %s, 0, '{}', '{}', '{}', to_timestamp(%s))",
                          (load.plant(i), n, load.scheduled(t0, i, plants, n, speed) + late + 7))  # Postgres 7 s ahead
        for aid, onset in (("a", 3), ("b", 4), ("c", 2)):  # a's window just fits (3 + 10 - 1 = 12); b's never fills
            c.execute("INSERT INTO alarm (alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, "
                      "signals, statistic, threshold, shelved, stored_at) VALUES (%s, 'load-1', 'T', 'detector', %s, "
                      "%s, 'medium', '{}', 0, 0, false, to_timestamp(%s))",
                      (aid, onset, onset, load.scheduled(t0, 1, plants, onset, speed) + 8 + 1.5))
        c.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, "
                  "anchor_sample, window_end_sample, stored_at) VALUES ('a', 'specialist', 10, 1, 1, '', 3, 12, "
                  "to_timestamp(%s))", (load.scheduled(t0, 1, plants, 12, speed) + 11 + 0.25,))
        c.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, "
                  "anchor_sample, window_end_sample) VALUES ('c', 'shed', 10, 1, 1, '', 2, 11)")  # no specialist row
    r = load.score(db_url, "T", t0, plants, 12, speed, skew=7)
    assert r["stored"] == 24 and r["ingest_lag_s"]["max"] == pytest.approx(4.0)
    assert r["last_sample_lag_s"] == pytest.approx(4.0)
    assert r["ingest_lag_s"]["p50"] == pytest.approx(0.75)  # 12 x 0.5, 11 x 1.0, 1 x 4.0
    assert r["alarm_s"]["p50"] == pytest.approx(1.5) and r["first_triage_s"]["p50"] == pytest.approx(0.25)
    assert (r["unshelved_alarms"], r["triaged_alarms"], r["alarms_too_late_for_a_window"]) == (2, 1, 1)
