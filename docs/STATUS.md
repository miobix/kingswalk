# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 10 on branch `unit-10-floods` (floods).

Built: every unshelved alarm is triaged over gRPC, and with the local LLM configured each one also gets an
explanation of the specialist's fault. Under load HIGH alarms are explained first; what cannot be explained in time
is stored as shed with its reason, and the specialist's answer stands. A flood of 100 three-fault simulator plants
at 100x kept every target: HIGH answers 1.4 s p95, HIGH explanations 9.8 s p95, 11 MEDIUM explanations shed, none of
the 187 explanations naming another fault, nothing lost. Streams end when their plant goes silent. Before that: unit
9's triage contract, unit 8's streaming alarms, unit 7's event log and ingest, unit 6's Kafka and schemas, and cycle 1
(simulator, Rieth loader and splits, detection benchmark, fault specialist, gate G1, held-out read).

**Next unit:** unit 11, load test (throughput, lag and latency percentiles at 10x and 100x; the knee and its cause).
