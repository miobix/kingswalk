"""Agent eval (unit 19): MEDIUM retrieval cases loaded as alarms with their samples up to the first answer, three arms
(pipeline without an LLM, one LLM call with fixed evidence, the agent) and the scorer."""

import argparse
import asyncio
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
from langchain_core.messages import HumanMessage, SystemMessage
from mcp import StdioServerParameters
from openai import APIStatusError

from kingswalk import agent, db, g1, query, retrieval, specialist, tools
from kingswalk.evalset import SPLITS
from kingswalk.ingest import ALARM_INSERT, INSERT
from kingswalk.rieth import split_runs, write_once

PLANT = "eval"
W = g1.W  # samples stored from the onset: the specialist answers at W = 10, the system's first answer (G1's cases)
TREND_BEFORE = 20
ARMS = ("pipeline", "oneshot", "agent")
ONESHOT_MAX_TOKENS = 4096
BOOT_N, BOOT_SEED = 10_000, 20261210
ONESHOT_SYSTEM = (f"You triage alarms on a Tennessee Eastman plant from the evidence given. {tools.INSTRUCTIONS} "
                  + agent.CLOSING.replace("End with exactly these three lines:", "Start your answer with exactly these "
                                          "three lines, once, then give your reasoning:"))
SIGNAL = re.compile(r"\b(?:XMEAS|XMV)\(\d+\)|\bCTRL\d+\b")
CASE_ID = re.compile(r"\bcase-[0-9a-f]{12}\b")


def alarm_id(split: str, fault: int, run: int) -> str:
    """Opaque, so the id the models see carries no fault number."""
    return "case-" + hashlib.sha256(f"{split}/{fault}/{run}".encode()).hexdigest()[:12]


AGENT_RUNS = {"held_out": 20}  # 340 of about 1,700 held-out cases: LLM time (DECISIONS 2026-12-14)

def last_sample(case: dict) -> int:
    return case["onset"] + W - 1


def read_cases(split: str, results: Path = retrieval.RESULTS) -> dict:
    raw = (results / f"retrieval-cases-{split}.json").read_bytes()
    built = json.loads(raw)
    if split in AGENT_RUNS:  # the first N runs of each fault, fixed before the read
        keep = {f: sorted(c["run"] for c in built["cases"] if c["fault"] == f)[:AGENT_RUNS[split]]
                for f in {c["fault"] for c in built["cases"]}}
        built["cases"] = [c for c in built["cases"] if c["run"] in keep[c["fault"]]]
    for c in built["cases"]:
        c["alarm_id"] = alarm_id(split, c["fault"], c["run"])
    return {**built, "_sha256": hashlib.sha256(raw).hexdigest()}


def load(conn, built: dict, rieth_dir: Path) -> int:
    """Each case's run up to its first answer into event_log, and its detector alarm; idempotent. Refuses a case whose
    stored window then gives procedure_search a different top 3 than the scored trace + rank."""
    name, _ = SPLITS[built["split"]]
    by_fault: dict[int, dict[int, dict]] = {}
    for c in built["cases"]:
        by_fault.setdefault(c["fault"], {})[c["run"]] = c
    day, n = db.utc_today(), 0
    for f, cases in sorted(by_fault.items()):
        runs, x = split_runs(built["split"], name, rieth_dir, f)
        for r, xr in zip(runs.tolist(), x):
            c = cases.get(r)
            if c is None:
                continue
            a = c["alarm_id"]
            conn.cursor().executemany(INSERT, [(PLANT, a, s, s * 180_000, xr[s - 1, :41].tolist(),
                                                xr[s - 1, 41:].tolist(), [], day) for s in range(1, last_sample(c) + 1)])
            conn.execute(ALARM_INSERT, (a, PLANT, a, "detector", c["onset"], c["raised"], "medium", c["signals"],
                                        0.0, 0.0, False))
            m = tools.detector()
            mean_z = ((xr[c["onset"] - 1:c["raised"]] - m.mu) / m.sd).mean(axis=0).tolist()
            want = retrieval.ranked(mean_z, retrieval.candidates(conn, c["signals"]))[:3]
            got = [p["record"] for p in tools.procedure_search(conn, a)]
            if got != want:
                raise SystemExit(f"fault {f} run {r}: stored window gives {got}, the scored rule {want}")
            n += 1
    if n != len(built["cases"]):
        raise SystemExit(f"{len(built['cases']) - n} cases have no run in the split")
    return n


def evidence(conn, labeller, case: dict) -> dict:
    """What the one-shot arm is given: the tools' answers the agent would most often fetch, fixed per case."""
    a = case["alarm_id"]
    return {"alarm": tools.alarm_lookup(conn, a), "specialist": tools.specialist_label(conn, labeller, a),
            "records": tools.procedure_search(conn, a),
            "trends": tools.trend_summary(conn, PLANT, a, max(1, case["onset"] - TREND_BEFORE), last_sample(case),
                                          case["signals"][:tools.MAX_TREND_SIGNALS])}


def pipeline(conn, labeller, case: dict) -> dict:
    """No LLM: the specialist's class, procedure_search's top 3 and the unit of its first record."""
    start, a = time.perf_counter(), case["alarm_id"]
    records = [p["record"] for p in tools.procedure_search(conn, a)]
    return {"alarm_id": a, "fault": tools.specialist_label(conn, labeller, a)["fault_class"], "records": records,
            "unit": retrieval.unit_of(records[0]) if records else None, "text": "", "evidence": "", "status": "final",
            "seconds": round(time.perf_counter() - start, 3)}


def oneshot_prompt(case: dict, ev: dict) -> str:
    return (f"Alarm {case['alarm_id']} was raised. Triage it from this evidence.\n"
            + "\n".join(f"{k}: {json.dumps(v, separators=(',', ':'))}" for k, v in ev.items()))


async def oneshot(model, conn, labeller, case: dict) -> dict:
    start, text, status = time.perf_counter(), "", "final"
    prompt = oneshot_prompt(case, evidence(conn, labeller, case))
    usage = {}
    try:
        msg = await model.ainvoke([SystemMessage(ONESHOT_SYSTEM), HumanMessage(prompt)])
        text, usage = msg.content or "", msg.usage_metadata or {}
    except APIStatusError as e:
        status = f"rejected: {str(e)[:120]}"
    return {"alarm_id": case["alarm_id"], **agent.parse(text), "text": text, "evidence": prompt, "status": status,
            "prompt_tokens": usage.get("input_tokens"), "seconds": round(time.perf_counter() - start, 2)}


def agent_evidence(pred: dict) -> str:
    return f"Alarm {pred['alarm_id']} was raised.\n" + "\n".join(c["result"] for c in pred["tool_calls"])


async def run_arm(arm: str, built: dict, model=None, server=None, url: str | None = None) -> list[dict]:
    labeller, out = specialist.Exported.load(), []
    with db.connect(url) as conn:
        if arm == "pipeline":
            return [pipeline(conn, labeller, c) for c in built["cases"]]
        if arm == "oneshot":
            start = time.perf_counter()
            for i, c in enumerate(built["cases"], 1):
                out.append(await oneshot(model, conn, labeller, c))
                agent.progress(i, built["n"], start)
            return out
    for p in await agent.run([c["alarm_id"] for c in built["cases"]], model, server):
        out.append({**p, "evidence": agent_evidence(p)})
    return out


def gold() -> dict[int, dict]:
    entries = json.loads(retrieval.GOLD_FILE.read_text(encoding="utf-8"))["faults"]
    return {int(f): {"records": set(v["records"]), "units": set(v.get("units", ()))} for f, v in entries.items()}


def unit_ok(unit: str | None, units: set[str]) -> bool:
    """The answer, or for a signal the unit it sits on (the mapping retrieval's root-unit match uses)."""
    return unit is not None and (unit in units or query.graph()[1].get(unit) in units)


def known_ids() -> set[str]:
    nodes = json.loads(query.GRAPH_FILE.read_text(encoding="utf-8"))["nodes"]
    return {n["id"] for n in nodes} | set(tools.records())


def appears(i: str, text: str) -> bool:
    return re.search(rf"(?<![\w(-]){re.escape(i)}(?![\w)-])", text) is not None


def cited(text: str, ids: set[str]) -> set[str]:
    """Ids named outside the Unit line (scored as root unit): records, signals and controllers by shape (so an invented
    one is caught), case alarm ids, and any other graph node id as a whole token."""
    body = "\n".join(line for line in text.splitlines() if not re.match(r"^\W*Unit\W*:", line, re.I))
    found = set(agent.RECORD.findall(body)) | set(SIGNAL.findall(body)) | set(CASE_ID.findall(body))
    return found | {i for i in ids if appears(i, body)}


def citations_valid(text: str, evidence_text: str, ids: set[str]) -> bool | None:
    """Every cited id appears in what the arm was shown (tools show only ids that exist; a record shows its signal);
    None when nothing is cited."""
    c = cited(text, ids)
    shown = evidence_text + "\n" + " ".join(r[len("ARR-"):].rsplit("-", 1)[0] for r in agent.RECORD.findall(evidence_text))
    return all(appears(i, shown) for i in c) if c else None


def paired_boot(a: np.ndarray, b: np.ndarray, n: int = BOOT_N, seed: int = BOOT_SEED) -> dict:
    """Mean of a - b per case with a 95% percentile interval over resampled cases (one case per run)."""
    d = np.asarray(a, float) - np.asarray(b, float)
    idx = np.random.default_rng(seed).integers(0, len(d), (n, len(d)))
    means = d[idx].mean(axis=1)
    return {"diff": float(d.mean()), "lo": float(np.percentile(means, 2.5)), "hi": float(np.percentile(means, 97.5)),
            "n": len(d)}


def per_case(built: dict, preds: list[dict], ids: set[str]) -> list[dict]:
    """Hits per case for one arm; a missing or rejected answer is wrong."""
    by_id, g = {p["alarm_id"]: p for p in preds}, gold()
    rows = []
    for c in built["cases"]:
        p, gf = by_id.get(c["alarm_id"], {}), g[c["fault"]]
        rows.append({"fault": c["fault"], "apart": c["apart"], "top1": p.get("fault") == c["fault"],
                     "no_answer": p.get("fault") is None, "proc3": bool(set(p.get("records", [])[:3]) & gf["records"]),
                     "unit": unit_ok(p.get("unit"), gf["units"]),
                     "cites": citations_valid(p.get("text", ""), p.get("evidence", ""), ids)
                     if p.get("text") else None, "seconds": p.get("seconds"), "status": p.get("status", "missing")})
    return rows


def arm_summary(rows: list[dict]) -> dict:
    main, apart = [r for r in rows if not r["apart"]], [r for r in rows if r["apart"]]
    cites = [r["cites"] for r in rows if r["cites"] is not None]
    secs = [r["seconds"] for r in rows if r["seconds"] is not None]
    mean = lambda xs, k: float(np.mean([x[k] for x in xs])) if xs else float("nan")  # noqa: E731
    statuses: dict[str, int] = {}
    for r in rows:
        statuses[r["status"].split(":")[0]] = statuses.get(r["status"].split(":")[0], 0) + 1
    return {"n": len(rows), "top1": mean(rows, "top1"), "top1_named": mean(main, "top1"),
            "top1_16_20": mean(apart, "top1"), "no_answers": sum(r["no_answer"] for r in rows),
            "procedure@3": mean(main, "proc3"), "procedure@3_16_20": mean(apart, "proc3"),
            "root_unit": mean(main, "unit"), "root_unit_16_20": mean(apart, "unit"),
            "citations": {"answers_citing": len(cites), "all_valid": float(np.mean(cites)) if cites else None},
            "seconds_p50": float(np.percentile(secs, 50)) if secs else None,
            "seconds_p95": float(np.percentile(secs, 95)) if secs else None, "status": statuses}


def decide(rows: dict[str, list[dict]]) -> dict:
    """The rule logged in DECISIONS 2026-12-10 before any score (see the unit 19 pre-registration entry)."""
    col = lambda arm, k, main=False: np.array([r[k] for r in rows[arm] if not (main and r["apart"])], float)  # noqa
    y = np.array([r["fault"] for r in rows["agent"]])
    agent_fault = np.where(col("agent", "top1") == 1, y, -1)
    pipe_fault = np.where(col("pipeline", "top1") == 1, y, -1)
    fault = g1.decide(y, pipe_fault, agent_fault)
    out: dict = {"fault_class_vs_pipeline": fault}
    for name, k in (("procedure@3", "proc3"), ("root_unit", "unit")):
        for other in [o for o in ("pipeline", "oneshot") if o in rows]:
            b = paired_boot(col("agent", k, True), col(other, k, True))
            out[f"{name}_vs_{other}"] = {**b, "agent_better": b["lo"] > 0, "agent_worse": b["hi"] < 0}
    if "oneshot" in rows:
        b = paired_boot(col("agent", "top1"), col("oneshot", "top1"))
        out["top1_vs_oneshot"] = {**b, "agent_better": b["lo"] > 0, "agent_worse": b["hi"] < 0}
    valid = [r["cites"] for r in rows["agent"] if r["cites"] is not None]
    out["agent_cites_validly"] = bool(valid) and float(np.mean(valid)) >= 0.95
    return out


def score(built: dict, preds: dict[str, list[dict]]) -> dict:
    ids = known_ids()
    rows = {arm: per_case(built, p, ids) for arm, p in preds.items()}
    return {"split": built["split"], "cases_sha256": built["_sha256"], "w": W,
            "arms": {arm: arm_summary(r) for arm, r in rows.items()}, "rule": decide(rows)}


def preds_path(results: Path, split: str, arm: str, tag: str) -> Path:
    return results / f"agent-{split}-{arm}-{tag}.jsonl"


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.agent_eval")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("load", "run", "score"):
        s = sub.add_parser(name)
        s.add_argument("--split", choices=["tune", "confirm", "confirm_b", "held_out"], default="tune")
        s.add_argument("--out", type=Path, default=retrieval.RESULTS)
        if name == "load":
            s.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
        else:
            s.add_argument("--tag", required=True)
        if name == "run":
            s.add_argument("--arm", choices=ARMS, required=True)
            s.add_argument("--url", default=agent.LLM_BASE)
            s.add_argument("--thinking-budget", type=int, default=agent.THINKING_BUDGET)
    a = p.parse_args(argv)
    built = read_cases(a.split, a.out)
    if a.cmd == "load":
        with db.connect() as conn:
            print(f"{load(conn, built, a.rieth)} cases stored up to W = {W} after the onset")
        return
    if a.cmd == "run":
        limit = ONESHOT_MAX_TOKENS if a.arm == "oneshot" else 1024
        model = agent.chat_model(a.url, a.thinking_budget, limit) if a.arm != "pipeline" else None
        server = StdioServerParameters(command=sys.executable, args=["-m", "kingswalk.tools"])
        preds = asyncio.run(run_arm(a.arm, built, model, server))
        data = "".join(json.dumps(x) + "\n" for x in preds).encode()
        print(f"{len(preds)} answers, sha256 {write_once(preds_path(a.out, a.split, a.arm, a.tag), data)[:12]}")
        return
    preds = {arm: [json.loads(x) for x in preds_path(a.out, a.split, arm, a.tag).read_text(encoding="utf-8").splitlines()]
             for arm in ARMS if preds_path(a.out, a.split, arm, a.tag).exists()}
    if not {"pipeline", "agent"} <= preds.keys():
        raise SystemExit(f"score needs the pipeline and agent answers for tag {a.tag}")
    res = score(built, preds)
    digest = write_once(a.out / f"agent-score-{a.split}-{a.tag}.json", json.dumps(res, indent=1).encode() + b"\n")
    for arm, s in res["arms"].items():
        print(arm, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items()})
    print(json.dumps(res["rule"], indent=1), f"sha256 {digest[:12]}")


if __name__ == "__main__":
    main()
