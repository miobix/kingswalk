# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 3 (detection benchmark) on branch `unit-3-detection`.

Built: the detection benchmark (`python -m kingswalk.detect`: PCA, DPCA, Mahalanobis, naive difference and fusion
with conformal thresholds, scored from onset, first difference and past noise; Raszka et al. replicated), the
per-run visibility table, and the simulator-vs-Rieth shift check (passed; the Rieth-fitted detector is kept). Before
that, unit 2's Rieth loader and fixed splits, unit 1's simulator in the image, and unit 0's API, Postgres and CI.

**Next unit:** fault classification and its evaluation set.
