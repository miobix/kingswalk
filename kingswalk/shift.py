"""Shift check, our simulator vs Rieth (EVAL-PLAN §2): generate Rieth-shaped runs in the image, then score them with
the detectors fitted and calibrated on Rieth and compare per-signal statistics."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from kingswalk import sim
from kingswalk.rieth import KEYS, SIGNALS, load_runs, split_id, split_runs

SAMPLES, ONSET = 960, 160
FREE_SEEDS = range(1, 101)
FAULT_SEEDS = range(1, 6)
OBSERVABLE = [f for f in range(1, 21) if f not in (3, 9, 15)]
PRIMARY = "MD+Naive-D30"
SMD_LIMIT, FAR_BAND, TPR_POINTS = 0.5, (0.005, 0.02), 0.10


def _run(job: tuple[int, int]) -> np.ndarray:
    seed, fault = job
    lines = sim.raw_lines(seed, SAMPLES, [(fault, ONSET)] if fault else [])
    x = np.array([[float(v) for v in line.split()[1:]] for line in lines])
    keys = np.column_stack([np.full(SAMPLES, fault), np.full(SAMPLES, seed), np.arange(1, SAMPLES + 1)])
    return np.column_stack([keys, x])


def generate(out: Path, workers: int) -> None:
    jobs = {"faultfree": [(s, 0) for s in FREE_SEEDS], "faulty": [(s, f) for f in OBSERVABLE for s in FAULT_SEEDS]}
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(workers) as pool:
        for name, js in jobs.items():
            rows = np.vstack(list(pool.map(_run, js)))
            cols = {k: rows[:, i].astype(np.int16) for i, k in enumerate(KEYS)}
            cols |= {s: rows[:, 3 + i] for i, s in enumerate(SIGNALS)}
            pq.write_table(pa.table(cols), out / f"{name}.parquet")
            print(name, len(js), "runs", flush=True)


def check(rieth: Path, ours: Path) -> dict:
    from kingswalk.detect import ALPHA, BURN_IN, Calibrated, Detectors

    det = Detectors().fit(split_runs("train", "faultfree_training", rieth)[1])
    cal = Calibrated(det.scores(split_runs("calibration", "faultfree_training", rieth)[1]))
    ref = split_runs("benchmark", "faultfree_testing", rieth)[1][:, BURN_IN:].reshape(-1, len(SIGNALS))
    free = load_runs(ours / "faultfree.parquet")[1]
    mine = free[:, BURN_IN:].reshape(-1, len(SIGNALS))
    smd = (mine.mean(axis=0) - ref.mean(axis=0)) / ref.std(axis=0)
    sd_ratio = mine.std(axis=0) / ref.std(axis=0)
    far = {m: float(a[:, BURN_IN:].mean()) for m, a in cal.alarms(det.scores(free)).items()}
    bench = json.loads(Path("results/detection.json").read_text())["methods"]
    _, faulty = load_runs(ours / "faulty.parquet")
    tpr = {m: {} for m in far}
    for i, f in enumerate(OBSERVABLE):
        runs = faulty[i * len(FAULT_SEEDS):(i + 1) * len(FAULT_SEEDS)]
        for m, a in cal.alarms(det.scores(runs)).items():
            tpr[m][f] = float(a[:, ONSET:].mean())
    methods = {}
    for m in far:
        gaps = {f: tpr[m][f] - bench[m]["faults"][str(f)]["tpr"] for f in OBSERVABLE}
        off = [f for f, g in gaps.items() if abs(g) > TPR_POINTS]
        methods[m] = {"far": far[m], "tpr": tpr[m], "tpr_gap": gaps, "faults_off": off,
                      "pass": FAR_BAND[0] <= far[m] <= FAR_BAND[1] and not off}
    shifted = {s: {"smd": float(smd[i]), "sd_ratio": float(sd_ratio[i])}
               for i, s in enumerate(SIGNALS) if abs(smd[i]) > SMD_LIMIT}
    return {"split_id": split_id(), "alpha": ALPHA, "primary": PRIMARY, "pass": methods[PRIMARY]["pass"],
            "seeds": {"faultfree": [FREE_SEEDS.start, FREE_SEEDS.stop - 1],
                      "faulty": [FAULT_SEEDS.start, FAULT_SEEDS.stop - 1]},
            "signals_smd_over_limit": shifted, "max_abs_smd": float(np.abs(smd).max()),
            "sd_ratio_range": [float(sd_ratio.min()), float(sd_ratio.max())], "methods": methods}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.shift", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="in the image: write our runs as Rieth-shaped Parquet")
    g.add_argument("--out", type=Path, required=True)
    g.add_argument("--workers", type=int, default=4)
    c = sub.add_parser("check", help="score our runs with the Rieth-fitted detectors")
    c.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    c.add_argument("--ours", type=Path, default=Path("data/local/sim"))
    c.add_argument("--out", type=Path, default=Path("results/shift.json"))
    a = p.parse_args(argv)
    if a.cmd == "generate":
        return generate(a.out, a.workers)
    res = check(a.rieth, a.ours)
    data = (json.dumps(res, indent=1) + "\n").encode()
    if a.out.exists() and a.out.read_bytes() != data:
        raise FileExistsError(f"{a.out} differs from this run; remove it first (and log why)")
    a.out.write_bytes(data)
    print("pass" if res["pass"] else "FAIL", f"(primary {PRIMARY}); max |SMD| {res['max_abs_smd']:.2f};",
          f"{len(res['signals_smd_over_limit'])} signals over {SMD_LIMIT}")
    for m, v in sorted(res["methods"].items()):
        print(f"{m:14} FAR {v['far'] * 100:5.2f}%  faults off by >10 pts: {v['faults_off'] or '-'}")


if __name__ == "__main__":
    main()
