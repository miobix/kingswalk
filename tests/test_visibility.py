import hashlib

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from kingswalk import visibility
from kingswalk.rieth import KEYS, SIGNALS


def write(path, fault, runs, n, signals):
    keys = np.array([(fault, r, s) for r in range(1, runs + 1) for s in range(1, n + 1)], dtype=np.int16)
    cols = {k: keys[:, i] for i, k in enumerate(KEYS)} | {s: signals[:, i] for i, s in enumerate(SIGNALS)}
    pq.write_table(pa.table(cols).take(np.random.default_rng(0).permutation(len(keys))), path)


def test_first_visible_and_past_noise():
    free = np.zeros((3, 6, 2))
    sigma = np.array([1.0, 10.0])
    faulty = free.copy()
    faulty[0, 2:, 0] = 0.5
    faulty[0, 4:, 0] = 1
    faulty[1, 4, 1] = 1e-12
    faulty[2, 3:, 1] = 15
    vis, noise = visibility.first_visible(free, faulty, 2, sigma)
    assert vis.tolist() == [3, 5, 4] and noise.tolist() == [5, 0, 4]
    assert visibility.first_visible(free, faulty, 2, sigma, k=2)[1].tolist() == [0, 0, 0]
    with pytest.raises(ValueError, match="before the onset"):
        visibility.first_visible(free, faulty, 3, sigma)


def test_build_unshuffles_and_pairs_twins(tmp_path, monkeypatch):
    monkeypatch.setattr(visibility, "ONSET", {"testing": 2})
    monkeypatch.setattr(visibility, "noise_sigma", lambda _: np.full(52, 10.0))
    runs, n = 3, 5
    base = np.random.default_rng(1).normal(size=(runs * n, 52))
    faulty = base.copy()
    faulty[0 * n + 3] += 1  # run 1, sample 4
    faulty[2 * n + 2] += 1  # run 3, sample 3
    write(tmp_path / "faultfree_testing.parquet", 0, runs, n, base)
    write(tmp_path / "faulty_testing.parquet", 7, runs, n, faulty)
    rows = visibility.build(tmp_path)
    got = [(r["faultNumber"], r["simulationRun"], r["first_visible"], r["first_past_noise"]) for r in rows]
    assert got == [(7, 1, 4, 0), (7, 2, 0, 0), (7, 3, 3, 0)]
    p = tmp_path / "v.csv"
    p.write_bytes(visibility.to_csv(rows))
    assert visibility.load(p, hashlib.sha256(p.read_bytes()).hexdigest()) == rows
    with pytest.raises(ValueError, match="fixed"):
        visibility.load(p, "0" * 64)


def test_committed_table_pinned():
    rows = visibility.load()
    assert len(rows) == 2 * 20 * 500
    assert all(r["first_visible"] > visibility.ONSET[r["file"]] for r in rows)
    assert all(r["first_past_noise"] == 0 or r["first_past_noise"] >= r["first_visible"] for r in rows)
