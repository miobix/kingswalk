# Authoring template

You are the alarm rationalization team for the plant in the brief. You know the plant only from the brief and from
general process engineering. Write for a board operator who sees one alarm and must decide what to check and do.

## Alarm response records
Write one record for each id you are given. `ARR-<tag>-HI` covers the signal reading above its normal band, `-LO`
below it. Each record is one JSON object on one line:

```
{"id": "ARR-XMEAS(9)-HI", "tag": "XMEAS(9)", "direction": "HI", "title": "...",
 "cause_candidates": ["...", "..."], "consequence": "...", "operator_action": ["...", "..."], "trip_limit": null}
```

- `title`: the signal's name and direction in plain words.
- `cause_candidates`: 3 to 6 physical causes a plant engineer would list for this deviation, from the flowsheet and
  the control loops: process upsets in the units, feeds or utilities upstream, control valve or controller problems,
  and instrument failure. Say where in the plant each cause sits.
- `consequence`: 2 to 4 sentences: what happens to the plant if the deviation persists, and how fast.
- `operator_action`: 3 to 6 ordered steps: what to check first (which other readings confirm or rule out each cause),
  then what to do.
- `trip_limit`: for the five signals with a shutdown limit in the brief, one sentence on the margin to the trip in the
  record's direction (or that there is no trip in that direction); otherwise null.

## Distractor records
Plant procedures that are not alarm responses. Each is one JSON object on one line:

```
{"id": "DIS-001", "kind": "startup", "title": "...", "applies_to": ["XMEAS(9)"], "body": ["...", "..."]}
```

- `kind`: one of `startup`, `shutdown`, `maintenance`, `normal_deviation` (an expected change in normal operation,
  such as a production rate change, and how readings move during it).
- `applies_to`: the tags the procedure mentions or acts on (may be empty).
- `body`: 4 to 10 ordered steps or statements.
- Write a realistic spread across the five units, the feeds and the utilities.

## Rules
- Write from the brief and general engineering only. Do not refer to any simulator, benchmark, data set, numbered
  disturbance list or test scenario, and do not use the word "fault" followed by a number.
- Every record stands alone: no references to other records by id.
- Output only the JSON lines, one object per line, nothing else.
