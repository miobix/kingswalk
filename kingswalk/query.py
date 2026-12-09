"""Retrieval query for one alarm, built from data only (EVAL-PLAN §6.3): the alarm's signals, a direction per signal
from its samples, and the plant unit each signal sits on, from the plant graph. Never reads procedure text."""

import json
import re
from collections import deque
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

from kingswalk.g1 import SIGNAL_TAGS

GRAPH_FILE = Path(__file__).resolve().parent.parent / "data" / "plant_graph.json"
UNIT_KINDS = ("equipment", "point", "connector")
WORDS = {"HI": "high", "LO": "low"}


@dataclass(frozen=True)
class Item:
    tag: str
    direction: str  # "HI" or "LO"
    unit: str  # graph node id


@dataclass(frozen=True)
class Query:
    source: str  # "detector" (MEDIUM) or "pretrip" (HIGH)
    items: tuple[Item, ...]


def _plain(name: str) -> str:
    """Lower case, except a standalone component letter A-H (change 1 of 3 on tune)."""
    low = re.sub(r"\s*\(STREAM \d+\)", "", name).lower()
    return re.sub(r"\b[a-h]\b", lambda m: m.group().upper(), low)


@cache
def graph() -> tuple[dict[str, dict], dict[str, str]]:
    """Graph nodes by id, and each signal tag's unit: the node it senses (or the valve itself), walked along pipes to
    the nearest equipment, junction or connector; ties go to equipment, then upstream."""
    g = json.loads(GRAPH_FILE.read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in g["nodes"]}
    sensed = {e["source"]: e["target"] for e in g["edges"] if e["kind"] == "sense"}
    up, down = {}, {}
    for e in g["edges"]:
        if e["kind"] == "pipe":
            down.setdefault(e["source"], []).append(e["target"])
            up.setdefault(e["target"], []).append(e["source"])

    def unit(start: str) -> str:
        if nodes[start]["kind"] in UNIT_KINDS:
            return start
        seen, frontier = {start}, deque([(start, 0)])
        found: list[tuple[int, int, int, str]] = []
        while frontier:
            n, d = frontier.popleft()
            if found and d >= found[0][0]:
                break
            for rank, nxt in [(0, m) for m in up.get(n, [])] + [(1, m) for m in down.get(n, [])]:
                if nxt in seen:
                    continue
                seen.add(nxt)
                if nodes[nxt]["kind"] in UNIT_KINDS:
                    found.append((d + 1, nodes[nxt]["kind"] != "equipment", rank, nxt))
                else:
                    frontier.append((nxt, d + 1))
        if not found:
            raise ValueError(f"no unit reachable from {start}")
        return min(found)[3]

    return nodes, {t: unit(sensed.get(t, t)) for t in SIGNAL_TAGS}


def standardize(x: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    return (x - mu) / sd


def make(signals: list[str], source: str, z: np.ndarray) -> Query:
    """z: standardized samples from the alarm's onset to its raising sample (last row), all 52 signals in tag order.
    Detector alarms take the sign of each signal's mean over those samples; pre-trip alarms the side of the limit at
    the raising sample. A mean of exactly zero counts as high."""
    if source not in ("detector", "pretrip"):
        raise ValueError(f"unknown alarm source {source!r}")
    z = np.atleast_2d(np.asarray(z, dtype=float))
    ref = z.mean(axis=0) if source == "detector" else z[-1]
    units = graph()[1]
    items = []
    for t in dict.fromkeys(signals):
        i = SIGNAL_TAGS.index(t)
        items.append(Item(t, "HI" if ref[i] >= 0 else "LO", units[t]))
    return Query(source, tuple(items))


def lookup(q: Query) -> list[str]:
    """The bar retrieval must beat: each (tag, direction) mapped to its alarm record id, in contributor order."""
    return [f"ARR-{i.tag}-{i.direction}" for i in q.items]


def text(q: Query) -> str:
    """Names, direction words and unit names only; no tags, so keyword retrieval is not the lookup in disguise."""
    nodes = graph()[0]
    return "; ".join(f"{_plain(nodes[i.tag]['name'])} {WORDS[i.direction]} at the {_plain(nodes[i.unit]['name'])}"
                     for i in q.items)
