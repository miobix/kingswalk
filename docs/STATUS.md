# STATUS (living state: rewrite in place, prune finished steps)

**Phase:** unit 4 (fault specialist and its eval set) on branch `unit-4-specialist`.

Built: the eval set (`python -m kingswalk.evalset audit`: alarm-anchored windows on the fusion detector, misses,
floors, loudest-signal baseline, visibility oracle) and the specialist (`python -m kingswalk.specialist`: numpy
logistic regression, W = 40; confirm top-1 0.985, shift check passed). Before that, unit 3's detection benchmark,
unit 2's Rieth loader and fixed splits, unit 1's simulator in the image, and unit 0's API, Postgres and CI.

**Next unit:** the specialist alone vs the local LLM (gate G1).
