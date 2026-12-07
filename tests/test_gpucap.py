import time

from kingswalk import gpucap


def test_level_counts_rate_and_latency_with_requests_in_flight(monkeypatch):
    def fake(url, text):
        time.sleep(0.2)
        return {"s": 0.2, "tokens": 100}

    monkeypatch.setattr(gpucap, "ask", fake)
    r = gpucap.level("u", ["a", "b"], 4, 8)  # 8 requests, 4 at a time: two rounds of 0.2 s
    assert r["requests"] == 8 and r["mean_tokens"] == 100 and r["latency_p95_s"] == 0.2
    assert 15 < r["explanations_per_s"] <= 20 and 1500 < r["tokens_per_s"] <= 2000
