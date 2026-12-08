"""Fault specialist (EVAL-PLAN §3): multinomial logistic regression in numpy on each signal's mean, std and slope over
the z window. Scored on tune (or confirm, once) beside the loudest-signal baseline, split by the visibility table,
onset-anchored beside alarm-anchored, faults 3, 9, 15 apart, and on our simulator's runs (shift check)."""

import argparse
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

import numpy as np

from kingswalk import evalset
from kingswalk.detect import UNOBSERVABLE
from kingswalk.rieth import load_runs, split_id, write_once
from kingswalk.visibility import TABLE_SHA256

FAMILY, W, ANCHOR = "lr-numpy", 40, "alarm"
L2, ITERS, STEP, MOMENTUM = 1e-3, 3000, 0.5, 0.9
SHIFT_POINTS = 0.10
SIM_ONSET = 160


def features(X: np.ndarray) -> np.ndarray:
    """(cases, w, signals) -> per-signal mean, std and least-squares slope, (cases, 3 * signals)."""
    X = X.astype(float)
    t = np.arange(X.shape[1]) - (X.shape[1] - 1) / 2
    slope = np.einsum("t,ntc->nc", t, X) / (t**2).sum()
    return np.hstack([X.mean(axis=1), X.std(axis=1), slope])


class Specialist:
    """Softmax regression with L2 (bias unpenalised), full-batch Nesterov gradient descent from zero: deterministic."""

    def fit(self, X: np.ndarray, y: np.ndarray, classes=evalset.OBSERVABLE) -> "Specialist":
        F = features(X)
        self.classes = np.array(classes)
        self.mu, self.sd = F.mean(axis=0), F.std(axis=0) + 1e-9
        A = self._design(F)
        Y = (y[:, None] == self.classes).astype(float)
        W = np.zeros((A.shape[1], len(classes)))
        V = np.zeros_like(W)
        penal = np.ones((A.shape[1], 1))
        penal[-1] = 0
        for _ in range(ITERS):
            L = W + MOMENTUM * V
            G = A.T @ (_softmax(A @ L) - Y) / len(A) + L2 * penal * L
            V = MOMENTUM * V - STEP * G
            W = W + V
        self.W = W
        self.train_loss = float(-np.log(_softmax(A @ W)[Y > 0]).mean())
        return self

    def _design(self, F: np.ndarray) -> np.ndarray:
        return np.hstack([(F - self.mu) / self.sd, np.ones((len(F), 1))])

    def proba(self, X: np.ndarray) -> np.ndarray:
        return _softmax(self._design(features(X)) @ self.W)

    def rank(self, X: np.ndarray) -> np.ndarray:
        return self.classes[np.argsort(-self.proba(X), axis=1, kind="stable")]


MODEL_FILE = Path(__file__).resolve().parent.parent / "data" / "specialist.npz"
MODEL_SHA256 = "44598ae6440f0bff5303de155982400e2d6fc80de60c5656d33ebd46c161939f"


def pack(models: dict[int, Specialist], mu: np.ndarray, sd: np.ndarray) -> bytes:
    """Fitted specialists per window size plus the detector's z scaling their windows were cut in."""
    buf = io.BytesIO()
    arrays = {"split_id": np.array(split_id()), "mu": mu, "sd": sd, "ws": np.array(sorted(models)),
              "classes": next(iter(models.values())).classes}
    for w, m in models.items():
        arrays |= {f"w{w}_mu": m.mu, f"w{w}_sd": m.sd, f"w{w}_W": m.W}
    np.savez(buf, **arrays)
    return buf.getvalue()


def export(rieth: Path) -> bytes:
    """The alarm-anchored specialist at every W in the grid, fitted on train as `score_config` fits it."""
    built = evalset.build(rieth, splits=("train",))
    det, _ = built["_fitted"]
    models = {}
    for w in evalset.W_GRID:
        tr = evalset.cases(built, "train", w)
        models[w] = Specialist().fit(tr["X"], tr["y"])
    return pack(models, det.mu, det.sd)


class Exported:
    """The exported specialists: label a window of raw samples (xmeas then xmv) starting at the alarm's anchor."""

    def __init__(self, data: bytes, sha256: str | None = None):
        if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError("not the pinned specialist; rebuild with python -m kingswalk.specialist --export")
        self.sha256 = hashlib.sha256(data).hexdigest()
        a = np.load(io.BytesIO(data))
        self.mu, self.sd, self.ws = a["mu"], a["sd"], [int(w) for w in a["ws"]]
        self.models = {}
        for w in self.ws:
            m = Specialist()
            m.classes, m.mu, m.sd, m.W = a["classes"], a[f"w{w}_mu"], a[f"w{w}_sd"], a[f"w{w}_W"]
            self.models[w] = m

    @classmethod
    def load(cls, path: Path = MODEL_FILE) -> "Exported":
        return cls(path.read_bytes(), MODEL_SHA256)

    def label(self, x: np.ndarray) -> tuple[int, float, int]:
        """(fault, probability, window used) on the largest trained window x covers; (0, 0.0, 0) if none."""
        fits = [w for w in self.ws if w <= len(x)]
        if not fits:
            return 0, 0.0, 0
        w = max(fits)
        p = self.models[w].proba(((x[:w] - self.mu) / self.sd)[None])[0]
        return int(self.models[w].classes[p.argmax()]), float(p.max()), w


def _softmax(z: np.ndarray) -> np.ndarray:
    e = np.exp(z - z.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def _subset(y: np.ndarray, ranked: np.ndarray, mask: np.ndarray) -> dict:
    return {"n": int(mask.sum()), "top1": float((ranked[mask, 0] == y[mask]).mean()) if mask.any() else None}


def score_config(built: dict, half: str, w: int, anchor: str) -> tuple[dict, Specialist]:
    tr, te = evalset.cases(built, "train", w, anchor), evalset.cases(built, half, w, anchor)
    model = Specialist().fit(tr["X"], tr["y"])
    ranked = model.rank(te["X"])
    s = evalset.score(te["y"], ranked)
    base = evalset.score(te["y"], evalset.guess_floors(tr, te)[evalset.BASELINE])
    s["baseline_top1"], s["margin_top1"] = base["top1"], s["top1"] - base["top1"]
    for f, v in s["faults"].items():
        b = base["faults"][f]["top1"]
        v["baseline_top1"], v["margin_top1"] = b, None if v["top1"] is None else v["top1"] - b
    past = evalset.past_noise(te, w, "testing")
    s["visibility"] = {"past_noise": _subset(te["y"], ranked, past), "not_past_noise": _subset(te["y"], ranked, ~past)}
    s["misses"], s["train_loss"] = te["misses"], model.train_loss
    ap = evalset.cases(built, half, w, anchor, sorted(UNOBSERVABLE))
    pred = model.rank(ap["X"])[:, 0] if len(ap["y"]) else np.array([], int)
    s["apart"] = {int(f): {"runs": ap["runs"][f], "alarmed": ap["runs"][f] - ap["misses"][f],
                           "called": {int(k): n for k, n in sorted(Counter(pred[ap["y"] == f].tolist()).items())}}
                  for f in sorted(UNOBSERVABLE)}
    return s, model


def sim_cases(built: dict, ours: Path) -> dict:
    det, cal = built["_fitted"]
    parts = []
    for f in evalset.OBSERVABLE:
        runs, x = load_runs(ours / "faulty.parquet", [("faultNumber", "=", f)])
        parts.append(evalset.windows(det, cal, f, runs, x, SIM_ONSET))
    return {"sim": evalset.concat(parts)}


def evaluate(rieth: Path, half: str, ours: Path | None) -> dict:
    built = evalset.build(rieth, splits=("train", half))
    sim = sim_cases(built, ours) if ours else None
    configs, shift = {}, {}
    for anchor in ("alarm", "onset"):
        for w in evalset.W_GRID:
            s, model = score_config(built, half, w, anchor)
            configs[f"{anchor}-w{w}"] = s
            if sim and anchor == "alarm":
                c = evalset.cases(sim, "sim", w)
                top1 = float((model.rank(c["X"])[:, 0] == c["y"]).mean())
                shift[f"w{w}"] = {"n": len(c["y"]), "misses": sum(c["misses"].values()), "top1": top1,
                                  "gap": top1 - s["top1"], "pass": abs(top1 - s["top1"]) <= SHIFT_POINTS}
    out = {"split_id": split_id(), "visibility_sha256": TABLE_SHA256, "half": half, "alarm_detector": evalset.ALARM,
           "shipped": {"family": FAMILY, "w": W, "anchor": ANCHOR, "l2": L2, "iters": ITERS, "step": STEP},
           "configs": configs}
    if shift:
        out["shift"] = {"rule": f"|sim top-1 - {half} top-1| <= {SHIFT_POINTS}", "pass": shift[f"w{W}"]["pass"],
                        "by_w": shift}
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.specialist", description=__doc__)
    p.add_argument("--half", choices=["tune", "confirm", "held_out"], default="tune",
                   help="confirm is read once per decision, held_out at cycle ends; log every read in DECISIONS")
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    p.add_argument("--ours", type=Path, default=Path("data/local/sim"), help="our simulator's runs (shift check)")
    p.add_argument("--out", type=Path, default=Path("results"))
    p.add_argument("--export", type=Path, help="write the triage service's specialist file here instead of scoring")
    a = p.parse_args(argv)
    if a.export:
        print(f"{a.export} sha256 {write_once(a.export, export(a.rieth))}")
        return
    res = evaluate(a.rieth, a.half, a.ours if a.half == "tune" else None)
    digest = write_once(a.out / f"specialist-{a.half}.json", (json.dumps(res, indent=1) + "\n").encode())
    print(f"{a.half}  sha256 {digest[:12]}  (shipped {ANCHOR}-w{W})")
    print(f"  {'config':10} {'n':>4} {'top1':>6} {'top3':>6} {'F1':>6} {'base':>6} {'margin':>7} {'past':>11} {'not past':>11}")
    for name, s in res["configs"].items():
        v = s["visibility"]
        vis = [f"{x['top1']:.3f}/{x['n']}" if x["top1"] is not None else f"-/{x['n']}" for x in v.values()]
        print(f"  {name:10} {s['n']:4} {s['top1']:6.3f} {s['top3']:6.3f} {s['macro_f1']:6.3f} {s['baseline_top1']:6.3f} "
              f"{s['margin_top1']:+7.3f} {vis[0]:>11} {vis[1]:>11}")
    shipped = res["configs"][f"{ANCHOR}-w{W}"]
    print("  per fault (shipped): " + ", ".join(f"{f}:{v['top1']:.2f}({v['margin_top1']:+.2f})"
                                                for f, v in shipped["faults"].items()))
    print("  apart: " + "; ".join(f"{f} alarmed {v['alarmed']}/{v['runs']} called {v['called']}"
                                  for f, v in shipped["apart"].items()))
    if "shift" in res:
        print("  shift: " + ", ".join(f"{k} top1 {v['top1']:.3f} gap {v['gap']:+.3f} n {v['n']} miss {v['misses']}"
                                      for k, v in res["shift"]["by_w"].items()) + f"  -> {'pass' if res['shift']['pass'] else 'FAIL'}")


if __name__ == "__main__":
    main()
