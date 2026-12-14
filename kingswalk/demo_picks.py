"""Unit 21: applies the demo picking rule (docs/DECISIONS.md, 2026-12-14) to the tune answers of the last tag."""

import argparse
import hashlib
import json
from pathlib import Path

from kingswalk.rieth import write_once

KINDS = {"step": [1, 2, 4, 5, 6, 7], "random": [8, 10, 11, 12], "drift": [13, 14], "unknown": [16, 17, 18, 19, 20]}
RESERVED = (1, 8)
WINS = [(1, 2, "step"), (2, 4, "step"), (3, 10, "random"), (4, 11, "random"), (5, 13, "drift"), (6, 16, "unknown"),
        (7, 17, "unknown")]


def is_win(r: dict) -> bool:
    return r["top1"] and r["proc3"] and r["unit"] and r["cites"] is not False


def pick(rows: list[dict]) -> list[dict]:
    """rows: one per tune case with fault, run, alarm_id, priority, top1, proc3, unit, cites (agent arm) and pipe_proc3."""
    rows, used, out = sorted(rows, key=lambda r: (r["fault"], r["run"])), set(), []

    def slot(n: int, role: str, qual: list[dict], planned: int | None = None) -> None:
        r = qual[0] if qual else None
        if r:
            used.add(r["fault"])
        out.append({"slot": n, "role": role, "planned_fault": planned, "qualified": len(qual),
                    "moved": bool(r and planned is not None and r["fault"] != planned),
                    **({k: r[k] for k in ("fault", "run", "alarm_id")} if r else {"fault": None, "run": None, "alarm_id": None})})

    for n, fault, kind in WINS:
        order = [fault] + [f for f in KINDS[kind] if f > fault and f not in RESERVED]
        qual = next(([r for r in rows if r["fault"] == f and is_win(r)] for f in order
                     if f not in used and any(r["fault"] == f and is_win(r) for r in rows)), [])
        slot(n, "win", qual, fault)
    slot(8, "win, HIGH alarm", [r for r in rows if r["fault"] not in used and is_win(r) and r["priority"] == "HIGH"])
    slot(9, "agent hits procedure@3, pipeline does not",
         [r for r in rows if r["fault"] not in used and r["proc3"] and not r["pipe_proc3"]])
    miss = next(([r for r in rows if r["fault"] == f and r["top1"] and not r["proc3"]] for f in RESERVED
                 if any(r["fault"] == f and r["top1"] and not r["proc3"] for r in rows)), [])
    slot(10, "visible miss", miss, 1)
    return out


def main(argv: list[str] | None = None) -> None:
    from kingswalk import agent_eval as ae

    p = argparse.ArgumentParser()
    p.add_argument("--tag", default="t3")
    p.add_argument("--results", type=Path, default=Path("results"))
    a = p.parse_args(argv)
    built = ae.read_cases("tune", a.results)
    files = {arm: ae.preds_path(a.results, "tune", arm, a.tag) for arm in ("agent", "pipeline")}
    preds = {arm: [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line] for arm, f in files.items()}
    ids = ae.known_ids()
    ag, pl = ae.per_case(built, preds["agent"], ids), ae.per_case(built, preds["pipeline"], ids)
    rows = [{"run": c["run"], "alarm_id": c["alarm_id"], "priority": c.get("priority", built["priority"]),
             **x, "pipe_proc3": y["proc3"]} for c, x, y in zip(built["cases"], ag, pl)]
    res = {"rule": "docs/DECISIONS.md 2026-12-14 Unit 21", "tag": a.tag, "cases": len(rows), "priority_of_pool": built["priority"],
           "inputs_sha256": {"cases": built["_sha256"], **{k: hashlib.sha256(f.read_bytes()).hexdigest() for k, f in files.items()}},
           "slots": pick(rows)}
    data = json.dumps(res, indent=1).encode() + b"\n"
    digest = write_once(a.results / f"demo-picks-tune-{a.tag}.json", data)
    print(data.decode(), f"sha256 {digest[:12]}")


if __name__ == "__main__":
    main()
