# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 15 on branch `unit-15-progressive-delivery`: progressive delivery for triage, PR open.

Cycle 3 so far: one command (`deploy/k3d.sh up`) runs the whole stack on k3d from Kustomize manifests on a GPU-ready
node image; a simulator run in the cluster is detected and triaged. The event log is split into daily partitions
dropped after 7 days, a nightly backup proves it restores, and the detector forgets plants silent for a day. CI runs
the same stack on stock k3s. The GPU is scheduled in the cluster and `deploy/k3d.sh llm on` brings triage's
explanations in-cluster. Unit 14 measured the scaling curve (knee 2,000 / 4,000 / 6,000 plants at 1 / 2 / 4 detector
replicas), chose a CPU HPA over KEDA under a pre-registered rule, and put the GPU's cap at about 1.66 explanations/s.
Unit 15 puts new triage builds live only through `deploy/k3d.sh rollout TAG` (Argo Rollouts): a shadow pod and a
pre-registered gate on 340 tune runs, then one pod of four on live alarms, then all. A no-op and a fix were
promoted; a deliberately broken build was held and triage set back.

Built before: cycle 2 (compose: Kafka, event log with replay, streaming detection, gRPC triage, LLM explanations
under load, load test; on held-out, live answers equal offline on all 1,690 cases; capacity 833 samples/s on this
machine) and cycle 1 (simulator, Rieth loader and splits, detection benchmark, fault specialist, gate G1).

**Open:** compose's database keeps 3.3 M load-test rows (deletable by run id); any eval read run in the cluster must
be kept with `deploy/k3d.sh backup <tag>` (retention deletes its rows after 7 days). With vLLM at 0, the first
triage streams of a run wait for an explanation until their deadline (DECISIONS 2026-12-08). KEDA stays installed in
the cluster from unit 14 (unused).

**Next unit:** unit 16.
