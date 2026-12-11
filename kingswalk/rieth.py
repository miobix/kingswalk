"""Rieth et al. 2017 TEP runs: .RData (browser download) to Parquet, md5 and counts checked; fixed splits."""

import argparse
import functools
import hashlib
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pyreadr

SPLITS_FILE = Path(__file__).resolve().parent.parent / "data" / "splits.json"
SPLITS_SHA256 = "bbc93e88008077ddf109688c2b7c33aef61d705b2493e2c078176f1cd257be1c"

# name: (file, faults, runs, samples per run), as described by the dataset.
FILES = {
    "faultfree_training": ("TEP_FaultFree_Training.RData", [0], 500, 500),
    "faulty_training": ("TEP_Faulty_Training.RData", list(range(1, 21)), 500, 500),
    "faultfree_testing": ("TEP_FaultFree_Testing.RData", [0], 500, 960),
    "faulty_testing": ("TEP_Faulty_Testing.RData", list(range(1, 21)), 500, 960),
}
MD5 = {
    "faultfree_training": "ec126484534331f85001d8c4ebce6d17",
    "faulty_training": "c5f594d54c47e620ff877feb58407fda",
    "faultfree_testing": "38ad9810fc871026157086ae2c2f0ee9",
    "faulty_testing": "556bdb64c83021bc0c5f92e427753565",
}
SIGNALS = [f"xmeas_{i}" for i in range(1, 42)] + [f"xmv_{i}" for i in range(1, 12)]
KEYS = ["faultNumber", "simulationRun", "sample"]


def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_counts(table: pa.Table, faults: list[int], runs: int, samples: int) -> None:
    cols = {k: table.column(k).to_numpy() for k in KEYS}
    if table.column_names != KEYS + SIGNALS:
        raise ValueError(f"unexpected columns: {table.column_names[:5]}...")
    if table.num_rows != len(faults) * runs * samples:
        raise ValueError(f"{table.num_rows} rows, expected {len(faults) * runs * samples}")
    for key, want in [("faultNumber", set(faults)), ("simulationRun", set(range(1, runs + 1))),
                      ("sample", set(range(1, samples + 1)))]:
        if set(cols[key].tolist()) != want:
            raise ValueError(f"{key} values differ from the dataset description")


def convert(name: str, raw_dir: Path, out_dir: Path) -> tuple[Path, str]:
    """Idempotent: skips when the Parquet file already records this source's md5; never overwrites another."""
    file, faults, runs, samples = FILES[name]
    src, out = raw_dir / file, out_dir / f"{name}.parquet"
    digest = md5(src)
    if MD5[name] and digest != MD5[name]:
        raise ValueError(f"{file}: md5 {digest} differs from the recorded {MD5[name]}")
    if out.exists():
        recorded = (pq.read_schema(out).metadata or {}).get(b"source_md5", b"").decode()
        if recorded == digest:
            return out, digest
        raise FileExistsError(f"{out} was built from md5 {recorded or '?'}, not {digest}; remove it first")
    (frame,) = pyreadr.read_r(src).values()
    frame = frame.astype({k: "int16" for k in KEYS})
    table = pa.Table.from_pandas(frame, preserve_index=False)
    check_counts(table, faults, runs, samples)
    table = table.replace_schema_metadata({"source_md5": digest, "source_file": file})
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    pq.write_table(table, tmp, row_group_size=samples * runs)
    os.replace(tmp, out)
    return out, digest


def write_once(path: Path, data: bytes) -> str:
    """Write a result file unless it already holds different bytes; returns the sha256."""
    if path.exists() and path.read_bytes() != data:
        raise FileExistsError(f"{path} differs from this run; remove it first (and log why)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def splits(path: Path | None = None) -> dict:
    path = path or SPLITS_FILE
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SPLITS_SHA256:
        raise ValueError(f"{path} changed: the splits are fixed (update SPLITS_SHA256 only with a logged decision)")
    return json.loads(data)


def split_id() -> str:
    return SPLITS_SHA256[:12]


def load_runs(path: Path, filters=None) -> tuple[np.ndarray, np.ndarray]:
    """Run ids and signals as (runs, samples, 52), sorted by run and sample whatever the file's row order."""
    t = pq.read_table(path, columns=KEYS + SIGNALS, filters=filters)
    keys = [t.column(k).to_numpy() for k in KEYS]
    order = np.lexsort(keys[::-1])
    x = np.column_stack([t.column(s).to_numpy() for s in SIGNALS])[order]
    return np.unique(keys[1]), x.reshape(-1, len(np.unique(keys[2])), len(SIGNALS))


LOCKED = {"held_out": "at a cycle end", "sealed": "once, at the final evaluation"}


@functools.cache
def unlocked(split: str) -> None:
    """Locked splits are read only from committed code, so each read names the exact commit it scored (EVAL-PLAN §7)."""
    if split not in LOCKED:
        return
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True,
                           check=True, cwd=SPLITS_FILE.parent).stdout
    if dirty.strip():
        raise SystemExit(f"{split} is read only from a committed tree, {LOCKED[split]}: commit first, log the read")


def split_runs(split: str, name: str, out_dir: Path, fault: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Run ids and signals of one source's runs in a split, optionally one fault only."""
    unlocked(split)
    ((first, last),) = [(a, b) for n, a, b in splits()[split] if n == name]
    filt = [("simulationRun", ">=", first), ("simulationRun", "<=", last)]
    return load_runs(out_dir / f"{name}.parquet", filt + ([("faultNumber", "=", fault)] if fault else []))


def read_split(split: str, out_dir: Path, columns: list[str] | None = None) -> pa.Table:
    unlocked(split)
    parts = []
    for name, first, last in splits()[split]:
        filt = [("simulationRun", ">=", first), ("simulationRun", "<=", last)]
        parts.append(pq.read_table(out_dir / f"{name}.parquet", columns=columns, filters=filt))
    return pa.concat_tables(parts)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.rieth", description=__doc__)
    p.add_argument("--raw", type=Path, default=Path("data/raw"))
    p.add_argument("--out", type=Path, default=Path("data/local/rieth"))
    a = p.parse_args(argv)
    for name in FILES:
        out, digest = convert(name, a.raw, a.out)
        print(name, digest, out, flush=True)


if __name__ == "__main__":
    main()
