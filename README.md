# KingsWalk

A plant alarm pipeline with a triage agent, built on the Tennessee Eastman Process (the standard public
chemical-plant simulation). Work in progress, built in units; `docs/STATUS.md` says where it stands.

## Run
```
docker compose up --build --wait
curl http://127.0.0.1:8020/health
```
The API listens on 127.0.0.1:8020 and Postgres on 127.0.0.1:5436 (localhost only, no auth).

Tests need the database up (`docker compose up -d --wait db`):
```
py -3.14 -m venv .venv
.venv\Scripts\pip install --require-hashes -r requirements-dev.txt
.venv\Scripts\python -m pytest tests -q
```

## Docs
`docs/STATUS.md` (current state), `docs/SPEC.md` (what has been built), `docs/DECISIONS.md` (why).

## Licence
MIT.
