from kingswalk.drill import Timeline


def alert(name: str, **labels) -> dict:
    return {"alertname": name, **labels}


def test_timeline_records_fire_and_clear_and_side_alerts_but_not_what_was_already_firing():
    tl = Timeline({"ServiceDown": {"job": "ingest"}, "ConsumerLagHigh": {"consumergroup": "ingest"}},
                  baseline=[alert("Watchdog")])
    tl.see([alert("Watchdog"), alert("ServiceDown", job="detector")], 10)  # another job: not ours
    assert tl.fired == {} and not tl.all_fired()
    tl.see([alert("Watchdog"), alert("ServiceDown", job="ingest")], 80)
    tl.see([alert("Watchdog"), alert("ServiceDown", job="ingest"), alert("ConsumerLagHigh", consumergroup="ingest"),
            alert("ConsumerStalled", consumergroup="ingest")], 200)
    assert tl.all_fired() and tl.fired == {"ServiceDown": 80, "ConsumerLagHigh": 200}
    assert tl.others == {"ConsumerStalled": 200}
    tl.see([alert("Watchdog"), alert("ConsumerLagHigh", consumergroup="ingest")], 260)
    assert tl.cleared == {"ServiceDown": 260, "ConsumerStalled": 260} and not tl.all_cleared()
    tl.see([alert("Watchdog")], 300)
    assert tl.all_cleared() and tl.cleared["ConsumerLagHigh"] == 300


def test_an_alert_that_flaps_back_counts_as_cleared_only_at_its_last_clear():
    tl = Timeline({"DLQMessage": {"topic": "sensor.samples.dlq"}}, baseline=[])
    on, off = [alert("DLQMessage", topic="sensor.samples.dlq")], []
    for t, now in [(10, on), (20, off), (30, on)]:
        tl.see(now, t)
    assert tl.fired == {"DLQMessage": 10} and not tl.all_cleared()
    tl.see(off, 40)
    assert tl.cleared == {"DLQMessage": 40}
