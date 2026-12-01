# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 6 on branch `unit-6-kafka` (Kafka and the sensor schema).

Built: a KRaft Kafka broker in the stack, the protobuf `SensorSample` schema with additive-only checks in CI, the
simulator publishing to `sensor.samples` (one process per plant, 1x to 100x), and a consumer group reading it back.
The branch also carries the held-out lock and the sealed split (testing runs 301-400). Before that, cycle 1: the
simulator, Rieth loader and fixed splits, the detection benchmark, the fault specialist, gate G1 (explanation claim)
and the held-out read.

**Next unit:** unit 7, the ingest consumer (samples into the Postgres event log, idempotently, with retry and dead-letter topics).
