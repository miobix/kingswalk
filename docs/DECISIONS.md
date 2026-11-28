# DECISIONS (append-only log: never rewrite, never compress)

## 2026-11-28 Unit 0: scaffold
- **Health means the database answers.** `/health` connects and reads the server version, so a wrong or missing
  database fails health at once instead of at the first query. No startup hook yet: there is no schema to create.
- **Postgres in the pgvector image** from the start, so later document search needs no image swap; nothing uses the
  extension yet.
- **Database per test** (uuid name, dropped with `WITH (FORCE)`): tests can commit and run in any order without
  seeing each other's data.
- **`docker compose up --wait` as a CI job:** proves the image builds, the healthchecks pass and the wiring between
  services works, beyond the unit tests.
- **Pins:** base image and Postgres image by digest, GitHub Actions by commit SHA, hashed lockfiles (pip-tools).
- **LF line endings** for every text file (`.gitattributes`), so scripted edits behave the same on Windows and in CI.
- **Ports** 8020 (API) and 5436 (Postgres) on 127.0.0.1, chosen not to collide with other local services.
