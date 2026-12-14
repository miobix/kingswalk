"""Unit 21: copy one flood run (alarm, triage, event_log rows of run TAG) from compose's database into a fresh scratch
database `kingswalk_demo` (created here, replacing any old one), with the plant graph loaded, for the recorder to read.
Usage: PYTHONPATH=. python scripts/copy_flood.py TAG   (drop it afterwards: DROP DATABASE kingswalk_demo WITH (FORCE))."""

import json
import sys

import psycopg

from kingswalk import db, graph

TAG = sys.argv[1]
SRC = "postgresql://kingswalk:kingswalk@127.0.0.1:5436/kingswalk"
DST = "postgresql://kingswalk:kingswalk@127.0.0.1:5436/kingswalk_demo"
with psycopg.connect(SRC, autocommit=True) as c:
    c.execute("DROP DATABASE IF EXISTS kingswalk_demo WITH (FORCE)")
    c.execute("CREATE DATABASE kingswalk_demo")
with db.connect(DST) as d:
    graph.load(d, json.loads(graph.GRAPH.read_text(encoding="utf-8")))
    with psycopg.connect(SRC) as s:
        for table, where in (("alarm", "run_id = %s"), ("event_log", "run_id = %s"),
                             ("triage", "alarm_id IN (SELECT alarm_id FROM alarm WHERE run_id = %s)")):
            cols = [r[0] for r in s.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s AND column_name <> 'tableoid' ORDER BY ordinal_position", (table,))]
            lst = ", ".join(cols)
            n = 0
            with s.cursor().copy(f"COPY (SELECT {lst} FROM {table} WHERE {where.replace('%s', repr(TAG))}) TO STDOUT") as out, \
                 d.cursor().copy(f"COPY {table} ({lst}) FROM STDIN") as inn:
                for chunk in out:
                    inn.write(chunk)
            print(table, d.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
