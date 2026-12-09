import json
import re
from pathlib import Path

from kingswalk.alarms import LIMITS, SIGNAL_TAGS

ALARMS = [json.loads(line) for line in Path("procedures/records.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
DISTRACTORS = [json.loads(line) for line in Path("procedures/distractors.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
KINDS = ["startup", "shutdown", "maintenance", "normal_deviation"]
TRIP_TAGS = {SIGNAL_TAGS[i] for i in LIMITS}
# test-set wording a blind author has no reason to use (D3); generic engineering terms stay allowed
BANNED = re.compile(r"\bIDV|\bfault\s*\(?\d|simulat|benchmark|tennessee|eastman|\bTEP\b|A/C feed ratio|B composition constant"
                    r"|A/C ratio constant|header pressure loss|reduced availability|random variation", re.I)


def test_alarm_records_cover_every_signal_and_direction_once():
    assert [r["id"] for r in ALARMS] == [f"ARR-{t}-{d}" for t in SIGNAL_TAGS for d in ("HI", "LO")]


def test_alarm_record_fields():
    for r in ALARMS:
        assert set(r) == {"id", "tag", "direction", "title", "cause_candidates", "consequence", "operator_action", "trip_limit"}, r["id"]
        assert r["id"] == f"ARR-{r['tag']}-{r['direction']}"
        assert r["title"] and r["consequence"]
        assert 3 <= len(r["cause_candidates"]) <= 6 and 3 <= len(r["operator_action"]) <= 6, r["id"]
        assert (r["trip_limit"] is not None) == (r["tag"] in TRIP_TAGS), r["id"]


def test_distractors_ids_kinds_and_fields():
    assert [d["id"] for d in DISTRACTORS] == [f"DIS-{i:03d}" for i in range(1, 105)]
    for i, d in enumerate(DISTRACTORS):
        assert set(d) == {"id", "kind", "title", "applies_to", "body"}, d["id"]
        assert d["kind"] == KINDS[i // 26] and d["title"]
        assert set(d["applies_to"]) <= set(SIGNAL_TAGS) and 4 <= len(d["body"]) <= 10, d["id"]


def test_no_record_uses_test_set_wording():
    hits = [(r["id"], m.group()) for r in ALARMS + DISTRACTORS for m in [BANNED.search(json.dumps(r))] if m]
    assert hits == []
