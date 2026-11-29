# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 1 (simulator service) on branch `unit-1-simulator`.

Built: the Braatz TEP simulator in the `kingswalk` image (`python -m kingswalk.sim`), with seeds, per-fault onsets and
pacing, JSON lines out, determinism and onset tests, and a golden checksum in CI. Before that, unit 0's FastAPI
`/health`, Postgres in Compose, pins and CI.

**Next unit:** the TEP benchmark data and the fixed run splits.
