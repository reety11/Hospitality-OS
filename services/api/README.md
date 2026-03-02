# HospoDash API (FastAPI)

## Local dev

From repo root:

```bash
make dev-api
```

Then:

```bash
curl -s http://127.0.0.1:8000/health | jq
```

## Migrations

Run migrations against a local Postgres (via `docker-compose up`) using:

```bash
make db-migrate
```
