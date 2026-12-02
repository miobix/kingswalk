# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 8 on branch `unit-8-alarms` (streaming detection and alarms).

Built: the `detector` service runs the fused detector on every plant's samples and raises MEDIUM alarms, plus HIGH
pre-trip alarms when a shutdown variable covers 45% of its margin to its limit (tuned and confirmed on the simulator
faults that trip). Repeats are raised once, even across a restart (Redis); plants can be shelved; the
`alarm-projection` service stores alarms in Postgres. Before that: unit 7's event log and ingest service, unit 6's
Kafka broker and protobuf schema, and cycle 1 (simulator, Rieth loader and splits, detection benchmark, fault
specialist, gate G1, held-out read).

**Next unit:** unit 9, the gRPC triage contract (the detector asks a triage service about each alarm, with a deadline).
