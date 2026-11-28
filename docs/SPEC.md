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
