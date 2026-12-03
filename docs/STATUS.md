# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 9 on branch `unit-9-triage` (gRPC triage contract).

Built: every unshelved alarm is triaged over gRPC. The `triage-dispatch` service follows each alarm with a deadline;
the `triage` service names the fault with the specialist at 30 min, 1 h and 2 h after the alarm (pre-trip alarms on
the run's detector-alarm window) and the results land in Postgres. On the Rieth tune half replayed live at 100x the
labels equal batch on all 340 runs (91.8% / 96.5% / 97.9%) and arrive within about a second. Before that: unit 8's
streaming alarms, unit 7's event log and ingest, unit 6's Kafka and schemas, and cycle 1 (simulator, Rieth loader
and splits, detection benchmark, fault specialist, gate G1, held-out read).

**Next unit:** unit 10, floods (several faults at once; triage under load).
