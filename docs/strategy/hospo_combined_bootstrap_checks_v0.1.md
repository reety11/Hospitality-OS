# Hospo Combined Bootstrap + Checks v0.1

Date: 2026-03-02
Scope: deterministic local bootstrap + service-local check commands for the combined repo.

This is the **developer happy path** for running the minimum quality gates in one combined repository **without guessing**.

> Architecture reminder (decision lock): Hospo-OS owns operational state (Postgres), Hospo-dash is a review surface and must use Hospo-OS APIs.

---

## 0) Prerequisites

- macOS/Linux
- `python3.12` available on PATH
  - check: `python3.12 --version`
- Node.js (only required if you want to run the web app locally)
  - check: `node --version && npm --version`

If you do not have Python 3.12:
- macOS (Homebrew): `brew install python@3.12`
- or use `pyenv`.

---

## 1) One-command bootstrap (recommended)

From repo root:

```bash
./scripts/bootstrap_combined.sh
```

What it does:

- Creates two virtualenvs (repo-local, ignored by git):
  - `./.venv-hospo-os` (Hospo-OS)
  - `./.venv-hospo-dash` (Hospo-dash Python services)
- Installs Python dependencies deterministically using pinned requirements files.

Expected result:

- Script exits `0`
- You can run the service-level test commands below.

---

## 2) Service-local checks (fast, deterministic)

### 2.1 Hospo-OS (targeted tests)

```bash
./scripts/check_hospo_os.sh
```

### 2.2 Hospo-dash ingest service (tests)

```bash
./scripts/check_hospo_dash_ingest.sh
```

---

## 3) Minimum combined quality gates (required for PRs)

This runs the exact minimum gates listed in the combined foundation task:

```bash
./scripts/check_min_quality_gates.sh
```

Expected result:

- `pytest` exits `0` for Hospo-OS targeted tests
- `pytest` exits `0` for ingest service tests

---

## 4) Fail-fast behavior (negative case)

If you run any `check_*.sh` script before bootstrapping, it should fail fast with:

- a clear message telling you to run `./scripts/bootstrap_combined.sh`, and
- the expected venv paths.

---

## 5) Optional: Hospo-dash web app bootstrap

If you want to run the Next.js web app locally:

```bash
cd apps/hospo-dash/apps/web
npm ci
npm run dev
```

Notes:

- This does **not** create operational state. The dashboard must read/write via Hospo-OS APIs.
