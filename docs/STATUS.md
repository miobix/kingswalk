# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** cycle 4 closed on branch `cycle-4-end` (PR open); all 21 units built. Repo public, demo live at
https://miobix.github.io/kingswalk/, `main` protected (ruleset `main`).

Cycle 4 end: demo tour in both READMEs (6 screenshots) with the legend and trend-axis fixes it found; the name and
EulerWalk paragraph; held-out read of what cycle 4 added (procedures recall@3 0.736 on 1,700 cases, confirm 0.733;
agent 89.4% fault right and 71.7% procedure@3 against the no-LLM pipeline's 90.6% and 72.5%, gap not significant);
sealed left unread; hardening pass (`live-check` now exits 1 on any differing case). Unit 21: the recorded demo
(8 picks and the 100-plant flood as static JSON, built and browser-tested in CI, published by CI's `pages` job).

Built: unit 20 (the alarm console at 127.0.0.1:8020/: alarms by priority, the plant P&ID with the alarm's signals,
trends, classifier, explanation and an on-demand agent, response procedures, an about page; plant diagrams drawn from
the graph; the tools server over HTTP, 2 replicas in k3d that lose no call when a pod is deleted; fault injection
for local demos; CI walks a fault-6 run through the console's API). Unit 19 (five MCP tools over Postgres and a
LangGraph agent on the local LLM; procedure search ranks signals upstream of the alarm by how far they moved, recall@3
0.733 on confirm against lookup's 0.400, the graph's own share not shown; on `confirm_b` the agent's fault class is
the specialist's (explanation claim), its procedures 1.7 points behind the no-LLM pipeline, ahead of a one-shot LLM on
every metric, citations valid in 98% of citing answers). Unit 18 (104 alarm response records and 104 distractor
procedures written blind, reviewed; lookup beat BM25 and dense search). Unit 17 (the TEP plant graph in Postgres,
trace by recursive CTE). Cycle 3 (local Kubernetes: `deploy/k3d.sh up` runs the stack on k3d with the GPU scheduled;
daily event_log partitions kept 7 days and a nightly backup that proves it restores; CI on stock k3s; detector on a
CPU HPA, knee 2,000 / 4,000 / 6,000 plants at 1 / 2 / 4 replicas; triage builds go live only through
`deploy/k3d.sh rollout TAG`, a shadow accuracy gate then a one-pod canary; Prometheus, Alertmanager and Grafana with
nine promtool-tested alerts, a runbook and drills). On held-out in the cluster, live answers equal batch on all 1,690
cases and the HIGH first answer p95 is 2.6 s. Cycle 2 (compose: Kafka, streaming detection, gRPC triage, LLM
explanations under load, load test, 833 samples/s) and cycle 1 (simulator, Rieth loader and splits, detection
benchmark, fault specialist, gate G1).

**Open:**
- Agent: HIGH (pre-trip) alarms not measured (no HIGH retrieval cases); answers only at W = 10. `confirm` and
  `confirm_b` are spent for the agent and procedure rules; agent answer files (about 40 MB) are untracked, shas in
  DECISIONS.
- Console: faults can be set only at a run's launch.
- Demo: the flood replay shows an alarm's final triage at once (detail is not time-sliced); the 8 picks have no
  language-model explanation (that path needs the GPU); slots 8 (HIGH) and 9 (agent beats pipeline) of the pick rule
  are empty by the rule. `demo-flood-1` rows stay in compose's database (deletable by run id).
- Procedures: faults 1 and 8 stay at or below 0.35 recall@3 in every arm. Seen on held-out: a fault that starts
  while a detector alarm is already open gets no case of its own live (runs 424 and 426).
- Compose's `eval` plant grows by each `agent_eval load` (187,085 rows after held-out; deletable by plant id).
- Explanation latency regressed in the cluster (HIGH LLM p95 31.7 s on tune, 73 s on held-out, 23.4 s in cycle 2):
  needs its own look on tune.
- Eval reads in the cluster must be kept with `deploy/k3d.sh backup <tag>`; `backups/k3d/keep/` is never pruned
  automatically (3.7 GB, about 1 GB per kept read; prune by hand per SPEC, or move old dumps off this machine).
- Compose's database keeps 3.3 M load-test rows (deletable by run id).
- From the hardening passes, not done: cap the cluster's event_log by size as well as days (a week like unit 14's
  would exceed the 20 Gi PVC); a TTL on the Rollout's gate/share Jobs; prune old `kingswalk-triage:<tag>` images; raise
  Postgres `max_wal_size`; compose services that crash on a cold start wait for their dependencies.

**Next:** none planned; pick from Open.
