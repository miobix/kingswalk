# KingsWalk

A plant alarm pipeline with a triage agent, on the Tennessee Eastman Process. Read `personal_notes/` (untracked)
first every session, if present.

## Docs
`docs/` describes shipped work only; each unit's PR adds its own part.
- `docs/STATUS.md`: living state. Rewrite in place.
- `docs/SPEC.md`: what has been built, as a contract. Change it in the same commit as any deviation.
- `docs/DECISIONS.md`: append-only log of what was decided and why.
- `docs/FEATURES.md`: how each part works, its measured results and reruns (public). README keeps a short results
  table linking into it; a changed headline updates both.

## Run
- Stack: `docker compose up --build --wait` (API 127.0.0.1:8020, Postgres 127.0.0.1:5436).
- k3d (beside compose): `deploy/k3d.sh up` (GPU node image, `deploy/k8s/local`; API 127.0.0.1:8030), `smoke`, `down`
  (stops, keeps data); `delete-with-data` erases the cluster's volumes. `up ci` = stock k3s + `deploy/k8s/ci` (CI job).
  Cluster event_log keeps 7 days; nightly dumps land in `backups/k3d/` (newest 14). After any eval read in the cluster:
  `deploy/k3d.sh backup <tag>` (kept in `backups/k3d/keep/`, never deleted automatically; prune by hand per SPEC). Retention by hand: `python -m kingswalk.db retention`.
  GPU: `llm on|off` scales vLLM (0 by default; `up` resets it to 0; compose's vLLM stopped first), `smoke llm` checks
  explanations in-cluster. Weights: Job `weights` into PVC `hf-weights` (delete the Job before changing the revision).
  Detector: CPU HPA by default (local overlay); `scale fixed N|hpa|keda` switches it (re-applying the overlay restores
  the HPA). Host access: Kafka 127.0.0.1:19093, Postgres 127.0.0.1:5437. Load cells in the cluster: `load on`, then
  `load run --k3d ...` (step: `--late N --late-at S --reference T`), `load off` after. GPU cap: `llm on`, port-forward
  `svc/vllm` to 127.0.0.1:8031, `python -m kingswalk.gpucap --tag T`. Flood in the cluster: a one-off pod from
  `kingswalk:k3d` running `kingswalk.flood run ... --bootstrap kafka:9092` (the simulator is only in the image).
- Triage builds in k3d (Argo Rollouts, local overlay): new code goes live only via `deploy/k3d.sh rollout TAG [IMAGE]`
  (fresh tag; shadow + gate on 340 tune plants, then 1 of 4 pods on live alarms with the Prometheus canary step;
  about 30 min; exit 0 promoted, 2 held or inconclusive and set back). `up` keeps triage's live image; `load on|off`
  are the only bypass (settings only, promoteFull). Gate rule in `kingswalk/gate.py` and the `triage-canary-metrics`
  thresholds change only by a new DECISIONS entry before the run they affect. Known-worse build:
  `scripts/worse_build.sh`; known-slow: `scripts/slow_build.sh`. Keep the gate reads with `backup <tag>` like any
  cluster eval read. Procedure (worse build, bypass to stable, reading the Jobs, backup): `triage-rollout` skill.
- Monitoring in k3d (local overlay): `deploy/k3d.sh monitor` port-forwards Grafana 127.0.0.1:3006, Prometheus
  127.0.0.1:9091, Alertmanager 127.0.0.1:9094 (UI only, no notifications). Rules in
  `deploy/k8s/local/monitoring/alerts.yml`; every alert needs a promtool test in `alerts_test.yml` (CI job `alerts`)
  and a section in `docs/RUNBOOK.md` whose anchor matches its `runbook_url`. Drills: `deploy/k3d.sh drill ingest|dlq
  TAG` (fresh tag; about 3-4 min each) -> `results/drill-TAG.json`; the fix runs even when the drill fails.
- Console: built into the image (`web/`, React + Vite) at 127.0.0.1:8020/. Dev: `npm run dev` in `web/` (5180,
  `KINGSWALK_API` for another API port). The compose `app` runs the image: rebuild it to see API changes there.
  Ask agent needs vLLM up (`KINGSWALK_AGENT_LLM`); fault injection only with `KINGSWALK_INJECT=1` when starting the
  app (local only; injections live in the API process). `python -m kingswalk.console_check --plant P --alarms N`
  walks a plant through the console's API (CI and `smoke` run it). Tools in k3d: 2 replicas; `deploy/k3d.sh
  tools-proof [N]` deletes one mid-series (about 75 s). Apply k3d manifests only through `deploy/k3d.sh` (a plain
  `kubectl apply -k` moves triage's image and starts a rollout).
- Tests need the db up (`docker compose up -d --wait db`): `.venv\Scripts\python -m pytest tests -q` (Python 3.14 venv).
- Simulator: `docker compose run --rm -T app python -m kingswalk.sim --seed 1 --samples 480 --fault 4:160`
  (JSON lines). Record runs come from the image only; a change to its output must update `sim/golden.sha256`.
- Kafka (127.0.0.1:19092 host, `kafka:9092` in compose): `... kingswalk.sim ... --kafka kafka:9092` publishes to
  `sensor.samples`; `python -m kingswalk.stream --group G` reads it back. Schema in `proto/`; after editing it,
  regenerate `kingswalk/v1/` (command in README; a test fails if stale). Fields are only added (`buf breaking` in CI).
- Ingest: the `ingest` service (`python -m kingswalk.ingest run`) writes `sensor.samples` into `event_log`;
  `replay` sends dead-lettered messages back and stops before the first still-invalid one; `replay --skip-invalid`
  skips those on purpose (recorded in `dlq_replay`). In k3d, replay from `deploy/ingest` (it has the db secret).
  Tests that consume use their own group, never `ingest`.
- Alarms: the `detector` service (`python -m kingswalk.alarms run`, Redis 127.0.0.1:6380) raises to `alarms`; the
  `alarm-projection` service (`ingest run --source alarms`) writes the `alarm` table. `data/detector.npz` is
  hash-pinned (rebuild: `detect --export`). Pre-trip T: `alarms pretrip --half tune|confirm` in the image with
  `-v ./results:/app/results`; confirm is a logged decision read.
- Triage: the `triage` service (`python -m kingswalk.triage serve`, gRPC `triage:50051`, compose network only) and
  `triage-dispatch` (`triage dispatch`) write the `triage` table. `data/specialist.npz` is hash-pinned (rebuild:
  `specialist --export`). Schema: `triage.proto` also needs `--grpc_python_out` (README). Eval read, stack up, fresh
  tag each time: `.venv\Scripts\python -m kingswalk.triage_eval replay --tag T` (about 30 min at 100x), then
  `score --tag T` (`--half held_out`: cycle ends only, logged; 2,100 plants). Host-side asyncio needs the selector loop on Windows (`triage.run_async`).
- Explanations and floods: `KINGSWALK_LLM_URL=http://vllm:8000/v1/chat/completions` (vLLM up) turns the LLM on in
  `triage`; `KINGSWALK_SPEED=100` sets the dispatcher's pace. Flood read, fresh tag: `docker compose run --rm -T app
  python -m kingswalk.flood run --tag T --bootstrap kafka:9092` (about 15 min), wait for the dispatcher to show
  `following 0`, then `.venv\Scripts\python -m kingswalk.flood score --tag T`. Stop vLLM and unset both after.
- Plant graph: `data/plant_graph.json` (ours; tests check it against `sim/teprob.f` and `sim/temain_mod.f`), loaded
  by `.venv\Scripts\python -m kingswalk.graph load` (db up), walked by `graph trace START [--down] [--kinds ...]
  [--stop-at equipment]`. Every edge in flow direction only. TEP DEXPI file: `python -m kingswalk.dexpi fetch` into
  git-ignored `data/raw/dexpi/`, local cross-check only, never committed or shown (`docs/DATA.md`).
- Plant diagrams: `python scripts/plant_layout.py` writes `data/plant.drawio` (checked against the graph), then
  `.venv\Scripts\python -m kingswalk.pid export` (draw.io desktop 32.8.0, `KINGSWALK_DRAWIO` overrides the path) ->
  `docs/img/plant-{reference,simplified,thumbnail}.*`; `pid check`, `pid evidence NODE` (graph edges + source lines).
- Procedures and retrieval: records in `procedures/` (written blind: never hand-edit; a failing record is regenerated
  from its prompt cut to one id). `.venv\Scripts\python -m kingswalk.retrieval cases --split tune` (MEDIUM cases from
  Rieth with the pinned detector), `live-check --split S`, `score --split S [--dense | --lookup-only]`. Dense needs
  `python -m kingswalk.embed fetch` once (pinned weights, CPU). Confirm only from a committed tree; it is spent.
- Agent (vLLM up): `.venv\Scripts\python -m kingswalk.agent ALARM_ID...` -> JSON lines (fault, records, unit, tool
  calls, prompt tokens per step); tools over stdio (`kingswalk.tools`), at most 6 calls, `--thinking-budget 0` = off.
  Agent eval: `agent_eval load|run|score --split S` (`run --arm pipeline|oneshot|agent --tag T`, fresh tag; agent
  about 55 min, one-shot about 4.5 h on 340 cases); procedure in the `agent-eval-read` skill.
- Benchmark data: Rieth `.RData` files downloaded by hand into `data/raw/` (`docs/DATA.md`), then
  `.venv\Scripts\python -m kingswalk.rieth` (Parquet in `data/local/rieth/`). `data/splits.json` is hash-pinned.
- Detection: `python -m kingswalk.detect` -> `results/detection.json`; `kingswalk.visibility` rebuilds the pinned
  `data/visibility.csv`; shift check per README (generate in the image, check on the host); `scripts/figures.py`
  redraws `docs/img/` (`PYTHONPATH=.`). Results files refuse to be overwritten by a different run.
- Specialist: `python -m kingswalk.evalset audit [--anchor onset]` (about 3 min) and `python -m kingswalk.specialist`
  (tune; `--half confirm` is a logged decision read) -> `results/`.
- Load: `.venv\Scripts\python -m kingswalk.load prepare` once, then per cell, on an idle machine with the dispatcher at
  the same pace (`KINGSWALK_SPEED`), LLM off: `load run --tag T --plants N --samples S --speed X` ->
  `results/load-T.json` (fresh tag each time; 100x x 1,000 plants takes about 8 min).
- G1: `docker compose --profile gpu up -d --wait vllm` (127.0.0.1:8021), then `python -m kingswalk.g1 [--prompt p1]`
  (about 40 min per half; confirm is a decision read). Stop vLLM after.
- vLLM start reliability: `vllm-up` skill, start-series mode (`.claude/skills/vllm-up/start-series.sh N LABEL [HOLD_MIB]`,
  N fresh pods in k3d, optionally with GPU memory held by a host container; about 2.5 min per start). Run it after any
  change to vLLM's args or image, or when a start fails only sometimes; compare configs by counts at the same hold.
- Held-out (cycle ends only, logged): `detect --split held_out`, `specialist --half held_out`, `g1 --half held_out
  --prompt p1` (about 4.5 h).
- Demo (unit 21): `npm test` in `web/` (vitest); `npm run test:e2e` (Playwright on the built demo; build it first; `DEMO_URL=https://miobix.github.io/kingswalk/` tests the live site; CI `demo-browser`, whose tested build CI's `pages` job publishes from main); `npm run build:demo` builds the static page from
  `web/public-demo/demo/` (`dev:demo` serves it). Recording: a scratch database (never compose's: eval alarms must keep
  0 triage rows), `agent_eval load --split tune` and `scripts/load_picks.py` there, then a tools server and API on
  8022/8023 against it and `python -m kingswalk.record scenario|plant|index`; the flood itself runs in compose under a
  fresh tag (`flood-read` skill) and `scripts/copy_flood.py TAG` copies its rows to the scratch database first. Recordings go through
  `write_once`: delete a file to re-record it. `KINGSWALK_WRITE_FIXTURE=1 pytest tests/test_record.py` rewrites
  `web/test/fixture/`. `python -m kingswalk.demo_picks --tag t3` is the pick rule applied.
- Deps: edit `requirements*.in`, then `pip-compile --allow-unsafe --generate-hashes --strip-extras` to the matching
  `.txt` (prod first, then dev).

## Rules
1. **One unit = one branch + one PR**, green CI, docs updated. The user merges on GitHub; never merge yourself.
   `main` is protected (ruleset `main`: PR only, CI jobs `test alerts buf compose demo-browser k3d` required); renaming
   or adding a CI job updates the ruleset in the same PR.
   Docs and README changes ride the current unit's PR, never their own.
2. **Third-party data is fetched, not committed,** unless its licence allows it. Run `robots-verdict` before writing
   any fetcher for a new site.
3. **Pin versions** (`pin-versions` skill): images by digest, actions by SHA, model weights by revision, hashed locks.
4. **Tests pass offline and without a GPU.** Use `127.0.0.1`, never `localhost`, in URLs on Windows.
5. **No paid model APIs.**
6. Text files are LF (`.gitattributes`); for multi-anchor edits use the Edit tool or the `safe-edit` skill, never
   heredoc replacement scripts.
7. **README.md says what KingsWalk does and how to run it; it never lists or headlines design pattern names.** Patterns
   appear only where the design needs them (code, design docs). Check every PR with the README grep in `ship-unit`.
