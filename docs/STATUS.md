# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 11 on branch `unit-11-load` (load test).

Built: a load test that replays simulator plants at a fixed pace and measures the whole stack. On this machine
everything up to 1,500 plants at 100x (833 samples/s) meets the targets with nothing lost: ingest lag p99 under 1 s,
detection to alarm p95 1.5 s at 1,000 plants. At 2,000 plants (1,111 samples/s) the single detector process hits one
core and alarms fall 48 s behind (p95): the knee, and the next thing to scale. Targets kept; the 10 s HIGH triage
target is timed from the window complete. Before that: unit 10's floods (LLM explanations under load), unit 9's
triage contract, unit 8's streaming alarms, unit 7's ingest, unit 6's Kafka and schemas, and cycle 1 (simulator,
Rieth loader and splits, detection benchmark, fault specialist, gate G1, held-out read).

**Next unit:** cycle 2 end (held-out flood replay, hardening pass, doc roll-up).
