import subprocess
import sys
from pathlib import Path

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

from kingswalk import stream
from kingswalk.v1 import sensor_pb2
from kingswalk.v1.sensor_pb2 import SensorSample
from conftest import BOOTSTRAP, record

ROOT = Path(__file__).resolve().parent.parent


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
    protoc = [sys.executable, "-m", "grpc_tools.protoc", "-I", str(ROOT / "proto"), f"--python_out={tmp_path}",
              f"--pyi_out={tmp_path}"]
    subprocess.run([*protoc, "kingswalk/v1/sensor.proto", "kingswalk/v1/alarm.proto"], check=True, cwd=ROOT)
    subprocess.run([*protoc, f"--grpc_python_out={tmp_path}", "kingswalk/v1/triage.proto"], check=True, cwd=ROOT)
    for name in ("sensor_pb2.py", "sensor_pb2.pyi", "alarm_pb2.py", "alarm_pb2.pyi", "triage_pb2.py", "triage_pb2.pyi",
                 "triage_pb2_grpc.py"):
        fresh = (tmp_path / "kingswalk/v1" / name).read_text()
        assert fresh == (ROOT / "kingswalk/v1" / name).read_text(), f"regenerate {name} (see README)"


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
