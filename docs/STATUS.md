# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** cycle 2 close on branch `cycle-2-end` (held-out read, hardening pass, doc roll-up).

Built in cycle 2 (Compose): Kafka and the sensor schema, the event log with ingest and replay, streaming detection
and alarms, gRPC triage with the specialist, LLM explanations under load with HIGH alarms first, and a load test. On
the held-out split, streamed live, the classifier's answers equal its offline answers on all 1,690 cases and nothing
is lost. Capacity on this machine is 833 samples/s; above about 1,100/s the single detector falls behind, which is
also why the held-out read (1,167 samples/s) missed the HIGH triage target. Before that, cycle 1: simulator, Rieth
loader and splits, detection benchmark, fault specialist, gate G1, held-out read.

**Open from the hardening pass:** a nightly database backup with a restore check (the stored rows of a held-out read
cannot be recreated by replay); evicting detector state for silent plants; deleting load-test rows by run id.

**Next unit:** unit 12, the stack on local Kubernetes.
