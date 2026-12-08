from prometheus_client import REGISTRY

from kingswalk import metrics


def value(name: str, **labels) -> float | None:
    return REGISTRY.get_sample_value(name, labels)


def test_counts_stay_a_dict_and_count_in_prometheus():
    c = metrics.Counts("test-counts", "stored", "dead")
    assert value("kingswalk_events_total", component="test-counts", event="dead") == 0  # visible before the first
    c["stored"] += 3
    c["stored"] += 2
    c["shed queue full"] += 1  # undeclared key reads 0
    assert c == {"stored": 5, "dead": 0, "shed queue full": 1}
    assert value("kingswalk_events_total", component="test-counts", event="stored") == 5
    assert value("kingswalk_events_total", component="test-counts", event="shed queue full") == 1
