"""README figures from the Rieth data: fault visibility (docs/img/). Needs data/local/rieth and requirements-dev."""

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from kingswalk.rieth import load_runs
from kingswalk.visibility import ONSET, load, noise_sigma

RIETH, OUT = Path("data/local/rieth"), Path("docs/img")
INK, INK2, GRID, BLUE, ORANGE = "#191919", "#666666", "#e6e6e6", "#257de0", "#f47230"
plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": INK2, "axes.edgecolor": GRID,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
                     "axes.spines.right": False, "figure.facecolor": "white", "axes.facecolor": "white"})


def gap(fault: int, sigma: np.ndarray) -> np.ndarray:
    """Max over signals of |faulty - twin| / sigma, shape (runs, samples), testing file."""
    _, free = load_runs(RIETH / "faultfree_testing.parquet")
    _, faulty = load_runs(RIETH / "faulty_testing.parquet", [("faultNumber", "=", fault)])
    return (np.abs(faulty - free) / sigma).max(axis=2)


def run_figure(g: np.ndarray, fault: int, run: int, fv: int, fm: int) -> None:
    onset = ONSET["testing"]
    x = np.arange(1, g.shape[1] + 1)
    fig, ax = plt.subplots(figsize=(8, 3.6), dpi=150)
    ax.semilogy(x[onset:], np.maximum(g[run - 1, onset:], 1e-16), color=BLUE, lw=2)
    ax.axhline(1, color=INK2, lw=1, ls=(0, (4, 3)))
    ax.text(395, 1.4, "normal noise (1σ)", ha="right", va="bottom", color=INK2)
    ax.text(onset + 3, 3e-16, "identical to the normal twin", color=INK2, va="bottom")
    for s, label, y in [(onset, "fault starts", 1e-12), (fv, "first difference", 1e-8), (fm, "passes noise", 1e-4)]:
        ax.axvline(s, color=GRID if s == onset else ORANGE, lw=1.5)
        ax.text(s + 3, y, f"{label}\nsample {s}", color=INK, va="bottom")
    ax.set_xlim(onset - 5, 400)
    ax.set_xlabel("sample (3 min each)")
    ax.set_ylabel("largest gap to normal twin (σ)")
    ax.set_title(f"Fault {fault}, run {run}: every signal stays within its normal noise for "
                 f"{(fm - onset) * 3 / 60:.1f} h", loc="left", color=INK)
    ax.grid(axis="y", color=GRID, lw=0.5)
    fig.tight_layout()
    fig.savefig(OUT / f"fault{fault}_visibility.png")


def lag_figure(lags: dict[int, np.ndarray], hidden: dict[int, int]) -> None:
    faults = sorted(lags, key=lambda f: np.median(lags[f]))
    note = ", ".join(f"fault {f} in {n} of 500 runs" for f, n in sorted(hidden.items()))
    fig, ax = plt.subplots(figsize=(8, 5), dpi=150)
    ax.boxplot([lags[f] * 3 / 60 for f in faults], orientation="horizontal", widths=0.5, showfliers=False,
               medianprops={"color": BLUE, "lw": 2}, boxprops={"color": INK2}, whiskerprops={"color": INK2},
               capprops={"color": INK2})
    ax.set_yticks(range(1, len(faults) + 1), [f"fault {f}" for f in faults])
    ax.set_xlabel("hours from fault start until any one signal leaves its normal noise (500 runs each, whiskers 1.5 IQR)")
    ax.set_title("Some faults keep every signal inside its normal noise for hours", loc="left", color=INK)
    fig.text(0.01, 0.01, f"Not shown, no signal ever leaves its noise: {note}.", color=INK2, fontsize=9)
    ax.grid(axis="x", color=GRID, lw=0.5)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(OUT / "visibility_lag.png")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    onset = ONSET["testing"]
    rows = [r for r in load() if r["file"] == "testing"]
    lags, hidden = {}, {}
    for f in range(1, 21):
        m = np.array([r["first_past_noise"] for r in rows if r["faultNumber"] == f])
        if (m == 0).sum() > len(m) // 2:
            hidden[f] = int((m == 0).sum())
        else:
            lags[f] = m[m > 0] - onset
    lag_figure(lags, hidden)
    f18 = sorted((r for r in rows if r["faultNumber"] == 18), key=lambda r: (r["first_past_noise"], r["simulationRun"]))
    r = f18[len(f18) // 2]
    run_figure(gap(18, noise_sigma(RIETH)), 18, r["simulationRun"], r["first_visible"], r["first_past_noise"])


if __name__ == "__main__":
    sys.exit(main())
