import io
import os
from uuid import uuid4

import numpy as np
import pytest
import redis
from confluent_kafka import Consumer

from conftest import BOOTSTRAP
from kingswalk import alarms, detect, stream
from kingswalk.detect import ALPHA, BURN_IN, Calibrated, Detectors, first_alarm, p_values
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.sensor_pb2 import SensorSample

REDIS = os.getenv("KINGSWALK_REDIS", "redis://127.0.0.1:6380/0")


class FakeStore(dict):
    def set(self, key, value, ex=None, get=False):
        prev, self[key] = self.get(key), str(value)
        return prev if get else True

    def exists(self, key):
        return int(key in self)


class DeadStore:
    def __getattr__(self, name):
        def fail(*a, **k):
            raise redis.ConnectionError("down")
        return fail


class Scripted:
    """Stands in for the detector: sample n is over threshold iff n is in `over`; normal is all zeros."""
    mu, sd, threshold = np.zeros(52), np.ones(52), 1.0

    def __init__(self, over):
        self.over, self.n = set(over), 0

    def score(self, z, back):
        self.n += 1
        return (0.001 if self.n in self.over else 0.5), 2.0, np.arange(52.0)


def sample(n, plant="p1", run="r1", xmeas=None):
    return SensorSample(plant_id=plant, run_id=run, sample=n, xmeas=list(xmeas if xmeas is not None else [0.0] * 41),
                        xmv=[0.0] * 11)


def feed(a, samples, plant="p1"):
    return [al for n in samples for al in a.on_sample(sample(n, plant))]


def test_detector_file_is_pinned_and_threshold_is_where_p_crosses_alpha():
    m = alarms.Model.load()
    assert p_values(m.fused, np.array([m.threshold]))[0] > ALPHA
    assert p_values(m.fused, np.array([np.nextafter(m.threshold, np.inf)]))[0] <= ALPHA


def test_streaming_raises_where_the_batch_detector_first_alarms():
    rng = np.random.default_rng(0)
    mix = rng.normal(size=(52, 52)) * 0.3 + np.eye(52)
    normal = lambda runs, n: rng.normal(size=(runs, n, 52)) @ mix  # noqa: E731
    det = Detectors().fit(normal(20, 300))
    cal = Calibrated(det.scores(normal(20, 300)))
    model = alarms.Model(np.load(io.BytesIO(detect.pack(det, cal))))
    x = normal(6, 200)
    for r, (start, size) in enumerate([(80, 2.0), (120, 0.6), (60, 4.0), (150, 1.0), (90, 0.3), (999, 0)]):
        x[r, start:, r * 7] += size * 3
    s = det.scores(x)
    batch = first_alarm(cal.alarms(s)["MD+Naive-D30"], BURN_IN + 1)
    batch_p = p_values(cal.fused["MD+Naive-D30"], cal._fuse("MD+Naive-D30", s))
    score, seen = model.score, []
    model.score = lambda z, back: seen.append(score(z, back)[0]) or score(z, back)
    for r in range(6):
        a, seen[:] = alarms.Alarmer(model, FakeStore(), pretrip_t=None), []
        got = [al for n in range(200) for al in a.on_sample(SensorSample(
            plant_id="p", run_id=str(r), sample=n + 1, xmeas=list(x[r, n, :41]), xmv=list(x[r, n, 41:])))]
        assert (got[0].onset_sample if got else 0) == batch[r]
        np.testing.assert_allclose(seen, batch_p[r])
    assert (batch > 0).sum() >= 4


def test_chatter_is_one_alarm_until_it_clears():
    a = alarms.Alarmer(Scripted([51, 52, 53, 59, 60, 61, 87, 88, 89]), FakeStore(), pretrip_t=None)
    got = feed(a, range(1, 100))
    assert [al.onset_sample for al in got] == [51, 87]
    assert a.counts["repeats"] == 1 and got[0].priority == Alarm.PRIORITY_MEDIUM
    assert got[0].alarm_id == "p1/r1/51/detector" and got[0].signals == ["XMV(11)", "XMV(10)", "XMV(9)"]


def test_nothing_is_raised_during_burn_in():
    assert feed(alarms.Alarmer(Scripted(range(1, 52)), FakeStore(), pretrip_t=None), range(1, 60)) == []


def test_a_restart_mid_fault_does_not_raise_again():
    store = FakeStore()
    assert len(feed(alarms.Alarmer(Scripted(range(51, 200)), store, pretrip_t=None), range(1, 70))) == 1
    b = alarms.Alarmer(Scripted(range(1, 200)), store, pretrip_t=None)
    assert feed(b, range(70, 90)) == [] and b.counts["repeats"] == 1


def test_plants_silent_for_a_day_leave_memory_and_restart_cleanly():
    now = [0.0]
    store = FakeStore()
    a = alarms.Alarmer(Scripted(range(51, 200)), store, pretrip_t=None, clock=lambda: now[0])
    assert len(feed(a, range(1, 60), "quiet")) == 1
    now[0] = alarms.IDLE_S - 1
    feed(a, [1], "busy")
    assert a.evict() == 0
    now[0] = alarms.IDLE_S + 1
    assert a.evict() == 1 and set(a.plants) == {"busy"} and a.counts["evicted"] == 1
    assert feed(a, range(60, 70), "quiet") == []  # back mid-fault: Redis still holds the alarm, no repeat


def test_without_redis_alarms_are_still_raised():
    a = alarms.Alarmer(Scripted(range(51, 60)), DeadStore(), pretrip_t=None)
    assert len(feed(a, range(1, 60))) == 1


def test_shelved_alarm_is_recorded_and_flagged():
    store = FakeStore({"kingswalk:shelved:p1": "1"})
    a = alarms.Alarmer(Scripted(range(51, 60)), store, pretrip_t=None)
    (al,) = feed(a, range(1, 60))
    assert al.shelved and a.counts == {**a.counts, "shelved": 1, "raised": 0}


def test_limits_follow_teprob():
    assert alarms.LIMITS[7] == pytest.approx((-2.0955, 114.4365), abs=1e-4)
    normal = np.zeros(41)
    at_limit = np.zeros(41)
    at_limit[6], at_limit[11] = 3000.0, alarms.LIMITS[11][0]
    assert alarms.margin_used(at_limit, normal).tolist() == pytest.approx([1.0, 0, 0, 1.0, 0])


def test_pressure_near_its_trip_raises_a_high_pretrip_alarm():
    m = Scripted([])
    m.mu = np.zeros(52)
    m.mu[6] = 2700.0
    a = alarms.Alarmer(m, FakeStore(), pretrip_t=0.45)
    high = [0.0] * 41
    high[6] = 2700 + 0.5 * 300
    got = [al for n in range(1, 60) for al in a.on_sample(sample(n, xmeas=high if n > 50 else [0.0] * 41))]
    (al,) = [al for al in got if al.source == "pretrip"]
    assert al.priority == Alarm.PRIORITY_HIGH and al.signals == ["XMEAS(7)"] and al.onset_sample == 51
    assert al.statistic == pytest.approx(0.5) and al.threshold == 0.45
    assert al.detector_onset_sample == 0


def test_pretrip_alarm_carries_the_runs_latest_detector_onset():
    m = Scripted([52, 53, 54, 80, 81, 82])
    m.mu = np.zeros(52)
    m.mu[6] = 2700.0
    a = alarms.Alarmer(m, FakeStore(), pretrip_t=0.45)
    high = [0.0] * 41
    high[6] = 2850.0
    got = [al for n in range(1, 100) for al in a.on_sample(sample(n, xmeas=high if n > 90 else [0.0] * 41))]
    assert [(al.source, al.onset_sample, al.detector_onset_sample) for al in got] == [
        ("detector", 52, 0), ("detector", 80, 0), ("pretrip", 91, 80)]
    m.over, m.n = set(), 0
    (al,) = [al for n in range(1, 100) for al in a.on_sample(sample(n, run="r2", xmeas=high if n > 90 else [0.0] * 41))]
    assert (al.source, al.detector_onset_sample) == ("pretrip", 0)


@pytest.fixture
def store():
    r = alarms.connect_redis(REDIS)
    try:
        r.ping()
    except redis.RedisError:
        if os.getenv("CI"):
            pytest.fail(f"no Redis at {REDIS} in CI")
        pytest.skip(f"no Redis at {REDIS}")
    return r


def test_service_raises_once_across_a_restart(topic, store):
    """Real broker and Redis: a pressure excursion raises one detector and one pre-trip alarm; a second detector
    reading the same samples (as after lost offsets) raises nothing new."""
    model, plant = alarms.Model.load(), f"p-{uuid4().hex[:6]}"
    out = f"{topic}.alarms"
    p = stream.Producer(BOOTSTRAP, topic)
    for n in range(1, 81):
        xmeas = model.mu[:41].copy()
        if n > 60:
            xmeas[6] += 0.6 * (3000 - model.mu[6])
        p.send(plant.encode(), SensorSample(plant_id=plant, run_id="r1", sample=n, xmeas=list(xmeas),
                                            xmv=list(model.mu[41:])).SerializeToString())
    p.flush()
    for group in ("first", "second"):
        alarms.run(BOOTSTRAP, store, source=topic, topic=out, group=f"{topic}.{group}", idle_s=3, model=model)
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": f"peek-{out}", "auto.offset.reset": "earliest"})
    c.subscribe([out])
    got = []
    while (m := c.poll(5)) is not None:
        got.append(Alarm.FromString(m.value()))
    c.close()
    assert sorted((a.source, a.onset_sample) for a in got) == [("detector", 61), ("pretrip", 61)]
