# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 0 (scaffold) on branch `unit-0-scaffold`.

Built: a FastAPI service with `GET /health` (Postgres reachable, its version), Postgres in Compose, a pinned image,
hashed lockfiles, and CI that runs the tests and brings the whole stack up healthy.

**Next unit:** the Tennessee Eastman simulator as a service.
