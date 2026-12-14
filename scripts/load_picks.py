"""Unit 21: store the triage rows the demo's 8 hand-picked cases show, into the database DATABASE_URL names.

Run it on a scratch database (never compose's: the agent's alarm tool reads triage rows, so rows on eval alarms
would change evidence in a later eval read). Needs `graph load` and `agent_eval load --split tune` done there first.
The classifier row is the specialist's label as triage would store it; the agent row is the stored t3 tune answer,
written through the API's own agent_row/STORE_AGENT."""

import json
import sys
from pathlib import Path

from psycopg.rows import dict_row

from kingswalk import app, db, specialist, tools
from kingswalk.triage import STORE

PICKS = Path("results/demo-picks-tune-t3.json")
ANSWERS = "results/agent-tune-agent-t3.jsonl"


def main() -> None:
    ids = [s["alarm_id"] for s in json.loads(PICKS.read_text(encoding="utf-8"))["slots"] if s["alarm_id"]]
    answers = {a["alarm_id"]: a for a in map(json.loads, Path(ANSWERS).read_text(encoding="utf-8").splitlines()) if a["alarm_id"] in ids}
    labeller = specialist.Exported.load()
    with db.connect() as conn:
        for i in ids:
            a = conn.cursor(row_factory=dict_row).execute(f"SELECT {app.ALARM_COLS} FROM alarm WHERE alarm_id = %s", (i,)).fetchone()
            if a is None:
                sys.exit(f"{i} is not in this database: run agent_eval load --split tune first")
            s = tools.specialist_label(conn, labeller, i)
            conn.execute(STORE, (i, "specialist", s["window_samples"], s["fault_class"], s["probability"], "", s["anchor_sample"],
                                 s["anchor_sample"] + s["window_samples"] - 1, ""))
            conn.execute(app.STORE_AGENT, app.agent_row(a, answers[i]))
            print(f"{i}: specialist {s['fault_class']} p={s['probability']} w={s['window_samples']}, agent fault {answers[i]['fault']}")


if __name__ == "__main__":
    main()
