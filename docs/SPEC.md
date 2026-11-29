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
