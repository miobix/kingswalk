# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 17 (plant graph) on branch `unit-17-plant-graph`, PR open.

Built: unit 17 (the TEP plant graph in Postgres, authored from the published flowsheet and tested against the
simulator's model and controller code; trace upstream or downstream by recursive CTE; DEXPI model as a local
cross-check only). Cycle 3 (local Kubernetes: `deploy/k3d.sh up` runs the stack on k3d with the GPU scheduled; daily event_log
partitions kept 7 days and a nightly backup that proves it restores; CI on stock k3s; detector on a CPU HPA, knee
2,000 / 4,000 / 6,000 plants at 1 / 2 / 4 replicas; triage builds go live only through `deploy/k3d.sh rollout TAG`,
a shadow accuracy gate then a one-pod canary; Prometheus, Alertmanager and Grafana with nine promtool-tested alerts, a
runbook and drills). On held-out in the cluster, live answers equal batch on all 1,690 cases and the HIGH first
answer p95 is 2.6 s. Cycle 2 (compose: Kafka, streaming detection, gRPC triage, LLM explanations under load, load
test, 833 samples/s) and cycle 1 (simulator, Rieth loader and splits, detection benchmark, fault specialist, gate G1).

**Open:**
- Explanation latency regressed in the cluster (HIGH LLM p95 31.7 s on tune, 73 s on held-out, 23.4 s in cycle 2):
  needs its own look on tune.
- Eval reads in the cluster must be kept with `deploy/k3d.sh backup <tag>`; `backups/k3d/keep/` is never pruned
  automatically (3.7 GB, about 1 GB per kept read; prune by hand per SPEC, or move old dumps off this PC).
- Compose's database keeps 3.3 M load-test rows (deletable by run id).
- From the hardening pass, not done: cap the cluster's event_log by size as well as days (a week like unit 14's would
  exceed the 20 Gi PVC); a TTL on the Rollout's gate/share Jobs; prune old `kingswalk-triage:<tag>` images; raise
  Postgres `max_wal_size`; compose services that crash on a cold start wait for their dependencies.
- Plant graph: how a trace starts from an alarm is not decided (graph edges stay in flow direction; the fallback is in
  DECISIONS 2026-12-09). The graph is loaded in compose's database by hand only, not in the k3d cluster.
- README: add a scope note. The service count is far more than the task needs (one process reading the simulator,
  writing Postgres and calling the models gives the same labels; the k3d tune read equals batch on 340 of 340). The
  streaming, serving, cluster, release and monitoring layers were added on purpose to practise them, one per cycle.
  Say it plainly, never as a list of pattern names (rule 7).

**Next unit:** unit 18.
