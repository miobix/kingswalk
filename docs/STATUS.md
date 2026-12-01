# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 5 (gate G1) on branch `unit-5-g1`.

Built: gate G1 (`python -m kingswalk.g1`): on confirm the W = 10 specialist scores 0.921, the local LLM alone 0.141
and the LLM given the specialist's label 0.685 (0 wins, 80 losses), so the fault class shown is the specialist's and
the LLM is judged on explanation. Before that, unit 4's specialist and eval set, unit 3's detection benchmark, unit 2's
Rieth loader and fixed splits, unit 1's simulator in the image, and unit 0's API, Postgres and CI.

**Next unit:** cycle 1 close (held-out run of detection, specialist and G1, hardening pass).
