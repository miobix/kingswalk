"""Gate G1 (EVAL-PLAN §4): the W = 10 specialist alone (S) vs the local LLM unaided (L) and with the specialist's label
(L+S), on the same alarm-anchored cases. One deterministic `Answer:` reader for every arm; paired sign test on top-1."""

import argparse
import json
import math
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from kingswalk import evalset
from kingswalk.rieth import split_id, write_once
from kingswalk.specialist import Specialist

W = 10
LLM_URL = "http://127.0.0.1:8021/v1/chat/completions"
MODEL = {"repo": "RedHatAI/Qwen3.5-4B-quantized.w4a16", "revision": "7a613872f394578b0b52b683ff4ac47516b4bcaf"}
TOP_SIGNALS = 8
MAX_TOKENS = 1500
CLAIM_POINTS, CLAIM_P = 0.03, 0.05

SIGNAL_NAMES = [
    "A feed (stream 1)", "D feed (stream 2)", "E feed (stream 3)", "A and C feed (stream 4)", "Recycle flow (stream 8)",
    "Reactor feed rate (stream 6)", "Reactor pressure", "Reactor level", "Reactor temperature",
    "Purge rate (stream 9)", "Product separator temperature", "Product separator level",
    "Product separator pressure", "Product separator underflow (stream 10)", "Stripper level", "Stripper pressure",
    "Stripper underflow (stream 11)", "Stripper temperature", "Stripper steam flow", "Compressor work",
    "Reactor cooling water outlet temperature", "Separator cooling water outlet temperature",
    *[f"Reactor feed analysis, component {c} (stream 6)" for c in "ABCDEF"],
    *[f"Purge gas analysis, component {c} (stream 9)" for c in "ABCDEFGH"],
    *[f"Product analysis, component {c} (stream 11)" for c in "DEFGH"],
    "D feed flow valve (stream 2)", "E feed flow valve (stream 3)", "A feed flow valve (stream 1)",
    "A and C feed flow valve (stream 4)", "Compressor recycle valve", "Purge valve (stream 9)",
    "Separator pot liquid flow valve (stream 10)", "Stripper liquid product flow valve (stream 11)",
    "Stripper steam valve", "Reactor cooling water flow valve", "Condenser cooling water flow valve",
]
SIGNAL_TAGS = [f"XMEAS({i})" for i in range(1, 42)] + [f"XMV({i})" for i in range(1, 12)]

FAULTS = {
    1: "A/C feed ratio, B composition constant (stream 4): step",
    2: "B composition, A/C ratio constant (stream 4): step",
    4: "Reactor cooling water inlet temperature: step",
    5: "Condenser cooling water inlet temperature: step",
    6: "A feed loss (stream 1): step",
    7: "C header pressure loss, reduced availability (stream 4): step",
    8: "A, B, C feed composition (stream 4): random variation",
    10: "C feed temperature (stream 4): random variation",
    11: "Reactor cooling water inlet temperature: random variation",
    12: "Condenser cooling water inlet temperature: random variation",
    13: "Reaction kinetics: slow drift",
    14: "Reactor cooling water valve: sticking",
    16: "Unknown", 17: "Unknown", 18: "Unknown", 19: "Unknown", 20: "Unknown",
}
assert list(FAULTS) == evalset.OBSERVABLE
UNKNOWN = [f for f, d in FAULTS.items() if d == "Unknown"]

PROCESS = (
    "The Tennessee Eastman process makes products G and H from reactants A, C, D and E (B is an inert, F a "
    "byproduct). Gaseous feeds enter an exothermic reactor cooled by cooling water; the reactor effluent is cooled in "
    "a condenser and split in a vapour-liquid separator. Separator vapour returns to the reactor through a recycle "
    "compressor, with a purge to remove inerts. Separator liquid goes to a stripper, where steam strips light "
    "components; the stripper bottoms are the product. The plant runs under closed-loop control, so a disturbance "
    "often shows up in the manipulated valves as much as in the measurements.")

SYSTEM = "You are a process engineer diagnosing alarms on a chemical plant."

PROMPTS = {
    "p1": ("{process}\n\n{evidence}\n\nPossible faults (IDV number: description):\n{faults}\n{specialist}"
           "Which fault is most likely? Reason briefly from the signals, then end with a last line 'Answer: IDV(n)' "
           "naming exactly one fault from the list (nothing else on that line)."),
    "p2": ("{process}\n\n{evidence}\n\nPossible faults (IDV number: description):\n{faults}\n{specialist}"
           "Which fault is most likely? Reason in at most 150 words from the signals, then end with a last line "
           "'Answer: IDV(n)' naming exactly one fault from the list (nothing else on that line)."),
}


def evidence(X: np.ndarray, alarm: int) -> str:
    """One case's window (w, signals) of z values as text: the TOP_SIGNALS signals by RMS z with mean, sd and change."""
    w = X.shape[0]
    rms = np.sqrt((X**2).mean(axis=0))
    t = np.arange(w) - (w - 1) / 2
    change = (t @ X) / (t**2).sum() * (w - 1)
    lines = [f"Alarm: the plant-wide multivariate monitor alarmed at sample {alarm} (minute {alarm * 3}). "
             f"Window: the {w} samples ({w * 3} minutes) from the alarm. Values are z-scores against normal "
             "operation (standard deviations from the normal mean).",
             f"Signals furthest from normal ({TOP_SIGNALS} of 52):"]
    for i in np.argsort(-rms, kind="stable")[:TOP_SIGNALS]:
        lines.append(f"- {SIGNAL_TAGS[i]} {SIGNAL_NAMES[i]}: mean z {X[:, i].mean():+.1f}, sd {X[:, i].std():.1f}, "
                     f"change over window {change[i]:+.1f}")
    return "\n".join(lines)


def prompt(X: np.ndarray, alarm: int, label: int | None = None, conf: float | None = None, version: str = "p1") -> str:
    spec = "" if label is None else (f"\nA fault classifier trained on simulated runs of this plant says: IDV({label}) "
                                     f"(confidence {conf:.2f}).\n\n")
    return PROMPTS[version].format(process=PROCESS, evidence=evidence(X, alarm), specialist=spec or "\n",
                                   faults="\n".join(f"IDV({f}): {d}" for f, d in FAULTS.items()))


def read_answer(text: str | None) -> int | None:
    """The fault number on the last 'Answer:' line (markdown stripped): its first integer in 1-21; None if absent."""
    lines = [ln.replace("*", "").strip() for ln in (text or "").splitlines()]
    ans = [ln for ln in lines if ln.lower().startswith("answer:")]
    if not ans:
        return None
    for n in re.findall(r"\d+", ans[-1]):
        if 1 <= int(n) <= 21:
            return int(n)
    return None


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact binomial p for wins vs losses at 1/2 (ties dropped)."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)


def ask(text: str, url: str = LLM_URL, max_tokens: int = MAX_TOKENS, timeout: float = 300) -> str:
    body = {"model": "llm", "temperature": 0, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}]}
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["choices"][0]["message"]["content"]


def decide(y: np.ndarray, s: np.ndarray, ls: np.ndarray) -> dict:
    """EVAL-PLAN §4's rule: accuracy claim if L+S beats S by >= 3 points and wins > losses with sign-test p < 0.05."""
    wins, losses = int(((ls == y) & (s != y)).sum()), int(((s == y) & (ls != y)).sum())
    gain, p = float((ls == y).mean() - (s == y).mean()), sign_test(wins, losses)
    claim = "accuracy" if gain >= CLAIM_POINTS and wins > losses and p < CLAIM_P else "explanation"
    return {"gain_top1": gain, "wins": wins, "losses": losses, "p": p, "claim": claim}


def arm_score(y: np.ndarray, pred: np.ndarray) -> dict:
    per = {int(f): float((pred[y == f] == f).mean()) for f in evalset.OBSERVABLE if (y == f).any()}
    unknown = np.isin(y, UNKNOWN)
    return {"n": len(y), "top1": float((pred == y).mean()), "no_answer": int((pred == 0).sum()),
            "distinct": int(len(np.unique(pred[pred > 0]))),
            "named_top1": float((pred[~unknown] == y[~unknown]).mean()),
            "unknown_top1": float((pred[unknown] == y[unknown]).mean()), "faults": per}


def run(rieth: Path, half: str, version: str, ask_fn=ask) -> dict:
    built = evalset.build(rieth, max(evalset.W_GRID), ("train", half))
    tr, te = evalset.cases(built, "train", W), evalset.cases(built, half, W)
    model = Specialist().fit(tr["X"], tr["y"])
    P = model.proba(te["X"])
    s_lab, s_conf = model.classes[P.argmax(axis=1)], P.max(axis=1)
    cases, preds = [], {"S": s_lab, "L": [], "L+S": []}
    pool = ThreadPoolExecutor(2)
    for i in range(len(te["y"])):
        X, a = te["X"][i], int(te["start"][i])
        texts = dict(zip(["L", "L+S"], pool.map(ask_fn, [prompt(X, a, version=version),
                                                         prompt(X, a, int(s_lab[i]), float(s_conf[i]), version)])))
        c = {"fault": int(te["y"][i]), "run": int(te["run"][i]), "alarm": a, "S": int(s_lab[i]),
             "S_conf": round(float(s_conf[i]), 4)}
        for arm, t in texts.items():
            c[arm], c[f"{arm}_text"] = read_answer(t) or 0, t
            preds[arm].append(c[arm])
        cases.append(c)
        if (i + 1) % 20 == 0:
            print(f"  {i + 1}/{len(te['y'])}", flush=True)
    y = te["y"]
    preds = {k: np.asarray(v) for k, v in preds.items()}
    k = len(evalset.OBSERVABLE)
    return {"split_id": split_id(), "half": half, "w": W, "anchor": "alarm", "alarm_detector": evalset.ALARM,
            "model": MODEL, "prompt": version, "misses": te["misses"],
            "floors": {"random": 1 / k, "most_common": float(np.bincount(y).max() / len(y))},
            "arms": {arm: arm_score(y, p) for arm, p in preds.items()},
            "g1": decide(y, preds["S"], preds["L+S"]), "cases": cases}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.g1", description=__doc__)
    p.add_argument("--half", choices=["tune", "confirm", "held_out"], default="tune",
                   help="confirm is read once for G1, held_out at cycle ends; log the read in DECISIONS")
    p.add_argument("--prompt", choices=list(PROMPTS), default=list(PROMPTS)[-1])
    p.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    p.add_argument("--out", type=Path, default=Path("results"))
    a = p.parse_args(argv)
    res = run(a.rieth, a.half, a.prompt)
    digest = write_once(a.out / f"g1-{a.half}-{a.prompt}.json", (json.dumps(res, indent=1) + "\n").encode())
    print(f"G1 {a.half} prompt {a.prompt}  sha256 {digest[:12]}  floors random {res['floors']['random']:.3f}")
    for arm, s in res["arms"].items():
        print(f"  {arm:4} top1 {s['top1']:.3f} (named {s['named_top1']:.3f}, unknown 16-20 {s['unknown_top1']:.3f})  no-answer {s['no_answer']}  distinct {s['distinct']}  n {s['n']}")
    g = res["g1"]
    print(f"  L+S - S {g['gain_top1']:+.3f}  wins {g['wins']} losses {g['losses']}  p {g['p']:.3g}  -> {g['claim']}")


if __name__ == "__main__":
    main()
