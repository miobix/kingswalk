import itertools

import numpy as np
import pandas as pd
import pyreadr
import pytest

from kingswalk import rieth


def fake_rdata(path, faults, runs, samples):
    rows = list(itertools.product(faults, range(1, runs + 1), range(1, samples + 1)))
    frame = pd.DataFrame(rows, columns=rieth.KEYS).astype(float)
    signals = np.arange(len(rows) * 52, dtype=float).reshape(len(rows), 52)
    frame = pd.concat([frame, pd.DataFrame(signals, columns=rieth.SIGNALS)], axis=1)
    pyreadr.write_rdata(str(path), frame, df_name="data")


@pytest.fixture
def small(tmp_path, monkeypatch):
    monkeypatch.setattr(rieth, "FILES", {"faulty_training": ("f.RData", [1, 2], 4, 3)})
    monkeypatch.setattr(rieth, "MD5", {"faulty_training": None})
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    fake_rdata(raw / "f.RData", [1, 2], 4, 3)
    return raw, out


def test_convert_checks_counts_and_is_idempotent(small):
    raw, out = small
    path, digest = rieth.convert("faulty_training", raw, out)
    table = rieth.pq.read_table(path)
    assert table.num_rows == 24 and table.column_names == rieth.KEYS + rieth.SIGNALS
    mtime = path.stat().st_mtime_ns
    assert rieth.convert("faulty_training", raw, out) == (path, digest)
    assert path.stat().st_mtime_ns == mtime


def test_convert_refuses_changed_source(small, monkeypatch):
    raw, out = small
    rieth.convert("faulty_training", raw, out)
    (raw / "f.RData").write_bytes((raw / "f.RData").read_bytes() + b"x")
    with pytest.raises(FileExistsError):
        rieth.convert("faulty_training", raw, out)
    monkeypatch.setitem(rieth.MD5, "faulty_training", "0" * 32)
    with pytest.raises(ValueError, match="md5"):
        rieth.convert("faulty_training", raw, out)


def test_convert_rejects_wrong_counts(small, monkeypatch):
    raw, out = small
    monkeypatch.setitem(rieth.FILES, "faulty_training", ("f.RData", [1, 2], 5, 3))
    with pytest.raises(ValueError, match="rows"):
        rieth.convert("faulty_training", raw, out)
    assert not (out / "faulty_training.parquet").exists()


def test_splits_fixed_and_run_disjoint():
    sp = rieth.splits()
    runs = {s: {(n, r) for n, a, b in parts for r in range(a, b + 1)} for s, parts in sp.items()}
    disjoint = ["train", "calibration", "tune", "confirm", "confirm_b", "free", "sealed", "held_out"]
    for a, b in itertools.combinations(disjoint, 2):
        assert not runs[a] & runs[b], (a, b)
    assert runs["tune"] | runs["confirm"] | runs["confirm_b"] <= runs["benchmark"]
    assert {r for n, r in runs["confirm_b"]} == set(range(41, 61))
    assert not runs["benchmark"] & (runs["free"] | runs["sealed"] | runs["held_out"])
    assert {r for n, r in runs["sealed"]} == set(range(301, 401))
    assert set(rieth.LOCKED) == {"held_out", "sealed"}
    assert len(rieth.split_id()) == 12


def test_write_once_refuses_different_bytes(tmp_path):
    p = tmp_path / "out" / "r.json"
    digest = rieth.write_once(p, b"a")
    assert rieth.write_once(p, b"a") == digest == rieth.hashlib.sha256(b"a").hexdigest()
    with pytest.raises(FileExistsError):
        rieth.write_once(p, b"b")
    assert p.read_bytes() == b"a"


def test_changed_splits_file_rejected(tmp_path):
    p = tmp_path / "splits.json"
    p.write_text("{}")
    with pytest.raises(ValueError, match="fixed"):
        rieth.splits(p)


def test_read_split_filters_runs(small, monkeypatch, tmp_path):
    raw, out = small
    rieth.convert("faulty_training", raw, out)
    p = tmp_path / "s.json"
    p.write_text('{"x": [["faulty_training", 2, 3]]}')
    monkeypatch.setattr(rieth, "SPLITS_FILE", p)
    monkeypatch.setattr(rieth, "SPLITS_SHA256", rieth.hashlib.sha256(p.read_bytes()).hexdigest())
    t = rieth.read_split("x", out)
    assert sorted(set(t.column("simulationRun").to_pylist())) == [2, 3] and t.num_rows == 12


@pytest.mark.parametrize("split", ["held_out", "sealed"])
def test_locked_splits_refuse_uncommitted_code(monkeypatch, tmp_path, split):
    rieth.unlocked.cache_clear()
    monkeypatch.setattr(rieth.subprocess, "run", lambda *a, **k: rieth.subprocess.CompletedProcess(a, 0, " M x.py\n"))
    with pytest.raises(SystemExit, match="committed tree"):
        rieth.split_runs(split, "faulty_testing", tmp_path)
    rieth.unlocked.cache_clear()
