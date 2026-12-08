# Runbook

One section per alert in `deploy/k8s/local/monitoring/alerts.yml` (each alert's `runbook_url` points here). Alerts
show in the Alertmanager UI only; there are no notifications. Open the UIs with `deploy/k3d.sh monitor`: Grafana
127.0.0.1:3006, Prometheus 127.0.0.1:9091, Alertmanager 127.0.0.1:9094.

Commands below assume `K="kubectl --context k3d-kingswalk -n kingswalk"`; in Git Bash, set `MSYS_NO_PATHCONV=1`
before any `$K exec` that passes an absolute path.

Drills (`deploy/k3d.sh drill ingest|dlq TAG`) break one thing, wait for its alerts, apply the fix below and wait
until they clear. Recorded runs: [`drill-u16-ingest-1`](../results/drill-u16-ingest-1.json) (ServiceDown,
ConsumerLagHigh, ConsumerStalled) and [`drill-u16-dlq-2`](../results/drill-u16-dlq-2.json) (DLQMessage).

## ServiceDown

**Means:** a KingsWalk service (or an exporter) has not been scraped for 1 min, or has no pod at all (scaled to 0).
**Impact:** depends on the job. ingest down: samples pile up in Kafka, nothing is lost while within retention (7 days).
detector down: no new alarms. triage or triage-dispatch down: alarms are not triaged. kafka-exporter down: every lag
and DLQ alert goes blind.

1. `$K get deploy,rollout,pods` for the job named in the alert: replicas 0, CrashLoopBackOff, Pending?
2. Crashing: `$K logs deploy/<job> --previous --tail 50`. Pending: `$K describe pod <pod>` (resources, image).
3. Scaled to 0 by hand or by a drill: `$K scale deployment/<job> --replicas=1`. triage is an Argo Rollout: never
   scale it directly; see `triage-rollout` (`deploy/k3d.sh rollout`).
4. Clears about 15 s after the target is back. Drill `u16-ingest-1`: fired 105 s after ingest went to 0, cleared
   17 s after the fix.

## ConsumerLagHigh

**Means:** ingest or detector is over 25,000 samples behind on `sensor.samples` (30 s of the 100x SLO) for 2 min.
**Impact:** event_log (ingest) or alarms (detector) arrive late; HIGH triage latency follows.

1. Is the consumer running? ServiceDown or ConsumerStalled alongside it means fix that first.
2. Grafana "Consumer lag" panel: a step up that drains (a load burst) or a line that keeps growing (too slow)?
3. Too slow, detector: check its HPA (`$K get hpa`), or pin replicas with `deploy/k3d.sh scale fixed N`. Too slow,
   ingest: check Postgres (`$K logs db-0 --tail 50`) and the ingest log for retries.
4. A known load run (`load on` / `load run`) is expected to fire this; it clears when the run drains.

## ConsumerStalled

**Means:** ingest, detector or alarm-projection is behind and has committed nothing for 3 min.
**Impact:** that consumer's output has stopped; lag only grows.

1. Pod gone or crashing: see ServiceDown.
2. Pod running but stuck: `$K logs deploy/<group> --tail 100`. ingest and alarm-projection retry while Postgres is
   down (look for repeated connection errors; fix the db first). A single message that fails on every try goes to
   the retry topics, then the DLQ, so it should not stall the group; if it does, that is a bug, keep the log.
3. Restart once the cause is known: `$K rollout restart deployment/<group>`.
4. Fires early after a long idle stretch (the "no commit in 2 min" half is already true): in drill `u16-ingest-1` it
   was the first alert, at 74 s.

## DLQMessage

**Means:** a dead-letter topic (`sensor.samples.dlq`, `alarms.dlq`) holds messages not yet replayed or skipped.
**Impact:** those samples or alarms are missing from Postgres until handled. The DLQ keeps them for 30 days.

Two kinds land here: **store failures** (valid message, Postgres refused it 4 times: a bad migration, a constraint, a
missing partition) and **invalid messages** (undecodable or missing fields, dead-lettered at once). Replay can fix the
first kind; the second would only dead-letter again.

1. **Inspect.** Where replay is up to, then each pending message's error:
   ```
   $K exec kafka-0 -- /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:9092 \
     --describe --group sensor.samples.dlq-replay
   $K exec kafka-0 -- /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server kafka:9092 \
     --topic sensor.samples.dlq --partition 0 --offset <CURRENT-OFFSET> --max-messages 1 \
     --formatter-property print.offset=true --formatter-property print.headers=true \
     --formatter-property print.value=false
   ```
   No replay group yet: start at offset 0. Headers: `x-error` (why), `x-attempt` (1 = invalid, 4 = store failure
   after the retries), `x-origin` (topic it goes back to).
2. **Decide.** Store failure: fix the cause first (drop the constraint, add the partition, roll back the migration).
   Invalid: find the producer that sent it; the message itself cannot be fixed by replay.
3. **Replay** from the ingest pod (it has the database secret; a bare `kubectl run` pod does not):
   ```
   $K exec deploy/ingest -- python -m kingswalk.ingest replay --bootstrap kafka:9092 --by <you>
   ```
   Valid messages are resent in order. Replay **stops before the first still-invalid message**, prints its partition,
   offset and error, and exits non-zero without moving past it; messages behind it wait.
4. **Skip on purpose**, only after step 1 for that message:
   ```
   $K exec deploy/ingest -- python -m kingswalk.ingest replay --bootstrap kafka:9092 --by <you> --skip-invalid
   ```
   Each still-invalid message is recorded as `skipped` in `dlq_replay` with its error and not sent; valid ones are
   resent as in step 3. Nothing is deleted from the topic.
5. Every replay and skip is in Postgres: `SELECT * FROM dlq_replay ORDER BY id DESC`. For `alarms.dlq`, use
   `$K exec deploy/alarm-projection -- python -m kingswalk.ingest replay --source alarms ...` and group
   `alarms.dlq-replay`.
6. Clears on the next scrape once the replay group reaches the end. Drill `u16-dlq-2`: fired 174 s after the message
   was sent (3 retries), cleared 12 s after the fix.

## TriageHighSlow

**Means:** p95 of the first specialist (or shed) answer to HIGH alarms is over 10 s for 2 min, measured from when an
answer was possible (the window's last sample, or the alarm's raising sample, stored).
**Impact:** operators wait past the SLO for HIGH triage.

1. Is upstream late? ConsumerLagHigh on ingest delays the samples triage waits for; fix that first.
2. A rollout in progress? `$K get rollout triage`. A new build at its 25%
   step is checked by `triage-canary-metrics` on the canary pods alone; a slow canary is held and set back there.
3. Otherwise: triage pod CPU (`$K top pods`), its log for Postgres retries, and the Grafana "Triage p95" panel.
4. A build that went fully live and is slow: put the previous build back through `triage-rollout`.

## TriageHighLlmSlow

**Means:** p95 of LLM explanations for HIGH alarms is over 30 s for 2 min (only with the LLM on).
**Impact:** explanations arrive late; the specialist answer is unaffected.

1. Grafana "GPU memory used, vLLM KV cache usage" panel: KV cache near full means queueing in vLLM.
2. `$K logs deploy/vllm --tail 50` for preemptions or restarts.
3. A flood is expected to push this; the explainer sheds by deadline, queue and circuit (see the shed counts on the
   "Service events per second" panel). If shed is 0 and p95 stays high, lower the load or turn the LLM off: `deploy/k3d.sh llm off`.

## TriageDeadlineMissed

**Means:** at least one alarm's Follow stream hit its deadline in the last 5 min.
**Impact:** that alarm keeps whatever triage rows it had; a missed deadline is never retried.

1. `$K logs deploy/triage-dispatch | grep "deadline exceeded"` for the alarm ids.
2. Is triage down or restarting (ServiceDown)? The dispatcher waits for it within the same deadline.
3. Is the dispatcher's pace right? The deadline comes from `KINGSWALK_SPEED`; a dispatcher at 100x following plants
   published at a slower pace misses every deadline.
4. Alarms already missed are not re-followed; record the ids if the gap matters for a read.

## GpuHeldWhileLlmOff

**Means:** over 3 GiB of GPU memory in use for 5 min and no vLLM pod scraped.
**Impact:** the next `deploy/k3d.sh llm on` will fail for lack of KV memory.

1. `nvidia-smi` on the host: which process holds it.
2. Usual cause: compose's vLLM still up. `docker compose --profile gpu stop vllm`.
3. A finished GPU job or a host container (`docker ps`) holding memory: stop it.
4. The desktop itself holds about 1.1 GiB; that alone does not fire this.

## Watchdog

**Means:** always firing, by design. It proves Prometheus evaluates rules and reaches Alertmanager.
**Impact:** none while present. **Missing** from the Alertmanager UI means alerting itself is down, and an empty
screen would look healthy.

1. `$K get pods -l app=prometheus` and `-l app=alertmanager`: running?
2. Prometheus UI, Status > Rule health and Status > Runtime (Alertmanagers): rules loaded, Alertmanager discovered?
3. `$K logs deploy/prometheus --tail 50` for config or rule errors after a change; rules are checked in CI by
   `promtool test rules`.
4. Nothing outside the cluster watches for this alert going missing; look for it when opening the UI.
