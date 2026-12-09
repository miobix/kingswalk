# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 16 on branch `unit-16-monitoring`: monitoring, PR open. It closes cycle 3.

Cycle 3: one command (`deploy/k3d.sh up`) runs the whole stack on k3d from Kustomize manifests on a GPU-ready node
image; a simulator run in the cluster is detected and triaged. The event log is split into daily partitions dropped
after 7 days, a nightly backup proves it restores, and the detector forgets plants silent for a day. CI runs the same
stack on stock k3s. The GPU is scheduled in the cluster and `deploy/k3d.sh llm on` brings triage's explanations
in-cluster. Unit 14 measured the scaling curve (knee 2,000 / 4,000 / 6,000 plants at 1 / 2 / 4 detector replicas),
chose a CPU HPA over KEDA under a pre-registered rule, and put the GPU's cap at about 1.66 explanations/s. Unit 15
puts new triage builds live only through `deploy/k3d.sh rollout TAG` (Argo Rollouts: shadow pod and accuracy gate,
then one pod of four on live alarms). Unit 16 adds Prometheus, Alertmanager and Grafana in the cluster, nine alert
rules tested by promtool in CI with a runbook, a canary step that holds a build slower than the 10 s HIGH SLO (a
known-slow build was held, a good one promoted), and drills that prove the ingest and DLQ alerts fire and clear.

Built before: cycle 2 (compose: Kafka, event log with replay, streaming detection, gRPC triage, LLM explanations
under load, load test; on held-out, live answers equal offline on all 1,690 cases; capacity 833 samples/s on this
machine) and cycle 1 (simulator, Rieth loader and splits, detection benchmark, fault specialist, gate G1).

**Open:** compose's database keeps 3.3 M load-test rows (deletable by run id); any eval read run in the cluster must
be kept with `deploy/k3d.sh backup <tag>` (retention deletes its rows after 7 days); `backups/k3d/keep/` is never pruned automatically (3.7 GB,
~1 GB per kept read; prune by hand per SPEC, or move old dumps off this PC). Explanation latency regressed
in the cluster (HIGH LLM p95 31.7 s on tune, 73 s on held-out, vs 23.4 s in cycle 2): needs its own look on tune.
**Next:** cycle 3 end docs and PR, then unit 17. Proposed by the cycle 3 hardening pass (not done): cap event_log in
the cluster by size as well as days (a week of unit 14's load days would exceed the 20 Gi PVC); a TTL on the
Rollout's gate/share Jobs (15 kept today); prune old `kingswalk-triage:<tag>` images; raise Postgres `max_wal_size`
(74 "checkpoints too frequent" during eval reads); compose services that crash on a cold start wait for their
dependencies instead.

**README to do:** add a scope note. The service count is far more than the task needs (a single process reading the
simulator, writing Postgres and calling the models gives the same labels; the k3d tune read equals batch on 340 of
340). The streaming, serving, cluster, release and monitoring layers were added on purpose to practise them, one per
cycle. Say this plainly, never as a list of pattern names (rule 7).
