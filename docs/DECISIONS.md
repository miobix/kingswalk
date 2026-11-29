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

## 2026-11-29 Unit 1: simulator service
- **Braatz Fortran, vendored with its licence**, over Python ports of unknown fidelity; it runs 10 simulated hours in
  about 0.2 s, so replay and load tests at any speed are cheap.
- **Minimal edits to the Fortran:** stdin inputs, stdout records, seed via a COMMON block. The seed has to be set
  before `TEINIT`'s own `TEFUNC` call (which draws noise), so it goes into `TEINIT`, not after it.
- **Onset semantics fixed by a test:** samples up to the onset equal the fault-free run byte for byte, and the onset +
  1 sample is the first to differ. This settles the earlier spike's apparent 3-sample-early onset: no earlier sample
  can carry the fault in this build, so that offset came from how the spike labelled its printed timeline.
- **Per-fault onsets** in the binary now (a few lines), so multi-fault scenarios need no second change to the Fortran.
- **Full-precision output** (`ES25.16`) so byte comparison is meaningful and nothing is lost before the detector.
- **The image is the source of record runs.** Floating-point results can differ between compiler versions at `-O2`,
  and differences grow over hours of simulated plant, so the same seed is only the same data within one build. CI
  checks a golden checksum of the image's output; the determinism tests in pytest prove only that one binary is
  stable.
- **One image** for the API and the simulator (different commands) until a service needs its own.
