import asyncio
import os
import threading
import time
from uuid import uuid4

import grpc
import numpy as np
import pytest
import redis.asyncio as aredis

from kingswalk import explain, triage
from kingswalk.v1 import triage_pb2_grpc
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.triage_pb2 import FollowRequest, TriageResult
from test_triage import alarm, put, raw, served

REDIS = os.getenv("KINGSWALK_REDIS", "redis://127.0.0.1:6380/0")
Z = np.zeros((10, 52))


def spec(alarm_id: str, fault: int = 4) -> TriageResult:
    return TriageResult(alarm_id=alarm_id, fault_class=fault, confidence=0.9, explanation="specialist: x",
                        path="specialist", window_samples=10, window_end_sample=19, anchor_sample=10)


def pri(a: Alarm, high: bool) -> Alarm:
    a.priority = Alarm.PRIORITY_HIGH if high else Alarm.PRIORITY_MEDIUM
    return a


def test_breaker_opens_after_failures_probes_once_then_closes_or_reopens():
    now = [0.0]
    b = explain.Breaker(after=3, for_s=10, clock=lambda: now[0])
    for _ in range(2):
        assert b.allow()
        b.record(False)
    assert b.allow()
    b.record(False)
    assert b.is_open() and not b.allow()
    now[0] = 11
    assert b.allow() and not b.allow()  # one probe only
    b.record(False)  # failed probe reopens at once
    assert not b.allow()
    now[0] = 22
    assert b.allow()
    b.record(True)
    assert b.allow() and b.allow() and b.fails == 0


def test_high_goes_first_evicts_medium_and_a_full_queue_sheds(monkeypatch):
    gate = threading.Event()
    order = []
    monkeypatch.setattr(explain, "prompt", lambda z, anchor, fault: f"job{anchor}")

    def ask(text, timeout):
        order.append(text)
        gate.wait(5)
        return "fits"

    async def go():
        e = explain.Explainer(ask, queue=2, workers=1)
        calls = []
        for i, high in [(1, False), (2, False), (3, False), (4, False), (5, True)]:
            r = spec(f"a{i}")
            r.anchor_sample = i
            calls.append(asyncio.create_task(e.explain(pri(alarm(i), high), r, Z, 30)))
            await asyncio.sleep(0.05)  # job 1 is with the worker before the rest queue
        gate.set()
        out = await asyncio.gather(*calls)
        await e.close()
        return out, e.counts

    out, counts = asyncio.run(go())
    assert [r.path for r in out] == ["llm", "shed", "llm", "shed", "llm"]
    assert out[1].explanation.startswith("shed: evicted") and out[3].explanation.startswith("shed: queue full")
    assert order == ["job1", "job5", "job3"]
    assert counts["explained"] == 3 and counts["shed evicted"] == 1 and counts["shed queue full"] == 1


def test_the_llm_never_changes_the_fault_and_other_faults_are_flagged():
    replies = iter(["Reactor temperature rises, which fits IDV(4).", "This looks more like IDV(14) or IDV 6."])

    async def go():
        e = explain.Explainer(lambda text, timeout: next(replies), workers=1)
        out = [await e.explain(pri(alarm(i), False), spec(f"a{i}"), Z, 30) for i in (1, 2)]
        await e.close()
        return out, e.counts

    (ok, bad), counts = asyncio.run(go())
    assert ok.fault_class == bad.fault_class == 4 and ok.path == bad.path == "llm"
    assert ok.explanation == "Reactor temperature rises, which fits IDV(4)."
    assert bad.explanation.startswith("[names IDV(6), IDV(14), not the specialist's IDV(4)] ")
    assert counts["contradicted"] == 1
    p = explain.prompt(Z, 10, 4)
    assert "IDV(4): Reactor cooling water inlet temperature: step" in p and "IDV(14)" not in p


def test_llm_errors_shed_and_open_the_circuit():
    def ask(text, timeout):
        raise ConnectionError("vllm down")

    async def go():
        e = explain.Explainer(ask, breaker=explain.Breaker(after=2, for_s=60), workers=1)
        out = [await e.explain(pri(alarm(i), True), spec(f"a{i}"), Z, 30) for i in range(3)]
        await e.close()
        return out

    out = asyncio.run(go())
    assert [r.path for r in out] == ["shed"] * 3 and all(r.fault_class == 4 for r in out)
    assert [r.explanation.split(";")[0] for r in out] == [
        "shed: llm error ConnectionError", "shed: llm error ConnectionError", "shed: circuit open"]


def test_a_call_that_would_outlive_the_deadline_is_shed_not_made():
    calls = []

    async def go():
        e = explain.Explainer(lambda text, timeout: calls.append(timeout) or "late", workers=1)
        r = await e.explain(pri(alarm(), True), spec("a"), Z, 1.5)  # 1.5 s left minus the 1 s margin
        await e.close()
        return r

    assert asyncio.run(go()).explanation.startswith("shed: deadline") and calls == []


def test_a_job_still_queued_at_its_deadline_is_shed_before_it():
    gate = threading.Event()

    def ask(text, timeout):
        gate.wait(5)
        return "fits"

    async def go():
        e = explain.Explainer(ask, workers=1)
        busy = asyncio.create_task(e.explain(pri(alarm(1), True), spec("a1"), Z, 30))
        await asyncio.sleep(0.05)  # the only worker is stuck on a1
        t = time.monotonic()
        try:
            r = await asyncio.wait_for(e.explain(pri(alarm(2), True), spec("a2"), Z, 2.0), 3)  # 1 s after the margin
        finally:
            gate.set()
        took = time.monotonic() - t
        await busy
        await e.close()
        return r, took

    r, took = asyncio.run(go())
    assert r.explanation.startswith("shed: deadline") and 0.8 < took < 1.5


def test_an_open_circuit_drains_the_queue_without_waiting_for_tokens():
    class SlowBucket:
        async def take(self):
            await asyncio.sleep(0.5)  # one shared token every 0.5 s

    def ask(text, timeout):
        raise ConnectionError("vllm at 0")

    async def go():
        e = explain.Explainer(ask, bucket=SlowBucket(), breaker=explain.Breaker(after=1, for_s=60), workers=1)
        t = time.monotonic()
        out = await asyncio.gather(*[e.explain(pri(alarm(i), True), spec(f"a{i}"), Z, 30) for i in range(5)])
        took = time.monotonic() - t
        await e.close()
        return out, took

    out, took = asyncio.run(go())
    assert [r.explanation.split(";")[0] for r in out] == ["shed: llm error ConnectionError"] + ["shed: circuit open"] * 4
    assert took < 1.0  # one token, not five


def test_bucket_paces_calls_in_redis_and_fails_open_without_it():
    async def go():
        store = aredis.Redis.from_url(REDIS, socket_timeout=0.5)
        try:
            await store.ping()
        except Exception:
            if os.getenv("CI"):
                pytest.fail(f"no Redis at {REDIS} in CI")
            pytest.skip(f"no Redis at {REDIS}")
        key = f"test:bucket:{uuid4().hex[:8]}"
        b = explain.Bucket(store, rate=5, burst=2, key=key)
        t0 = time.monotonic()
        for _ in range(4):
            await b.take()
        paced = time.monotonic() - t0
        await store.delete(key)
        await store.aclose()
        down = explain.Bucket(aredis.Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2), key=key)
        t0 = time.monotonic()
        await down.take()
        return paced, time.monotonic() - t0, down.down

    paced, open_s, was_down = asyncio.run(go())
    assert 0.3 <= paced < 1.0  # burst 2 free, then 2 more at 5/s
    assert open_s < 1.0 and was_down


def test_follow_adds_one_explanation_after_the_first_window_and_ends_on_silence(db_url):
    async def go():
        e = explain.Explainer(lambda text, timeout: "Signal 4 is high, which fits IDV(4).", workers=1)
        s, port, stop, task = await served(db_url)
        s.explainer = e
        put(db_url, raw(4, 3), 5)  # W 2 and 3 can be answered; W 5 never fills
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as ch:
            stub = triage_pb2_grpc.TriageServiceStub(ch)
            t0 = asyncio.get_running_loop().time()
            got = [m.result async for m in stub.Follow(FollowRequest(alarm=alarm(), idle_s=2), timeout=30)]
            took = asyncio.get_running_loop().time() - t0
        stop.set()
        await task
        await e.close()
        return got, took, s.counts | dict(e.counts)

    got, took, counts = triage.run_async(go())
    assert counts["explained"] == 1  # one LLM call per alarm, however many windows follow
    assert sorted((r.path, r.window_samples) for r in got) == [("llm", 2), ("specialist", 2), ("specialist", 3)]
    assert all(r.fault_class == 4 for r in got)
    assert took < 10 and counts["idle"] == 1 and counts["cancelled"] == 0
