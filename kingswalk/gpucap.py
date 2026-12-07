"""Where the GPU caps triage: explanations per second one vLLM pod sustains at 1/2/4/8 requests in flight, with the
triage service's own prompt and token budget, on windows from the load-test runs. Write-once results."""

import argparse
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from kingswalk import alarms, explain, g1, load
from kingswalk.evalset import W_GRID
from kingswalk.rieth import write_once

LEVELS = (1, 2, 4, 8)


def prompts() -> list[str]:
    """One per load seed: the smallest window from the first post-onset sample, z against the detector's normal."""
    m, w = alarms.Model.load(), min(W_GRID)
    out = []
    for seed, run in sorted(load.base_runs().items()):
        rows = run[load.ONSET:load.ONSET + w]
        z = (np.array([[*r["xmeas"], *r["xmv"]] for r in rows]) - m.mu) / m.sd
        out.append(explain.prompt(z, load.ONSET + 1, seed - 200))
    return out


def ask(url: str, text: str) -> dict:
    body = {"model": "llm", "temperature": 0, "max_tokens": explain.MAX_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": g1.SYSTEM}, {"role": "user", "content": text}]}
    t = time.monotonic()
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        usage = json.load(r)["usage"]
    return {"s": time.monotonic() - t, "tokens": usage["completion_tokens"]}


def level(url: str, texts: list[str], n: int, requests: int) -> dict:
    jobs = [texts[k % len(texts)] for k in range(requests)]
    t = time.monotonic()
    with ThreadPoolExecutor(n) as pool:
        done = list(pool.map(lambda x: ask(url, x), jobs))
    wall = time.monotonic() - t
    s = sorted(d["s"] for d in done)
    return {"in_flight": n, "requests": requests, "wall_s": round(wall, 1),
            "explanations_per_s": round(requests / wall, 3),
            "tokens_per_s": round(sum(d["tokens"] for d in done) / wall, 1),
            "mean_tokens": round(sum(d["tokens"] for d in done) / requests, 1),
            "latency_p50_s": round(s[len(s) // 2], 2), "latency_p95_s": round(s[int(0.95 * (len(s) - 1))], 2)}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.gpucap", description=__doc__)
    p.add_argument("--url", default="http://127.0.0.1:8031/v1/chat/completions")
    p.add_argument("--requests", type=int, default=32, help="per level")
    p.add_argument("--tag", required=True)
    p.add_argument("--note", default="")
    a = p.parse_args(argv)
    texts = prompts()
    ask(a.url, texts[0])  # warm-up, not counted
    out = {"tag": a.tag, "note": a.note, "max_tokens": explain.MAX_TOKENS, "bucket_rate_per_s": explain.RATE,
           "levels": [level(a.url, texts, n, a.requests) for n in LEVELS]}
    digest = write_once(Path(f"results/gpucap-{a.tag}.json"), (json.dumps(out, indent=1) + "\n").encode())
    print(json.dumps(out, indent=1), f"\nsha256 {digest[:12]}", file=sys.stderr)


if __name__ == "__main__":
    main()
