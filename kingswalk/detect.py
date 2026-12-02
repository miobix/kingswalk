"""Detection benchmark on the Rieth splits (EVAL-PLAN §2): PCA, DPCA, Mahalanobis (static, dynamic), naive difference
and their fusion, conformal thresholds on the calibration split, scored from onset, first visible and past-noise."""

import argparse
import io
import json
from pathlib import Path

import numpy as np

from kingswalk.rieth import split_id, split_runs, write_once
from kingswalk.visibility import TABLE_SHA256, load

ALPHA = 0.01
BURN_IN = 50
ONSET = 160
CONSECUTIVE = 3
N_PCA, N_DPCA, LAGS, NAIVE_H = 12, 41, 2, 30
UNOBSERVABLE = {3, 9, 15}
FUSED = {"MD+Naive-D30": ("MD", "Naive-D30")}


def ledoit_wolf(x: np.ndarray) -> np.ndarray:
    """Ledoit-Wolf shrunk covariance of rows of x; equals scikit-learn 1.8.0's LedoitWolf (pinned in test_detect)."""
    x = x - x.mean(axis=0)
    n, p = x.shape
    x2 = x**2
    trace = x2.sum(axis=0) / n
    mu = trace.sum() / p
    delta_ = ((x.T @ x) ** 2).sum() / n**2
    delta = (delta_ - 2 * mu * trace.sum() + p * mu**2) / p
    beta = min(((x2.T @ x2).sum() / n - delta_) / (p * n), delta)
    s = 0.0 if beta == 0 else beta / delta
    return (1 - s) * (x.T @ x / n) + s * mu * np.eye(p)


def lagged(z: np.ndarray, k: int) -> np.ndarray:
    """(runs, n, m) -> (runs, n, m*(k+1)) as [x_t, x_t-1, ..., x_t-k]; NaN where the history is missing."""
    r, n, m = z.shape
    out = np.full((r, n, m * (k + 1)), np.nan)
    for j in range(k + 1):
        out[:, j:, j * m:(j + 1) * m] = z[:, :n - j]
    return out


def differenced(z: np.ndarray, h: int) -> np.ndarray:
    out = np.full_like(z, np.nan)
    out[:, h:] = z[:, h:] - z[:, :-h]
    return out


def _rows(a: np.ndarray) -> np.ndarray:
    flat = a.reshape(-1, a.shape[-1])
    return flat[~np.isnan(flat).any(axis=1)]


def _pca(rows: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    lam, vec = np.linalg.eigh(np.cov(rows, rowvar=False))
    return vec[:, ::-1][:, :k], lam[::-1][:k]


def _md(a: np.ndarray, mean: np.ndarray, inv: np.ndarray) -> np.ndarray:
    d = a - mean
    return np.einsum("...i,ij,...j->...", d, inv, d)


class Detectors:
    def fit(self, normal: np.ndarray) -> "Detectors":
        flat = normal.reshape(-1, normal.shape[-1])
        self.mu, self.sd = flat.mean(axis=0), flat.std(axis=0)
        z = self._z(normal)
        zr = _rows(z)
        self.p, self.lam = _pca(zr, N_PCA)
        self.inv = np.linalg.inv(np.cov(zr, rowvar=False))
        dr = _rows(lagged(z, LAGS))
        self.pd, self.lamd = _pca(dr, N_DPCA)
        self.mean_d, self.inv_d = dr.mean(axis=0), np.linalg.inv(ledoit_wolf(dr))
        rr = _rows(differenced(z, NAIVE_H))
        self.mean_r, self.inv_r = rr.mean(axis=0), np.linalg.inv(ledoit_wolf(rr))
        return self

    def _z(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mu) / self.sd

    def scores(self, x: np.ndarray) -> dict[str, np.ndarray]:
        """Per-sample scores, shape (runs, n) each; NaN where a dynamic score lacks history."""
        z = self._z(x)
        d = lagged(z, LAGS)
        out = {}
        for name, a, p, lam in [("PCA", z, self.p, self.lam), ("DPCA", d, self.pd, self.lamd)]:
            t = a @ p
            out[f"{name}-SPE"] = ((a - t @ p.T) ** 2).sum(axis=-1)
            out[f"{name}-T2"] = (t**2 / lam).sum(axis=-1)
        out["MD"] = _md(z, 0, self.inv)
        out["MD-dyn"] = _md(d, self.mean_d, self.inv_d)
        out["Naive-D30"] = _md(differenced(z, NAIVE_H), self.mean_r, self.inv_r)
        return out


def p_values(cal: np.ndarray, s: np.ndarray) -> np.ndarray:
    """Marginal conformal p-value (1 + #{cal >= s}) / (n + 1); NaN scores get p = 1."""
    cal = np.sort(cal[~np.isnan(cal)])
    ge = len(cal) - np.searchsorted(cal, np.nan_to_num(s, nan=-np.inf), side="left")
    return np.where(np.isnan(s), 1.0, (1 + ge) / (len(cal) + 1))


def first_alarm(alarms: np.ndarray, start: int) -> np.ndarray:
    """Per run, the 1-based sample opening the first CONSECUTIVE alarms at or after sample `start`; 0 if none."""
    a = alarms[:, start - 1:]
    w = a.shape[1] - CONSECUTIVE + 1
    run = np.ones((a.shape[0], w), bool)
    for j in range(CONSECUTIVE):
        run &= a[:, j:j + w]
    return np.where(run.any(axis=1), run.argmax(axis=1) + start, 0)


class Calibrated:
    """Conformal alarms at level ALPHA: single scores against the whole calibration split; fused scores take
    p-values against its first half and their threshold from its second half."""

    def __init__(self, cal: dict[str, np.ndarray]):
        half = cal["MD"].shape[0] // 2
        self.cal = {k: v[:, BURN_IN:].ravel() for k, v in cal.items()}
        self.first = {k: v[:half, BURN_IN:].ravel() for k, v in cal.items()}
        self.fused = {f: self._fuse(f, {k: v[half:] for k, v in cal.items()})[:, BURN_IN:].ravel() for f in FUSED}

    def _fuse(self, name: str, s: dict[str, np.ndarray]) -> np.ndarray:
        return np.max([-np.log(p_values(self.first[k], s[k])) for k in FUSED[name]], axis=0)

    def alarms(self, s: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        out = {k: p_values(self.cal[k], v) <= ALPHA for k, v in s.items()}
        for f in FUSED:
            out[f] = p_values(self.fused[f], self._fuse(f, s)) <= ALPHA
        return out


def _since(alarms: np.ndarray, start: np.ndarray) -> tuple[float, np.ndarray]:
    """Detection rate over samples >= start (per run) and signed delay from start - 1, for runs with start > 0."""
    keep = start > 0
    a, st = alarms[keep], start[keep]
    idx = np.arange(1, a.shape[1] + 1)
    mask = idx >= st[:, None]
    rate = float(a[mask].mean()) if mask.any() else float("nan")
    fa = first_alarm(a, ONSET + 1)
    return rate, np.where(fa > 0, fa - (st - 1), np.nan)


def _median(x: np.ndarray) -> float | None:
    x = x[~np.isnan(x)]
    return float(np.median(x)) if len(x) else None


def evaluate(rieth_dir: Path, split: str = "benchmark") -> dict:
    det = Detectors().fit(split_runs("train", "faultfree_training", rieth_dir)[1])
    cal = Calibrated(det.scores(split_runs("calibration", "faultfree_training", rieth_dir)[1]))
    free = cal.alarms(det.scores(split_runs(split, "faultfree_testing", rieth_dir)[1]))
    vis = {(r["faultNumber"], r["simulationRun"]): r for r in load() if r["file"] == "testing"}
    methods = {m: {"far": float(a[:, BURN_IN:].mean()),
                   "runs_over_alpha": float((a[:, BURN_IN:].mean(axis=1) > ALPHA).mean()), "faults": {}}
               for m, a in free.items()}
    pooled = {m: [] for m in methods}
    for f in range(1, 21):
        runs, x = split_runs(split, "faulty_testing", rieth_dir, f)
        alarms = cal.alarms(det.scores(x))
        fv = np.array([vis[f, r]["first_visible"] for r in runs.tolist()])
        fm = np.array([vis[f, r]["first_past_noise"] for r in runs.tolist()])
        for m, a in alarms.items():
            rate_v, delay_v = _since(a, fv)
            rate_n, delay_n = _since(a, fm)
            fa = first_alarm(a, ONSET + 1)
            delay = np.where(fa > 0, fa - ONSET, np.nan)
            if f not in UNOBSERVABLE:
                pooled[m].append(delay)
            methods[m]["faults"][f] = {
                "tpr": float(a[:, ONSET:].mean()),
                "delay": _median(delay),
                "tpr_visible": rate_v, "delay_visible": _median(delay_v),
                "tpr_past_noise": rate_n, "delay_past_noise": _median(delay_n),
                "negative_delay_runs_past_noise": int((delay_n < 0).sum()),
                "runs_past_noise": int((fm > 0).sum()), "runs_never_detected": int((fa == 0).sum()),
            }
    for name, m in methods.items():
        tpr = {f: v["tpr"] for f, v in m["faults"].items()}
        m["tpr_20"] = float(np.mean(list(tpr.values())))
        m["tpr_17"] = float(np.mean([v for f, v in tpr.items() if f not in UNOBSERVABLE]))
        m["median_delay_17"] = _median(np.concatenate(pooled[name]))
    return {"split_id": split_id(), **({"split": split} if split != "benchmark" else {}),
            "visibility_sha256": TABLE_SHA256, "alpha": ALPHA, "burn_in": BURN_IN,
            "consecutive": CONSECUTIVE, "sample_minutes": 3, "methods": methods}


def export(rieth_dir: Path) -> bytes:
    """The fused detector the streaming service runs: MD and Naive-D30 fits plus the calibration scores it needs."""
    det = Detectors().fit(split_runs("train", "faultfree_training", rieth_dir)[1])
    return pack(det, Calibrated(det.scores(split_runs("calibration", "faultfree_training", rieth_dir)[1])))


def pack(det: Detectors, cal: Calibrated) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, split_id=np.array(split_id()), mu=det.mu, sd=det.sd, inv=det.inv, mean_r=det.mean_r,
             inv_r=det.inv_r, first_md=np.sort(cal.first["MD"]), first_naive=np.sort(cal.first["Naive-D30"]),
             fused=np.sort(cal.fused["MD+Naive-D30"]))
    return buf.getvalue()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.detect", description=__doc__)
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    p.add_argument("--export", type=Path, help="write the streaming detector file here instead of scoring")
    p.add_argument("--split", choices=["benchmark", "held_out"], default="benchmark",
                   help="held_out is read at cycle ends only; log the read in DECISIONS")
    p.add_argument("--out", type=Path)
    a = p.parse_args(argv)
    if a.export:
        print(f"{a.export} sha256 {write_once(a.export, export(a.rieth))}")
        return
    a.out =a.out or Path("results/detection.json" if a.split == "benchmark" else f"results/detection-{a.split}.json")
    res = evaluate(a.rieth, a.split)
    data = (json.dumps(res, indent=1) + "\n").encode()
    digest = write_once(a.out, data)
    print(f"{'method':14} {'FAR%':>6} {'TPR17%':>7} {'TPR20%':>7} {'delay(min)':>10}   sha256 {digest[:12]}")
    for name, m in sorted(res["methods"].items(), key=lambda kv: -kv[1]["tpr_17"]):
        d = m["median_delay_17"]
        print(f"{name:14} {m['far'] * 100:6.2f} {m['tpr_17'] * 100:7.1f} {m['tpr_20'] * 100:7.1f} "
              f"{'-' if d is None else round(d * 3):>10}")


if __name__ == "__main__":
    main()
