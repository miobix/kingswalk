# KingsWalk

[한국어](README.ko.md)

KingsWalk watches a chemical plant and handles its alarms the way an operator's alarm console would. It notices
when the plant's signals leave normal operation and raises an alarm, names the fault most likely behind it, explains
in plain words why the signals point there, and opens the response procedures to follow. The plant is the Tennessee
Eastman process, the standard public simulation of a chemical plant used to test monitoring methods. Everything runs
on one machine, the language model included; no paid model API is used.

**Demo: [miobix.github.io/kingswalk](https://miobix.github.io/kingswalk/)**, in English or Korean. It is recorded
from real runs and nothing in it is live: 8 hand-picked alarms from the benchmark data (one of them a case the system
gets wrong) and a replay of 100 plants that alarm at once (198 alarms). The [tour](#tour-of-the-demo) below shows
what each part of it is.

Built in 21 units over four cycles, one PR each; `docs/STATUS.md` says where it stands and what is open.

## What happens to an alarm
1. **Detection.** The plant reports 52 signals every 3 minutes of plant time. A detector compares each new sample
   with normal operation and raises a MEDIUM alarm when the plant has left it, or a HIGH alarm when a signal that can
   shut the plant down is getting close to its limit.
2. **Naming the fault.** A small trained classifier names which of the 17 detectable faults is happening, 30
   minutes, 1 hour and 2 hours after the alarm. On runs kept back until the end it was right first time on 90.7% of
   alarms at 30 minutes and 96.8% at 2 hours.
3. **Explanation.** A local language model (Qwen3.5-4B, served by vLLM) explains why the signals fit the
   classifier's answer. It does not pick the fault itself: it was much worse at that ([Does a local LLM help?](docs/FEATURES.md#does-a-local-llm-help)).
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

## Tour of the demo
The demo opens on **Highlights**: the 8 hand-picked alarms, plus the flood's alarms as they arrive on a replay clock
(Pause, Restart, speed). Open alarms are listed on the left, most urgent first; the plant overview shows which units
have them. **View** switches to the hand-picked cases alone or to the whole flood, **Show every alarm** lists all of
them instead of the first few, and the buttons on the right switch the language.

![The demo on first load: the demo bar, the alarm list and the plant overview](docs/img/demo-start.png)

Select an alarm to open it. **A** places it on the plant diagram: the signals the detector flagged are ringed, and
the lines feeding the unit its main signal measures are drawn in blue. **B** shows those signals' trends; the shaded
band runs from when the change began to the alarm. Here, plant F0EB: three signals moved together in a way normal
operation does not explain, though none left its normal range on its own.

![An open alarm: the plant diagram with the flagged signals, and their trends](docs/img/demo-alarm.png)

**C** gives the fault classifier's answer, here fault 5 (a step in the condenser cooling water inlet temperature), and
the agent's own answer: the same fault, where it thinks the fault starts and the procedures it picked. The 8
hand-picked alarms have no language model explanation (they were recorded without the GPU); 186 of the flood's 198
alarms have one, with the signals it names numbered on the diagram.

![The classifier's and the agent's answers for the same alarm](docs/img/demo-answer.png)

**D** lists the alarm response procedures, first for the alarm's own signals, then for the signals upstream that moved
most. Each was written in advance for one signal moving in one direction, like a page of an alarm response manual;
**Open** shows the whole record.

![Response procedures for the alarm's signals and the signals upstream](docs/img/demo-procedures.png)

One pick is a deliberate miss: plant AF2E, fault 1. The classifier and the agent both name the fault, but none of
the three procedures the agent picked is the one that applies. It is in the demo because this happens: the right
procedure is among the agent's first three for about 3 alarms in 4 ([Alarm procedures](docs/FEATURES.md#alarm-procedures)).

![The deliberate miss: the right fault, the wrong procedures](docs/img/demo-miss.png)

**Flood replay** plays 100 simulated plants that alarm within the same 13 minutes, 198 alarms in all. By default the
list keeps the first 4 HIGH and 6 MEDIUM alarms to arrive; here, at 60 times speed and 10 minutes in, the reactor has
four plants close to their pressure trip.

![The flood replay at 60 times speed: four HIGH alarms on the reactor](docs/img/demo-flood.png)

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
The first `up` downloads the base images (about 2.8 GB on disk) and builds the app image; with the images already
there, the build took 48 s and the start 27 s on the test machine. The last line runs one simulated plant, as fast as it can, that loses its A feed (fault 6) at sample 100. Within a
few seconds the console at http://127.0.0.1:8020/ shows a MEDIUM alarm, then a HIGH alarm as the reactor pressure
heads for its shutdown limit, each with the classifier's answer and its procedures. Without the language model the
console says the explanation is off. `/about` describes the plant.

The API listens on 127.0.0.1:8020, Postgres on 127.0.0.1:5436 and Kafka on 127.0.0.1:19092 (localhost only, no
auth). The classifier answers again at 10, 20 and 40 samples after the alarm; the console shows its latest answer
(earlier ones are in the `triage` table and `/alarms/{id}`).

**Explanations and the agent** (NVIDIA GPU): start vLLM with `docker compose --profile gpu up -d --wait vllm`
(127.0.0.1:8021; the first start downloads the pinned model). "Ask the agent" in the console then runs the agent on
the open alarm. For an explanation on every new alarm, set `KINGSWALK_LLM_URL=http://vllm:8000/v1/chat/completions`
before `docker compose up` ([Triage](docs/FEATURES.md#triage)). Stop vLLM after: it holds most of the GPU.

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
On Linux or macOS make the venv with `python3.14 -m venv .venv`. The suite takes about 6 minutes; 6 simulator tests
skip unless `gfortran` is installed (CI runs them).
The console's own tests: `npm test` in `web/`, and the browser test on the built demo with `npm run build:demo`, then
`npx playwright install chromium` once and `npm run test:e2e` (with `DEMO_URL=https://miobix.github.io/kingswalk/`
it tests the live demo instead).

**On local Kubernetes** (k3d, one node, beside compose):
```
deploy/k3d.sh up        # about 2 minutes on a fresh cluster; API on 127.0.0.1:8030
deploy/k3d.sh smoke     # a simulated fault run, detected, triaged and shown by the console's API inside the cluster
deploy/k3d.sh llm on    # vLLM on the GPU in the cluster (first time: weights download); llm off frees the GPU
deploy/k3d.sh smoke llm # the same run, with an LLM explanation for each alarm
deploy/k3d.sh rollout T # a new triage build, checked before it goes live (docs/FEATURES.md, "Releasing a new triage build")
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

## Results
Measured on the public benchmark runs (Rieth et al. 2017) and our own simulator; every number, how it was measured
and how to rerun it is in [docs/FEATURES.md](docs/FEATURES.md). "Held-out" runs were locked away during development
and scored once at the end.

| What | Result |
|---|---|
| [Detection](docs/FEATURES.md#detection), held-out, at 1.1% false alarms | 97.2% of faulty runs detected, median 24 min after the fault starts (Raszka et al. report 96.9% for the same detector) |
| [Naming the fault](docs/FEATURES.md#naming-the-fault), held-out, first guess | 90.7% 30 minutes after the alarm, 96.8% after 2 hours |
| [The local LLM naming the fault](docs/FEATURES.md#does-a-local-llm-help), held-out | 16.6% alone, 69.6% given the classifier's answer: so the classifier names it and the LLM explains |
| [Live against offline](docs/FEATURES.md#held-out-check), 2,100 held-out plants streamed at once in the cluster | the same answer on all 1,690 cases; first answer to a HIGH alarm 2.6 s (95th pct.) |
| [Response procedures](docs/FEATURES.md#alarm-procedures), right one in the first 3 (faults 1-14, confirm runs) | 0.733, against 0.400 for looking up the alarm's own signals |
| [Agent](docs/FEATURES.md#triage-agent), 340 confirm alarms | fault right 88.2%, procedure in the first 3 74.6% (the pipeline without an LLM: 90.9% and 76.2%); cited ids all valid in 97.9% of answers; 9.6 s per alarm |
| [Load](docs/FEATURES.md#how-much-it-can-take), 100 times real time, LLM off | 1,500 plants on compose (833 samples/s), 5,000 on k3d with 4 detectors, every target held |
| [Release check](docs/FEATURES.md#releasing-a-new-triage-build) | a deliberately broken triage build and a deliberately slow one were both held and put back |

## Docs
`docs/FEATURES.md` (how each part works, results, reruns), `docs/STATUS.md` (current state), `docs/SPEC.md` (what has been built), `docs/DECISIONS.md` (why), `docs/DATA.md`
(data sources, terms, citations), `docs/RUNBOOK.md` (what to do when an alert fires).

## Data
Uses the Tennessee Eastman Process (Downs and Vogel, 1993), the Braatz group's closed-loop simulator code, and the
Rieth et al. (2017) simulation runs (public domain dedication). Full citations in `docs/DATA.md`.

## The name
Named after Kingsport, Tennessee: Downs and Vogel of Eastman Chemical Company, Kingsport, published the Tennessee
Eastman process in 1993 (its chemicals left unnamed, A to H). *Walk* for the walk along the plant graph each alarm
gets, and after [EulerWalk](https://github.com/miobix/eulerwalk), the project KingsWalk continues: EulerWalk stopped for lack of usable data, so KingsWalk
started from public data, the Tennessee Eastman benchmark, and built the idea around it.

## Licence
MIT.
