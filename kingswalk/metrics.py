"""Prometheus metrics for the services: every count a service logs is also a counter, plus the two SLO latencies."""

import os

from prometheus_client import Counter, Histogram, start_http_server

PORT = 9464
EVENTS = Counter("kingswalk_events", "Service events by kind, the same counts the services log",
                 ["component", "event"])
TRIAGE_LATENCY = Histogram(
    "kingswalk_triage_latency_seconds", "Window complete (its last sample stored) to the triage answer sent",
    ["priority", "path"], buckets=(0.25, 0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 45, 60, 90, 120))
ALARM_DELAY = Histogram("kingswalk_alarm_delay_seconds", "Raising sample produced to its alarm raised", ["source"],
                        buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 7.5, 10, 20, 30, 60))
# Series exist from start-up, so rate() sees the first observations too.
for _s in ("detector", "pretrip"):
    ALARM_DELAY.labels(_s)
for _p in ("high", "medium"):
    for _path in ("specialist", "llm", "shed"):
        TRIAGE_LATENCY.labels(_p, _path)


class Counts(dict):
    """A service's counts dict that also counts in Prometheus. Declared keys start at 0 in both, so the first event
    shows up in increase(); undeclared keys read 0 and appear when first counted."""

    def __init__(self, component: str, *keys: str):
        super().__init__(dict.fromkeys(keys, 0))
        self.component = component
        for k in keys:
            EVENTS.labels(component, k)

    def __missing__(self, key: str) -> int:
        return 0

    def __setitem__(self, key: str, value: int) -> None:
        EVENTS.labels(self.component, key).inc(value - self[key])
        super().__setitem__(key, value)


def serve() -> None:
    """Exposes /metrics on KINGSWALK_METRICS_PORT (default 9464), from a background thread."""
    start_http_server(int(os.environ.get("KINGSWALK_METRICS_PORT", PORT)))
