"""Specialist eval set (EVAL-PLAN §3): windows anchored at the first fusion alarm (or at the onset) on train, tune
and confirm runs, detector misses, blind guess floors, the loudest-signal baseline and the visibility-table oracle."""

import argparse
import json
from pathlib import Path

import numpy as np

from kingswalk.detect import UNOBSERVABLE, Calibrated, Detectors, first_alarm
from kingswalk.rieth import split_id, split_runs, write_once
from kingswalk.visibility import TABLE_SHA256, load

ALARM = "MD+Naive-D30"
OBSERVABLE = [f for f in range(1, 21) if f not in UNOBSERVABLE]
W_GRID = (10, 20, 40)
SPLITS = {"train": ("faulty_training", 20), "tune": ("faulty_testing", 160), "confirm": ("faulty_testing", 160),
          "confirm_b": ("faulty_testing", 160),
          "held_out": ("faulty_testing", 160)}
DEV = ("train", "tune", "confirm")
FLOOR_LIMIT = 0.30
ORACLE_MIN = 0.5
BLIND = ("most_common", "random")
BASELINE = "loudest"


def cut(x: np.ndarray, start: np.ndarray, w: int) -> np.ndarray:
    """Windows x[r, s-1 : s-1+w] per run (1-based start), float32; NaN-filled when start is 0 or too late."""
    out = np.full((len(x), w, x.shape[2]), np.nan, np.float32)
    for i, s in enumerate(start.tolist()):
        if 0 < s <= x.shape[1] - w + 1:
            out[i] = x[i, s - 1:s - 1 + w]
    return out


def fitted(rieth_dir: Path) -> tuple[Detectors, Calibrated]:
    """Unit 3's detectors, fitted and calibrated on Rieth (the live alarm source)."""
    det = Detectors().fit(split_runs("train", "faultfree_training", rieth_dir)[1])
    return det, Calibrated(det.scores(split_runs("calibration", "faultfree_training", rieth_dir)[1]))


def windows(det: Detectors, cal: Calibrated, fault: int, runs: np.ndarray, x: np.ndarray, onset: int,
            wmax: int = max(W_GRID)) -> dict:
    """One fault's runs: first fusion alarm after onset and wmax-sample z windows from it and from onset + 1."""
    a = first_alarm(cal.alarms(det.scores(x))[ALARM], onset + 1)
    z = det._z(x)
    return {"fault": np.full(len(runs), fault), "run": runs, "onset": np.full(len(runs), onset), "alarm": a,
            "alarm_win": cut(z, a, wmax), "onset_win": cut(z, np.full(len(runs), onset + 1), wmax)}


def concat(parts: list[dict]) -> dict:
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


def build(rieth_dir: Path, wmax: int = max(W_GRID), splits=DEV) -> dict:
    """Per split: fault, run, first alarm and wmax-sample z windows (alarm- and onset-anchored), all 20 faults."""
    det, cal = fitted(rieth_dir)
    out: dict = {"_fitted": (det, cal)}
    for split in splits:
        name, onset = SPLITS[split]
        out[split] = concat([windows(det, cal, f, *split_runs(split, name, rieth_dir, f), onset, wmax)
                             for f in range(1, 21)])
    return out


def cases(built: dict, split: str, w: int, anchor: str = "alarm", faults=OBSERVABLE) -> dict:
    """Cases with a full w-sample window; `misses` counts each fault's runs left out."""
    b = built[split]
    win = b[f"{anchor}_win"][:, :w]
    ok = ~np.isnan(win).any(axis=(1, 2))
    sel = np.isin(b["fault"], faults)
    keep = sel & ok
    start = b["alarm"] if anchor == "alarm" else b["onset"] + 1
    return {"X": win[keep], "y": b["fault"][keep], "run": b["run"][keep], "start": start[keep],
            "misses": {int(f): int((sel & ~ok & (b["fault"] == f)).sum()) for f in faults},
            "runs": {int(f): int((b["fault"] == f).sum()) for f in faults}}


def loudest(X: np.ndarray) -> np.ndarray:
    """Index of the signal with the largest mean |z| over each window."""
    return np.abs(X).mean(axis=1).argmax(axis=1)


def guess_floors(train: dict, test: dict, classes=OBSERVABLE) -> dict[str, np.ndarray]:
    """Ranked fault guesses (cases, classes) per floor; random is scored analytically, not here."""
    idx = {f: i for i, f in enumerate(classes)}
    yi = np.array([idx[f] for f in train["y"]])
    prior = np.bincount(yi, minlength=len(classes)).astype(float)
    counts = np.zeros((train["X"].shape[2], len(classes)))
    np.add.at(counts, (loudest(train["X"]), yi), 1)
    cls = np.array(classes)
    tie = prior / (prior.sum() + 1)
    common = np.tile(cls[np.argsort(-prior, kind="stable")], (len(test["y"]), 1))
    loud = cls[np.argsort(-(counts[loudest(test["X"])] + tie), axis=1, kind="stable")]
    return {"most_common": common, "loudest": loud}


def score(y: np.ndarray, ranked: np.ndarray, classes=OBSERVABLE) -> dict:
    """Top-1, top-3, macro-F1 and per-fault top-1/top-3 and distinct top-1 labels; n with every number."""
    top1 = ranked[:, 0] == y
    top3 = (ranked[:, :3] == y[:, None]).any(axis=1)
    per, f1 = {}, []
    for f in classes:
        m, p = y == f, ranked[:, 0] == f
        tp = int((m & p).sum())
        f1.append(2 * tp / (m.sum() + p.sum()) if m.sum() + p.sum() else 0.0)
        per[int(f)] = {"n": int(m.sum()), "top1": float(top1[m].mean()) if m.any() else None,
                       "top3": float(top3[m].mean()) if m.any() else None,
                       "distinct": int(len(np.unique(ranked[m, 0])))}
    return {"n": len(y), "top1": float(top1.mean()), "top3": float(top3.mean()), "macro_f1": float(np.mean(f1)),
            "distinct": int(len(np.unique(ranked[:, 0]))), "faults": per}


def past_noise(c: dict, w: int, file: str) -> np.ndarray:
    """Per case: does its window hold a sample past noise (visibility table: 0 < first_past_noise < start + w)."""
    fpn = {(r["faultNumber"], r["simulationRun"]): r["first_past_noise"] for r in load() if r["file"] == file}
    return np.array([0 < fpn[f, r] < s + w for f, r, s in zip(c["y"].tolist(), c["run"].tolist(),
                                                               c["start"].tolist())], bool)


def oracle(train: dict, w: int) -> dict[int, float]:
    """Share of each fault's train windows holding a sample past noise."""
    past = past_noise(train, w, "training")
    return {int(f): float(past[train["y"] == f].mean()) for f in np.unique(train["y"])}


def audit(built: dict, w: int, anchor: str = "alarm") -> dict:
    sets = {s: cases(built, s, w, anchor) for s in DEV}
    keys = {s: {(int(f), int(r)) for f, r in zip(c["y"], c["run"])} for s, c in sets.items()}
    assert not keys["tune"] & keys["confirm"], "tune and confirm share runs"
    tr, tu = sets["train"], sets["tune"]
    floors = {k: score(tu["y"], v) for k, v in guess_floors(tr, tu).items()}
    k = len(OBSERVABLE)
    floors["random"] = {"n": len(tu["y"]), "top1": 1 / k, "top3": 3 / k, "macro_f1": None,
                        "faults": {f: {"top1": 1 / k, "top3": 3 / k} for f in OBSERVABLE}}
    orc = oracle(tr, w)
    # most_common answers one fault always, so it is judged overall; random is the same on every fault
    blind = [f"{n} floor {floors[n]['top1']:.2f}" for n in BLIND if floors[n]["top1"] > FLOOR_LIMIT]
    verdict = {}
    for f in OBSERVABLE:
        why = list(blind)
        if orc.get(f, 0) < ORACLE_MIN:
            why.append(f"oracle {orc.get(f, 0):.2f}")
        verdict[f] = {"verdict": "reported-only" if why else "discriminating", "why": why}
    apart = {s: cases(built, s, w, anchor, sorted(UNOBSERVABLE)) for s in DEV}
    return {"split_id": split_id(), "visibility_sha256": TABLE_SHA256, "alarm_detector": ALARM, "anchor": anchor,
            "w": w, "sample_minutes": 3,
            "cases": {s: {f: {"runs": c["runs"][f], "cases": c["runs"][f] - c["misses"][f], "misses": c["misses"][f]}
                          for f in OBSERVABLE} for s, c in sets.items()},
            "apart": {s: {f: {"runs": c["runs"][f], "alarmed": c["runs"][f] - c["misses"][f]} for f in c["runs"]}
                      for s, c in apart.items()},
            "oracle": orc, "baseline": BASELINE, "floors": floors, "verdict": verdict}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.evalset", description=__doc__)
    p.add_argument("command", choices=["audit"])
    p.add_argument("--w", type=int, choices=W_GRID, nargs="*", default=list(W_GRID))
    p.add_argument("--anchor", choices=["alarm", "onset"], default="alarm")
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    p.add_argument("--out", type=Path, default=Path("results"))
    a = p.parse_args(argv)
    built = build(a.rieth)
    for w in a.w:
        res = audit(built, w, a.anchor)
        digest = write_once(a.out / f"evalset-audit-{a.anchor}-w{w}.json",
                            (json.dumps(res, indent=1) + "\n").encode())
        tu, fl = res["cases"]["tune"], res["floors"]
        print(f"anchor {a.anchor} W={w} ({w * 3} min)  sha256 {digest[:12]}")
        print(f"  tune cases {sum(v['cases'] for v in tu.values())}, misses {sum(v['misses'] for v in tu.values())};"
              f" train misses {sum(v['misses'] for v in res['cases']['train'].values())}")
        print("  floors top1/top3: " + ", ".join(f"{n} {v['top1']:.3f}/{v['top3']:.3f}" for n, v in fl.items()))
        print(f"  {'fault':>5} {'tune':>4} {'miss':>4} {'loud1':>6} {'oracle':>6}  verdict")
        for f in OBSERVABLE:
            v = res["verdict"][f]
            print(f"  {f:5} {tu[f]['cases']:4} {tu[f]['misses']:4} {fl['loudest']['faults'][f]['top1'] or 0:6.2f} "
                  f"{res['oracle'][f]:6.2f}  {v['verdict']} {'; '.join(v['why'])}")


if __name__ == "__main__":
    main()
