import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from confluent_kafka.admin import AdminClient
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

from kingswalk import stream
from kingswalk.v1 import sensor_pb2
from kingswalk.v1.sensor_pb2 import SensorSample

ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = os.getenv("KINGSWALK_KAFKA", "127.0.0.1:19092")


def record(plant="p1", sample=1, faults=()):
    return {"plant_id": plant, "run_id": "r1", "sample": sample, "time_ms": sample * 180_000,
            "xmeas": [0.1 * i + sample for i in range(41)], "xmv": [-1.5 * i for i in range(11)],
            "active_faults": list(faults)}


def test_round_trip_is_exact():
    r = record(sample=7, faults=[4, 11])
    s = stream.decode(stream.encode(r))
    assert list(s.xmeas) == r["xmeas"] and list(s.xmv) == r["xmv"]
    assert (s.plant_id, s.run_id, s.sample, s.time_ms, list(s.active_faults)) == ("p1", "r1", 7, 1_260_000, [4, 11])


def test_publish_keys_by_plant():
    sent = []
    n = stream.publish([record("p1"), record("p2"), record("p1", 2)], lambda k, v: sent.append((k, v)))
    assert n == 3 and [k for k, _ in sent] == [b"p1", b"p2", b"p1"]


def next_version():
    """SensorSample with field 8 added, as a later producer would have it."""
    fd = descriptor_pb2.FileDescriptorProto.FromString(sensor_pb2.DESCRIPTOR.serialized_pb)
    fd.name, fd.package = "next/sensor.proto", "kingswalk.next"
    fd.message_type[0].field.add(name="quality", number=8, type=descriptor_pb2.FieldDescriptorProto.TYPE_DOUBLE,
                                 label=descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL)
    pool = descriptor_pool.DescriptorPool()
    pool.Add(fd)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName("kingswalk.next.SensorSample"))


def test_old_consumer_reads_new_producer():
    New = next_version()
    r = record(sample=3, faults=[6])
    old = stream.decode(New(**r, quality=0.5).SerializeToString())
    assert New.FromString(old.SerializeToString()).quality == 0.5  # an old relay passes the new field on
    old.DiscardUnknownFields()
    assert old == SensorSample(**r)


def test_new_consumer_reads_old_producer():
    New = next_version()
    n = New.FromString(stream.encode(record(sample=3)))
    assert n.sample == 3 and n.quality == 0.0


def test_generated_code_matches_proto(tmp_path):
    subprocess.run([sys.executable, "-m", "grpc_tools.protoc", "-I", str(ROOT / "proto"), f"--python_out={tmp_path}",
                    f"--pyi_out={tmp_path}", "kingswalk/v1/sensor.proto"], check=True, cwd=ROOT)
    for name in ("sensor_pb2.py", "sensor_pb2.pyi"):
        fresh = (tmp_path / "kingswalk/v1" / name).read_text()
        assert fresh == (ROOT / "kingswalk/v1" / name).read_text(), f"regenerate {name} (see README)"


@pytest.fixture
def topic():
    try:
        AdminClient({"bootstrap.servers": BOOTSTRAP}).list_topics(timeout=3)
    except Exception:
        if os.getenv("CI"):
            pytest.fail(f"no Kafka at {BOOTSTRAP} in CI")
        pytest.skip(f"no Kafka at {BOOTSTRAP}")
    name = f"test.samples.{uuid4().hex[:8]}"
    stream.ensure_topic(BOOTSTRAP, name)
    stream.ensure_topic(BOOTSTRAP, name)  # second call is a no-op
    yield name
    AdminClient({"bootstrap.servers": BOOTSTRAP}).delete_topics([name])


def test_broker_orders_per_plant_and_groups_keep_offsets(topic):
    p = stream.Producer(BOOTSTRAP, topic)
    plants = ["p1", "p2", "p3"]
    assert stream.publish((record(pl, i) for i in range(1, 31) for pl in plants), p.send) == 90
    p.flush()

    got = list(stream.consume(BOOTSTRAP, "g1", idle_s=5, topic=topic))
    assert len(got) == 90
    for pl in plants:
        mine = [(part, s.sample) for part, s in got if s.plant_id == pl]
        assert [n for _, n in mine] == list(range(1, 31))
        assert len({part for part, _ in mine}) == 1

    assert len(list(stream.consume(BOOTSTRAP, "g2", idle_s=5, topic=topic))) == 90
    assert list(stream.consume(BOOTSTRAP, "g1", idle_s=5, topic=topic)) == []
