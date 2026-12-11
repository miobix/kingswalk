# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 19 on branch `unit-19-agent`, PR open. Unit 18 merged (PR #23, 2026-12-09).

Built: unit 19 (five MCP tools over Postgres and a LangGraph agent on the local LLM; procedure search ranks signals
upstream of the alarm by how far they moved, recall@3 0.733 on confirm against lookup's 0.400, the graph's own share
not shown; on `confirm_b` the agent's fault class is the specialist's (explanation claim), its procedures 1.7 points
behind the no-LLM pipeline, ahead of a one-shot LLM on every metric, citations valid in 98% of citing answers). Unit 18
(104 alarm response records and 104 distractor procedures written blind, reviewed; lookup beat BM25 and dense search).
Unit 17 (the TEP plant graph in Postgres, trace by recursive CTE). Cycle 3 (local Kubernetes: `deploy/k3d.sh up` runs
the stack on k3d with the GPU scheduled; daily event_log partitions kept 7 days and a nightly backup that proves it
restores; CI on stock k3s; detector on a CPU HPA, knee 2,000 / 4,000 / 6,000 plants at 1 / 2 / 4 replicas; triage
builds go live only through `deploy/k3d.sh rollout TAG`, a shadow accuracy gate then a one-pod canary; Prometheus,
Alertmanager and Grafana with nine promtool-tested alerts, a runbook and drills). On held-out in the cluster, live
answers equal batch on all 1,690 cases and the HIGH first answer p95 is 2.6 s. Cycle 2 (compose: Kafka, streaming
detection, gRPC triage, LLM explanations under load, load test, 833 samples/s) and cycle 1 (simulator, Rieth loader
and splits, detection benchmark, fault specialist, gate G1).

**Open:**
- Agent: HIGH (pre-trip) alarms not measured (no HIGH retrieval cases); answers only at W = 10. The tools run over
  stdio only; as a network service they come with the alarm console. `confirm` and `confirm_b` are spent for the
  agent and procedure rules; agent answer files (about 40 MB) are untracked, shas in DECISIONS.
- Procedures: faults 1 and 8 stay at or below 0.35 recall@3 in every arm.
- The graph is loaded in compose's database by hand only (not in the k3d cluster), and nothing checks at run time
  that the loaded graph equals `data/plant_graph.json` (proposed: store its sha at load, the tools refuse a mismatch).
- Explanation latency regressed in the cluster (HIGH LLM p95 31.7 s on tune, 73 s on held-out, 23.4 s in cycle 2):
  needs its own look on tune.
- Eval reads in the cluster must be kept with `deploy/k3d.sh backup <tag>`; `backups/k3d/keep/` is never pruned
  automatically (3.7 GB, about 1 GB per kept read; prune by hand per SPEC, or move old dumps off this machine).
- Compose's database keeps 3.3 M load-test rows (deletable by run id).
- From the hardening passes, not done: cap the cluster's event_log by size as well as days (a week like unit 14's
  would exceed the 20 Gi PVC); a TTL on the Rollout's gate/share Jobs; prune old `kingswalk-triage:<tag>` images; raise
  Postgres `max_wal_size`; compose services that crash on a cold start wait for their dependencies.
- README: add a scope note. The service count is far more than the task needs (one process reading the simulator,
  writing Postgres and calling the models gives the same labels; the k3d tune read equals batch on 340 of 340). The
  streaming, serving, cluster, release and monitoring layers were added on purpose to practise them, one per cycle.
  Say it plainly, never as a list of pattern names (rule 7).

**Next unit:** unit 20.
