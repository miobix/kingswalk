# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 7 on branch `unit-7-event-log` (event log and reliable consumption).

Built: the `ingest` service stores every sensor sample in the Postgres event log exactly once (duplicates and
redelivery change nothing), routes rows Postgres refuses through three retry topics with backoff to a dead-letter
topic, sends undecodable or invalid messages straight there, waits out database outages without losing anything, and
`kingswalk.ingest replay` sends dead-lettered messages back after a fix. Before that: unit 6's Kafka broker and
protobuf schema, and cycle 1 (simulator, Rieth loader and splits, detection benchmark, fault specialist, gate G1,
held-out read).

**Next unit:** unit 8, streaming detection and alarms (the detector consumes samples and emits `Alarm` events).
