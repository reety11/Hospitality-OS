# Local development runbook

## API (FastAPI) — run via Docker

Build the image from repo root:

```bash
docker build -t hospo-dash-api -f services/api/Dockerfile .
```

Run it:

```bash
docker run --rm -p 8080:8080 hospo-dash-api
```

Verify health:

```bash
curl -s http://127.0.0.1:8080/health
```

## API (FastAPI) — run on host

From repo root:

```bash
make dev-api
```

## Web (Next.js) — run via Docker

Build the image from repo root:

```bash
docker build -t hospo-dash-web -f apps/web/Dockerfile .
```

Run it:

```bash
docker run --rm -p 8080:8080 hospo-dash-web
```

Open:

```bash
open http://127.0.0.1:8080
```
