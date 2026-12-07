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


def test_step_profile_starts_the_last_plants_late():
    assert [load.offset(i, 4, 2, 60) for i in range(4)] == [0, 0, 59, 59]
    assert [load.offset(i, 4, 0, 60) for i in range(4)] == [0, 0, 0, 0]


def test_score_puts_late_plants_on_their_own_schedule(db_url):
    db.connect(db_url).close()
    t0, speed, plants, late, late_at = 1_767_225_600.0, 100, 2, 1, 5
    with psycopg.connect(db_url, autocommit=True) as c:
        for i in range(plants):
            for n in range(1, 4):
                tick = n + load.offset(i, plants, late, late_at)
                c.execute("INSERT INTO event_log (plant_id, run_id, sample, time_ms, xmeas, xmv, active_faults, "
                          "ingested_at) VALUES (%s, 'T', %s, 0, '{}', '{}', '{}', to_timestamp(%s))",
                          (load.plant(i), n, load.scheduled(t0, i, plants, tick, speed) + 0.5 * (i + 1)))
    r = load.score(db_url, "T", t0, plants, 3, speed, skew=0, late=late, late_at=late_at)
    assert r["ingest_lag_s"]["max"] == pytest.approx(1.0) and r["last_sample_lag_s"] == pytest.approx(1.0)


def series(lags, replicas):
    return [{"t": 100.0 + 10 * k, "lag": {"detector": v}, "replicas": n} for k, (v, n) in enumerate(zip(lags, replicas))]


def test_lag_recovery_counts_until_lag_stays_under_the_ceiling():
    s = series([0, 50, 900, 1200, 400, 1100, 300, 200], [1] * 8)
    assert load.recovery_s(s, t_step=110, t_end=170, ceiling=1000) == 50.0  # last over at t=150, back at 160
    assert load.recovery_s(s, t_step=110, t_end=150, ceiling=1000) is None
    assert load.recovery_s(s, t_step=110, t_end=170, ceiling=5000) == 0.0


def test_replica_minutes_integrates_ready_replicas_over_the_run():
    assert load.replica_minutes(series([0] * 4, [1, 2, 4, 4]), 100, 130) == pytest.approx((10 + 20 + 40) / 60, abs=0.01)


def step(agreement=1.0, p95=1.0, rm=10.0):
    return {"agreement": agreement, "post_step_alarm_s": {"p95": p95}, "replica_minutes": rm}


@pytest.mark.parametrize("hpa, keda, want", [
    ([step(0.97), step()], [step(p95=9)] * 2, ("keda", "agreement")),        # worse run decides; 3 points apart
    ([step(0.995)] * 2, [step(p95=9)] * 2, ("hpa", "alarm SLO")),           # 0.5 points: not decisive
    ([step(p95=2.0), step(p95=4.0)], [step(p95=3.0)] * 2, ("keda", "alarm p95")),  # worse p95 4.0 vs 3.0: 25%
    ([step(p95=3.0, rm=8)] * 2, [step(p95=2.8)] * 2, ("hpa", "replica-minutes")),  # 7% p95 gap: cost decides
    ([step(p95=6.0)] * 2, [step(p95=12.0)] * 2, ("hpa", "alarm p95")),      # both miss the SLO
])
def test_autoscaler_rule(hpa, keda, want):
    assert load.winner(hpa, keda) == want
