"""Kafka transport for sensor samples: topic setup, producer, consumer group."""

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterable, Iterator

from confluent_kafka import Consumer, KafkaError
from confluent_kafka import Producer as KafkaProducer
from confluent_kafka.admin import AdminClient, NewTopic
from google.protobuf.json_format import MessageToDict

from kingswalk.v1.sensor_pb2 import SensorSample

TOPIC = "sensor.samples"
PARTITIONS = 12
RETENTION_MS = 7 * 24 * 3600 * 1000
TOPICS = {TOPIC: (PARTITIONS, RETENTION_MS), "alarms": (6, 30 * 24 * 3600 * 1000)}

Send = Callable[[bytes, bytes], None]


def encode(record: dict) -> bytes:
    return SensorSample(**record).SerializeToString()


def decode(value: bytes) -> SensorSample:
    return SensorSample.FromString(value)


def publish(records: Iterable[dict], send: Send) -> int:
    n = 0
    for r in records:
        send(r["plant_id"].encode(), encode(r))
        n += 1
    return n


def ensure_topic(bootstrap: str, topic: str = TOPIC, partitions: int | None = None,
                 retention_ms: int | None = None) -> None:
    """Creates the topic if absent and returns once the broker serves its metadata (a consumer subscribing earlier
    gets 'unknown topic'). Partitions and retention default to TOPICS, else those of sensor.samples."""
    default = TOPICS.get(topic, TOPICS[TOPIC])
    partitions, retention_ms = partitions or default[0], retention_ms or default[1]
    admin = AdminClient({"bootstrap.servers": bootstrap})
    new = NewTopic(topic, partitions, 1, config={"retention.ms": str(retention_ms)})
    try:
        admin.create_topics([new])[topic].result(30)
    except Exception as e:
        if e.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
            raise
    deadline = time.monotonic() + 30
    while True:
        t = admin.list_topics(topic, timeout=10).topics.get(topic)
        if t is not None and t.error is None and t.partitions or time.monotonic() > deadline:
            return
        time.sleep(0.2)


class Producer:
    """Idempotent producer: broker restarts are retried without duplicates or reordering."""

    def __init__(self, bootstrap: str, topic: str = TOPIC):
        self.topic = topic
        self._p = KafkaProducer({"bootstrap.servers": bootstrap, "enable.idempotence": True})
        self._errors: list[str] = []

    def _on_delivery(self, err, _msg) -> None:
        if err:
            self._errors.append(str(err))

    def send(self, key: bytes | None, value: bytes, topic: str | None = None, headers: dict | None = None) -> None:
        while True:
            try:
                self._p.produce(topic or self.topic, value, key, headers=headers, on_delivery=self._on_delivery)
                break
            except BufferError:
                self._p.poll(1)
        self._p.poll(0)

    def flush(self, timeout: float = 60) -> None:
        left = self._p.flush(timeout)
        errors, self._errors = self._errors, []
        if left or errors:
            raise RuntimeError(f"{left} undelivered, errors: {errors[:3]}")


def consume(bootstrap: str, group: str, max_messages: int = 0, idle_s: float = 10,
            topic: str = TOPIC) -> Iterator[tuple[int, SensorSample]]:
    """Yields (partition, sample). The offset is stored only after the caller has taken the message (at-least-once)."""
    c = Consumer({"bootstrap.servers": bootstrap, "group.id": group, "auto.offset.reset": "earliest",
                  "enable.auto.offset.store": False})
    c.subscribe([topic])
    n = 0
    try:
        while not max_messages or n < max_messages:
            msg = c.poll(idle_s)
            if msg is None:
                return
            if msg.error():
                raise RuntimeError(msg.error())
            yield msg.partition(), decode(msg.value())
            c.store_offsets(msg)
            n += 1
    finally:
        c.close()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.stream", description="Read sensor.samples as a consumer group.")
    p.add_argument("--bootstrap", default="127.0.0.1:19092")
    p.add_argument("--group", required=True)
    p.add_argument("--max", type=int, default=0, help="stop after N messages; 0 = until idle")
    p.add_argument("--idle", type=float, default=10, help="stop after this many seconds without a message")
    a = p.parse_args(argv)
    for part, s in consume(a.bootstrap, a.group, a.max, a.idle):
        sys.stdout.write(json.dumps({"partition": part, **MessageToDict(
            s, preserving_proto_field_name=True, always_print_fields_with_no_presence=True)}) + "\n")


if __name__ == "__main__":
    main()
