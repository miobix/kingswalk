# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** cycle 1 close on branch `cycle-1-end` (held-out read, hardening pass).

Built: held-out read of detection (fused FAR 1.11%, detection 97.2%, 24 min), the specialist (W40 0.968, W10 0.907)
and G1 (L+S 0.696 vs S 0.907, 1 win 360 losses: explanation claim stands), on 1,700 cases never read before. Hardening
pass: one silent overwrite fixed (`shift generate`), nothing else found. Before that, unit 5's gate G1, unit 4's
specialist and eval set, unit 3's detection benchmark, unit 2's Rieth loader and fixed splits, unit 1's simulator in
the image, and unit 0's API, Postgres and CI.

**Next unit:** unit 6, Kafka and protobuf schemas (the simulator streams into a broker).
