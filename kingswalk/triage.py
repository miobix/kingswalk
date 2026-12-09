"""Alarm triage over gRPC: the triage service labels each alarm with the specialist as the window after its anchor
fills (Follow) or on a window the caller sends (Assess), and with an LLM configured adds one explanation of that
label (or a shed answer under load); the dispatcher follows every unshelved alarm on the alarms topic with a deadline
and stores each result in Postgres."""

import argparse
import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path

import grpc
import numpy as np
import psycopg
from confluent_kafka import Consumer, KafkaException, TopicPartition
from google.protobuf.message import DecodeError

from kingswalk import alarms, db, explain, metrics, sim, specialist, stream
from kingswalk.alarms import TOPIC as ALARMS
from kingswalk.detect import CONSECUTIVE
from kingswalk.v1 import triage_pb2_grpc
from kingswalk.v1.alarm_pb2 import Alarm
from kingswalk.v1.triage_pb2 import AssessResponse, FollowRequest, FollowResponse, TriageResult

log = logging.getLogger("kingswalk.triage")

PORT = 50051
# Clients reconnect this often and so re-resolve and see pods added since; open streams finish (no grace limit).
MAX_CONNECTION_AGE_MS = 30_000
POLL_S = 1.0  # ponytail: Follow polls event_log; LISTEN/NOTIFY if the poll load shows up in unit 11
GROUP = "triage-dispatch"
IDLE_SAMPLES = 10
HEARTBEATS = {"serve": Path("/tmp/triage.alive"), "dispatch": Path("/tmp/dispatch.alive")}
DB_DOWN = (psycopg.OperationalError, psycopg.InterfaceError)
STORE = ("INSERT INTO triage (alarm_id, path, window_samples, fault_class, confidence, explanation, anchor_sample, "
         "window_end_sample, config) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING")
STORE_SHADOW = STORE.replace("INTO triage ", "INTO triage_shadow ")


def result(alarm: Alarm, model: specialist.Exported, x: np.ndarray, anchor: int) -> TriageResult:
    f, p, w = model.label(x)
    note = f" (anchored at the run's detector alarm, onset {anchor})" if anchor != alarm.onset_sample else ""
    text = (f"specialist: IDV({f}) with p {p:.2f} on {w} samples from sample {anchor}{note}" if w
            else f"specialist: {len(x)} samples is shorter than the smallest trained window {model.ws[0]}")
    return TriageResult(alarm_id=alarm.alarm_id, fault_class=f, confidence=p, explanation=text, path="specialist",
                        window_samples=w, window_end_sample=anchor + w - 1 if w else 0, anchor_sample=anchor)


class Servicer(triage_pb2_grpc.TriageServiceServicer):
    def __init__(self, model: specialist.Exported, url: str | None = None, explainer: explain.Explainer | None = None):
        self.model, self.url, self.explainer = model, url, explainer
        self.config = f"{os.environ.get('KINGSWALK_BUILD') or 'dev'}/{model.sha256[:12]}"
        self.conn: psycopg.AsyncConnection | None = None
        self.counts = metrics.Counts("triage", "assessed", "followed", "results", "cancelled", "idle")

    async def _query(self, sql: str, args: tuple) -> list[tuple]:
        """Retries while Postgres is down; the caller's deadline bounds the wait."""
        while True:
            try:
                if self.conn is None or self.conn.closed:
                    self.conn = await psycopg.AsyncConnection.connect(self.url or db.database_url(), autocommit=True,
                                                                      connect_timeout=5)
                return await (await self.conn.execute(sql, args)).fetchall()
            except DB_DOWN as e:
                log.warning("database unavailable: %s", str(e).splitlines()[0])
                self.conn = None
                await asyncio.sleep(POLL_S)

    async def anchor(self, a: Alarm) -> int:
        """A pre-trip alarm is labelled from the same run's latest detector alarm, the anchor the specialist was
        trained on: as the detector stamped it, else from the alarm table (detector restarted); else its own onset."""
        if a.source != "pretrip":
            return a.onset_sample
        if a.detector_onset_sample:
            return a.detector_onset_sample
        rows = await self._query("SELECT max(onset_sample) FROM alarm WHERE plant_id = %s AND run_id = %s "
                                 "AND source = 'detector' AND onset_sample <= %s", (a.plant_id, a.run_id, a.onset_sample))
        return rows[0][0] or a.onset_sample

    def stamp(self, r: TriageResult) -> TriageResult:
        r.config = self.config
        return r

    async def raised_at(self, a: Alarm) -> float:
        """When the alarm's raising sample was stored (epoch s); now if it is not stored yet."""
        rows = await self._query("SELECT extract(epoch FROM ingested_at)::float8 FROM event_log WHERE plant_id = %s "
                                 "AND run_id = %s AND sample = %s", (a.plant_id, a.run_id, a.raised_sample))
        return rows[0][0] if rows else time.time()

    def send(self, a: Alarm, r: TriageResult, complete: float, raised: float) -> FollowResponse:
        """The answer stamped, with its latency from when it was first possible (the scorer's clock): its window's last
        sample stored, or the alarm's raising sample stored if later (a pre-trip alarm anchored on an earlier window)."""
        priority = Alarm.Priority.Name(a.priority).removeprefix("PRIORITY_").lower()
        metrics.TRIAGE_LATENCY.labels(priority, r.path).observe(max(0.0, time.time() - max(complete, raised)))
        return FollowResponse(result=self.stamp(r))

    async def Assess(self, request, context):
        self.counts["assessed"] += 1
        x = np.array([[*s.xmeas, *s.xmv] for s in request.window]).reshape(-1, 52)
        return AssessResponse(result=self.stamp(result(request.alarm, self.model, x, request.alarm.onset_sample)))

    async def Follow(self, request, context):
        """A result per trained window; with an explainer, one `llm` or `shed` answer after the first of them."""
        a = request.alarm
        self.counts["followed"] += 1
        loop = asyncio.get_running_loop()
        explaining: asyncio.Task | None = None
        sent = False
        try:
            start = await self.anchor(a)
            raised = await self.raised_at(a)
            rows: list[list[float]] = []
            stored: list[float] = []  # each row's ingested_at, epoch s
            first = 0.0  # the explained window's completion
            grew = loop.time()
            for w in self.model.ws:
                while len(rows) < w:
                    got = await self._query(
                        "SELECT sample, xmeas || xmv, extract(epoch FROM ingested_at)::float8 FROM event_log "
                        "WHERE plant_id = %s AND run_id = %s AND sample >= %s AND sample < %s ORDER BY sample",
                        (a.plant_id, a.run_id, start + len(rows), start + w))
                    for n, x, t in got:
                        if n != start + len(rows):
                            break  # a gap: wait for the missing sample
                        rows.append(x)
                        stored.append(t)
                        grew = loop.time()
                    if explaining and explaining.done() and not sent:
                        sent = True
                        yield self.send(a, explaining.result(), first, raised)
                    if len(rows) < w:
                        if request.idle_s and loop.time() - grew > request.idle_s:
                            self.counts["idle"] += 1  # the run ended or its producer died
                            break
                        await asyncio.sleep(POLL_S)
                if len(rows) < w:
                    break
                r = result(a, self.model, np.array(rows), start)
                self.counts["results"] += 1
                yield self.send(a, r, stored[w - 1], raised)
                if self.explainer and explaining is None and r.window_samples:
                    z = (np.array(rows[:r.window_samples]) - self.model.mu) / self.model.sd
                    first = stored[r.window_samples - 1]
                    explaining = asyncio.create_task(self.explainer.explain(a, r, z, context.time_remaining()))
            if explaining and not sent:
                yield self.send(a, await explaining, first, raised)
        except asyncio.CancelledError:
            self.counts["cancelled"] += 1  # deadline passed or the caller went away
            if explaining:
                explaining.cancel()
            raise


async def serve(port: int = PORT, model: specialist.Exported | None = None, url: str | None = None,
                ready: asyncio.Future | None = None, stop: asyncio.Event | None = None,
                heartbeat: Path | None = None, explainer: explain.Explainer | None = None) -> Servicer:
    """Serves until stop is set; ready gets (servicer, bound port) once listening (port 0 picks one)."""
    await asyncio.to_thread(lambda: db.connect(url).close())  # schema
    s = Servicer(model or specialist.Exported.load(), url, explainer)
    server = grpc.aio.server(options=[("grpc.max_connection_age_ms", MAX_CONNECTION_AGE_MS)])
    triage_pb2_grpc.add_TriageServiceServicer_to_server(s, server)
    bound = server.add_insecure_port(f"0.0.0.0:{port}")
    await server.start()
    log.info("serving on %d", bound)
    if ready:
        ready.set_result((s, bound))
    stop = stop or asyncio.Event()
    last = time.monotonic()
    while not stop.is_set():
        if heartbeat:
            heartbeat.touch()
        if time.monotonic() - last > 60:
            log.info("counts %s%s", s.counts, f", explain {dict(explainer.counts)}" if explainer else "")
            last = time.monotonic()
        try:
            await asyncio.wait_for(stop.wait(), 5)
        except TimeoutError:
            pass
    await server.stop(5)
    if explainer:
        await explainer.close()
    if s.conn is not None:
        await s.conn.close()
    log.info("stopped, counts %s%s", s.counts, f", explain {dict(explainer.counts)}" if explainer else "")
    return s


def commit_points(seen: dict[int, int], inflight: dict[int, set[int]]) -> dict[int, int]:
    """Offset to commit per partition: the oldest alarm still followed, else one past the last one seen."""
    return {p: min(inflight[p]) if inflight.get(p) else last + 1 for p, last in seen.items()}


class Dispatcher:
    def __init__(self, bootstrap: str, target: str, deadline_s: float, url: str | None = None, topic: str = ALARMS,
                 group: str = GROUP, stream_idle_s: float = 0, shadow_target: str | None = None):
        self.bootstrap, self.target, self.deadline_s, self.url = bootstrap, target, deadline_s, url
        self.shadow_target, self.shadow_stub = shadow_target, None
        self.stream_idle_s = stream_idle_s
        self.topic, self.group = topic, group
        self.seen: dict[int, int] = {}
        self.inflight: dict[int, set[int]] = {}
        self.tasks: set[asyncio.Task] = set()
        self.conn: psycopg.AsyncConnection | None = None
        self.counts = metrics.Counts("dispatch", "followed", "stored", "shelved", "deadline", "failed", "skipped",
                                     "shadow_stored", "shadow_failed")

    async def store(self, r: TriageResult, shadow: bool = False) -> None:
        while True:
            try:
                if self.conn is None or self.conn.closed:
                    self.conn = await psycopg.AsyncConnection.connect(self.url or db.database_url(), autocommit=True,
                                                                      connect_timeout=5)
                await self.conn.execute(STORE_SHADOW if shadow else STORE, (
                    r.alarm_id, r.path, r.window_samples, r.fault_class, r.confidence, r.explanation, r.anchor_sample,
                    r.window_end_sample, r.config))
                self.counts["shadow_stored" if shadow else "stored"] += 1
                return
            except DB_DOWN as e:
                log.warning("database unavailable, retrying: %s", str(e).splitlines()[0])
                self.conn = None
                await asyncio.sleep(2)

    async def follow(self, stub, a: Alarm, part: int, offset: int) -> None:
        try:
            # wait_for_ready: a triage service that is down or restarting is waited for, within the same deadline
            async for resp in stub.Follow(FollowRequest(alarm=a, idle_s=self.stream_idle_s), timeout=self.deadline_s,
                                          wait_for_ready=True):
                await self.store(resp.result)
        except grpc.aio.AioRpcError as e:
            if e.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
                self.counts["deadline"] += 1
                log.warning("deadline exceeded for %s after %.0f s, not retried", a.alarm_id, self.deadline_s)
            else:
                self.counts["failed"] += 1
                log.warning("triage failed for %s: %s %s", a.alarm_id, e.code().name, e.details())
        finally:
            self.inflight.get(part, set()).discard(offset)

    async def shadow(self, a: Alarm) -> None:
        """The same alarm on the build under test, rows to triage_shadow; not waited for and outside the commit rule
        (a restart loses the shadow's open streams). A failed stream leaves a `failed` row naming the gRPC status."""
        try:
            async for resp in self.shadow_stub.Follow(FollowRequest(alarm=a, idle_s=self.stream_idle_s),
                                                      timeout=self.deadline_s):
                await self.store(resp.result, shadow=True)
        except grpc.aio.AioRpcError as e:
            self.counts["shadow_failed"] += 1
            await self.store(TriageResult(alarm_id=a.alarm_id, path="failed", explanation=e.code().name), shadow=True)

    def start(self, stub, m) -> None:
        part, offset = m.partition(), m.offset()
        self.seen[part] = max(offset, self.seen.get(part, -1))
        try:
            a = Alarm.FromString(m.value())
        except DecodeError as e:  # the projection dead-letters the same message
            self.counts["skipped"] += 1
            log.warning("skipped: %s", e)
            return
        if a.shelved:
            self.counts["shelved"] += 1
            return
        self.counts["followed"] += 1
        self.inflight.setdefault(part, set()).add(offset)
        for coro in [self.follow(stub, a, part, offset)] + ([self.shadow(a)] if self.shadow_stub else []):
            t = asyncio.create_task(coro)
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)

    def revoked(self, parts) -> None:
        for tp in parts:  # another member re-follows them; rows written meanwhile are idempotent
            self.seen.pop(tp.partition, None)
            self.inflight.pop(tp.partition, None)

    async def run(self, idle_s: float = 0, stop: Callable[[], bool] = lambda: False,
                  heartbeat: Path | None = None) -> dict:
        """Consumes until stop() or, if idle_s > 0, until nothing arrived for idle_s and no alarm is followed.
        Offsets of alarms still followed are not committed, so a restart follows them again."""
        stream.ensure_topic(self.bootstrap, self.topic)
        await asyncio.to_thread(lambda: db.connect(self.url).close())  # schema
        c = Consumer({"bootstrap.servers": self.bootstrap, "group.id": self.group, "auto.offset.reset": "earliest",
                      "enable.auto.commit": False})
        c.subscribe([self.topic], on_revoke=lambda _c, parts: self.revoked(parts))
        committed: dict[int, int] = {}
        last = report = time.monotonic()
        # A shadow that comes and goes: reconnect within 5 s of it appearing rather than gRPC's default 2 min backoff.
        shadow = (grpc.aio.insecure_channel(self.shadow_target, options=[("grpc.max_reconnect_backoff_ms", 5000)])
                  if self.shadow_target else None)
        self.shadow_stub = shadow and triage_pb2_grpc.TriageServiceStub(shadow)
        async with grpc.aio.insecure_channel(self.target, options=[("grpc.lb_policy_name", "round_robin")]) as channel:
            stub = triage_pb2_grpc.TriageServiceStub(channel)
            try:
                while not stop():
                    if heartbeat:
                        heartbeat.touch()
                    if time.monotonic() - report > 60:
                        log.info("counts %s, following %d", self.counts, len(self.tasks))
                        report = time.monotonic()
                    msgs = await asyncio.to_thread(c.consume, 500, 1.0)
                    for m in msgs:
                        if m.error():
                            raise KafkaException(m.error())
                        self.start(stub, m)
                    if msgs:
                        last = time.monotonic()
                    elif idle_s and not self.tasks and time.monotonic() - last > idle_s:
                        break
                    due = {p: o for p, o in commit_points(self.seen, self.inflight).items() if committed.get(p) != o}
                    if due:
                        try:
                            await asyncio.to_thread(c.commit, offsets=[TopicPartition(self.topic, p, o)
                                                                       for p, o in due.items()], asynchronous=False)
                            committed |= due
                        except KafkaException as e:
                            log.warning("offset commit failed, alarms will be followed again: %s", e)
            finally:
                for t in list(self.tasks):
                    t.cancel()
                await asyncio.gather(*self.tasks, return_exceptions=True)
                await asyncio.to_thread(c.close)
                if shadow:
                    await shadow.close()
                if self.conn is not None:
                    await self.conn.close()
        log.info("stopped, counts %s", self.counts)
        return self.counts


def follow_deadline_s(speed: float) -> float:
    """Wall time for the largest window plus the raising run to land, at the given pace (times real time)."""
    return (max(specialist.evalset.W_GRID) + 2 * CONSECUTIVE) * sim.SAMPLE_S / speed


def follow_idle_s(speed: float) -> float:
    """Wall time without a new sample after which a stream ends: IDLE_SAMPLES of plant time at the given pace."""
    return IDLE_SAMPLES * sim.SAMPLE_S / speed


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.triage", description=__doc__)
    p.add_argument("command", choices=["serve", "dispatch"])
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--target", default=f"127.0.0.1:{PORT}", help="dispatch: the triage service")
    p.add_argument("--speed", type=float, default=1, help="dispatch: plant pace in times real time, sets the deadline")
    p.add_argument("--deadline", type=float, help="dispatch: Follow deadline in seconds (default from --speed)")
    p.add_argument("--shadow-target", default=os.environ.get("KINGSWALK_SHADOW_TARGET") or None,
                   help="dispatch: also follow every alarm on this service, rows to triage_shadow")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    metrics.serve()

    async def go():
        stopping = asyncio.Event()
        try:
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
        except NotImplementedError:  # Windows: Ctrl+C still stops it
            pass
        if a.command == "serve":
            llm = os.environ.get("LLM_URL") if os.environ.get("KINGSWALK_ROLE") != "shadow" else None
            await serve(a.port, stop=stopping, heartbeat=HEARTBEATS["serve"],
                        explainer=explain.from_url(llm, alarms.redis_url()) if llm else None)
        else:
            await Dispatcher(a.bootstrap, a.target, a.deadline or follow_deadline_s(a.speed),
                             stream_idle_s=follow_idle_s(a.speed), shadow_target=a.shadow_target).run(stop=stopping.is_set,
                                                                       heartbeat=HEARTBEATS["dispatch"])

    run_async(go())


def run_async(coro):
    """psycopg's async connections cannot run on Windows' default (proactor) event loop."""
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)


if __name__ == "__main__":
    main()
