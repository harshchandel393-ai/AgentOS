# AgentOS

**AI Agent Governance & Control Platform** — a governed agent runtime where every
tool call is authorized by policy, high-risk actions require approval, and all
activity is recorded in a tamper-evident audit log.

- **Backend** — FastAPI + async SQLAlchemy 2 + PostgreSQL + Alembic (`backend/`)
- **Frontend** — Next.js 15 (App Router) + React 19 + Tailwind 4 (`frontend/`)
- **Runtime** — organization-scoped RBAC, separation of duties, an AI agent
  runtime with a bounded reasoning loop, a tool-execution gateway, analytics and
  an MVP evaluation suite.

> This README covers repository layout, Docker/compose, environment variables,
> migrations, tests and CI. The backend's own documentation (API routes,
> security model, limitations) lives in [`backend/README.md`](backend/README.md).

---

## 1. Repository layout

```
Agent OS/
├── backend/                 FastAPI application, migrations, tests
│   ├── app/                 application package (api, core, models, services, tools)
│   ├── migrations/          Alembic revision chain (single head)
│   ├── tests/               unit / integration / api suites
│   ├── Dockerfile           multi-stage, non-root production image
│   ├── pyproject.toml       dependencies + tool configuration
│   └── uv.lock              locked dependency set
├── frontend/                Next.js application
│   ├── src/app/             routes (App Router) incl. the BFF proxy
│   ├── Dockerfile           multi-stage standalone production image
│   └── package-lock.json    locked dependency set
├── .github/workflows/ci.yml lint + test + build validation
├── compose.yaml             local production-like stack
├── .env.example             compose/container environment template
└── AgentOS_Blueprint_Compliance_Matrix.md
```

---

## 2. Prerequisites

| Tool | Version | Used for |
| --- | --- | --- |
| Docker + Docker Compose | recent | the recommended container workflow |
| Python | 3.13 | running the backend outside Docker |
| [uv](https://docs.astral.sh/uv/) | 0.14.x | backend dependencies |
| Node.js | 20 LTS | running the frontend outside Docker |
| PostgreSQL | 16 | the database (Docker or a local instance) |

Redis is **not** required — see [§8](#8-why-there-is-no-redis-or-worker-container).

---

## 3. Quick start — Docker (recommended)

```bash
# 1. Create your environment file and edit the values.
cp .env.example .env

# 2. Build and start the stack (database + API + frontend).
docker compose up --build -d

# 3. Apply the database schema EXPLICITLY (never automatic — see §6).
docker compose run --rm migrate

# 4. Wait until every service reports healthy.
docker compose ps
```

Once healthy:

| Service | URL |
| --- | --- |
| Frontend | <http://localhost:3000> |
| API root | <http://localhost:8000/> |
| OpenAPI docs | <http://localhost:8000/docs> |
| API health | <http://localhost:8000/api/v1/health> |

Stop with `docker compose down` (add `-v` to also delete the database volume).

> **Order matters.** The API starts without a schema, but requests fail until
> `docker compose run --rm migrate` has been executed. This is deliberate: schema
> changes are never applied as a side effect of starting a container.

---

## 4. Quick start — without Docker

### Backend

```bash
cd backend
cp .env.example .env            # then set DATABASE_URL and JWT_SECRET_KEY
uv sync                         # install from uv.lock

# Create the databases (once). `agentos_test_db` is only for tests.
createdb agentos_db
createdb agentos_test_db

uv run alembic upgrade head     # apply the schema (reads DATABASE_URL from .env)
uv run uvicorn app.main:app --reload
```

### Frontend

```bash
cd frontend
cp .env.example .env.local      # point BACKEND_API_URL at the backend
npm ci
npm run dev
```

---

## 5. Environment variables

Container/Compose variables are documented in [`.env.example`](.env.example).
Backend application settings (with defaults and descriptions) are documented in
[`backend/.env.example`](backend/.env.example) and `backend/app/core/config.py`.

**Required (no safe default):**

| Variable | Scope | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | backend | Async SQLAlchemy URL, e.g. `postgresql+psycopg://USER:PASSWORD@HOST:5432/DB` |
| `JWT_SECRET_KEY` | backend | Long, random, per-environment signing key |
| `POSTGRES_PASSWORD` | compose | Password for the `db` service |
| `BACKEND_API_URL` | frontend | Server-side URL the Next.js server uses to reach the API |

**Notable optional variables** (`ENVIRONMENT`, `ACCESS_TOKEN_EXPIRE_MINUTES`,
`RLS_ENABLED`, `AI_PROVIDER`, `AI_MODEL`, `GEMINI_API_KEY`, `WEB_SEARCH_*`,
`STALE_RECOVERY_*`, …): see `backend/.env.example`.

Secrets are supplied through environment files or a secret manager only. No
credential is committed to this repository, baked into an image, or exposed to
the browser (the frontend uses **no** `NEXT_PUBLIC_*` variables).

---

## 6. Database migrations (run manually, on purpose)

Migrations are **never** run automatically by the API container. Apply them
explicitly:

```bash
# Docker
docker compose run --rm migrate          # alembic upgrade head

# Local
cd backend
uv run alembic current                   # show the current revision
uv run alembic upgrade head
uv run alembic downgrade -1              # roll back one revision
```

`backend/migrations/env.py` targets `AGENTOS_DATABASE_URL` when set, otherwise
`DATABASE_URL`. **Always confirm the target database name before migrating.**

> **Safety:** never point migrations at a production database from a development
> machine, and never run them as part of `docker compose up`. The repository's
> own test suite refuses to run against any database whose name is not
> `agentos_test_db` (`backend/tests/conftest.py`).

---

## 7. Running the tests

```bash
# Backend (needs a migrated agentos_test_db)
cd backend
uv run ruff check app tests migrations
AGENTOS_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@localhost:5432/agentos_test_db" uv run pytest -q

# Frontend
cd frontend
npm run lint
npm run typecheck
npm run build
```

---

## 8. Why there is no Redis or worker container

The Blueprint's compose sketch mentions `postgres + redis + api + worker`. This
repository's **actual** architecture does not use them, and the stack does not
pretend otherwise:

- **Redis** — rate limiting is a per-process in-memory limiter
  (`backend/app/core/rate_limit.py`) and the stale-execution scheduler
  coordinates instances through PostgreSQL advisory locks
  (`backend/app/core/scheduler.py`). Nothing connects to Redis. A Redis service
  the application never talks to would be a fake service, so it is not started.
- **Worker** — trusted tool handlers execute as a **subprocess of the API**
  (`python -m app.workers.bootstrap`, via `app/workers/dispatcher.py`) using the
  same image. There is no long-running queue consumer to host separately.

Both remain post-v1.0 items (see the compliance matrix, "Advanced" list).

---

## 9. CI

`.github/workflows/ci.yml` runs on every push to `main` and every pull request.
No deployment or publishing jobs exist.

| Job | What it does |
| --- | --- |
| `backend` | Starts an isolated PostgreSQL 16 service, installs locked deps with `uv`, runs `ruff check`, applies migrations to the ephemeral **`agentos_test_db`**, then runs `pytest`. |
| `frontend` | `npm ci`, `npm run lint`, `npm run typecheck`, `npm run build`. |
| `docker` | Builds both images (`docker/build-push-action`, no push) to validate the Dockerfiles, with GitHub Actions layer caching. |

The workflow uses `permissions: contents: read` (least privilege) and pins every
third-party action to a stable major version. CI never references a production
database and uses only throw-away, test-scoped credentials.

---

## 10. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `POSTGRES_PASSWORD must be set in .env` | You ran compose without creating `.env`. `cp .env.example .env` and set a value. |
| API turns healthy but every request errors | Migrations not applied. Run `docker compose run --rm migrate`. |
| Login succeeds but the session does not persist | Cookies are `Secure` when `NODE_ENV=production`. Over plain HTTP this only works on `localhost`; use `http://localhost:3000` or terminate TLS. |
| The frontend shows "backend API is unreachable" | `BACKEND_API_URL` is wrong. In Docker it must be `http://api:8000`; locally `http://127.0.0.1:8000`. |
| `uv sync --frozen` reports a stale lockfile | `pyproject.toml` and `uv.lock` disagree. Run `uv lock` locally and commit it. |
| Tests refuse to start | `AGENTOS_DATABASE_URL` is missing or does not name `agentos_test_db`. |
| Need `psql` access to the container database | `docker compose exec db psql -U agentos -d agentos` (the port is intentionally not published). |

---

## 11. Production considerations

- **Secrets** — supply `JWT_SECRET_KEY`, `GEMINI_API_KEY`, `WEB_SEARCH_API_KEY`
  and database credentials from a secret manager, never from a committed file.
- **TLS** — terminate TLS in front of the frontend so `Secure` cookies are sent.
- **Tenant isolation** — set `RLS_ENABLED=true` **and** connect as the non-owner
  `agentos_app` role; the table owner bypasses row-level security. See
  `backend/README.md`.
- **Migrations** — run them as a separate, gated step in your release process.
  They are intentionally decoupled from container startup.
- **Rate limiting** — the in-process limiter protects a single process. For a
  multi-instance deployment, place a shared limiter or gateway in front; see
  `backend/README.md` for the documented limitation.
- **Scale-out** — the API is stateless; the stale-execution scheduler is safe to
  run in every replica because it serializes on a PostgreSQL advisory lock.
- **Images** — both images run as unprivileged users (UID 1001), contain no
  secrets and ship no development dependencies.

---

## 12. License

Proprietary — internal project.
