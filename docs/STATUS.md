# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 21 on branch `unit-21-demo`, PR #26 open (ready for review). Unit 20 merged (PR #25, 2026-12-13).

Unit 21 (recorded demo): the 8 hand-picked cases and the 100-plant flood recorded to static JSON
(`kingswalk.record`, `web/public-demo/demo/`); the console builds as a static page that reads them (`npm run
build:demo`: view picker, flood replay clock, read-only, Korean labels and about page), checked in a browser in CI
(`demo-browser`). README (what it does, demo link, run steps, short results table) and `docs/FEATURES.md` (detailed
results), each with a Korean version. CI's `pages` job publishes the tested demo from main.
Left after the merge, in order: pre-flip check (new commits, PR texts #1-26, CI logs); repo public and
Pages source set (user); branch protection ruleset on main; first Pages deploy (rerun the failed `pages` job), browser
test against the live URL, Korean anchor links clicked on github.com; fresh-clone check of the README.

**To do (next, after the unit's PR):** screenshots of the demo in the README and in `docs/FEATURES.md` (and the Korean
pages): an open alarm (diagram, trends, classifier, explanation, procedures), the flood replay, the agent's answer. The
text alone is hard to follow; each picture goes where the text describes that part.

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
- Procedures: faults 1 and 8 stay at or below 0.35 recall@3 in every arm.
- Explanation latency regressed in the cluster (HIGH LLM p95 31.7 s on tune, 73 s on held-out, 23.4 s in cycle 2):
  needs its own look on tune.
- Eval reads in the cluster must be kept with `deploy/k3d.sh backup <tag>`; `backups/k3d/keep/` is never pruned
  automatically (3.7 GB, about 1 GB per kept read; prune by hand per SPEC, or move old dumps off this machine).
- Compose's database keeps 3.3 M load-test rows (deletable by run id).
- From the hardening passes, not done: cap the cluster's event_log by size as well as days (a week like unit 14's
  would exceed the 20 Gi PVC); a TTL on the Rollout's gate/share Jobs; prune old `kingswalk-triage:<tag>` images; raise
  Postgres `max_wal_size`; compose services that crash on a cold start wait for their dependencies.

**Next:** after the steps above and the screenshots, the cycle 4 end (unit 21 closes cycle 4).
