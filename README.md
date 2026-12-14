# KingsWalk

KingsWalk watches a chemical plant and handles its alarms the way an operator's alarm console would. It notices
when the plant's signals leave normal operation and raises an alarm, names the fault most likely behind it, explains
in plain words why the signals point there, and opens the response procedures to follow. The plant is the Tennessee
Eastman process, the standard public simulation of a chemical plant used to test monitoring methods. Everything runs
on one machine, the language model included; no paid model API is used.

**Demo: [miobix.github.io/kingswalk](https://miobix.github.io/kingswalk/)**, in English or Korean. It is recorded
from real runs and nothing in it is live: 8 hand-picked alarms from the benchmark data (one of them a case the system
gets wrong) and a replay of 100 plants that alarm at once (198 alarms).

Work in progress, built in units; `docs/STATUS.md` says where it stands.

## What happens to an alarm
1. **Detection.** The plant reports 52 signals every 3 minutes of plant time. A detector compares each new sample
   with normal operation and raises a MEDIUM alarm when the plant has left it, or a HIGH alarm when a signal that can
   shut the plant down is getting close to its limit.
2. **Naming the fault.** A small trained classifier names which of the 17 detectable faults is happening, 30
   minutes, 1 hour and 2 hours after the alarm. On runs kept back until the end it was right first time on 90.7% of
   alarms at 30 minutes and 96.8% at 2 hours.
3. **Explanation.** A local language model (Qwen3.5-4B, served by vLLM) explains why the signals fit the
   classifier's answer. It does not pick the fault itself: it was much worse at that (see "Does a local LLM help?").
4. **Procedures.** The console lists the alarm response procedures for the alarm's signals and for the signals
   upstream of them that moved most, using a graph of the plant's pipes and control loops.
5. **Agent, on demand.** An agent on the same local model looks things up itself (plant graph, procedures,
   classifier, trends) and gives its own answer, citing what it used.

The console shows all of this per alarm: the plant diagram with the alarm's signals, their trends, the classifier,
the explanation, the agent and the procedures.

**Scope:** KingsWalk runs far more services than the task needs. One process that reads the simulator, writes
Postgres and calls the models would give the same answers (inside the cluster, live triage equals the batch run on
every tune case). The streaming, serving, Kubernetes, release and monitoring parts were added on purpose, one per
cycle, to practise building and running them, and each is measured as if it mattered.

## Run it
**Needs:** Docker with Compose. For explanations and the agent, an NVIDIA GPU with 8 GB. For the tests and the
benchmark tools, Python 3.14. Commands are written for Windows (PowerShell, and Git Bash for `deploy/k3d.sh`); on
Linux or macOS use `.venv/bin/python` where they say `.venv\Scripts\python`.

**Start the stack and raise an alarm:**
```
git clone https://github.com/miobix/kingswalk
cd kingswalk
docker compose up --build --wait
docker compose run --rm -T app python -m kingswalk.sim --seed 3 --samples 200 --fault 6:100 --plant-id first --kafka kafka:9092
```
The last line runs one simulated plant, as fast as it can, that loses its A feed (fault 6) at sample 100. Within a
few seconds the console at http://127.0.0.1:8020/ shows a MEDIUM alarm, then a HIGH alarm as the reactor pressure
heads for its shutdown limit, each with the classifier's answer and its procedures. Without the language model the
console says the explanation is off. `/about` describes the plant.

The API listens on 127.0.0.1:8020, Postgres on 127.0.0.1:5436 and Kafka on 127.0.0.1:19092 (localhost only, no
auth). The classifier answers again at 10, 20 and 40 samples after the alarm; the console shows its latest answer
(earlier ones are in the `triage` table and `/alarms/{id}`).

**Explanations and the agent** (NVIDIA GPU): start vLLM with `docker compose --profile gpu up -d --wait vllm`
(127.0.0.1:8021; the first start downloads the pinned model). "Ask the agent" in the console then runs the agent on
the open alarm. For an explanation on every new alarm, set `KINGSWALK_LLM_URL=http://vllm:8000/v1/chat/completions`
before `docker compose up` (see "Triage"). Stop vLLM after: it holds most of the GPU.

**More plants:** started with `KINGSWALK_INJECT=1` in the environment, the console's overview can start a new
simulated plant with a fault of your choice (at most two at once); its alarms are tagged Injected. To work on the
console, run `npm ci` then `npm run dev` in `web/` (http://127.0.0.1:5180, calling the API on 8020;
`KINGSWALK_API` points it elsewhere). The recorded demo builds with `npm run build:demo` (into `web/dist-demo/`).

**Tests** need the database up (`docker compose up -d --wait db`):
```
py -3.14 -m venv .venv
.venv\Scripts\pip install --require-hashes -r requirements-dev.txt
.venv\Scripts\python -m pytest tests -q
```
The console's own tests: `npm test` in `web/`, and the browser test on the built demo with `npm run build:demo`, then
`npx playwright install chromium` once and `npm run test:e2e`.

**On local Kubernetes** (k3d, one node, beside compose):
```
deploy/k3d.sh up        # about 2 minutes on a fresh cluster; API on 127.0.0.1:8030
deploy/k3d.sh smoke     # a simulated fault run, detected, triaged and shown by the console's API inside the cluster
deploy/k3d.sh llm on    # vLLM on the GPU in the cluster (first time: weights download); llm off frees the GPU
deploy/k3d.sh smoke llm # the same run, with an LLM explanation for each alarm
deploy/k3d.sh rollout T # a new triage build, checked before it goes live (see "Releasing a new triage build")
deploy/k3d.sh backup    # a database dump in backups/k3d/, restored into a scratch database to prove it
deploy/k3d.sh monitor   # Grafana 127.0.0.1:3006, Prometheus 127.0.0.1:9091, Alertmanager 127.0.0.1:9094 (Ctrl+C ends)
deploy/k3d.sh drill ingest T  # stops ingest under load, waits for its alerts, restarts it, waits until they clear
deploy/k3d.sh tools-proof     # 400 tool calls through the tools Service while one of its 2 pods is deleted: none lost
deploy/k3d.sh down      # stops the cluster and keeps its data; delete-with-data erases it
```
The cluster watches itself: every service reports its counts and latencies to Prometheus, the Grafana dashboard shows
consumer lag, stored-message failures, triage and alarm latency against their targets and GPU memory, and nine alert
rules (each tested in CI) show in Alertmanager's page; there are no notifications. `docs/RUNBOOK.md` says what each
alert means and what to do. A second drill makes one sample fail to store until it is set aside, then follows the
runbook to put it back. Each drill writes when each alert fired and cleared to `results/drill-T.json`: stopping
ingest raised its alerts within 3 minutes and cleared them 17 s after it restarted.
In the cluster, raw sensor rows are kept 7 days and the database is dumped nightly (newest 14 kept);
`backup NAME` keeps a dump outside that rotation. vLLM is off by default (the GPU is shared with the desktop), and `up`
turns it off again; stop compose's vLLM before `llm on`, since only one fits on the card.

Benchmark data (Rieth et al. 2017, about 1.4 GB) is downloaded by hand; `docs/DATA.md` has the link and checksums.
Then convert it, and rerun the detection benchmark and the simulator comparison:
```
.venv\Scripts\python -m kingswalk.rieth
.venv\Scripts\python -m kingswalk.detect
docker compose run --rm -T -v "${PWD}\data\local\sim:/out" app python -m kingswalk.shift generate --out /out
.venv\Scripts\python -m kingswalk.shift check
.venv\Scripts\python -m kingswalk.evalset audit
.venv\Scripts\python -m kingswalk.specialist
```

## Streaming
The simulator can publish to the Kafka broker in the stack (`127.0.0.1:19092` from the host), one process per plant,
and a consumer group reads the samples back:
```
docker compose run --rm -T app python -m kingswalk.sim --seed 1 --samples 480 --fault 4:160 --speed 100 --plant-id p1 --kafka kafka:9092
.venv\Scripts\python -m kingswalk.stream --group demo
```
`--speed 100` sends a 3-minute sample every 1.8 s. Messages are protobuf (`proto/kingswalk/v1/sensor.proto`); after
editing the schema, regenerate the Python code with
`.venv\Scripts\python -m grpc_tools.protoc -I proto --python_out=. --pyi_out=. kingswalk/v1/sensor.proto kingswalk/v1/alarm.proto`
and, for the triage service,
`.venv\Scripts\python -m grpc_tools.protoc -I proto --python_out=. --pyi_out=. --grpc_python_out=. kingswalk/v1/triage.proto`.

The `ingest` service stores every sample in Postgres (table `event_log`). A sample sent twice is stored once.
Messages it cannot store are set aside with the reason; after fixing the cause, send
them back with:
```
docker compose run --rm -T app python -m kingswalk.ingest replay --bootstrap kafka:9092
```

## Alarms
The `detector` service watches every plant's samples and raises two kinds of alarm to the `alarms` topic; the
`alarm-projection` service stores them in Postgres (table `alarm`):
- **MEDIUM:** the fused detector above (Mahalanobis + naive difference) is over its threshold for 3 samples in a row.
- **HIGH:** a variable that can shut the plant down (reactor pressure, level or temperature, separator or stripper
  level, limits from the simulator's own shutdown checks) has covered 45% of the way from normal to its limit for 3
  samples in a row.

An alarm that keeps coming back is raised once, until 20 samples (1 hour) pass without it, even if the detector
restarts in between. Samples already seen (same plant, run and sample number) are skipped, so sending the same
run again raises nothing; to replay a run, give it a new `--plant-id` or `--run-id`. The detector settings are in `data/detector.npz` (rebuild with
`python -m kingswalk.detect --export data/detector.npz` from the benchmark data). A plant can be shelved for a
while; its alarms are still stored, marked as shelved:
```
docker compose exec detector python -m kingswalk.alarms shelve p1 --minutes 60
```
The 45% was tuned on simulator seeds 1-20 so that no fault-free run alarms and at least 95% of runs that reach a
shutdown limit get 30 minutes of warning, then checked once on seeds 21-40 (`results/pretrip-*.json`, rerun with
`docker compose run --rm -T -v ./results:/app/results app python -m kingswalk.alarms pretrip --half tune`). Only
faults 6 and 18 (and a few runs of 12 and 13) reach a limit, so that is what the number is tested on: single faults,
not several at once.

## Triage
Every alarm that is not shelved is triaged: the `triage-dispatch` service asks the `triage` service (gRPC) about it,
with a time limit, and the answers land in Postgres (table `triage`). The triage service names the fault with the
classifier described below, three times as the plant's samples come in: 30 minutes, 1 hour and 2 hours after the
alarm. A HIGH pre-trip alarm is judged on the samples from the run's first-sign detector alarm, the moment the
classifier learned from, so it usually gets all three answers at once. Each answer says which samples it used. The
classifier's settings are in `data/specialist.npz` (rebuild with `python -m kingswalk.specialist --export
data/specialist.npz` from the benchmark data).

The 420 tune-split benchmark runs were played through the running stack as live plants at 100 times real time
(29 minutes for 48 plant hours):

| After the alarm | Right first guess (340 runs) | Same answer as offline | Answer stored after, median / 95th pct. |
|---|---|---|---|
| 30 minutes | 91.8% | 340 of 340 | 0.6 / 1.0 s |
| 1 hour | 96.5% | 340 of 340 | 0.8 / 1.1 s |
| 2 hours | 97.9% | 340 of 340 | 0.6 / 1.0 s |

Every answer was stored before the plant's next sample (1.8 s apart at that speed). To rerun, with the stack up and
a run id never used before:
```
.venv\Scripts\python -m kingswalk.triage_eval replay --tag mytag --speed 100
.venv\Scripts\python -m kingswalk.triage_eval score --tag mytag --out results\mine.json
```

With a local LLM running, each alarm also gets a short explanation of why the signals fit the classifier's answer.
The LLM is told the classifier's fault and never picks its own (it was worse at naming faults, see below); an
explanation that mentions a different fault is marked as such. The LLM answers about one alarm a second, so when
many alarms arrive together HIGH alarms are explained first, and an explanation that cannot come in time is skipped
and stored with the reason; the classifier's answer is always there. A triage stream ends when its plant has sent
nothing for 10 samples.

Many alarms at once: 100 simulated plants with three faults each, all started together at 100 times real time,
gave 198 alarms:

| | Alarms | First answer stored after, median / 95th pct. | Explanation after that, median / 95th pct. | Explanations skipped |
|---|---|---|---|---|
| HIGH | 95 | 0.7 / 1.4 s | 2.6 / 9.8 s | 0 |
| MEDIUM | 103 | 0.8 / 1.1 s | 25 / 35 s | 11 of 103 |

The first answer is timed from the last sample it needed; a MEDIUM alarm also waits for 7 more samples after it is
raised (14 s at that speed, 21 minutes of plant time). None of the 187 explanations named a different fault, and
every sample and alarm was stored. To rerun, start the LLM and the stack with the explanations on, then:
```
docker compose run --rm -T app python -m kingswalk.flood run --tag myflood --bootstrap kafka:9092
.venv\Scripts\python -m kingswalk.flood score --tag myflood --out results\mine.json
```
(`KINGSWALK_LLM_URL=http://vllm:8000/v1/chat/completions` and `KINGSWALK_SPEED=100` before `docker compose up`.)

## Releasing a new triage build
In the k3d cluster, new triage code goes live only through one command, which tests it before it serves anyone:
```
deploy/k3d.sh rollout TAG [IMAGE]   # IMAGE defaults to kingswalk:k3d; TAG must be new; about 25-35 minutes
```
1. **Side by side, unseen.** One pod of the new build starts beside the four live ones. Every alarm is also sent to
   it; its answers go to a separate table (`triage_shadow`) and never reach anyone. The 340 tune-split benchmark
   runs of the 17 detectable faults are replayed (samples 1-320, 100 times real time) under run id `gate-TAG`.
2. **Gate.** For each run, the live build's and the new build's answers 2 hours after the first alarm are compared
   with the true fault. The new build is held if it gets clearly more wrong than the live build (one-sided exact
   test on the runs where only one of them is right, P ≤ 0.05), if it is right on fewer than 94.9% of the runs, or
   if the comparison is too thin to read (fewer than 227 live answers, or more than 17 runs that never reached the
   new build). These rules were fixed before the first gate ran.
3. **One pod of four.** If it passes, one live pod is replaced by the new build and real alarms (a simulated flood)
   must reach it: at least 20 alarms answered, of which the new build answered between 10% and 45%. After 6 minutes,
   Prometheus is asked about that pod alone: its first answers to HIGH alarms must take 10 s or less (95th
   percentile, at least 15 answers) and it must miss at most 5% of its alarm deadlines. Too little traffic to tell
   also holds.
4. **All pods.** Then all four pods run it.

A hold at any step puts triage back on the previous build. The script prints each check's result and writes
`results/gate-TAG.json`. Disagreements between the two builds can be read from the `triage_disagreement` view.
Each triage answer records which build and classifier gave it (`config`).

| Release | Live build right | New build right | Result |
|---|---|---|---|
| Same build, new tag | 333 of 340 | 333 of 340 | released |
| Deliberately broken build (`scripts/worse_build.sh`) | 333 | 20 | held at step 2, put back |
| The real build over the broken one | 20 | 333 | released |
| Current build, with the step-3 latency check | 333 | 333 | released (HIGH answers 0.97 s) |
| Deliberately slow build (`scripts/slow_build.sh`: 12 s before each HIGH answer) | 333 | 333 | held at step 3 (14.7 s), put back |

Things to know:
- `deploy/k3d.sh up` keeps triage on whatever build is live; rebuilding the image never changes triage by itself.
- `load on` / `load off` change only triage's settings (environment), and skip the checks to do so. That is the
  one allowed skip: never use it to put new code live.
- A failing gate holds every build, including a fix for a broken live build (the 94.9% bar still applies). If the
  live build itself is broken, the way out is a deliberate skip, done by hand and written down in
  `docs/DECISIONS.md`: point the `triage` Deployment at the fixed image, then
  `kubectl -n kingswalk patch rollout triage --subresource status --type merge -p '{"status":{"promoteFull":true}}'`.
- The gate data is the tune split, where classifier choices are tried. A build tuned on it will look better here
  than it is; it also needs a read on the confirm split before it is trusted.

## How much it can take
Simulated plants replayed at 10 and 100 times real time, LLM off, on a 12-CPU Docker Desktop with nothing else
running:

| Plants at 100x | Samples/s | Sample stored after, 99th pct. | Alarm stored after, 95th pct. | First answer, 95th pct. | Lost |
|---|---|---|---|---|---|
| 1,000 | 556 | 0.9 s | 1.5 s | 1.2 s | 0 |
| 1,500 | 833 | 0.6 s | 1.3 s | 1.1 s | 0 |
| 2,000 | 1,111 | 0.5 s | 48 s | 49 s | 0 |

Up to 1,500 plants every target holds. At 2,000 the detector, one process on one core, cannot keep up and alarms
fall behind, though nothing is lost; running more detectors is the way past it. All 10x runs (up to 1,000 plants)
pass too. To rerun one setting, with the stack up and `KINGSWALK_SPEED` matching `--speed`:
```
.venv\Scripts\python -m kingswalk.load prepare
.venv\Scripts\python -m kingswalk.load run --tag mytag --plants 1000 --samples 240 --speed 100
```

On k3d (one node, same machine), with the detector run as several copies:

| Detectors | Most plants at 100x with every target held | What gives out next |
|---|---|---|
| 1 | 1,000 | the detector |
| 2 | 3,000 | the detectors |
| 4 | 5,000 | the shared CPU: the ingest service and Kafka are at their limit too |

The cluster adds detectors by itself when their CPU passes 70%, up to 4. When the load jumps from 1,000 to 4,000
plants at once, it takes 2.5 to 3 minutes to reach 4, and alarms raised meanwhile come 6 to 11 s late (95th pct.)
where 4 detectors running all along stay under 2 s. Scaling on how far behind the detectors are (KEDA) was tried
against it and lost on how many alarms stayed the same as with 4 fixed detectors (`docs/DECISIONS.md`). One GPU
explains at most about 1.7 alarms a second, so the one-a-second limit on explanations leaves it room. To rerun in
the cluster: `deploy/k3d.sh load on`, `deploy/k3d.sh scale fixed 2` (or `hpa`, `keda`), then `kingswalk.load run
--k3d ...`, and `deploy/k3d.sh load off` after.

## Detection so far
Fault detection on 100 benchmark runs per fault at a 1% false-alarm rate, against the published numbers of Raszka et
al. (mean over the 17 detectable faults):

| Detector | Detection rate | Published | Median delay |
|---|---|---|---|
| Mahalanobis + naive difference, fused | 97.2% | 96.9% | 21 min |
| Mahalanobis distance | 95.0% | 94.9% | 21 min |
| PCA (12 components, SPE) | 72.2% | 70.0% | 39 min |
| Naive 90-minute difference | 70.3% | 69.4% | 27 min |

Some faults hide in normal noise for hours, so part of every "slow detection" is the data, not the detector. Each
faulty run is scored three ways: from the fault's start, from the first sample that differs from the same run without
the fault, and from the first sample where a signal leaves its normal noise.

![Fault 18: identical to normal operation, then a tiny difference, then past normal noise two hours in](docs/img/fault18_visibility.png)

Our own simulator's runs match the published dataset (largest per-signal mean difference 0.02 standard deviations),
so the detector fitted on it is used unchanged on live data.

## Naming the fault
After an alarm, a small classifier names which of the 17 observable faults is happening, from the signals in the
window that starts at the alarm. Scored once on 340 held-back runs (20 per fault):

| Window after the alarm | Right first guess | Right in top 3 | Loudest-signal rule |
|---|---|---|---|
| 2 hours (shipped) | 98.5% | 100% | 67.6% |
| 1 hour | 96.8% | 100% | 61.8% |
| 30 minutes | 92.1% | 98.8% | 55.0% |

The loudest-signal rule names the fault most often linked, in training, to the signal that moved most; the classifier
has to beat it. A logistic regression in numpy matched gradient boosting and a time-series convolution model within
2 points at 2 hours, so it ships without new dependencies. It scores 96.5% on our own simulator's runs.

## Does a local LLM help?
Before building on a language model, the same 340 held-back runs (30 minutes after the alarm) went to a small local
LLM (Qwen3.5-4B on vLLM) with the alarm, the signals that moved most and the fault list, once alone and once also
given the classifier's answer:

| Who names the fault | Right first guess |
|---|---|
| Classifier alone | 92.1% |
| LLM given the classifier's answer | 68.5% |
| LLM alone | 14.1% (random: 5.9%) |

Given the classifier's answer, the LLM never fixed one of its 27 mistakes and overrode 80 of its right answers, so
the fault the system shows is the classifier's; the LLM is kept for explaining, not naming. Five of the 17 faults
are described only as "unknown" in the original process paper, which caps the LLM alone. To rerun (needs an NVIDIA
GPU with 8 GB):
```
docker compose --profile gpu up -d --wait vllm
.venv\Scripts\python -m kingswalk.g1
```

## Held-out check
100 runs per fault (1,700 cases) were locked away during development and scored once, after the numbers above were
final:

| What | Development read | Held-out |
|---|---|---|
| Fused detector: detection rate / false alarms / median delay | 97.2% / 1.1% / 21 min | 97.2% / 1.1% / 24 min |
| Classifier, 2 hours after the alarm | 98.5% | 96.8% |
| Classifier, 30 minutes after the alarm | 92.1% | 90.7% |
| LLM given the classifier's answer | 68.5% | 69.6% (fixed 1 mistake, overrode 360 right answers) |
| LLM alone | 14.1% | 16.6% |

Rerun with `--split held_out` (detect) or `--half held_out` (specialist, g1).

The same held-out runs were later streamed through the whole system at once, 2,100 plants at 100 times real time
with the LLM explaining. The classifier's live answers equal its offline answers on all 1,690 cases (90.7%, 94.0%
and 96.7% at 30 minutes, 1 hour and 2 hours after the alarm), no sample was lost, and none of 1,238 explanations named
a different fault. That load is above what this machine handles (see above), so the detector fell behind and the
first answer to a HIGH alarm took 192 s (95th percentile) against a 10 s target.

The same read rerun on the local Kubernetes cluster, with the detector scaling itself out, gives identical answers on
all 1,690 cases, and the first answer to a HIGH alarm took 2.6 s (95th percentile). Explanations got slower there (95th
percentile 73 s against 23 s), which is still open.

## Plant graph
The plant is stored as a graph in Postgres (`data/plant_graph.json`): the five units, every valve and sensor under
the names alarms use (`XMEAS(9)`, `XMV(10)`), and the 20 control loops. It was drawn from the published flowsheet and
is tested against the simulator's own model and controller code. Load it and walk it upstream or downstream from any
node:
```
docker compose up -d --wait db
.venv\Scripts\python -m kingswalk.graph load
.venv\Scripts\python -m kingswalk.graph trace REACTOR --stop-at equipment
.venv\Scripts\python -m kingswalk.graph trace "XMV(10)" --kinds signal
```
The first trace lists what feeds the reactor up to the next unit; the second lists the sensors and controllers that
move the reactor cooling water valve. A published DEXPI model of the plant is used only as a local cross-check, never
committed (`docs/DATA.md`): `.venv\Scripts\python -m kingswalk.dexpi fetch` downloads it into `data/raw/dexpi/`.

## Alarm procedures
`procedures/` holds 104 alarm response records, one per signal and direction (`ARR-XMEAS(9)-HI`: likely causes, what
happens if it persists, what the operator checks and does), and 104 other plant procedures (startup, shutdown,
maintenance, normal changes). They were written by an agent with no file or web access, from a short plant brief and
template only, after the answer key per fault was committed, then reviewed. For each alarm, a query is built from the
alarm's own data (its top signals, their direction, the unit each sits on) and three ways of finding the right record
are scored on Rieth runs the detector alarmed on:
```
.venv\Scripts\python -m kingswalk.retrieval cases --split tune
.venv\Scripts\python -m kingswalk.retrieval score --split tune
.venv\Scripts\python -m kingswalk.embed fetch          # once, for --dense (pinned model, CPU)
.venv\Scripts\python -m kingswalk.retrieval score --split tune --dense
```
| Faults 1-14, recall@3 | tune | confirm |
|---|---|---|
| Lookup (the record named after each top signal and direction) | 0.408 | 0.400 |
| Always the three most common records | 0.333 | 0.333 |
| Keyword search (BM25) | 0.021 | not run |
| Embedding search (arctic-embed-m-v2.0) | 0.033 | not run |

Lookup beats both searches, and no claim is made for search on these records. At the first alarm the loudest signals
are mostly the separator and stripper levels, which every fault disturbs, not the signals a fault moves first; every
method follows the signals it is given.

So the agent's procedure search ranks signals by how far each moved in the alarm window instead, keeping only those
upstream of the alarm's signals in the plant graph (`retrieval score --split tune --trace`):

| Faults 1-14, recall@3 | tune | confirm |
|---|---|---|
| Lookup | 0.408 | 0.400 |
| All 52 signals ranked by how far they moved | 0.717 | 0.721 |
| The same, upstream in the plant graph only | 0.733 | 0.733 |

Ranking by movement is the gain (0.40 to 0.72). The graph adds 3 cases of 240 on confirm, within resampling noise
(95% interval -0.013 to +0.042), so the plant graph's contribution here is not shown.

## Triage agent
An agent triages one alarm with five tools served over MCP: walk the plant graph, look up the alarm, find its
procedures, ask the fault specialist, summarise signal trends. It runs on the local LLM with
at most 6 tool calls and ends with the fault, the procedure records and the unit where the fault starts, naming the
ids it relied on:
```
docker compose --profile gpu up -d --wait vllm
.venv\Scripts\python -m kingswalk.agent ALARM_ID
```
It is scored against the pipeline with no LLM (the specialist's class and the top 3 procedures) and against one LLM
call given the same evidence, on the alarms above with data up to the first answer (30 minutes after the alarm):
```
.venv\Scripts\python -m kingswalk.agent_eval load --split tune
.venv\Scripts\python -m kingswalk.agent_eval run --split tune --arm agent --tag T     # also pipeline, oneshot
.venv\Scripts\python -m kingswalk.agent_eval score --split tune --tag T
```
| Confirm, 340 alarms | no LLM | one LLM call | agent |
|---|---|---|---|
| Fault right | 0.909 | 0.124 | 0.882 |
| Right procedure in the first 3 (faults 1-14) | 0.762 | 0.446 | 0.746 |
| Right starting unit (faults 1-14) | 0.471 | 0.267 | 0.446 |
| Answers whose cited ids were all in what it was shown | - | 0.226 | 0.979 |
| Seconds per alarm (median) | 0.05 | 47.6 | 9.6 |

At the first answer the agent's fault class is the specialist's, so what it adds is the explanation. Its procedures
are slightly behind the no-LLM ranking (-1.7 points at 3), with no difference shown on the starting unit. It beats a
single LLM call given the same evidence on all three, and cites validly (98% of citing answers). Alarms near a trip
(HIGH) were not measured.

## Docs
`docs/STATUS.md` (current state), `docs/SPEC.md` (what has been built), `docs/DECISIONS.md` (why), `docs/DATA.md`
(data sources, terms, citations), `docs/RUNBOOK.md` (what to do when an alert fires).

## Data
Uses the Tennessee Eastman Process (Downs and Vogel, 1993), the Braatz group's closed-loop simulator code, and the
Rieth et al. (2017) simulation runs (public domain dedication). Full citations in `docs/DATA.md`.

## Licence
MIT.
