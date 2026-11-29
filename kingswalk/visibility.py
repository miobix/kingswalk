"""Per faulty Rieth run: the first sample that differs from its fault-free twin, and the first whose largest gap to
the twin reaches normal noise (NOISE_K x each signal's std over the calibration split)."""

import argparse
import csv
import hashlib
import io
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from kingswalk.rieth import SIGNALS, load_runs, splits

TABLE_FILE = Path(__file__).resolve().parent.parent / "data" / "visibility.csv"
TABLE_SHA256 = "baad32d9bd4c14866429bfb105768801da8f43ca729d7ce748f6e64c4f4541de"
ONSET = {"training": 20, "testing": 160}
NOISE_K = 1.0
FIELDS = ["file", "faultNumber", "simulationRun", "first_visible", "first_past_noise"]


def noise_sigma(rieth_dir: Path) -> np.ndarray:
    parts = [load_runs(rieth_dir / f"{name}.parquet", [("simulationRun", ">=", a), ("simulationRun", "<=", b)])[1]
             for name, a, b in splits()["calibration"]]
    return np.concatenate([p.reshape(-1, len(SIGNALS)) for p in parts]).std(axis=0)


def _first(hit: np.ndarray) -> np.ndarray:
    return np.where(hit.any(axis=1), hit.argmax(axis=1) + 1, 0)


def first_visible(free: np.ndarray, faulty: np.ndarray, onset: int, sigma: np.ndarray,
                  k: float = NOISE_K) -> tuple[np.ndarray, np.ndarray]:
    """Per run (axis 0): 1-based first differing sample and first sample with max |gap|/sigma >= k (0 = never).
    Raises if any run differs before the onset."""
    gap = np.abs(faulty - free)
    diff = (gap > 0).any(axis=2)
    if diff[:, :onset].any():
        raise ValueError("a faulty run differs from its twin before the onset")
    return _first(diff), _first((gap / sigma).max(axis=2) >= k)


def build(rieth_dir: Path, k: float = NOISE_K) -> list[dict]:
    rows, sigma = [], noise_sigma(rieth_dir)
    for kind, onset in ONSET.items():
        runs, free = load_runs(rieth_dir / f"faultfree_{kind}.parquet")
        faults = sorted(set(pq.read_table(rieth_dir / f"faulty_{kind}.parquet", columns=["faultNumber"])
                            .column(0).to_pylist()))
        for f in faults:
            fruns, faulty = load_runs(rieth_dir / f"faulty_{kind}.parquet", [("faultNumber", "=", f)])
            if not np.array_equal(runs, fruns):
                raise ValueError(f"{kind} fault {f}: runs differ from the fault-free file")
            vis, noise = first_visible(free, faulty, onset, sigma, k)
            for r, v, m in zip(runs.tolist(), vis.tolist(), noise.tolist()):
                rows.append({"file": kind, "faultNumber": f, "simulationRun": r, "first_visible": v,
                             "first_past_noise": m})
    return rows


def to_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()


def load(path: Path | None = None, sha256: str | None = None) -> list[dict]:
    path, sha256 = path or TABLE_FILE, sha256 or TABLE_SHA256
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError(f"{path} changed: the table is fixed (update TABLE_SHA256 only with a logged decision)")
    return [{k: v if k == "file" else int(v) for k, v in r.items()} for r in csv.DictReader(io.StringIO(data.decode()))]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.visibility", description=__doc__)
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    p.add_argument("--out", type=Path, default=TABLE_FILE)
    p.add_argument("--k", type=float, default=NOISE_K, help="noise multiple; the committed table uses the default")
    a = p.parse_args(argv)
    data = to_csv(build(a.rieth, a.k))
    if a.out.exists() and a.out.read_bytes() != data:
        raise FileExistsError(f"{a.out} differs from this build; remove it first (and log why)")
    a.out.write_bytes(data)
    print(a.out, hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    main()
