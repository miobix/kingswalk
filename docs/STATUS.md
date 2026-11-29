# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 2 (TEP benchmark data) on branch `unit-2-benchmark-data`.

Built: the Rieth et al. benchmark loader (`python -m kingswalk.rieth`: md5-checked `.RData` to Parquet, counts
verified) and the fixed, hash-pinned run splits in `data/splits.json`. Before that, unit 1's Braatz TEP simulator in
the image, and unit 0's FastAPI `/health`, Postgres in Compose, pins and CI.

**Next unit:** the detection benchmark on these splits.
