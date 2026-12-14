"""Procedure retrieval eval (EVAL-PLAN §6): MEDIUM cases built in batch from Rieth runs with the pinned detector, one
per run at its first post-onset detector alarm, each carrying the query made from the alarm's data."""

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np

from kingswalk import db, graph, query
from kingswalk.alarms import MODEL_SHA256, TOP, Alarmer, Model
from kingswalk.detect import ALPHA, BURN_IN, CONSECUTIVE, NAIVE_H, first_alarm, p_values
from kingswalk.evalset import OBSERVABLE, SPLITS
from kingswalk.g1 import SIGNAL_TAGS
from kingswalk.rieth import split_id, split_runs, write_once
from kingswalk.v1.sensor_pb2 import SensorSample

RESULTS = Path(__file__).resolve().parent.parent / "results"
GOLD_FILE = Path(__file__).resolve().parent.parent / "data" / "gold_faults.json"
PROCEDURES = Path(__file__).resolve().parent.parent / "procedures"
KS = (1, 3, 5)
BM25_K1, BM25_B = 1.2, 0.75  # the textbook values, fixed before any score (DECISIONS)
TOKEN = re.compile(r"[a-z0-9]+")
COMPONENT = re.compile(r"\b[A-H]\b")  # change 1 of 3 on tune (DECISIONS)
APART = (16, 17, 18, 19, 20)  # gold from the model code (D2), reported apart


def score_all(model: Model, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Model.score on every sample of every run (runs, n, 52) at once: z, fused p-values and the louder detector's
    contributions, as the streaming detector computes them sample by sample on a gap-free run."""
    z = (x - model.mu) / model.sd
    c = z * (z @ model.inv.T)
    lp = -np.log(p_values(model.first_md, c.sum(axis=2).ravel())).reshape(z.shape[:2])
    d = z[:, NAIVE_H:] - z[:, :-NAIVE_H] - model.mean_r
    c_nv = d * (d @ model.inv_r.T)
    lp_nv = -np.log(p_values(model.first_naive, c_nv.sum(axis=2).ravel())).reshape(d.shape[:2])
    louder = lp_nv > lp[:, NAIVE_H:]
    c[:, NAIVE_H:] = np.where(louder[..., None], c_nv, c[:, NAIVE_H:])
    lp[:, NAIVE_H:] = np.where(louder, lp_nv, lp[:, NAIVE_H:])
    pv = p_values(model.fused, lp.ravel()).reshape(lp.shape)
    return z, pv, c


def first_alarms(model: Model, x: np.ndarray, start: int) -> list[dict | None]:
    """Per run, the first detector alarm opening at or after 1-based sample `start`: onset, raising sample, its top
    contributing signals and the query; None where the detector never alarms."""
    z, pv, c = score_all(model, x)
    n = np.arange(1, x.shape[1] + 1)
    onset = first_alarm((n > BURN_IN) & (pv <= ALPHA), max(start, 1))
    out = []
    for r, o in enumerate(onset.tolist()):
        if not o:
            out.append(None)
            continue
        raised = o + CONSECUTIVE - 1
        signals = [SIGNAL_TAGS[i] for i in np.argsort(-c[r, raised - 1])[:TOP]]
        q = query.make(signals, "detector", z[r, o - 1:raised])
        out.append({"onset": o, "raised": raised, "signals": signals,
                    "items": [[i.tag, i.direction, i.unit] for i in q.items], "lookup": query.lookup(q),
                    "text": query.text(q), "mean_z": z[r, o - 1:raised].mean(axis=0).tolist()})
    return out


def build(rieth_dir: Path, split: str = "tune") -> dict:
    """One case per run of each observable fault in the split; runs without a post-onset alarm counted per fault."""
    name, onset = SPLITS[split]
    model = Model.load()
    cases, misses = [], {}
    for f in OBSERVABLE:
        runs, x = split_runs(split, name, rieth_dir, f)
        got = first_alarms(model, x, onset + 1)
        misses[f] = sum(g is None for g in got)
        cases += [{"fault": f, "run": int(r), "apart": f in APART, **{k: v for k, v in g.items() if k != "mean_z"}}
                  for r, g in zip(runs.tolist(), got) if g]
    return {"split": split, "split_id": split_id(), "detector_sha256": MODEL_SHA256,
            "graph_sha256": hashlib.sha256(query.GRAPH_FILE.read_bytes()).hexdigest(), "priority": "MEDIUM",
            "fault_onset": onset, "misses": misses, "n": len(cases), "cases": cases}


def recall(ranked: list[list[str]], gold: list[set[str]], k: int) -> float:
    """Share of cases with any gold record among the first k answered."""
    return float(np.mean([bool(set(r[:k]) & g) for r, g in zip(ranked, gold)])) if gold else float("nan")


def most_common(gold: list[set[str]], k: int = max(KS)) -> list[str]:
    """The constant answer: records by how many cases list them as gold (ties by id), ranked on the scored group."""
    count: dict[str, int] = {}
    for g in gold:
        for r in g:
            count[r] = count.get(r, 0) + 1
    return sorted(count, key=lambda r: (-count[r], r))[:k]


def window_means(rieth_dir: Path, built: dict) -> dict[tuple[int, int], list[float]]:
    """Each case's mean z over its alarm window, rebuilt from the Rieth runs; refuses a case whose recomputed onset,
    raising sample or contributors differ from the cases file."""
    name, onset = SPLITS[built["split"]]
    model, cases, out = Model.load(), {(c["fault"], c["run"]): c for c in built["cases"]}, {}
    for f in sorted({f for f, _ in cases}):
        runs, x = split_runs(built["split"], name, rieth_dir, f)
        for r, g in zip(runs.tolist(), first_alarms(model, x, onset + 1)):
            c = cases.get((f, r))
            if c is None:
                continue
            if g is None or (g["onset"], g["raised"], g["signals"]) != (c["onset"], c["raised"], c["signals"]):
                raise SystemExit(f"fault {f} run {r}: recomputed alarm differs from the cases file")
            out[f, r] = g["mean_z"]
    if len(out) != len(cases):
        raise SystemExit(f"{len(cases) - len(out)} cases have no run in the split")
    return out


def candidates(conn, contributors: list[str]) -> dict[str, tuple[int, int]]:
    """Signals the upstream trace reaches from the contributors, each with its fewest (pipe hops, loop crossings)
    (rule in DECISIONS 2026-12-09): loop step on signal edges, pipes upstream from every start's place."""
    sense = dict(conn.execute("SELECT source, target FROM edge WHERE kind = 'sense'").fetchall())
    readers: dict[str, list[str]] = {}
    for s, t in sense.items():
        readers.setdefault(t, []).append(s)
    starts = dict.fromkeys(contributors, 0)
    for t in contributors:
        for n in graph.trace_nodes(conn, t, "down" if t.startswith("XMEAS") else "up", kinds=["signal"]):
            if n["id"] in SIGNAL_TAGS:
                starts[n["id"]] = min(starts.get(n["id"], n["hops"] - 1), n["hops"] - 1)  # controllers on the path
    best: dict[str, tuple[int, int]] = {}
    for t, crossings in starts.items():
        place = sense.get(t, t)
        for n in [{"id": place, "hops": 0}, *graph.trace_nodes(conn, place, "up")]:
            for s in [n["id"], *readers.get(n["id"], [])]:
                if s in SIGNAL_TAGS and (n["hops"], crossings) < best.get(s, (math.inf, math.inf)):
                    best[s] = (n["hops"], crossings)
    return best


def ranked(mean_z: list[float], pool: dict[str, tuple[int, int]] | None = None) -> list[str]:
    """Records by |mean z|, ties by fewer pipe hops, fewer loop crossings, tag order; no pool is the no-graph floor
    (all 52 signals)."""
    pool = pool if pool is not None else dict.fromkeys(SIGNAL_TAGS, (0, 0))
    i = SIGNAL_TAGS.index
    order = sorted(pool, key=lambda t: (-abs(mean_z[i(t)]), *pool[t], i(t)))
    return [f"ARR-{t}-{'HI' if mean_z[i(t)] >= 0 else 'LO'}" for t in order]


def unit_of(record: str) -> str:
    return query.graph()[1][record[len("ARR-"):].rsplit("-", 1)[0]]


def score(built: dict, gold_file: Path = GOLD_FILE, bm25: "BM25 | None" = None, dense=None,
          extra: dict[str, list[list[str]]] | None = None) -> dict:
    """Lookup, the most-common-record floor and (given indexes) BM25 and the dense retriever on the query text,
    recall@k for faults 1-14 and, apart, 16-20 (D2); per fault at @3. extra: more arms, one ranked list per case in
    the cases' order; with it, each arm's root-unit match (its top-1 record's unit in the gold's units)."""
    entries = json.loads(gold_file.read_text(encoding="utf-8"))["faults"]
    gold = {int(f): set(v["records"]) for f, v in entries.items()}
    units = {int(f): set(v.get("units", ())) for f, v in entries.items()}
    out = {"split": built["split"], "priority": built["priority"], "cases_sha256": built.get("_sha256")}
    if bm25 is not None:
        out["corpus"] = {"docs": len(bm25.ids), "sha256": bm25.sha256, "k1": BM25_K1, "b": BM25_B}
    if dense is not None:
        from kingswalk.embed import REPO, REVISION
        out["dense"] = {"model": REPO, "revision": REVISION, "docs": len(dense.ids)}
    for group, apart in (("main", False), ("apart_16_20", True)):
        idx = [j for j, c in enumerate(built["cases"]) if c["apart"] == apart]
        cs = [built["cases"][j] for j in idx]
        g = [gold[c["fault"]] for c in cs]
        floor = most_common(g)
        arms = {"lookup": [c["lookup"] for c in cs], "most_common": [floor] * len(cs)}
        for name, lists in (extra or {}).items():
            arms[name] = [lists[j] for j in idx]
        if bm25 is not None:
            arms["bm25"] = [bm25.rank(c["text"], max(KS)) for c in cs]
        if dense is not None:
            arms["dense"] = [dense.rank(c["text"], max(KS)) for c in cs]
        faults = sorted({c["fault"] for c in cs})
        out[group] = {"n": len(cs), "faults": faults, "most_common_list": floor,
                      **{a: {f"recall@{k}": recall(r, g, k) for k in KS} for a, r in arms.items()},
                      "recall@3_by_fault": {a: {f: recall([x for x, c in zip(r, cs) if c["fault"] == f],
                                                          [gold[f]] * sum(c["fault"] == f for c in cs), 3)
                                                for f in faults} for a, r in arms.items()}}
        if extra is not None:
            out[group]["root_unit"] = {a: float(np.mean([unit_of(r[0]) in units[c["fault"]] for r, c in zip(rs, cs)])) if cs else float("nan")
                                       for a, rs in arms.items()}
    return out


def tokens(text: str) -> list[str]:
    """Lowercase alphanumeric runs; a standalone capital A-H is a component, kept apart from the article "a"."""
    return TOKEN.findall(COMPONENT.sub(lambda m: f"comp{m.group().lower()}", text).lower())


def corpus(root: Path = PROCEDURES) -> list[tuple[str, str]]:
    """(id, text): every alarm record (title, causes, consequence, actions, trip limit), every distractor (title,
    body) and the brief, one chunk per section."""
    docs = []
    for line in (root / "records.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        docs.append((r["id"], " ".join([r["title"], *r["cause_candidates"], r["consequence"], *r["operator_action"],
                                        r["trip_limit"] or ""])))
    for line in (root / "distractors.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        docs.append((r["id"], " ".join([r["title"], *r["body"]])))
    chunks = re.split(r"^## ", (root / "brief.md").read_text(encoding="utf-8"), flags=re.M)
    for i, ch in enumerate(chunks):
        docs.append((f"BRIEF-{i}", ch))
    return docs


class BM25:
    """Okapi BM25 over the corpus, k1 and b fixed before any score; ties keep corpus order."""

    def __init__(self, docs: list[tuple[str, str]], k1: float = BM25_K1, b: float = BM25_B):
        self.ids = [d for d, _ in docs]
        self.sha256 = hashlib.sha256(json.dumps(docs).encode()).hexdigest()
        toks = [tokens(t) for _, t in docs]
        self.vocab = {w: i for i, w in enumerate(sorted({w for t in toks for w in t}))}
        tf = np.zeros((len(docs), len(self.vocab)))
        for j, t in enumerate(toks):
            for w in t:
                tf[j, self.vocab[w]] += 1
        n, df = len(docs), (tf > 0).sum(axis=0)
        idf = np.log(1 + (n - df + 0.5) / (df + 0.5))
        dl = tf.sum(axis=1, keepdims=True)
        self.w = idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / dl.mean()))

    def scores(self, text: str) -> np.ndarray:
        cols = [self.vocab[w] for w in tokens(text) if w in self.vocab]
        return self.w[:, cols].sum(axis=1)

    def rank(self, text: str, k: int) -> list[str]:
        return [self.ids[i] for i in np.argsort(-self.scores(text), kind="stable")[:k]]


class _Memory(dict):
    def set(self, key, value, ex=None, get=False):
        prev, self[key] = self.get(key), str(value)
        return prev if get else True

    def exists(self, key):
        return int(key in self)


def live_check(rieth_dir: Path, built: dict) -> dict:
    """Replays each case's run through the streaming alarm logic: its first detector alarm opening after the fault
    must have the case's onset and signals (a false alarm spanning the onset, or a repeat suppressed, would not)."""
    name, onset = SPLITS[built["split"]]
    model, cases = Model.load(), {(c["fault"], c["run"]): c for c in built["cases"]}
    differ = []
    for f in OBSERVABLE:
        runs, x = split_runs(built["split"], name, rieth_dir, f)
        for r, xr in zip(runs.tolist(), x):
            a = Alarmer(model, _Memory(), pretrip_t=None)
            live = next((al for n in range(len(xr)) for al in a.on_sample(SensorSample(
                plant_id="p", run_id=str(r), sample=n + 1, xmeas=list(xr[n, :41]), xmv=list(xr[n, 41:])))
                if al.source == "detector" and al.onset_sample > onset), None)
            c = cases.get((f, r))
            want = (c["onset"], c["signals"]) if c else None
            got = (live.onset_sample, list(live.signals)) if live else None
            if got != want:
                differ.append({"fault": f, "run": r, "batch": want, "live": got})
    return {"split": built["split"], "cases": built["n"], "equal": built["n"] - len(differ), "differ": differ}


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.retrieval")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cases", help="build MEDIUM retrieval cases from Rieth runs")
    c.add_argument("--split", choices=["tune", "confirm", "confirm_b", "held_out"], default="tune")
    c.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    c.add_argument("--out", type=Path, default=RESULTS)
    lc = sub.add_parser("live-check", help="replay the cases' runs through the streaming alarm logic")
    lc.add_argument("--split", choices=["tune", "confirm", "confirm_b", "held_out"], default="tune")
    lc.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    lc.add_argument("--out", type=Path, default=RESULTS)
    sc = sub.add_parser("score", help="recall@k of lookup and the floors on built cases")
    sc.add_argument("--split", choices=["tune", "confirm", "confirm_b", "held_out"], default="tune")
    sc.add_argument("--out", type=Path, default=RESULTS)
    sc.add_argument("--dense", action="store_true", help="add the dense retriever (pinned weights, CPU)")
    sc.add_argument("--lookup-only", action="store_true", help="lookup and the most-common floor only")
    sc.add_argument("--trace", action="store_true", help="trace + rank and the no-graph floor (db with the graph)")
    sc.add_argument("--rieth", type=Path, default=Path("data/local/rieth"))
    a = p.parse_args(argv)
    if a.cmd == "score" and a.trace:
        raw = (a.out / f"retrieval-cases-{a.split}.json").read_bytes()
        built = {**json.loads(raw), "_sha256": hashlib.sha256(raw).hexdigest()}
        means = window_means(a.rieth, built)
        with db.connect() as conn:
            pools = [candidates(conn, c["signals"]) for c in built["cases"]]
        m = [means[c["fault"], c["run"]] for c in built["cases"]]
        res = score(built, extra={"no_graph": [ranked(z) for z in m],
                                  "trace": [ranked(z, pool) for z, pool in zip(m, pools)]})
        res["candidates"] = {"min": min(map(len, pools)), "median": float(np.median([len(x) for x in pools])),
                             "max": max(map(len, pools))}
        digest = write_once(a.out / f"retrieval-trace-{a.split}.json", json.dumps(res, indent=1).encode() + b"\n")
        for grp in ("main", "apart_16_20"):
            r = res[grp]
            print(grp, r["n"], {arm: [round(r[arm][f"recall@{k}"], 3) for k in KS]
                                for arm in ("lookup", "most_common", "no_graph", "trace")},
                  "root_unit", {arm: round(v, 3) for arm, v in r["root_unit"].items()})
        print("candidates", res["candidates"], f"sha256 {digest[:12]}")
        return
    if a.cmd == "score":
        raw = (a.out / f"retrieval-cases-{a.split}.json").read_bytes()
        dense = None
        if a.dense and not a.lookup_only:
            from kingswalk.embed import Arctic, Dense
            dense = Dense(corpus(), Arctic())
        res = score({**json.loads(raw), "_sha256": hashlib.sha256(raw).hexdigest()},
                    bm25=None if a.lookup_only else BM25(corpus()), dense=dense)
        name = (f"retrieval-lookup-{a.split}.json" if a.lookup_only
                else f"retrieval-score{'-dense' if a.dense else ''}-{a.split}.json")
        digest = write_once(a.out / name, json.dumps(res, indent=1).encode() + b"\n")
        for grp in ("main", "apart_16_20"):
            r = res[grp]
            print(grp, r["n"], {arm: [round(r[arm][f"recall@{k}"], 3) for k in KS]
                                for arm in ("lookup", "most_common", "bm25", "dense") if arm in r})
        print(f"sha256 {digest[:12]}")
        return
    if a.cmd == "live-check":
        built = json.loads((a.out / f"retrieval-cases-{a.split}.json").read_text(encoding="utf-8"))
        res = live_check(a.rieth, built)
        write_once(a.out / f"retrieval-live-check-{a.split}.json", json.dumps(res, indent=1).encode() + b"\n")
        print(f"{res['equal']} of {res['cases']} cases equal live, {len(res['differ'])} differ")
        if res["differ"]:
            raise SystemExit(1)
        return
    res = build(a.rieth, a.split)
    digest = write_once(a.out / f"retrieval-cases-{a.split}.json", json.dumps(res, indent=1).encode() + b"\n")
    print(f"{res['n']} cases, misses {sum(res['misses'].values())}, sha256 {digest[:12]}")


if __name__ == "__main__":
    main()
