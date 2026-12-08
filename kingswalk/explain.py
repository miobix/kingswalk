"""LLM explanations of the specialist's fault, guarded for alarm floods: HIGH alarms ahead of MEDIUM on one bounded
queue, a fixed pool of workers, a token bucket in Redis shared by every replica, a circuit breaker and a timeout inside
the caller's deadline. Whatever cannot be explained in time is shed: the specialist's answer stands alone."""

import asyncio
import logging
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import redis
import redis.asyncio as aredis

from kingswalk import g1, metrics
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.triage_pb2 import TriageResult

log = logging.getLogger("kingswalk.explain")

RATE, BURST = 1.0, 4  # LLM answers per second (ARCHITECTURE §7); burst = vLLM max-num-seqs
QUEUE, WORKERS = 32, 4
TIMEOUT_S = 20.0
MARGIN_S = 1.0  # a shed answer must reach the caller before its deadline
BREAK_AFTER, BREAK_FOR_S = 5, 30.0
MAX_TOKENS = 300
BUCKET_KEY = "kingswalk:llm:bucket"
PROMPT = ("{process}\n\n{evidence}\n\nA fault classifier trained on simulated runs of this plant names IDV({f}): "
          "{desc}. Explain in at most four sentences which of the signals above fit that fault, and what an operator "
          "should check first. Do not name or suggest any other fault.")

# Redis TIME, so every replica refills the same bucket on one clock.
BUCKET_LUA = """
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1e6
local rate, burst = tonumber(ARGV[1]), tonumber(ARGV[2])
local s = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(s[1]) or burst
local ts = tonumber(s[2]) or now
tokens = math.min(burst, tokens + math.max(0, now - ts) * rate)
local wait = 0
if tokens >= 1 then tokens = tokens - 1 else wait = (1 - tokens) / rate end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', KEYS[1], 60)
return tostring(wait)
"""


def prompt(z: np.ndarray, anchor: int, fault: int) -> str:
    return PROMPT.format(process=g1.PROCESS, evidence=g1.evidence(z, anchor), f=fault,
                         desc=g1.FAULTS.get(fault, "Unknown"))


def others(text: str, fault: int) -> list[int]:
    """Faults other than the specialist's that the reply names."""
    return sorted({int(n) for n in re.findall(r"IDV\s*\(?\s*(\d+)", text)} - {fault})


def answer(r: TriageResult, path: str, text: str) -> TriageResult:
    out = TriageResult()
    out.CopyFrom(r)
    out.path, out.explanation = path, text
    return out


class Bucket:
    """Token bucket in Redis. Redis down fails open: the worker pool still bounds the load on vLLM."""

    def __init__(self, store: aredis.Redis, rate: float = RATE, burst: int = BURST, key: str = BUCKET_KEY):
        self.script, self.rate, self.burst, self.key = store.register_script(BUCKET_LUA), rate, burst, key
        self.down = False

    async def take(self) -> None:
        while True:
            try:
                wait = float(await self.script(keys=[self.key], args=[self.rate, self.burst]))
            except (redis.RedisError, OSError) as e:
                if not self.down:
                    log.warning("redis unavailable, LLM calls bounded by the workers only: %s", e)
                self.down = True
                return
            if self.down:
                log.info("redis back")
                self.down = False
            if wait <= 0:
                return
            await asyncio.sleep(wait)


class Breaker:
    """Opens after `after` failures in a row; after `for_s` lets one probe through, which closes or reopens it."""

    def __init__(self, after: int = BREAK_AFTER, for_s: float = BREAK_FOR_S, clock: Callable[[], float] = time.monotonic):
        self.after, self.for_s, self.clock = after, for_s, clock
        self.fails, self.opened, self.probing = 0, None, False

    def is_open(self) -> bool:
        return self.opened is not None and (self.probing or self.clock() - self.opened < self.for_s)

    def allow(self) -> bool:
        if self.is_open():
            return False
        if self.opened is not None:
            self.probing = True
        return True

    def record(self, ok: bool) -> None:
        self.probing = False
        if ok:
            self.fails, self.opened = 0, None
            return
        self.fails += 1
        if self.fails >= self.after or self.opened is not None:
            if self.opened is None:
                log.warning("circuit open after %d LLM failures", self.fails)
            self.opened = self.clock()


@dataclass
class Job:
    result: TriageResult
    text: str
    deadline: float
    future: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())

    def finish(self, r: TriageResult) -> None:
        if not self.future.done():
            self.future.set_result(r)


class Explainer:
    def __init__(self, ask: Callable[[str, float], str], bucket: Bucket | None = None, breaker: Breaker | None = None,
                 queue: int = QUEUE, workers: int = WORKERS):
        self.ask, self.bucket, self.breaker = ask, bucket, breaker or Breaker()
        self.size, self.n_workers = queue, workers
        self.high: deque[Job] = deque()
        self.medium: deque[Job] = deque()
        self.queued = asyncio.Semaphore(0)
        self.workers: list[asyncio.Task] = []
        self.counts = metrics.Counts("explain", "explained", "contradicted", "shed deadline", "shed circuit open",
                                     "shed queue full", "shed evicted")

    def shed(self, job: Job, reason: str) -> None:
        self.counts[f"shed {reason}"] += 1
        job.finish(answer(job.result, "shed", f"shed: {reason}; {job.result.explanation}"))

    async def explain(self, alarm: Alarm, r: TriageResult, z: np.ndarray, remaining_s: float | None) -> TriageResult:
        """An `llm` answer explaining r's fault, or a `shed` one, before remaining_s runs out."""
        loop = asyncio.get_running_loop()
        if not self.workers:
            self.workers = [asyncio.create_task(self.work()) for _ in range(self.n_workers)]
        job = Job(r, prompt(z, r.anchor_sample, r.fault_class), loop.time() + (remaining_s or 120.0) - MARGIN_S)
        high = alarm.priority == Alarm.PRIORITY_HIGH
        if self.breaker.is_open():
            self.shed(job, "circuit open")
        elif len(self.high) + len(self.medium) >= self.size:
            if high and self.medium:
                self.shed(self.medium.popleft(), "evicted")
                self.high.append(job)  # one out, one in: the semaphore count still matches
            else:
                self.shed(job, "queue full")
        else:
            (self.high if high else self.medium).append(job)
            self.queued.release()
        try:
            return await asyncio.wait_for(asyncio.shield(job.future), max(0.0, job.deadline - loop.time()))
        except TimeoutError:  # still queued or waiting for a token: answer before the caller's deadline
            self.shed(job, "deadline")
            return job.future.result()
        except asyncio.CancelledError:
            job.future.cancel()  # a worker skips it
            raise

    async def work(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await self.queued.acquire()
            job = (self.high or self.medium).popleft()
            if job.future.done():
                continue
            if self.breaker.is_open():  # drain at once, not one shared token per second
                self.shed(job, "circuit open")
                continue
            if self.bucket:
                await self.bucket.take()
            left = min(TIMEOUT_S, job.deadline - loop.time())
            if left < 1:
                self.shed(job, "deadline")
                continue
            if not self.breaker.allow():
                self.shed(job, "circuit open")
                continue
            try:
                text = await asyncio.wait_for(asyncio.to_thread(self.ask, job.text, left), left)
            except Exception as e:  # timeouts, HTTP and connection errors alike
                self.breaker.record(False)
                self.shed(job, f"llm error {type(e).__name__}")
                continue
            self.breaker.record(True)
            f = job.result.fault_class
            named = others(text, f)
            self.counts["explained"] += 1
            self.counts["contradicted"] += bool(named)
            flag = f"[names {', '.join(f'IDV({n})' for n in named)}, not the specialist's IDV({f})] " if named else ""
            job.finish(answer(job.result, "llm", flag + text.strip()))

    async def close(self) -> None:
        for t in self.workers:
            t.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)


def from_url(llm_url: str, redis_url: str) -> Explainer:
    store = aredis.Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
    return Explainer(lambda text, timeout: g1.ask(text, llm_url, MAX_TOKENS, timeout), Bucket(store))
