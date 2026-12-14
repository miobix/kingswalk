# SPEC (contract: what has been built; one section per shipped unit)

*Keep accurate. When the build deviates, change this file in the same commit and log why in `DECISIONS.md`.*

## 0. Unit 0: scaffold
- **Service:** FastAPI app `kingswalk.app`, `GET /health` returns `{"status": "ok", "postgres": <server version>}`, or
  503 when the database is unreachable.
- **Compose:** `app` (port 127.0.0.1:8020, healthcheck on `/health`, waits for a healthy db) and `db` (Postgres 18 in
  the `pgvector/pgvector` image, port 127.0.0.1:5436, named volume); json-file log rotation on both.
- **Image:** `python:3.14.10-slim-trixie` by digest, dependencies installed with `--require-hashes`, non-root user,
  allowlist `.dockerignore`.
- **CI** (`.github/workflows/ci.yml`): `test` runs pytest against a Postgres service container; `compose` builds the
  image, runs `docker compose up --build --wait` and curls `/health`. Actions pinned by commit SHA.
- **Tests:** each test creates and drops its own database; the 503 path is tested with an unreachable server.
- **Done when:** CI green; the stack comes up healthy locally.

## 1. Unit 1: simulator service
- **Source:** the Braatz closed-loop TEP (`temain_mod.f`, `teprob.f`) vendored in `sim/` from
  `camaramm/tennessee-eastman-profBraatz` at `0643318`, with its licence (`sim/LICENSE`, also copied into the image).
  Changes: seed passed in through `COMMON/KWSEED/` instead of hard-coded in `TEINIT`; inputs read from stdin; output
  files and progress prints removed; one line per sample on stdout. Plant model and controllers untouched.
- **Binary contract:** stdin `SEED NSAMPLES NFAULTS`, then `NFAULTS` lines `IDV ONSET`. Stdout: one line per 180 s
  sample, `sample xmeas(1..41) xmv(1..11)` in `ES25.16`. Integration step 1 s; about 36,000x real time.
- **Fault onset:** a fault with onset `N` is active from the integration step after sample `N` is recorded, so
  samples 1..N equal the fault-free run with the same seed and sample N+1 is the first affected (the Rieth
  convention: "introduced after sample 20/160"). Onset 0 = faulty from the start. Faults IDV 1-20, each with its own
  onset.
- **Wrapper:** `python -m kingswalk.sim --seed S --samples N --fault IDV[:ONSET] ... --speed X --plant-id P
  --run-id R` writes JSON lines with the fields of the future `SensorSample` (`plant_id`, `run_id`, `sample`,
  `time_ms` = sample x 180 000, `xmeas`, `xmv`, `active_faults` as ground truth). `--speed` is simulated seconds per
  real second (0 = unpaced). Seed in [1, 2^32).
- **Image:** the `kingswalk` image builds the binary in a `gcc:14.2.0` stage (pinned by digest; gfortran
  `-std=legacy -O2`, runtime libraries static) and installs it as `/usr/local/bin/tep`.
- **Record runs come from the image.** CI checks the image's output for seed 42, 200 samples, IDV(4) at 20 against
  `sim/golden.sha256`; any toolchain or source change that alters the numbers fails there.
- **Tests:** same inputs give the same bytes, a different seed differs; first differing sample is onset + 1 for
  IDV 1, 4 and 6; record shape and `active_faults`; pacing; bad fault arguments rejected. They compile with gfortran
  when no binary is given, skip without one locally and fail in CI.
- **Done when:** CI green, including the golden checksum.

## 2. Unit 2: TEP benchmark data
- **Source:** Rieth et al. (2017), Harvard Dataverse DOI 10.7910/DVN/6C3JR1, v1.0: four `.RData` files, fault-free
  and faulty (IDV 1-20), training (500 runs x 500 samples, fault after sample 20) and testing (500 runs x 960
  samples, fault after sample 160), 52 signals each. Downloaded by hand in a browser into `data/raw/` (git-ignored);
  see `docs/DATA.md`.
- **Loader:** `python -m kingswalk.rieth [--raw data/raw] [--out data/local/rieth]` reads each file with `pyreadr`,
  checks its md5 against the recorded value (equal to Dataverse's own checksums), checks columns
  (`faultNumber, simulationRun, sample, xmeas_1..41, xmv_1..11`), row count and the exact sets of faults, runs and
  samples, then writes one Parquet file per source (keys as int16, the source md5 in the schema metadata).
- **Idempotent, never overwrites:** a Parquet file already built from the same md5 is skipped; one built from a
  different source raises instead of being replaced. Writes go to a temp file and are renamed into place.
- **Splits:** `data/splits.json`, committed and pinned by sha256 in `kingswalk/rieth.py`; `splits()` refuses a changed
  file and `split_id()` (first 12 hex digits) names the split in every result. `read_split(name, out_dir)` reads a
  split's runs by Parquet filter. Run-disjoint: a run number keeps its fault-free and faulty twins in the same split.

  | Split | Runs (fault-free and faulty) | Used for |
  |---|---|---|
  | train | training 1-400 | fitting |
  | calibration | fault-free training 401-500 | thresholds (normal data only) |
  | tune / confirm | testing 1-20 / 21-40 | iteration / scored once per gate |
  | benchmark | testing 1-100 (contains tune and confirm) | published-comparison replication |
  | free | testing 101-300 (101-400 until 2026-12-01) | replays, load tests, demos; never scored |
  | sealed | testing 301-400 | read once, at the final evaluation |
  | held_out | testing 401-500 | cycle ends only |

  `held_out` and `sealed` are locked (`rieth.LOCKED`): `split_runs` and `read_split` refuse them from a tree with
  uncommitted changes, so every read names its commit.
- **Verified on the full data:** counts as described; in all 20 faults x 500 runs of both files, the faulty run equals
  the fault-free run with the same `simulationRun` up to the onset, and sample 21 (training) or 161 (testing) is the
  first that can differ. False-alarm rates are measured on fault-free runs only.
- **Tests:** conversion, idempotence, refusal of a changed source or a wrong md5, wrong counts leave no output, splits
  fixed and run-disjoint, `read_split` filters by run. They use small synthetic `.RData` files, so they need no
  download.
- **Done when:** counts match the dataset's description; splits committed; CI green.

## 3. Unit 3: detection benchmark
- **Visibility table:** `python -m kingswalk.visibility` -> `data/visibility.csv` (committed, sha256-pinned in
  `kingswalk/visibility.py`). Per faulty run of both Rieth files: `first_visible`, the first sample that differs from
  the fault-free twin with the same `simulationRun`, and `first_past_noise`, the first sample whose largest gap to the
  twin reaches 1σ (σ per signal over the calibration split). Building raises if any run differs before its onset;
  a rebuild that differs from the committed file is refused.
- **Detectors** (`kingswalk/detect.py`, numpy only), after Raszka et al.: signals standardized on the train split's
  fault-free runs; PCA (12 components) and DPCA (lags 0-2, 156 variables, 41 components) with SPE and T²;
  full-covariance Mahalanobis (MD), static and dynamic (lag 2, Ledoit-Wolf, checked against scikit-learn 1.8.0 in a
  test); naive 30-sample difference aggregated by MD (Ledoit-Wolf, fitted on the train split); fusion MD + naive by
  Tippett's rule (max of -log p).
- **Thresholds:** marginal conformal p-values, alarm at p <= 1%, from the calibration split (fault-free training runs
  401-500, 50-sample burn-in). Fusion takes p-values against runs 401-450 and its threshold from 451-500.
- **Scoring** (`python -m kingswalk.detect` -> `results/detection.json`, with the split id and the table hash):
  - false-alarm rate on the benchmark's fault-free runs only (samples 51-960);
  - detection rate on samples 161-960 of faulty benchmark runs 1-100; means over 20 faults and over the 17
    detectable ones (3, 9 and 15 excluded);
  - delay = samples from onset to the first of 3 consecutive alarms;
  - the same rate and delay from `first_visible` (a hard limit: earlier samples are identical to normal data) and
    from `first_past_noise` (a reference point, not a limit: a multivariate score can alarm before any single
    signal leaves 1σ, so this delay is signed).
- **Shift check:** `python -m kingswalk.shift generate --out DIR` runs in the image and writes 100 fault-free runs
  (seeds 1-100) and 5 runs per detectable fault (seeds 1-5, fault after sample 160, 960 samples) in the Rieth schema;
  `python -m kingswalk.shift check` scores them with the Rieth-fitted detectors -> `results/shift.json`. Pass:
  false-alarm rate within 0.5-2%, every detectable fault within 10 points of the benchmark, and per-signal
  standardized mean differences reported above 0.5.
- **Tests:** conformal p-values, the consecutive-alarm rule, Ledoit-Wolf (pinned to scikit-learn's numbers),
  detectors holding the alarm level and catching a shift on synthetic data, the visibility logic and table pin.
- **Done when:** the Raszka replication is within 3 points for the naive difference, PCA-SPE and MD (or the gap is
  explained) and the shift check is decided.

## 4. Unit 4: fault specialist and its eval set
- **Task:** after an alarm, name the fault among the 17 observable ones (faults 3, 9 and 15 are not classes; their
  runs are reported apart, with how often they alarm and what the specialist calls them).
- **Cases** (`kingswalk/evalset.py`): one per faulty run of the train, tune and confirm splits. The window is the W
  samples starting at the first fusion alarm (unit 3's MD + naive difference, Rieth-fitted, 1%, 3 in a row) at or
  after the onset, in z units of the train split's fault-free runs. Secondary: the W samples after the onset. A run
  with no alarm before its last W samples gets no case and is counted as a miss per fault. W is 10, 20 or 40 samples
  (30 min, 1 h, 2 h).
- **Audit** (`python -m kingswalk.evalset audit [--anchor onset]` -> `results/evalset-audit-<anchor>-w<W>.json`):
  cases and misses per fault and split, a check that tune and confirm share no run, blind guess floors (most common
  class, judged overall; random among the 17), the loudest-signal baseline (signal with the largest mean |z| in the
  window, mapped to the fault it most often tops in train), and an oracle from the visibility table (share of a
  fault's train windows holding a sample past noise; under 0.5 flags the fault). A floor above 0.30 top-1 makes a
  fault reported-only.
- **Specialist** (`kingswalk/specialist.py`, numpy only): multinomial logistic regression (L2 1e-3, bias unpenalised,
  3,000 Nesterov steps from zero, so deterministic) on each signal's mean, standard deviation and slope over the
  window (156 features). Shipped: alarm-anchored, W = 40, chosen on tune.
- **Scoring** (`python -m kingswalk.specialist [--half confirm]` -> `results/specialist-<half>.json`): every anchor
  and W, with top-1, top-3, macro-F1, per-fault top-1 and top-3, distinct labels, the margin over the loudest-signal
  baseline overall and per fault, top-1 split by whether the window holds a sample past noise, misses and faults 3,
  9, 15. Confirm is read once per decision.
- **Shift check** (tune run): the Rieth-trained specialist on our simulator's faulty runs (unit 3's 5 per fault,
  windows from the same fusion alarms). Pass: top-1 within 10 points of tune.
- **Tests:** window cutting and misses, the loudest-signal mapping, scoring, features, determinism and separation on
  synthetic data.
- **Done when:** the eval set discriminates (no fault reported-only on the primary windows), floors and scores are
  committed, and the shift check is decided.

## 5. Unit 5: gate G1, specialist alone vs the local LLM
- **Question:** does a local small LLM add anything over the specialist it is given? Decided once, on confirm, by a
  rule fixed before any score.
- **Cases:** the unit 4 eval set at alarm-anchored W = 10 (30 minutes after the alarm, the system's first answer):
  17 observable faults x 20 runs = 340 on tune and 340 on confirm, no detector misses.
- **Arms** (`kingswalk/g1.py`, same cases and evidence): **S**, the W = 10 specialist's top-1; **L**, the LLM given a
  process description, the alarm, the 8 of 52 signals with the largest RMS z in the window (mean z, sd, change over
  the window) and the 17 faults with their Downs and Vogel descriptions; **L+S**, as L plus the specialist's label and
  probability. Faults 16-20 are described only as "Unknown", so every arm also reports top-1 on named faults (1-14)
  and on 16-20.
- **LLM:** Qwen3.5-4B w4a16 (RedHatAI, pinned revision) on vLLM (`docker compose --profile gpu up -d vllm`,
  127.0.0.1:8021, 8,192 context); temperature 0, thinking off, at most 1,500 tokens. One reader for every arm: the
  first fault number on the last `Answer:` line; none is a no-answer and counts as wrong.
- **Decision rule:** accuracy claim if L+S beats S by at least 3 points of top-1 and wins more cases than it loses
  with a two-sided sign test p < 0.05; otherwise the explanation claim (the fault class shown is the specialist's,
  and the LLM is judged on what the specialist cannot give).
- **Run** (`python -m kingswalk.g1 [--half confirm] [--prompt p1]` -> `results/g1-<half>-<prompt>.json`): per arm
  top-1, named and unknown top-1, no-answers, distinct answers, per-fault top-1; wins, losses, p and the claim; every
  reply's text. At most 3 prompt iterations on tune; confirm read once. `results/g1-looked-tune.json` lists the tune
  cases read while shaping prompts.
- **Tests:** reader probes (each fault's gold in 8 phrasings a model might use reads back as gold), no-answer cases,
  the sign test, the decision rule, and the prompt's contents.
- **Done when:** the gate is decided on confirm and logged.

## 6. Cycle 1 close: held-out run
- **Held-out split** (testing runs 401-500, never read during development): `python -m kingswalk.detect --split
  held_out` -> `results/detection-held_out.json`; `python -m kingswalk.specialist --half held_out` and
  `python -m kingswalk.g1 --half held_out --prompt p1` -> `results/<name>-held_out[-p1].json`. Same code, fits and
  thresholds as the development reads; `evalset.build` loads only the splits a run asks for, so development runs
  never touch held-out data. Development results regenerate byte-identical.
- **Lock:** no change may cite a held-out number. A problem it shows is fixed and measured on tune or confirm and
  logged as seen on held-out; if held-out ever drives a change, it is declared burned in DECISIONS, and the sealed
  split remains the one clean final test.
- **Done when:** all three are scored once and logged, with no change to any decision.

## 7. Unit 6: Kafka and the sensor schema
- **Broker:** Apache Kafka 4.4.0 in KRaft mode (no ZooKeeper), one node in compose; containers use `kafka:9092`, the
  host `127.0.0.1:19092`. Topics are never auto-created: code creates them with their partitions and retention.
- **Topic `sensor.samples`:** 12 partitions, 7 days retention, key = plant id, so one plant's samples stay in order in
  one partition.
- **Schema** (`proto/kingswalk/v1/sensor.proto`): `SensorSample {plant_id, run_id, sample, time_ms, xmeas[41],
  xmv[11], active_faults}`, the simulator's JSON record field for field. Python code is generated into
  `kingswalk/v1/` with `grpcio-tools` and committed; a test regenerates it and fails on any difference. Versioning
  rule: fields are only added, never renumbered or retyped (`buf lint` and `buf breaking` against the base branch in
  CI); a new major version gets a new package (`kingswalk.v2`) and a new topic.
- **Producer:** `python -m kingswalk.sim ... --kafka BOOTSTRAP` publishes instead of printing; one process per plant
  (replicas = virtual plants), paced by `--speed`. Idempotent producer (`enable.idempotence`): a broker restart is
  retried without duplicates or reordering; the run fails if any message is undelivered.
- **Consumer:** `python -m kingswalk.stream --group G` reads the topic as a consumer group and prints JSON lines with
  the partition. Offsets are stored only after a message is handed on (at-least-once); a group resumes where it
  stopped, another group reads everything independently.
- **Tests:** exact round trip, keys per plant, schema evolution both ways (a consumer on the current schema reads a
  message with an added field and passes it on; a newer consumer reads an old message with the default), generated
  code fresh; against a real broker (required in CI, skipped locally without one): 3 plants x 30 samples arrive in
  order, each plant in one partition, a second group reads all, a finished group reads nothing.
- **Done when:** the 52 signals stream at 1x and 100x through the broker from the image, and the evolution test passes.

## 8. Unit 7: event log and reliable consumption
- **Event log** (Postgres `event_log`, key `(plant_id, run_id, sample)`): every sensor sample, inserted with
  `ON CONFLICT DO NOTHING`, so a redelivered or duplicated message changes nothing. Tables are created by code on
  connect (`kingswalk/db.py`, under an advisory lock so replicas starting together do not race).
- **Ingest consumer** (`python -m kingswalk.ingest run`, the `ingest` service in compose, group `ingest`): reads
  `sensor.samples` and its retry topics in batches of up to 500, writes a batch in one transaction, then commits the
  offsets of exactly the messages handled (at-least-once). Stops cleanly on SIGTERM. Healthy while the loop turns
  (heartbeat file, 30 s).
- **Failure routing:**
  - Permanent (undecodable bytes; empty plant or run id, sample < 1, not 41 + 11 signals): straight to
    `sensor.samples.dlq`.
  - A row Postgres refuses (the batch falls back to one savepoint per row to find it): `sensor.samples.retry.1`, `.2`,
    `.3` with 5 s, 30 s and 120 s backoff, then the dead-letter topic. A retry message not yet due rewinds and pauses
    its partition until it is; other partitions keep flowing.
  - Database unreachable: nothing is routed; the batch waits with capped backoff (1 s doubling to 30 s, one log line
    per attempt) and offsets stay uncommitted.
  - Copies to retry or dead-letter topics are flushed before the source offset is committed. Headers: `x-error`,
    `x-attempt`, `x-origin` (the source topic).
- **Topics:** retry topics 1 partition, 1 day; dead-letter 1 partition, 30 days; created by code with the main topic.
- **Replay** (`python -m kingswalk.ingest replay [--by NAME]`): sends every dead-lettered message back to its
  origin as a fresh message (attempt count restarts) and records each in `dlq_replay` (DLQ partition and offset,
  target topic, error, who, when); group `sensor.samples.dlq-replay`, so a second replay sends nothing again.
- **Tests:** valid rows and four kinds of poison; a database outage outlasted with reconnects; against Kafka and
  Postgres: 40 samples sent twice and re-read by a second group leave 40 rows with nothing routed; poison reaches the
  dead-letter topic once with its reason; rows refused by an injected constraint go through three retries with the
  backoff respected, reach the dead-letter topic, and after the constraint is dropped a replay restores all of them.
- **Done when:** poison messages reach the dead-letter topic, replay restores them, duplicates are harmless; the CI
  compose job checks that 50 streamed samples land in the event log exactly once.

## 9. Unit 8: streaming detection and alarms
- **Detector file** (`data/detector.npz`, sha256 pinned in `kingswalk/alarms.py`): the unit 3 fusion (Mahalanobis +
  naive 30-sample difference) fitted on the train split and calibrated on the calibration split; means, inverse
  covariances and the sorted calibration scores the conformal p-values need (587 KB, derived from public-domain
  Rieth runs). Rebuilt byte-identical by `python -m kingswalk.detect --export data/detector.npz`.
- **Detector service** (`python -m kingswalk.alarms run`, the `detector` service, group `detector`): reads
  `sensor.samples`, keeps per plant only the last 31 standardized samples, and raises to the `alarms` topic
  (6 partitions, 30 days, key = plant id). Alarms are flushed before the offsets that raised them are committed.
  Duplicate or older samples of a plant are skipped; a gap restarts its window. Invalid samples are skipped (ingest
  dead-letters the same message). Healthy while the loop turns (heartbeat file, 30 s).
- **Two alarm sources**, each raised after 3 consecutive samples over its threshold, never before sample 51:
  - `detector`, **MEDIUM**: fused p-value at most 1%. Signals: top 3 contributors of the louder detector.
  - `pretrip`, **HIGH**: a shutdown variable (XMEAS 7, 8, 9, 12, 15) has used at least **T = 0.45** of its margin
    from normal (training mean) to its shutdown limit (`sim/teprob.f:702-710`, levels converted with lines 686-693).
    Signals: the variables over T. LOW is defined but unused.
- **Repeats:** after a raise, the same plant, run and source raise nothing new until 20 samples pass without a
  qualifying run. The last sample of each qualifying run is kept in Redis (`kingswalk:active:<plant>:<run>:<source>`,
  1-day expiry), so a detector that restarts or takes over a plant mid-fault does not raise it again. Counted in
  samples, so it holds at any replay speed. Without Redis alarms are still raised (repeats possible), with one log
  line per outage and a 5 s back-off between attempts.
- **Shelving:** `python -m kingswalk.alarms shelve <plant> --minutes M` (`unshelve` to end it) sets a Redis key
  with that expiry; alarms raised meanwhile are still emitted and stored, with `shelved = true`.
- **Contract** (`proto/kingswalk/v1/alarm.proto`): `Alarm` with `alarm_id` = `plant/run/onset/source` (the
  idempotency key), plant, run, onset and raising sample, priority, signals, statistic and threshold, shelved,
  source. Fields are only added.
- **Projection** (`python -m kingswalk.ingest run --source alarms`, the `alarm-projection` service, group
  `alarm-projection`): the ingest consumer with an alarm sink writes the Postgres `alarm` table keyed on `alarm_id`
  (`ON CONFLICT DO NOTHING`), with the same retry and dead-letter topics (`alarms.retry.N`, `alarms.dlq`) and replay
  (`ingest replay --source alarms`).
- **T, tuned and confirmed** (`python -m kingswalk.alarms pretrip --half tune|confirm`, in the image): our simulator,
  faults 0-20, 48 h, onset 160. Criterion fixed before computing: the largest T on 0.30-0.95 (step 0.05) with no
  fault-free alarm and at least 95% of runs that reach a shutdown limit warned at least 30 min ahead. Tune (seeds
  1-20): T 0.45, 42/44. Confirm (seeds 21-40, once): passed, 0 fault-free alarms, 42/43, median warning 3.6 h,
  minimum 0.25 h. Faults 6 and 18 give 40 of the 44 tune trips; the claim covers single faults that trip in our
  simulator, nothing else.
- **Tests:** the streaming detector gives the batch detector's p-value on every sample and its first alarm on each
  run (synthetic fit); chatter within 20 samples is one alarm; nothing during burn-in; a restart mid-fault raises
  nothing new; alarms without Redis; shelved alarms flagged; limits follow teprob; a pressure excursion raises a HIGH
  pre-trip alarm; against Kafka and Redis, two detector groups reading the same samples raise one alarm per source;
  the projection keeps one row per alarm and dead-letters an undecodable one.
- **Done when:** replayed runs raise the expected alarms and repeats are suppressed; the CI compose job checks that a
  fault-6 run (seed 3, onset 100) projects exactly a detector alarm at onset 101 and a pre-trip alarm at onset 159.

## 10. Unit 9: gRPC triage contract
- **Contract** (`proto/kingswalk/v1/triage.proto`, buf STANDARD lint): `TriageService` with `Assess(AssessRequest)`
  (labels the window of samples the caller sends) and `Follow(FollowRequest)` (server stream: one result each time
  the window after the alarm's anchor reaches a trained size, then ends). `TriageResult`: alarm id, fault class
  (0 = window too short), confidence, explanation, citations (empty for now), path (`specialist`), window size,
  first sample (anchor) and last sample of the window. `Alarm` gained `detector_onset_sample` (field 12). Fields are
  only added; generated code is committed and checked fresh by a test.
- **Specialist file** (`data/specialist.npz`, sha256 pinned in `kingswalk/specialist.py`): the alarm-anchored
  logistic regression fitted on the train split at W 10, 20 and 40, as the tune scorer fits it, plus the detector's
  standardization. Built by `python -m kingswalk.specialist --export data/specialist.npz` (about 3 min).
- **Triage service** (`python -m kingswalk.triage serve`, the `triage` service, gRPC on `triage:50051` inside the
  compose network): `Follow` reads the plant's samples from `event_log` (polled every 1 s), waits for a missing
  sample rather than skipping it, and labels on the largest trained window covered. The caller's deadline bounds the
  whole stream; on expiry the server's handler is cancelled and counted. Healthy while it serves (heartbeat file).
- **Anchor:** a detector alarm is labelled from its onset. A pre-trip alarm is labelled from the onset of the same
  run's latest detector alarm, which the detector stamps on it (the window the specialist was trained on); if the
  alarm carries none, from the `alarm` table; else from its own onset (the explanation says which).
- **Dispatcher** (`python -m kingswalk.triage dispatch`, the `triage-dispatch` service, group `triage-dispatch`):
  reads `alarms`, skips shelved ones, opens one `Follow` per alarm (asyncio, many at once) with `wait_for_ready` and a
  deadline of 46 samples of plant time at `--speed` (default 1x: 2.3 h; `--deadline` overrides), and stores each
  result in the `triage` table, keyed `(alarm_id, path, window_samples)`, `ON CONFLICT DO NOTHING`. Offsets are
  committed only below the oldest alarm still followed, so a restart follows unfinished alarms again. A missed
  deadline is logged and counted, never retried. Postgres down: storing retries until it is back.
- **Eval read, tune half** (`python -m kingswalk.triage_eval replay --tag T --speed 100`, then `score --tag T`;
  `results/triage-tune.json`): all 420 Rieth tune runs (faults 0-20, runs 1-20) replayed through the running stack
  as concurrent plants at 100x (1.8 s per sample, 29 min). Scored on each observable run's first detector alarm
  after the fault's onset:

  | Window after the alarm | Right first guess (340 runs) | Same label as batch | Wall time to stored result p50 / p95 |
  |---|---|---|---|
  | W 10 (30 min) | 91.8% | 340 / 340 | 0.60 / 0.95 s |
  | W 20 (1 h) | 96.5% | 340 / 340 | 0.76 / 1.13 s |
  | W 40 (2 h) | 97.9% | 340 / 340 | 0.64 / 1.00 s |

  Every streamed alarm onset equals the batch first alarm; top-1 equals `results/specialist-tune.json`. Latency is
  measured from the later of window end and raise to the stored row; no result landed after the plant's next sample
  (lag 0 samples at p95 and max). Pre-trip alarms: 214, all anchored on a detector alarm, top-1 86.4% / 94.9% /
  100% at W 10 / 20 / 40, p95 1.7 s. Fault-free runs raised 4 alarms; faults 3, 9, 15 raised 20 (reported apart). One
  alarm (sample 955 of 960) has no result: its window ends after the run.
- **Tests:** exported labels equal the fitted specialist; the pinned file uses the detector's scaling; `Follow`
  streams a result per window as rows land and waits for a late sample; a deadline exceeded reaches the client and
  cancels the server's handler; pre-trip anchoring order; the commit rule; against Kafka, the dispatcher stores every
  window, skips shelved alarms and commits; a missed deadline is counted, not retried; the detector stamps the run's
  latest detector onset on a pre-trip alarm. The CI compose job checks the fault-6 run's six triage rows (both
  alarms at W 10, 20, 40, anchored at sample 101, IDV 6).

## 11. Unit 10: floods
- **Explanations** (`kingswalk/explain.py`): with `LLM_URL` set (compose: `KINGSWALK_LLM_URL`, empty by default), the
  triage service asks the local LLM once per alarm, after its first specialist result, why the signals fit the
  specialist's fault. The prompt names that fault and gives the evidence; it has no fault list. The answer is stored
  as `path = llm` with the specialist's `fault_class`; a reply that names any other IDV is stored with a
  `[names IDV(n), not the specialist's IDV(f)]` prefix and counted. Max 300 tokens, thinking off.
- **Guards in front of the LLM** (in the triage service, not the dispatcher: deviation, the LLM is the scarce
  resource and the service calls it): HIGH alarms are served before MEDIUM from one queue of 32; when it is full a new
  HIGH evicts the oldest queued MEDIUM, anything else is refused. 4 workers (vLLM `max-num-seqs`). A token bucket in
  Redis (1 call/s, burst 4, Lua on Redis's clock, shared by replicas; Redis down: fails open, the workers still bound
  the load). A breaker opens after 5 failures in a row, for 30 s, then lets one probe through. Each call's timeout is
  20 s or what is left of the stream's deadline minus 1 s, whichever is less. Whatever is not explained gets a
  `path = shed` row with the reason (`queue full`, `evicted`, `circuit open`, `deadline`, `llm error <type>`); the
  specialist rows stand.
- **Streams end on silence:** `FollowRequest.idle_s` (field 2, added). `Follow` ends when the window has not grown for
  that long; the dispatcher sets it to 10 samples of plant time at `--speed` (compose: `KINGSWALK_SPEED`, default 1),
  so an alarm whose window outlives its run no longer holds its partition's offset until the deadline.
- **Latest answer per alarm:** view `triage_current` (largest window; at equal window `llm`, then `specialist`).
- **Flood read** (`python -m kingswalk.flood run --tag T` in the image, then `score --tag T` on the host;
  `results/flood.json`, tag `flood10-a`): settings fixed before running. 100 simulator plants (seeds 101-200), three
  distinct faults each at samples 160, 200, 240, fault 6 first on every 4th plant, 480 samples, all started together
  at 100x; vLLM (Qwen3.5-4B w4a16) serving.

  | | Alarms | System delay p50 / p95 / p99 | Alarm to first answer p95 | Explanation after first answer p50 / p95 | Shed |
  |---|---|---|---|---|---|
  | HIGH | 95 | 0.68 / 1.41 / 1.78 s | 1.41 s | 2.6 / 9.8 s | 0 |
  | MEDIUM | 103 | 0.78 / 1.11 / 1.12 s | 14.3 s | 25.1 / 35.1 s | 11 (queue full) |

  System delay: stored row minus ingest of the later of window end and raise (unit 9's definition). Alarm to first
  answer: from ingest of the raising sample, so it includes the wait for the window (7 samples for a detector alarm;
  none for a pre-trip alarm, whose window starts at the earlier detector alarm). 187 explanations, 0 name another
  fault. Nothing lost: 48,000 of 48,000 samples stored, every alarm triaged, no deadline missed. HIGH alarms: 30 on
  the 25 fault-6 plants, 65 on the other 75 (the pre-trip threshold was tuned on single faults; reported, not retuned).
- **Tests:** breaker opens, probes once, closes or reopens; HIGH served first, a HIGH evicts the oldest MEDIUM and a
  full queue sheds; the explanation keeps the specialist's fault and flags others; LLM errors shed and open the
  breaker; a call that would outlive the deadline is not made; the bucket paces in Redis and fails open without it;
  `Follow` adds exactly one explanation and ends on silence; `triage_current` picks the latest; the flood scenarios
  are fixed and the scorer counts latency, shed, contradictions and losses (an unmeasured target reads as not
  measured, not passed).

## 12. Unit 11: load test
- **Runner** (`kingswalk/load.py`, on the host against the compose stack): `prepare` generates 20 simulator runs once
  in the image (seeds 201-220, fault = seed - 200 at sample 60, 240 samples) and caches them in `data/local/load/`;
  `run --tag T --plants N --samples S --speed X` replays plant i as `load-<i>` (seed 201 + i mod 20) under run id T
  from memory, starts staggered evenly over one sample interval, one producer. The generator is kept apart from the
  stack, and its own send slip is reported; a cell whose slip p99 exceeds 1 s is void. The dispatcher must run at the
  same pace (`KINGSWALK_SPEED`). The LLM is off: triage is specialist-only (the GPU limit is the flood's, section 11).
- **Measured per cell** (`results/load-<tag>.json`, write-once): ingest lag per sample = `event_log.ingested_at` minus
  its scheduled send time (pacing is fixed, so no schema change; Postgres's clock offset from the host is measured
  and removed); detection to alarm = alarm stored minus ingest of the raising sample; first triage = unit 9's system
  delay; p50/p95/p99/max of each; committed lag of the `ingest`, `detector`, `alarm-projection` and
  `triage-dispatch` groups and `docker stats` CPU and memory per service every 5 s; produced vs stored samples;
  event-log bytes per row.
- **Pass rule, fixed before any run:** ingest lag p99 under 30 s, the last sample ingested within 30 s of its scheduled
  time, detection to alarm p95 under 5 s, nothing lost (every sample stored, every unshelved alarm with a specialist
  row). Alarms whose onset leaves no room for a 10-sample window before the run ends are reported apart, not counted
  (deviation, DECISIONS). The knee is the lowest-rate failing cell; its cause is the group whose lag grows and the
  service at its CPU limit.
- **Results** (idle machine, Docker Desktop with 12 CPUs; 120 samples per plant at 10x, 240 at 100x; seconds):

  | Speed | Plants | Samples/s | Ingest lag p50 / p95 / p99 | Detection to alarm p50 / p95 / p99 | First triage p50 / p95 / p99 | Detector lag max (msgs) | CPU % detector / ingest / Postgres (mean) | Stored | Verdict |
  |---|---|---|---|---|---|---|---|---|---|
  | 10x | 10 | 0.6 | 0.51 / 0.96 / 1.00 | 0.63 / 1.09 / 1.15 | 0.22 / 0.81 / 1.02 | 1 | 1 / 1 / 1 | 1,200 of 1,200 | pass |
  | 10x | 100 | 5.6 | 0.52 / 0.97 / 1.01 | 0.21 / 1.20 / 1.41 | 0.25 / 0.55 / 0.65 | 6 | 1 / 1 / 1 | 12,000 of 12,000 | pass |
  | 10x | 1,000 | 55.6 | 0.52 / 0.98 / 1.02 | 0.47 / 1.35 / 1.60 | 0.26 / 0.60 / 1.44 | 61 | 5 / 2 / 3 | 120,000 of 120,000 | pass |
  | 100x | 10 | 5.6 | 0.52 / 0.97 / 1.01 | 0.58 / 1.08 / 1.13 | 0.74 / 1.13 / 1.37 | 6 | 1 / 1 / 1 | 2,400 of 2,400 | pass |
  | 100x | 100 | 55.6 | 0.52 / 0.98 / 1.02 | 0.40 / 1.11 / 1.56 | 0.22 / 1.03 / 1.70 | 60 | 5 / 2 / 2 | 24,000 of 24,000 | pass |
  | 100x | 1,000 | 555.6 | 0.46 / 0.87 / 0.90 | 0.79 / 1.51 / 1.67 | 0.41 / 1.20 / 1.47 | 778 | 52 / 17 / 7 | 240,000 of 240,000 | pass |
  | 100x | 1,500 | 833.3 | 0.31 / 0.58 / 0.60 | 0.83 / 1.28 / 1.39 | 0.54 / 1.05 / 1.26 | 932 | 78 / 25 / 10 | 360,000 of 360,000 | pass |
  | 100x | 2,000 | 1,111.1 | 0.23 / 0.44 / 0.45 | 2.94 / 48.17 / 49.77 | 0.50 / 48.56 / 49.71 | 54,838 | 95 / 31 / 13 | 480,000 of 480,000 | **fail** |

  Generator slip p99 under 1 ms in every cell. **The knee is 2,000 plants at 100x (1,111 samples/s); its cause is
  the detector**, one Python process on one core: 95% CPU on average, its lag growing to 54,838 messages while ingest
  kept up (lag p99 0.45 s). Capacity on this machine: 833 samples/s passes, above about 1,100/s the detector falls
  behind. Ingest lag has a floor of about 0.5 s at low rates (ingest takes a batch of 500 or waits 1 s) and falls as
  the rate rises. Event log: about 660 bytes per row.
- **Capacity and targets:** the targets hold with these measurements and are kept: zero loss; detection to alarm p95
  under 5 s and consumer lag under 30 s at 100x for 1,000 plants; HIGH first triage p95 under 10 s, timed from the
  window complete (the system delay; the alarm-to-answer clock is reported alongside, section 11); LLM explanation
  for HIGH under 30 s p95 when not shed. Capacity: up to 833 samples/s (1,500 plants at 100x) on this machine.
- **Tests:** the stagger schedule; the pass rule on each condition (void, each failure, the inclusive thresholds); the
  scorer on fixed rows with a Postgres clock offset (lag against the schedule, last-sample lag, alarm and triage
  delays, an alarm whose window just fits, one too late for a window, a shed-only alarm not counted as triaged).

## 13. Cycle 2 close: held-out read through the live stack
- **The read** (settings fixed before reading): unit 9's live triage read on the held-out split. `triage_eval replay
  --half held_out --tag c2-held-out --speed 100` sends all 2,100 held-out runs (100 per condition, fault-free and
  faults 1-20) at once as plants, at 100x, through the running stack with the LLM on; `triage_eval score --half
  held_out` scores it. Read once, from committed code; the tune result regenerates byte-identical.
- **Results** (n = 1,690 observable-fault runs; first post-onset detector alarm):

  | | W 10 | W 20 | W 40 |
  |---|---|---|---|
  | Live top-1, held-out | 0.907 | 0.940 | 0.967 |
  | Live equal to batch (same alarm) | 1,690 / 1,690 | 1,690 / 1,690 | 1,690 / 1,690 |
  | Batch specialist, held-out (cycle 1) | 0.907 | 0.940 | 0.968 |
  | Live top-1, tune (n = 340) | 0.918 | 0.965 | 0.979 |
  | System delay p50 / p95, held-out | 0.92 / 12.1 s | 0.67 / 1.68 s | 0.64 / 1.41 s |

  Streaming gives the batch labels exactly on data never seen during development. Pre-trip (HIGH) alarms: 1,085,
  top-1 0.878 / 0.922 / 0.957 (tune 0.864 / 0.949 / 1.000, n = 214). Explanations: 1,238, none naming another fault;
  HIGH 976 explained (p95 23.4 s after the first answer), 109 shed (queue full); MEDIUM 262 explained, 1,602 shed
  (1,544 queue full, 57 evicted, 1 deadline). Nothing lost: 2,016,000 of 2,016,000 samples stored; 5 alarms with
  onsets 930-939 of 960 could not fill their larger windows before the runs ended.
- **Targets:** LLM for HIGH under 30 s p95 met; nothing lost met; **HIGH first triage under 10 s p95 missed** (pre-trip
  system delay p50 76 s, p95 192 s). The held-out split is 2,100 plants, 1,167 samples/s at 100x, above the 833
  samples/s capacity measured in section 12: the detector ended the replay 181,500 messages behind, so pre-trip
  alarms, which come late in a run, were raised late. Same cause as the knee; nothing changes because of it.
- **Two result files:** `results/triage-held_out.json` as first scored, and `results/triage-held_out-specialist-rows.json`
  from the scorer fixed to read specialist rows only (with the LLM on, explanation rows at W 10 inflated the W 10
  delay and the missing-row count; the accuracy figures are identical in both). The table uses the second.

## 14. Unit 12: the stack on local Kubernetes (k3d)
- **Node image** (`deploy/k3d/node/`): k3s v1.35.5 on CUDA 12.8.1 with the NVIDIA container toolkit 1.20.2 in CDI mode,
  all pinned. `k3d-entrypoint-cdi.sh` runs before k3s on every start: on a node with the GPU it writes the CDI specs
  (the WSL2 `libdxcore` link, and a second spec naming the GPU by UUID, which the device plugin asks for); without a
  GPU it skips and the node runs CPU-only. Checked: both CDI names listed, the `nvidia` RuntimeClass present.
- **Manifests** (`deploy/k8s/`, Kustomize; Helm vs Kustomize compared on the Postgres manifest, DECISIONS):
  - `base` (local): StatefulSets with volumes for Postgres (20 Gi), Kafka (10 Gi) and Redis (1 Gi); Deployments for
    app, ingest, detector, alarm-projection, triage and triage-dispatch with the compose commands, liveness probes
    on the same heartbeat files, readiness on the app's `/health` and triage's heartbeat, requests and memory limits
    from unit 11's peaks (no CPU limits). Consumers use the `Recreate` strategy (one detector at a time). The db
    password and URL come from a generated Secret, so a change rolls the pods. Kafka runs with `enableServiceLinks:
    false` and `log.retention.bytes` 512 MiB per partition. The app is on NodePort 30020, mapped to 127.0.0.1:8030;
    triage gRPC stays inside the cluster. vLLM and the GPU device plugin are not in this unit (LLM off).
  - `ci`: 1 Gi volumes and a 100m detector CPU request (2-core runners).
  - Services start before their dependencies resolve, fail and are restarted by Kubernetes (triage about 3 times on a
    fresh cluster); no init containers.
- **Event log retention:** `event_log` is range-partitioned by a new `day` column (UTC), one partition per day; the
  primary key adds `day`. Ingest sets `day` from the Kafka record's timestamp, which the producer sets once, so a
  redelivered sample lands on the same day and is still stored once, across midnight too. `db.connect` creates the
  missing days from `KEEP_DAYS` (7, Kafka's retention) back to 2 ahead; `python -m kingswalk.db retention` (CronJob
  `retention`, 03:00 UTC) drops whole days older than 7. A database created before this unit keeps its plain table:
  it gains the `day` column (rehearsed on a copy of the compose database: 4,160,682 rows, 0.03 s, no rewrite) and is
  never partitioned or trimmed. A day without a partition is refused (and retried by ingest), never stored elsewhere.
- **Backups:** CronJob `backup` (03:30 UTC; up to 3 retries, so a run right after a restart waits out DNS and the
  database; a failed attempt removes its `.part`) runs `pg_dump -Fc` into `/var/lib/kingswalk-backups` on the node, which
  `deploy/k3d.sh` mounts from `backups/k3d/` on the PC (git-ignored), restores it into a scratch database, fails unless
  the tables match and no table has more rows restored than live, drops the scratch database and keeps the newest 14.
  `deploy/k3d.sh backup NAME` runs it now and also copies the dump to `backups/k3d/keep/NAME.dump` (refuses an existing
  name; never deleted automatically): the rule for any eval read run in the cluster, whose event_log rows retention
  deletes after 7 days and which its scoring reads. Pruning `keep/` is by hand, only for a dump whose runs' event_log
  days are all in a newer kept dump (`pg_restore -l` lists the partitions).
- **Detector memory:** per-plant state not updated for 24 h (monotonic clock) is evicted, checked once a minute; a
  plant that comes back starts fresh, the same reset as a partition revoke (Redis still blocks repeat alarms).
- **`deploy/k3d.sh`:** `up [local|ci]` builds the images, creates or starts the cluster, imports the app image (no
  registry), applies the overlay, restarts the Deployments and waits on each rollout (about 2 min fresh); `smoke`
  publishes a fault-6 simulator run in a pod and waits for its two alarms with triage at W 10, 20, 40 in the cluster's
  Postgres; `backup [NAME]`; `down` stops the cluster and keeps its volumes; `delete-with-data` erases them.
- **CI:** a `k3d` job installs k3d 5.9.0 (checksum), runs `up ci` on the stock k3s image, `smoke` and `backup`.
- **Tests:** partitions from 7 back to 2 ahead and idempotent; retention drops only days before the cutoff; a day with
  no partition is refused; a pre-unit-12 plain table gains `day`, keeps its stronger key and is left alone; a row's
  day is its record's day (23:59:59.999 stays on that day); the consumer stores a sample on its record's day; a
  redelivery is one row; an idle plant is evicted after 24 h and comes back without a repeat alarm. Hand mutants
  (record timestamp ignored, cutoff off by one, eviction disabled) each fail a test.

## 15. Unit 13: the LLM on the cluster's GPU
- **Overlay `deploy/k8s/local`** (this PC; `up` applies it): `base` plus `gpu.yaml` and one patch pointing triage's
  `LLM_URL` at `http://vllm:8000/v1/chat/completions` (a JSON-patch `test` op fails the render if the env order moves).
  CI keeps `base + ci` on stock k3s and renders `local` to catch broken YAML.
- **Device plugin:** NVIDIA k8s-device-plugin v0.20.2 (pinned by digest) as a DaemonSet in `kube-system` with
  `runtimeClassName: nvidia`; it detects WSL, discovers the GPU through NVML and the node offers `nvidia.com/gpu: 1`.
- **Weights:** PVC `hf-weights` (6 Gi, local-path) filled by Job `weights`, which downloads the pinned revision with
  `huggingface_hub` over plain HTTP (`HF_HUB_DISABLE_XET=1`), 12 files in 218 s. vLLM mounts it as its HF cache and
  serves with `HF_HUB_OFFLINE=1`. A changed revision needs the Job deleted first (its template is immutable).
- **vLLM Deployment:** compose's image and args (Qwen3.5-4B w4a16, 8,192 context, 0.78 of the GPU, 4 sequences, a
  fixed 512 MiB KV cache of 10,922 tokens, in compose too),
  `limits: nvidia.com/gpu: 1`, `strategy: Recreate`, `enableServiceLinks: false` (the `vllm` Service would inject
  `VLLM_PORT=tcp://...`, which vLLM refuses), an in-memory `/dev/shm` (2 Gi). `replicas: 0` in the manifest: off by
  default, and `up` turns it off again. Probes on `/health`: startup 30 x 10 s (about 2x the measured 150 s from
  container start to healthy; every start compiles anew), readiness every 10 s, liveness after 6 failures.
- **`deploy/k3d.sh`:** `llm on` waits for the weights Job, scales vLLM to 1 and waits for the rollout (about 2.5 min);
  `llm off` scales to 0 and waits for the pod to go. `up` restarts every Deployment except vLLM (its image is pinned,
  and a restart costs a model load). `smoke` counts only `specialist` rows, so it passes with the LLM on or off;
  `smoke llm` also needs one `llm` row per alarm.
- **With vLLM off,** the Service has no endpoints and a call is refused in about 50 ms, so triage sheds at once
  (`shed: llm error URLError`) and the specialist's answer stands.
- **Checked:** `smoke llm` passed in-cluster (both alarms of the fault-6 run explained by vLLM); a second replica stays
  Pending with `Insufficient nvidia.com/gpu`. Hand mutants: env order swapped (render fails), `smoke llm` with vLLM off
  (fails on two `shed` rows).

## 16. Unit 14: autoscaling
- **Cluster reachable for load tests:** Kafka's EXTERNAL listener is advertised as `127.0.0.1:19093` (NodePort 30093)
  and Postgres is on `127.0.0.1:5437` (NodePort 30432), both mapped at `cluster create`; `kingswalk.load --k3d` uses
  them and reads service CPU from `kubectl top pods`. The detector's dedup is one atomic `SET key val GET`, so two
  replicas briefly owning a plant during a rebalance cannot both raise; each replica logs its partition assignments.
- **Step profile:** `load run --late N --late-at S` starts N more plants at sample S (each still runs its full sample
  count); `--reference T` scores alarms raised after the step against run T (agreement on plant, onset and source;
  extra alarms), plus post-step alarm percentiles, lag recovery, replica-minutes and partition assignments.
  `load.winner` holds the autoscaler rule (below).
- **`deploy/k3d.sh`:** `load on|off` (dispatcher at 100x and the LLM off; `off` re-applies the overlay),
  `scale fixed N|hpa|keda` (removes any autoscaler, sets N replicas, then applies `deploy/k8s/local/<mode>.yaml`;
  `keda` first installs KEDA 2.21.1 from its release manifest, sha256-checked, images pinned by digest in
  `deploy/k8s/keda`).
- **Default:** the local overlay includes a CPU HPA on the detector (70% of its 1-core request, 1-4 replicas) and
  drops the Deployment's `replicas` field so a re-apply does not fight it. CI's overlay has no autoscaler.
- **Scaling curve** (k3d single node, 100x, 240 samples, LLM off; unit 11's knee rule; `results/load-u14-r*.json`):
  | Detector replicas | Largest pass | First fail | What gave out |
  |---|---|---|---|
  | 1 | 1,000 plants (556 samples/s) | 2,000, alarms p95 19.5 s | detector at about 95% of a core |
  | 2 | 3,000 (1,667/s) | 4,000, 65.3 s | detectors at about 95% each |
  | 4 | 5,000 (2,778/s) | 6,000, 53.3 s | shared CPU: detectors 84% mean, ingest 102% and Kafka 108% max |
  Nothing lost in any cell; generator slip p99 0.001 s throughout.
- **Autoscalers on a step** (1,000 to 4,000 plants at sample 60; `results/load-u14-step-*.json`): post-step alarm p95 /
  agreement / replica-minutes. Reference, 4 fixed: 1.7 s / n/a / 35.5. CPU HPA: 11.0 s / 0.982 / 25.0 and 5.8 s /
  1.000 / 26.4. KEDA on `detector` lag (5,000 per replica): 5.9 s / 0.917 / 20.7 and 6.2 s / 0.974 / 26.8. HPA wins
  under the rule on agreement; no autoscaled run meets 5 s through the step. Scale-out to 4 replicas takes 2.5 to 3
  min. Two earlier KEDA runs are kept as `*-keda-void-*` (they never scaled; see DECISIONS).
- **GPU cap** (`python -m kingswalk.gpucap --tag T`, vLLM port-forwarded to 127.0.0.1:8031; `results/gpucap-*.json`):
  0.49 / 0.93 / 1.66 / 1.60 explanations/s at 1 / 2 / 4 / 8 in flight (p95 2.65 / 2.62 / 2.96 / 5.43 s). One GPU
  caps at about 1.66/s, set by `max-num-seqs` 4.
- **Flood in the cluster** (unit 10's scenario from a one-off pod; `results/flood-u14-flood-2.json`): every SLO met,
  nothing lost, 187 of 198 alarms explained, 11 medium shed by triage's queue; high first triage p95 1.28 s, LLM p95
  9.6 s (compose: 1.41 s and 9.8 s). Peak explanations 1.40/s per 10 s, the token bucket's limit (1/s plus a burst of 4).

## 17. Unit 15: progressive delivery for triage
- **Argo Rollouts v1.10.2** in namespace `argo-rollouts`, installed by `deploy/k3d.sh up` (local overlay) from its
  release manifest, fetched once into a git-ignored file, checked by sha256 in the script, applied server-side, image
  pinned by digest in `deploy/k8s/argo`. CI's overlay has no Rollout.
- **Rollout `triage`** (`deploy/k8s/local/rollout.yaml`): 4 replicas, `workloadRef` to the `triage` Deployment (held
  at 0 by the overlay). Steps: (1) experiment: 1 shadow pod of the new template, labelled `role: shadow`, plus the
  AnalysisTemplate `triage-gate` (required for completion); (2) `setWeight 25` (1 of 4 pods, by replica count, no
  traffic router); (3) AnalysisTemplate `triage-canary-share`. Both analyses are Jobs from `kingswalk:k3d` running
  `python -m kingswalk.gate check|share --build B`, B from the Rollout annotation `kingswalk.io/build`. A
  `kustomizeconfig.yaml` rewrites the hashed db Secret name inside the AnalysisTemplates.
- **Traffic per pod:** triage pods are labelled `role: serve`; the dispatcher reaches them through the headless
  Service `triage-headless` with gRPC `round_robin`, and the server sets `grpc.max_connection_age_ms` 30,000 so a
  running dispatcher re-resolves and reaches pods added later. The shadow pod is behind its own Service
  `triage-shadow` (selector `role: shadow`) and turns its LLM off from that label (`KINGSWALK_ROLE`, Downward API).
- **Shadow in the dispatcher:** `triage dispatch --shadow-target triage-shadow:50051` (or `KINGSWALK_SHADOW_TARGET`,
  set by `deploy/k3d.sh rollout` for the rollout only; cycle 3 end) opens a second `Follow` per
  alarm (no wait-for-ready, reconnect backoff at most 5 s); its answers go to `triage_shadow` (same columns as
  `triage`). A failed shadow stream stores a `path = 'failed'` row with the gRPC status. View `triage_disagreement`:
  stable vs shadow fault class per (alarm, window) for the specialist path.
- **`config`** on every triage answer (proto field 10, column `triage.config`): `<KINGSWALK_BUILD or dev>/<first 12
  hex of the specialist file's sha256>`.
- **Separate image name** `kingswalk-triage:<tag>` for triage. Under the Rollout, `up` keeps triage's live image when
  it re-applies the overlay and never restarts triage; `load on|off` change triage's env and promote past the steps
  (`status.promoteFull`), settings only.
- **`deploy/k3d.sh rollout TAG [IMAGE]`:** refuses unless the Rollout is Healthy and TAG is new; tags and imports the
  image, sets the dispatcher to 100x, annotates the build, points the template at it; waits for the shadow endpoint,
  replays the gate data from the host (`kingswalk.gate replay`, Kafka 127.0.0.1:19093), then starts the flood
  scenario from a pod for live alarms; waits for Healthy or Degraded, prints its own Jobs' results, writes
  `results/gate-TAG.json` (`gate score`), restores the dispatcher's speed. Promoted: exit 0. Held: sets the template
  back to the previous image and build, settles, exit 2.
- **Gate rule** (`kingswalk/gate.py`, fixed before any gate run): Rieth tune `faulty_testing` runs 1-20 of the 17
  observable faults (340 plants), samples 1-320 (onset 160), 100x, run id `gate-<build>`. Per plant, the first
  detector alarm after onset; each side's specialist answer at W 40; correct = the plant's fault. A missing answer is
  wrong, except a shadow stream that never connected (`UNAVAILABLE`): left out and counted. Hold if fewer than 227
  stable answers, more than 17 unreached, b > c with one-sided exact binomial P(X ≥ b; b + c, 0.5) ≤ 0.05, or canary
  accuracy below 0.949. `check` waits until all 340 plants are landed at sample 320 and the run's alarms are idle
  for 92.8 s (times out at 40 min with a hold). Disagreement at W 10, 20, 40 and shadow failures per status are
  logged, not gated.
- **Live share rule:** from 40 s after the canary step until 40 answered alarms or 10 min, pass if at least 20 alarms
  were answered and the canary's share (by `config`) is in [0.10, 0.45].
- **Proofs** (`results/gate-u15-*.json`):
  | Rollout | Stable correct | Canary correct | b / c | Share | Outcome |
  |---|---|---|---|---|---|
  | `u15-noop-1` (same image) | 333 / 340 | 333 / 340 | 0 / 0 | 14 of 54 | promoted |
  | `u15-worse-1` (`scripts/worse_build.sh`: windows rolled one column) | 333 | 20 | 314 / 1 | not reached | held at the experiment, back to stable |
  | `u15-better-1` (real build over the worse one) | 20 | 333 | 1 / 314 | 15 of 59 | promoted |
  Disagreement 0 of 407 (no-op) and about 95% at every W (worse and reverse); no shadow failures in any run.

## 18. Unit 16: monitoring
- **Metrics in every service** (`kingswalk/metrics.py`, `prometheus_client` 0.26.0): `/metrics` on port 9464 from
  each service's `main` only (tests bind nothing). `kingswalk_events_total{component,event}` (the services' existing
  counts, declared keys start at 0), `kingswalk_triage_latency_seconds{priority,path}` (from when an answer was
  possible, the later of the window's last sample and the alarm's raising sample stored, to the answer sent; the
  triage scorer's clock), `kingswalk_alarm_delay_seconds{source}` (raising record's Kafka timestamp to the raise).
  Histogram series are created at start-up so `rate()` sees them before the first observation.
- **Explainer sheds at the deadline:** a job still queued at its stream's deadline is shed (`shed deadline`), and
  workers shed on an open circuit before taking a rate-limit token. With vLLM at 0, streams no longer wait out the
  Follow deadline.
- **Monitoring in the local overlay** (`deploy/k8s/local/monitoring.yaml`, configs in `deploy/k8s/local/monitoring/`
  as generated ConfigMaps, images pinned by digest): Prometheus v3.15.1 (Role on pods in `kingswalk`, PVC 2 Gi,
  7 days or 1,500 MB), Alertmanager v0.34.2 (one receiver, `ui`: no notifications), Grafana 13.2.6 (provisioned
  data source and dashboard `kingswalk.json`, anonymous viewer), kafka-exporter v1.12.0, nvidia_gpu_exporter 2.1.0
  (`runtimeClassName: nvidia`, no GPU request, so vLLM can still claim the card). Our pods are scraped by `app` label
  at podIP:9464 through relabelling (the triage pod template is untouched); targets keep `pod_hash` and `role`. vLLM
  is scraped while a pod runs. CI's overlay has no monitoring.
- **`deploy/k3d.sh monitor`:** port-forwards Grafana 127.0.0.1:3006, Prometheus 127.0.0.1:9091, Alertmanager
  127.0.0.1:9094 until Ctrl+C.
- **Alerts** (`deploy/k8s/local/monitoring/alerts.yml`, each with a `runbook_url` into `docs/RUNBOOK.md`):
  | Alert | Fires when | Severity |
  |---|---|---|
  | ServiceDown | a service or exporter `up == 0`, or a service has no target (scaled to 0), for 1 min | critical |
  | ConsumerLagHigh | ingest or detector over 25,000 behind on `sensor.samples`, for 2 min | warning |
  | ConsumerStalled | ingest, detector or alarm-projection behind with no commit in 2 min, for 1 min | warning |
  | DLQMessage | a `.dlq` topic's end offset beyond its replay group's commit (else its oldest offset) | warning |
  | TriageHighSlow | HIGH specialist answer p95 (shed excluded, cycle 3 end) over 5 min > 10 s, for 2 min | critical |
  | TriageHighLlmSlow | HIGH LLM explanation p95 > 30 s, for 2 min | warning |
  | TriageDeadlineMissed | any dispatcher Follow deadline in the last 5 min | warning |
  | GpuHeldWhileLlmOff | GPU memory > 3 GiB with no vLLM target, for 5 min | warning |
  | Watchdog | always (missing = alerting is down) | none |
  `alerts_test.yml`: 11 promtool tests (firing and quiet cases). CI job `alerts`: `promtool check config`,
  `promtool test rules`, `amtool check-config`.
- **Canary metric step** (AnalysisTemplate `triage-canary-metrics`, Argo's `prometheus` provider), beside
  `triage-canary-share` in the setWeight 25 analysis, on the canary pods only (`pod_hash` from
  `podTemplateHashValue: Latest`), one reading after 6 min over a 6 min window. **canary-high-p95:** HIGH specialist
  p95 ≤ 10 s passes, > 10 s fails, inconclusive under 15 answers. **canary-deadline:** cancelled / followed ≤ 0.05
  passes, inconclusive under 10 followed. Inconclusive pauses the Rollout; `rollout TAG` treats Paused as a hold (set
  back, exit 2) and prints each metric's phase and value.
- **Proofs** (`results/gate-u16-*.json`):
  | Rollout | Gate | Share | canary-high-p95 | Outcome |
  |---|---|---|---|---|
  | `u16-metrics-1` (step 2 code, old latency clock) | 333 / 333 | 12 of 48 | 106 s | held (clock bug, fixed) |
  | `u16-metrics-2` (clock fixed) | 333 / 333 | 15 of 56 | 0.97 s | promoted |
  | `u16-slow-1` (`scripts/slow_build.sh`: 12 s before each HIGH stream's first answer) | 333 / 333 | 15 of 60 | 14.74 s | held, put back |
  canary-deadline 0 in all three.
- **Drills** (`deploy/k3d.sh drill ingest|dlq TAG`, `kingswalk/drill.py`): break one thing, poll Alertmanager every
  5 s, apply the runbook fix (in a `finally`), wait until every alert the drill raised clears; write
  `results/drill-TAG.json`. `ingest`: ingest to 0 while 70 plants x 480 samples are published; fix: scale to 1.
  `dlq`: a check constraint on today's `event_log` partition rejects one drill plant, one valid sample from it is
  sent; fix: drop the constraint, replay from the ingest pod.
  | Drill | Fired (s) | Fix at (s) | Cleared (s) |
  |---|---|---|---|
  | `u16-ingest-1` | ConsumerStalled 74, ServiceDown 105, ConsumerLagHigh 178 (peak lag 33,600) | 178 | all 195 |
  | `u16-dlq-2` | DLQMessage 174 (after 3 retries) | 174 | 186 |
- **Replay with invalid messages:** `ingest replay` reruns ingest's validation on each dead-lettered message and
  stops before the first one still invalid (`StoppedAtInvalid`: partition, offset, error, count replayed; not
  committed, exit non-zero). `replay --skip-invalid` records each such message as `skipped` in `dlq_replay` with its
  error and moves past it. Nothing is deleted from the topic (30-day retention).
- **`docs/RUNBOOK.md`:** one section per alert (meaning, impact, steps), the DLQ one as inspect, decide, replay,
  then `--skip-invalid` on purpose.

## 19. Cycle 3 close: held-out read in the cluster, two fixes, hardening
- **The read** (settings fixed before reading): cycle 2's live triage read on `held_out` rerun through the k3d
  cluster (`triage_eval replay --half held_out --tag c3-held-out --speed 100 --bootstrap 127.0.0.1:19093`, LLM on,
  dispatcher at 100x, triage on its live build, detector on its CPU HPA), scored as cycle 2 into
  `results/triage-held_out-k3d.json`. Read once; nothing changed because of it.
  | | W 10 | W 20 | W 40 |
  |---|---|---|---|
  | Live top-1, held-out, k3d | 0.907 | 0.940 | 0.967 |
  | Live top-1, held-out, compose (cycle 2) | 0.907 | 0.940 | 0.967 |
  | System delay p95, k3d / compose | 7.7 / 12.1 s | 8.4 / 1.7 s | 1.2 / 1.4 s |
  1,690 of 1,690 equal to batch; pre-trip first answer p95 2.6 s (192 s in compose); HIGH explanation p95 73 s (23 s).
- **Two fixes seen there, measured on tune** (`results/triage-tune-k3d.json`, `results/gate-c3-fix-noop.json`):
  TriageHighSlow and `canary-high-p95` count `path="specialist"` only (shed notices excluded); the dispatcher follows
  the shadow only during `deploy/k3d.sh rollout` (`KINGSWALK_SHADOW_TARGET`, set and removed by it). The tune read in
  the cluster equals the compose tune read on every label and stores no shadow row; a no-op rollout was promoted with
  all 340 plants answered by the shadow.
- **Hardening:** backup CronJob `backoffLimit: 3` and its `.part` removed on any exit; KEDA uninstalled from the
  cluster (`scale keda` reinstalls it); `backups/k3d/keep/` pruned by hand only.

## 20. Unit 17: the plant graph
- **Graph** (`data/plant_graph.json`, ours): 92 nodes, 114 edges. Five units (reactor, condenser, separator,
  compressor, stripper), 11 valves tagged `XMV(k)`, 41 sensors tagged `XMEAS(k)` (the names alarms carry), the 20
  control functions, junctions for the feed header, the purge take-off, the compressor spillback and the recycle line,
  and connectors for feeds, product, purge, cooling water and steam. Edge kinds: `pipe` (flow direction), `sense`
  (sensor -> the place it measures), `signal` (sensor -> controller -> valve, or outer controller -> inner one).
  Pumps and the stripper reboiler are folded in (no signal on them).
- **Sources:** the Downs and Vogel flowsheet as reproduced in McAvoy and Ye (1994, Fig. 1) for streams, valves and
  sensor placement; `sim/teprob.f` (Downs and Vogel's model) for which volume each stream leaves and enters and which
  stream each valve and flow sensor is on; `sim/temain_mod.f` for the control loops: 19 PI controllers (CONTRL1-11,
  13-20; CONTRL22 is never called) plus the separator pressure override inside CONTRL6.
- **Checks** (`tests/test_plant_graph.py`): the signal edges equal the controllers parsed from `temain_mod.f`; the
  process pipes (junctions, compressor and condenser folded) equal the streams named in `teprob.f`'s mass balances,
  each tied to its statement; nine flow sensors sit on the stream `teprob.f` measures; trace results equal sets traced
  by hand on Fig. 1. A local-only cross-check against the TEP DEXPI model (`docs/DATA.md`) agrees on all 29 folded
  connections.
- **Store:** `node` (id, tag, kind, class, name) and `edge` (source, target, kind, line) in Postgres, created by
  `kingswalk.db`. `python -m kingswalk.graph load` replaces the whole graph in one transaction (rerunnable);
  `python -m kingswalk.graph trace START [--down] [--kinds pipe,signal,sense] [--stop-at equipment]` lists every node
  upstream (or downstream) of START. Trace is one recursive CTE: `UNION` drops revisited nodes, so the recycle loop
  terminates; nodes of a `--stop-at` kind are reached but not walked past. Every edge is walked in its direction only.
- **Fetch:** `python -m kingswalk.dexpi fetch` downloads the two DEXPI files at the pinned commit into git-ignored
  `data/raw/dexpi/` and refuses a file whose sha256 differs.
- **Not in this unit:** how a trace starts from an alarm (which nodes an alarmed signal leads to); the graph in the k3d
  cluster (loaded in compose's database by hand only).

## 21. Unit 18: procedures and the retrieval eval
- **Gold first** (`data/gold_faults.json`, committed before any record): per observable fault its cause, units, root
  signals with direction, the alarm records that apply (any listed record is a hit) and graph paths written by hand.
  Faults 16-20 take their gold from the model code and are reported apart.
- **Records, written blind** (`procedures/`): a plant brief (flow path, loops, trip limits, signal table) and an
  authoring template, both committed before any record. A project agent with no tools wrote the records from those
  two texts only (`procedures/prompts/`, one prompt per batch; a failing record is regenerated from its prompt cut to
  one id, never edited). 104 alarm response records `ARR-<tag>-<HI|LO>` (causes, consequence, operator actions, trip
  margin for the five shutdown variables) and 104 distractors `DIS-NNN` (startup, shutdown, maintenance, normal
  deviations). `tests/test_records.py` checks ids, fields, counts, trip limits and that no record uses test-set
  wording. A fresh reviewer agent checked all 208 records against committed rules (`procedures/prompts/review.txt`);
  the 7 errors it found, plus one that failed again, were regenerated; a sample drawn in advance
  (`data/review_sample.json`) was read by hand: 16 OK, 4 minor, 0 errors.
- **Query from data only** (`kingswalk/query.py`): for one alarm, its contributing signals, a direction each (sign of
  the mean standardized value from onset to raising; the side of the limit for pre-trip alarms) and the unit each sits
  on (from the plant graph). Two renderings: `lookup` maps each signal and direction to its record id; `text` writes
  names, direction words and unit names, no tags. The generator never reads `procedures/` (tested).
- **Cases** (`python -m kingswalk.retrieval cases --split tune|confirm`): the first post-onset detector alarm of each
  Rieth run of the 17 observable faults, computed in batch with the pinned detector (340 per split). `live-check`
  replays each run through the streaming alarm logic and requires the same onset and signals (340 of 340 on tune and
  on confirm).
- **Retrievers** (`python -m kingswalk.retrieval score --split S [--dense | --lookup-only]`): lookup; the most-common
  record floor (the best constant answer); BM25 over 213 documents (records, distractors, the brief by section;
  k1 1.2, b 0.75, component letters A-H as their own tokens); dense: Snowflake arctic-embed-m-v2.0 at a pinned
  revision, its published ONNX on CPU (`python -m kingswalk.embed fetch|verify` into git-ignored `data/raw/models/`,
  refused unless both files match their sha256). Tests run with a stub embedder, offline.
- **Result, MEDIUM alarms, recall@1/3/5:**

  | split | faults | lookup | most-common | BM25 | dense |
  |---|---|---|---|---|---|
  | tune | 1-14 (240) | 0.092 / 0.408 / 0.408 | 0.333 / 0.333 / 0.333 | 0.008 / 0.021 / 0.042 | 0.013 / 0.033 / 0.083 |
  | tune | 16-20 (100) | 0.08 / 0.68 / 0.68 | 0.40 / 0.40 / 0.60 | 0.07 / 0.24 / 0.35 | 0.17 / 0.27 / 0.30 |
  | confirm | 1-14 (240) | 0.096 / 0.400 / 0.400 | 0.333 / 0.333 / 0.333 | not run | not run |
  | confirm | 16-20 (100) | 0.09 / 0.68 / 0.68 | 0.40 / 0.40 / 0.60 | not run | not run |

  By the rules fixed before scoring: neither retriever beats lookup, so procedure search uses lookup; BM25 is within
  0.10 of dense, so there is no retrieval claim. Stated as "on our own rationalization records" only. Why: at the
  first alarm the top contributors are mostly the separator and stripper level loops, not the signals a fault moves,
  and every method follows the signals it is given.
- **Not in this unit:** HIGH (pre-trip) cases; the record text inside the agent's answers; reaching the gold from the
  contributors through the plant graph.

## 22. Unit 19: MCP tools and the triage agent
- **Procedure search, trace + rank** (`kingswalk.retrieval.candidates` / `ranked`, rule fixed before any score): each
  contributor's place in the plant graph, one loop step along `signal` edges (a sensor forward to the valves its
  loops move, a valve back to the sensors whose loops move it), then `pipe` edges upstream with the fewest hops per
  node. Candidates are the valves reached and the sensors reading a reached node; they are ranked by |mean z| over
  the alarm window (onset to raising sample, the pinned detector's mu and sd), ties by fewer pipe hops, fewer loop
  crossings, tag order; record `ARR-<tag>-<dir>` with direction the sign of the mean. The edges stay in flow
  direction. `python -m kingswalk.retrieval score --split S --trace` scores it beside lookup, the most-common record
  and a no-graph floor (all 52 signals ranked the same way).
- **Result, MEDIUM alarms, faults 1-14 (240 per half), recall@1/3/5:**

  | split | lookup | most-common | no-graph | trace + rank |
  |---|---|---|---|---|
  | tune | 0.092 / 0.408 / 0.408 | 0.333 / 0.333 / 0.333 | 0.608 / 0.717 / 0.783 | 0.600 / 0.733 / 0.804 |
  | confirm | 0.096 / 0.400 / 0.400 | 0.333 / 0.333 / 0.333 | 0.604 / 0.721 / 0.779 | 0.600 / 0.733 / 0.787 |

  The rule (trace above both lookup and no-graph at @3, on tune and confirm) is met, so the procedure tool is
  trace + rank. Claim: "On our own alarm response records and Rieth MEDIUM cases (faults 1-14, 240 per half), ranking
  each signal by how far it moved in the alarm window (|mean z|) raises recall@3 of the right record from 0.40
  (lookup of the detector's top contributors) to 0.72. Restricting that ranking to the signals upstream of the
  contributors in the plant graph adds 0.012 at @3 on confirm (3 of 240 cases net; 0.016 on tune), does not help @1,
  and lowers root-unit match (0.433 vs 0.467). The 0.012 is within resampling noise (95% interval -0.013 to +0.042),
  so the plant graph's contribution here is not shown."
- **MCP tools** (`python -m kingswalk.tools`, MCP over stdio): `trace` (graph nodes up or down along chosen edge
  kinds, nearest first, at most 40), `alarm_lookup` (the alarm and its latest triage), `procedure_search` (trace +
  rank, k 1-20, default 3; on pre-trip alarms it runs unscored), `specialist_label` (the fault class on the largest
  trained window stored after the alarm's anchor), `trend_summary` (up to 8 signals over at most 500 samples, in
  normal-operation standard deviations). Each call opens its own read-only connection (no schema DDL, so parallel
  calls cannot deadlock). Outputs are capped so one call of each fits about 4.2k tokens.
- **vLLM:** `--enable-auto-tool-choice --tool-call-parser=qwen3_coder` in compose and the k3d overlay; served model
  unchanged (Qwen3.5-4B w4a16, pinned revision); start series 5 of 5 clean.
- **Agent** (`python -m kingswalk.agent ALARM_ID...`): a LangGraph tool loop over the MCP tools, temperature 0,
  thinking budget 256 tokens (`--thinking-budget 0` turns it off), at most 6 tool calls (later calls are refused
  without running; a repeated identical call is answered from history), 1,024 tokens per step. Input: the alarm id.
  Output (JSON lines): `Fault:` (IDV, 0 = cannot tell), `Records:`, `Unit:` (one of 27 listed graph nodes of kind
  equipment, connector or inline), tool calls, prompt tokens per step, seconds. The step cap or a rejected request is
  a scored non-answer.
- **Agent eval** (`python -m kingswalk.agent_eval load|run|score --split S`, rule fixed before any score): each MEDIUM
  case is stored as plant `eval` with an opaque alarm id and samples up to onset + 9 only, so every arm answers at
  W = 10, the system's first answer. Arms: pipeline (no LLM: the specialist's class, procedure_search's top 3, the
  unit of the first record), one-shot (one LLM call given alarm_lookup, specialist_label, procedure_search and a
  trend summary; answer lines first, 4,096 tokens) and the agent. Metrics: fault top-1; procedure@3 and root unit
  (faults 1-14); citation validity (every id the answer names was in what it was shown); latency. Decisions: G1's
  sign rule on fault class against the pipeline; paired bootstrap (10,000 resamples) for procedure@3, root unit and
  top-1; cites validly at 0.95 or more. Tune used 3 changes (one-shot output limit, the `Unit:` list, one-shot answer
  lines first). Confirm was re-salted first to `confirm_b` (Rieth testing runs 41-60) and read once.
- **Result, `confirm_b` (340 cases):**

  | | pipeline | one-shot | agent |
  |---|---|---|---|
  | top-1 | 0.909 | 0.124 | 0.882 |
  | no answer | 0 | 150 | 4 |
  | procedure@3 (1-14) | 0.762 | 0.446 | 0.746 |
  | root unit (1-14) | 0.471 | 0.267 | 0.446 |
  | citing, all valid | - | 0.226 | 0.979 |
  | seconds p50 / p95 | 0.05 / 0.06 | 47.6 / 48.0 | 9.6 / 18.1 |

  Claim: "At the first answer (30 minutes after the alarm), the agent's fault class is the specialist's, so its claim
  is explanation. Its procedures are slightly behind the pipeline's ranking (-1.7 points at 3), with no difference
  shown on the root unit. It beats a one-shot LLM given the same evidence on all three, and cites validly (98% of
  citing answers). HIGH alarms not measured."
- **Not in this unit:** the tools server as a network service (stdio only); HIGH (pre-trip) cases; answers later than
  W = 10; the agent inside the triage service.

## 23. Unit 20: alarm console
- **Tools server as a service:** `python -m kingswalk.tools --http` serves the five MCP tools over streamable HTTP at
  `/mcp`, stateless (any replica answers any call) with JSON responses, and `/health`. At startup it loads the plant
  graph into Postgres unless the same content is there (advisory lock, so replicas starting together load once);
  `/health` is 503 when the database is down or the loaded graph's sha256 differs from `data/plant_graph.json`.
  Stdio stays the default; `kingswalk.agent --tools-url URL` uses HTTP. A fixed call list gives byte-identical answers
  over stdio and HTTP (test). Compose service `tools` (internal network only); in k3d a Deployment of 2 replicas
  behind Service `tools:8022` (base, so local and CI), ready on `/health`, live on TCP, `preStop` sleep 5 s.
- **Pod-delete proof** (`deploy/k3d.sh tools-proof [N]`, `kingswalk.tools_series`): N calls (default 400) from a pod
  through the Service, one tools pod deleted after a tenth, every answer compared with the first answer to the same
  call; once with one MCP session (the agent's way) and once with a client per call (the API's). Result: 15 of 15
  runs clean in both modes (12,000 calls). Without the `preStop` sleep, the session mode failed 3 of 14 runs; at 1
  replica the proof fails.
- **API** (`kingswalk/app.py`, FastAPI, 127.0.0.1:8020): `GET /alarms` (newest first with the latest triage; eval
  cases only on request), `GET /alarms/{id}` (alarm, every triage row, citations), `GET /stream/alarms` (server-sent
  events, 1 s poll of `alarm` and `triage`), `GET /plants/{plant}/trend`, `GET /plant` (signals with names, units and
  the detector's normal mean and sd; fault names), `GET /procedures/{id}`, `GET /graph/{node}`, `GET /metrics`. The
  API is the tools server's only network client: citations are `procedure_search`'s records, the graph node each is
  about and that signal's trend over the alarm window, each with an href that opens it. When the tools server is
  down, the alarm and its triage still load with `citations_error` set. The API applies the database schema at
  startup.
- **Console** (`web/`, React + Vite, built in the image and served by the API): routes `/`, `/alarm/{id}`, `/about`.
  The alarm list by priority with a unit filter; with no alarm open, the plant overview shaded per unit and plant
  status by unit; with one open, sections A to D: anomalies detected (full P&ID with alarm signals ringed and signals
  named in the explanation numbered), sensor trends (separate strips, or all signals in the detector's deviations),
  classifier, language model and agent, and response procedures (the alarm signals' own first, then the matches).
  ISA-101 grey; colour only for alarm priority. Plant codes are 4 hex characters of sha256(plant/run).
- **Ask agent:** `POST /alarms/{id}/agent` runs the agent on one alarm over the tools server and stores a `triage` row
  with path `agent`: window and anchor from its own `specialist_label` call (else the alarm window), fault 0 when it
  cannot tell, confidence 0 (it gives none), its records and unit in the new `citations` column (jsonb). One at a time
  (409 while busy, 503 when vLLM is down, `GET /agent` says which); asking again at the same window replaces the
  answer. Agent rows stay out of `triage_current`, so the list keeps the classifier's fault. Compose and k3d point the
  API at vLLM (`KINGSWALK_AGENT_LLM`); the button works while vLLM is up.
- **Inject a fault (local only):** `POST /plants {fault, onset, seed, samples, speed}` starts the simulator as an API
  subprocess, streaming to Kafka as plant `injected` with a random run id. Off unless `KINGSWALK_INJECT=1` (403); at
  most 2 running (409); `GET /plants` lists this API process's injections. The console shows the form and the list
  when it is on, and tags injected plants' alarms. Faults are set at launch only.
- **Console check** (`python -m kingswalk.console_check --plant P --alarms N`): a plant's alarms through the API the
  way the console reads them (classifier answer, citations with no error, every citation's link, the console page).
  CI's compose job runs it on the fault-6 run; `deploy/k3d.sh smoke` runs it from a pod.
- **Not in this unit:** login or roles (127.0.0.1 only); a browser test in CI (the browser check was local, Chrome);
  faults switched on or off mid-run and setpoint changes (the simulator reads its fault table once); the agent on
  every alarm; HIGH retrieval cases.

## 24. Unit 21: recorded demo
- **Alarm URLs:** `/alarm/<8-hex plant code>-<raised sample>-<source letter>` (for example `AF2EC3D0-164-D`; D
  detector, P pretrip). The page shows the code's first 4 characters as the plant. Every alarm row carries `public_id`; `GET /alarms/{ref}` and `POST /alarms/{ref}/agent` resolve it (409 if
  it names two alarms, 404 if none) and still accept the stored id. Plant and run ids no longer appear in a page URL.
- **The 10 demo scenarios:** the picking rule is in DECISIONS (2026-12-14), written before any pick.
  `python -m kingswalk.demo_picks --tag t3` applies it to the tune answers and writes
  `results/demo-picks-tune-t3.json` (write-once). Result: 8 picks (faults 4, 5, 10, 11, 14, 16, 17 as wins and fault 1
  as the visible miss; three win slots moved to the next fault of their kind because faults 2 and 13 have no case
  with a root-unit match); slot 8 (a HIGH alarm: every tune case is MEDIUM) and slot 9 (the agent hits procedure@3
  where the pipeline misses: 0 of 340 cases, 5 the other way) stay empty.
- **Recorder** (`python -m kingswalk.record scenario|plant|index`, default output `web/public-demo/demo/`): reads a
  running API and writes `plant.json`, one JSON file per scenario and `index.json`. A scenario holds its alarms as
  `/alarms` lists them, each alarm's detail (triage and citations), the procedure records and graph nodes the console
  asks for around them, and one trend per plant run, with only the signals the console can draw (the alarms' own signals
  plus the tags their explanations name) rounded to 4 decimals. A flood scenario also holds `events`
  (`{t, public_id}` per alarm) and the default list (first 4 HIGH and 6 MEDIUM by raise time). Every plant and run id is
  replaced by a hash-derived stand-in, in text, keys and hrefs. Files go through `write_once`.
- **Recordings:** `picks.json` 131,192 bytes (25,200 gzipped): the 8 picks, each with the specialist's label and the t3
  tune agent answer stored as triage rows on a scratch database (`scripts/load_picks.py`; never compose's, because the
  agent's alarm tool reads triage rows). `flood.json` 2,761,587 bytes (614,337 gzipped): the fixed 100-plant flood
  (tag `demo-flood-1`, seeds 101 to 200, 480 samples, 922 s at 100x, vLLM RedHatAI/Qwen3.5-4B-quantized.w4a16): 198
  alarms (95 high, 103 medium), 186 explanations, 12 shed ("queue full"; none on deadline, eviction or breaker). The
  trends around the picks come from the Rieth dataset (public domain dedication, DATA.md).
- **Static console** (`npm run build:demo`, `vite --mode demo`, `VITE_STATIC=1`): the same console reading the
  recordings through `get()`, which throws on anything not recorded. Hash routes (`#/alarm/ID?v=&all=&l=`) because
  Pages has no server. A bar offers three views (Highlights: the 8 picks and the flood's default alarms as they arrive;
  Hand-picked cases; Flood replay), "Show every alarm", the replay clock (play, pause, restart, 1x, 10x, 60x; the
  recording spans 770 s of flood time, 12:49 on the clock) and English or Korean. Read-only: no inject panel, no Ask agent button; the
  Agent block shows only where the recording holds an agent answer; section C hides the language-model block when only
  the agent answered, and says when an explanation was shed. The open alarm closes when a restart takes it out of the
  list. An alarm's detail is its final triage, not time-sliced.
- **Korean:** the console's labels and the about page (`web/src/ko.ts`, English text as the key, AI-assisted, not
  reviewed by a Korean speaker). Recorded text (signal and fault names, procedures, explanations) stays English.
- **Tests:** `npm test` in `web/` (vitest: the recording as the API, what the list shows, the open-alarm and Agent
  rules, and that every text passed to `t()` has a Korean entry with the same `{values}`; the image build runs it);
  `tests/test_record.py` (the recorder against the API, ids scrubbed, trends, events, and the fixture in
  `web/test/fixture/` having the recorder's shape; `KINGSWALK_WRITE_FIXTURE=1` rewrites it).
- **Browser test** (`npm run build:demo`, then `npm run test:e2e` in `web/`; Playwright 1.66.0, Chromium, `web/e2e/`;
  CI job `demo-browser`): serves `dist-demo` with `vite preview` and (1) opens every alarm of the default and of the
  full list, failing on any console error or page error (the static `get()` logs each "not in the recording"), (2) checks
  the flood clock runs, pauses and restarts, and at the end Play starts it again, with the header never claiming the
  live list's 200 cap, (3) checks a signal marker in an explanation scrolls without leaving the alarm or the language,
  and the about link stays inside the page, (4) checks the Korean toggle sets `lang`, the address and the labels.
  Locally, `npx playwright install chromium` once. Checked by deleting a graph node from the built file: the test fails
  on `not in the recording: /graph/COMPRESSOR`.
- **Hosting:** GitHub Pages at https://miobix.github.io/kingswalk/, from CI: on a push to main, `demo-browser` uploads
  the `dist-demo` it has just tested (`actions/upload-pages-artifact`), and the `pages` job (`needs` all six other
  jobs; `pages: write`, `id-token: write`; environment `github-pages`) deploys it with `actions/deploy-pages`. No
  separate build; relative paths and hash routes, so no Pages configuration step and no 404 page.

## 25. Cycle 4 close: held-out read
- **The read** (scope fixed before reading, DECISIONS 2026-12-14): `retrieval cases|live-check|score --split
  held_out` (all 1,700 cases; `--lookup-only` and `--trace`) and `agent_eval load|run|score --split held_out --tag h1`
  (340 cases, `agent_eval.AGENT_RUNS`: the first 20 per fault; pipeline and agent arms; `score` leaves the one-shot
  comparisons out when its answers are absent). Read once from a committed tree; nothing changed because of it.
  Sealed not read.
- **Result:** procedures, faults 1-14, recall@3 trace 0.736 (confirm 0.733), lookup 0.442 (0.400); agent top-1 0.894,
  procedure@3 0.717, root unit 0.417 against the pipeline's 0.906, 0.725, 0.446; citing all valid 0.976; p50 10.0 s.
  Live-check 1,690 of 1,700 equal (runs 424 and 426: an alarm open at the fault onset).
- **Hardening:** `retrieval live-check` writes its file, then exits 1 when any case differs (the pre-registered stop,
  now enforced by the command).
