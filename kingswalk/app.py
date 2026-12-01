import psycopg
from fastapi import FastAPI, HTTPException

from kingswalk.db import database_url

app = FastAPI(title="KingsWalk")


@app.get("/health")
def health():
    try:
        with psycopg.connect(database_url(), connect_timeout=3) as conn:
            version = conn.execute("SHOW server_version").fetchone()[0]
    except psycopg.OperationalError:
        raise HTTPException(503, "database unreachable")
    return {"status": "ok", "postgres": version}
