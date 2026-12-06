# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 13 on branch `unit-13-gpu`: the LLM on the cluster's GPU.

Cycle 3 so far: one command (`deploy/k3d.sh up`) runs the whole stack on k3d from Kustomize manifests on a GPU-ready
node image; a simulator run in the cluster is detected and triaged. The event log is split into daily partitions
dropped after 7 days, a nightly backup proves it restores, and the detector forgets plants silent for a day. CI runs
the same stack on stock k3s. The GPU is scheduled in the cluster: a device plugin offers it, vLLM serves from
weights a Job downloads into a volume, and `deploy/k3d.sh llm on` brings triage's explanations in-cluster.

Built before: cycle 2 (compose: Kafka, event log with replay, streaming detection, gRPC triage, LLM explanations
under load, load test; on held-out, live answers equal offline on all 1,690 cases; capacity 833 samples/s on this
machine) and cycle 1 (simulator, Rieth loader and splits, detection benchmark, fault specialist, gate G1).

**Open:** compose's database keeps 3.3 M load-test rows (deletable by run id); any eval read run in the cluster must
be kept with `deploy/k3d.sh backup <tag>` (retention deletes its rows after 7 days); about 2 in 7 vLLM starts fail on KV cache memory and are restarted by Kubernetes (DECISIONS, unit 13).

**Next unit:** unit 14, autoscaling.
