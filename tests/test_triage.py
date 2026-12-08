import asyncio
import functools
import io

import grpc
import numpy as np
import psycopg
import pytest
from confluent_kafka import Consumer, TopicPartition

from conftest import BOOTSTRAP
from kingswalk import alarms, db, evalset, specialist, stream, triage
from test_metrics import value
from kingswalk.v1 import triage_pb2_grpc
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.sensor_pb2 import SensorSample
from kingswalk.v1.triage_pb2 import AssessRequest, FollowRequest

CLASSES = [1, 2, 4]


@functools.cache
def toy_model() -> specialist.Exported:
    """Specialists at W 2, 3, 5 on a toy problem: class c lifts signal c (z scale: mean 10, sd 2)."""
    rng = np.random.default_rng(0)
    models = {}
    for w in (2, 3, 5):
        y = np.repeat(CLASSES, 200)
        X = rng.normal(size=(len(y), w, 52))
        for c in CLASSES:
            X[y == c, :, c] += 5.0
        models[w] = specialist.Specialist().fit(X, y, classes=CLASSES)
    return specialist.Exported(specialist.pack(models, np.full(52, 10.0), np.full(52, 2.0)))


def raw(c: int, n: int) -> np.ndarray:
    """n raw samples whose z lifts signal c."""
    x = 10.0 + 2.0 * np.random.default_rng(c * 100 + n).normal(size=(n, 52))
    x[:, c] += 10.0
    return x


def alarm(onset=5, source="detector", plant="p1", run="r1", shelved=False) -> Alarm:
    return Alarm(alarm_id=f"{plant}/{run}/{onset}/{source}", plant_id=plant, run_id=run, onset_sample=onset,
                 raised_sample=onset + 2, source=source, shelved=shelved, priority=Alarm.PRIORITY_MEDIUM)


def put(url: str, x: np.ndarray, start: int, plant="p1", run="r1") -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.cursor().executemany(
            "INSERT INTO event_log (plant_id, run_id, sample, time_ms, xmeas, xmv, active_faults) "
            "VALUES (%s, %s, %s, 0, %s, %s, '{}')",
            [(plant, run, start + i, list(r[:41]), list(r[41:])) for i, r in enumerate(x)])


async def served(url, model=None):
    ready = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()
    task = asyncio.create_task(triage.serve(0, model or toy_model(), url, ready=ready, stop=stop))
    s, port = await ready
    return s, port, stop, task


def test_exported_labels_equal_the_fitted_specialist_and_use_the_largest_window():
    m = toy_model()
    x = raw(2, 4)
    f, p, w = m.label(x)
    direct = m.models[3].proba(((x[:3] - 10.0) / 2.0)[None])[0]
    assert (f, w) == (2, 3) and p == pytest.approx(direct.max())
    assert m.label(raw(4, 9))[2] == 5
    assert m.label(raw(1, 1)) == (0, 0.0, 0)


def test_pinned_specialist_matches_the_detector_scaling():
    m = specialist.Exported.load()
    assert m.ws == list(evalset.W_GRID) and list(m.models[10].classes) == evalset.OBSERVABLE
    d = np.load(io.BytesIO(alarms.MODEL_FILE.read_bytes()))
    assert np.array_equal(m.mu, d["mu"]) and np.array_equal(m.sd, d["sd"])


def test_follow_streams_a_result_per_window_as_rows_land(db_url):
    async def go():
        s, port, stop, task = await served(db_url)
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as ch:
            stub = triage_pb2_grpc.TriageServiceStub(ch)
            put(db_url, raw(4, 2), 5)  # samples 5-6 before the call, 7-9 after it
            call = stub.Follow(FollowRequest(alarm=alarm()), timeout=20)
            got = [await call.read()]
            await asyncio.to_thread(put, db_url, raw(4, 3), 7)
            got += [await call.read(), await call.read()]
            assert await call.read() is grpc.aio.EOF
            assessed = await stub.Assess(AssessRequest(alarm=alarm(), window=[
                SensorSample(xmeas=list(r[:41]), xmv=list(r[41:])) for r in raw(1, 3)]), timeout=5)
        stop.set()
        await task
        return got, assessed

    seen = {"priority": "medium", "path": "specialist"}
    n0 = value("kingswalk_triage_latency_seconds_count", **seen) or 0
    s0 = value("kingswalk_triage_latency_seconds_sum", **seen) or 0
    got, assessed = triage.run_async(go())
    assert value("kingswalk_triage_latency_seconds_count", **seen) - n0 == 3  # one per window, from its last row
    assert 0 < value("kingswalk_triage_latency_seconds_sum", **seen) - s0 < 15
    rs = [g.result for g in got]
    assert [(r.window_samples, r.window_end_sample, r.anchor_sample, r.fault_class) for r in rs] == [
        (2, 6, 5, 4), (3, 7, 5, 4), (5, 9, 5, 4)]
    assert all(r.path == "specialist" and r.alarm_id == "p1/r1/5/detector" for r in rs)
    assert (assessed.result.fault_class, assessed.result.window_samples) == (1, 3)


def test_follow_waits_for_a_missing_sample_instead_of_skipping_it(db_url):
    async def go():
        s, port, stop, task = await served(db_url)
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as ch:
            stub = triage_pb2_grpc.TriageServiceStub(ch)
            x = raw(4, 5)
            put(db_url, x[:3], 5)
            put(db_url, x[4:], 9)  # sample 8 is late; 9 is already there
            call = stub.Follow(FollowRequest(alarm=alarm()), timeout=20)
            await call.read()
            await call.read()  # W 3 (samples 5-7)
            late = asyncio.create_task(asyncio.sleep(2.5))
            late.add_done_callback(lambda _: put(db_url, x[3:4], 8))
            t0 = asyncio.get_running_loop().time()
            r5 = (await call.read()).result
            waited = asyncio.get_running_loop().time() - t0
        stop.set()
        await task
        return r5, waited

    r5, waited = triage.run_async(go())
    assert waited >= 2.0 and (r5.window_samples, r5.window_end_sample) == (5, 9)


def test_deadline_exceeded_reaches_the_client_and_cancels_the_server(db_url):
    async def go():
        s, port, stop, task = await served(db_url)
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as ch:
            stub = triage_pb2_grpc.TriageServiceStub(ch)
            with pytest.raises(grpc.aio.AioRpcError) as e:
                async for _ in stub.Follow(FollowRequest(alarm=alarm()), timeout=1.0):
                    pass  # no rows ever land
            await asyncio.sleep(0.5)
        stop.set()
        await task
        return e.value.code(), s.counts

    code, counts = triage.run_async(go())
    assert code == grpc.StatusCode.DEADLINE_EXCEEDED
    assert counts["followed"] == 1 and counts["cancelled"] == 1 and counts["results"] == 0


def test_pretrip_alarm_is_anchored_at_the_runs_detector_alarm(db_url):
    with psycopg.connect(db_url, autocommit=True) as conn:
        db.connect(db_url).close()
        conn.execute("INSERT INTO alarm (alarm_id, plant_id, run_id, source, onset_sample, raised_sample, priority, "
                     "signals, statistic, threshold, shelved) VALUES ('p1/r1/3/detector', 'p1', 'r1', 'detector', "
                     "3, 5, 'medium', '{}', 0, 0, false)")

    async def go():
        s = triage.Servicer(toy_model(), db_url)
        stamped = alarm(30, "pretrip")
        stamped.detector_onset_sample = 12
        out = (await s.anchor(alarm(30, "pretrip")), await s.anchor(alarm(30, "pretrip", run="r2")),
               await s.anchor(alarm(2, "pretrip")), await s.anchor(alarm(30)), await s.anchor(stamped))
        await s.conn.close()
        return out

    # Stamped by the detector wins; else the alarm table (a restarted detector); else the alarm's own onset.
    assert triage.run_async(go()) == (3, 30, 2, 30, 12)


def test_latency_of_an_anchored_alarm_starts_when_it_was_raised_not_at_its_old_window(db_url):
    db.connect(db_url).close()
    put(db_url, raw(4, 5), 5, run="r-anchored")  # the detector's window, stored 100 s before the pre-trip alarm
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("UPDATE event_log SET ingested_at = now() - interval '100 seconds' WHERE run_id = 'r-anchored'")
    put(db_url, raw(4, 1), 32, run="r-anchored")  # the raising sample (onset 30 + 2), stored now
    a = alarm(30, "pretrip", run="r-anchored")
    a.detector_onset_sample = 5

    async def go():
        s, port, stop, task = await served(db_url)
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as ch:
            got = [r async for r in triage_pb2_grpc.TriageServiceStub(ch).Follow(FollowRequest(alarm=a), timeout=20)]
        stop.set()
        await task
        return got

    seen = {"priority": "medium", "path": "specialist"}
    n0 = value("kingswalk_triage_latency_seconds_count", **seen) or 0
    s0 = value("kingswalk_triage_latency_seconds_sum", **seen) or 0
    got = triage.run_async(go())
    assert [g.result.anchor_sample for g in got] == [5, 5, 5]
    assert value("kingswalk_triage_latency_seconds_count", **seen) - n0 == 3
    assert value("kingswalk_triage_latency_seconds_sum", **seen) - s0 < 15  # not 3 x 100 s


def test_commit_points_stop_at_the_oldest_alarm_still_followed():
    seen = {0: 9, 1: 4, 2: 7}
    assert triage.commit_points(seen, {0: {5, 8}, 1: set()}) == {0: 5, 1: 5, 2: 8}


def test_dispatch_stores_every_window_skips_shelved_and_commits(db_url, topic, monkeypatch):
    monkeypatch.setenv("KINGSWALK_BUILD", "k3d-t1")
    p = stream.Producer(BOOTSTRAP, topic)
    for a in (alarm(5), alarm(5, plant="p2", shelved=True), alarm(20, "pretrip")):
        p.send(a.plant_id.encode(), a.SerializeToString())
    p.flush()
    db.connect(db_url).close()
    put(db_url, raw(2, 20), 5)
    group = f"{topic}.triage"

    async def go():
        s, port, stop, task = await served(db_url)
        d = triage.Dispatcher(BOOTSTRAP, f"127.0.0.1:{port}", 20, db_url, topic, group)
        counts = await d.run(idle_s=3)
        stop.set()
        await task
        return counts

    counts = triage.run_async(go())
    assert counts["followed"] == 2 and counts["shelved"] == 1 and counts["stored"] == 6 and counts["deadline"] == 0
    with psycopg.connect(db_url) as conn:
        rows = conn.execute("SELECT alarm_id, window_samples, anchor_sample, fault_class FROM triage "
                            "ORDER BY alarm_id, window_samples").fetchall()
    # The pre-trip alarm has no detector alarm in the alarm table here, so it is anchored at its own onset.
    assert rows == [("p1/r1/20/pretrip", w, 20, 2) for w in (2, 3, 5)] + [("p1/r1/5/detector", w, 5, 2) for w in (2, 3, 5)]
    with psycopg.connect(db_url) as conn:
        configs = {r[0] for r in conn.execute("SELECT config FROM triage")}
    assert configs == {f"k3d-t1/{toy_model().sha256[:12]}"}
    with psycopg.connect(db_url) as conn:
        conn.execute("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, "
                     "anchor_sample, window_end_sample) VALUES ('p1/r1/5/detector', 'llm', 5, 2, 1, 'why', 5, 9)")
        current = conn.execute("SELECT alarm_id, path, window_samples FROM triage_current ORDER BY 1").fetchall()
    assert current == [("p1/r1/20/pretrip", "specialist", 5), ("p1/r1/5/detector", "llm", 5)]
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group})
    parts = c.list_topics(topic, timeout=10).topics[topic].partitions
    done = c.committed([TopicPartition(topic, n) for n in parts], timeout=10)
    c.close()
    assert sum(max(tp.offset, 0) for tp in done) == 3


def test_dispatch_deadline_is_counted_and_not_retried(db_url, topic):
    p = stream.Producer(BOOTSTRAP, topic)
    p.send(b"p1", alarm(5).SerializeToString())
    p.flush()

    async def go():
        s, port, stop, task = await served(db_url)
        d = triage.Dispatcher(BOOTSTRAP, f"127.0.0.1:{port}", 1.0, db_url, topic, f"{topic}.triage")
        counts = await d.run(idle_s=3)
        stop.set()
        await task
        return counts, s.counts

    counts, server = triage.run_async(go())
    assert counts["deadline"] == 1 and counts["stored"] == 0
    assert server["followed"] == 1 and server["cancelled"] == 1


def shifted(m: specialist.Exported) -> specialist.Exported:
    """A worse build: reads each signal from its neighbour's column (class 2's lift lands on signal 1)."""
    bad = functools.partial(lambda label, x: label(np.roll(x, -1, axis=1)), m.label)
    worse = specialist.Exported.__new__(specialist.Exported)
    worse.__dict__ |= m.__dict__ | {"label": bad, "sha256": "f" * 64}
    return worse


def test_dispatch_shadow_stores_apart_and_logs_disagreement(db_url, topic):
    p = stream.Producer(BOOTSTRAP, topic)
    p.send(b"p1", alarm(5).SerializeToString())
    p.flush()
    db.connect(db_url).close()
    put(db_url, raw(2, 20), 5)

    async def go():
        s, port, stop, task = await served(db_url)
        sh, sport, sstop, stask = await served(db_url, shifted(toy_model()))
        d = triage.Dispatcher(BOOTSTRAP, f"127.0.0.1:{port}", 20, db_url, topic, f"{topic}.triage",
                              shadow_target=f"127.0.0.1:{sport}")
        counts = await d.run(idle_s=3)
        stop.set(), sstop.set()
        await asyncio.gather(task, stask)
        return counts

    counts = triage.run_async(go())
    assert counts["stored"] == 3 and counts["shadow_stored"] == 3 and counts["shadow_failed"] == 0
    with psycopg.connect(db_url) as conn:
        current = conn.execute("SELECT fault_class FROM triage_current").fetchall()
        dis = conn.execute("SELECT window_samples, stable_class, shadow_class, disagree, shadow_config "
                           "FROM triage_disagreement ORDER BY 1").fetchall()
    assert current == [(2,)]  # the shadow's answers never reach the current view
    assert dis == [(w, 2, 1, True, "dev/ffffffffffff") for w in (2, 3, 5)]


def test_dispatch_without_a_running_shadow_fails_fast_and_triages_as_usual(db_url, topic):
    p = stream.Producer(BOOTSTRAP, topic)
    p.send(b"p1", alarm(5).SerializeToString())
    p.flush()
    db.connect(db_url).close()
    put(db_url, raw(2, 20), 5)

    async def go():
        s, port, stop, task = await served(db_url)
        d = triage.Dispatcher(BOOTSTRAP, f"127.0.0.1:{port}", 20, db_url, topic, f"{topic}.triage",
                              shadow_target="127.0.0.1:1")
        counts = await d.run(idle_s=3)
        stop.set()
        await task
        return counts

    counts = triage.run_async(go())
    assert counts["stored"] == 3 and counts["shadow_failed"] == 1 and counts["shadow_stored"] == 1
    with psycopg.connect(db_url) as conn:
        rows = conn.execute("SELECT alarm_id, path, window_samples, explanation FROM triage_shadow").fetchall()
    assert rows == [("p1/r1/5/detector", "failed", 0, "UNAVAILABLE")]
