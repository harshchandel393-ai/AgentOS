# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# AgentOS backend — production image (FastAPI + async SQLAlchemy + Alembic).
#
# Multi-stage: dependencies are resolved with `uv sync --frozen` against the
# committed `uv.lock`, then only the resulting virtualenv and the application
# source are copied into a slim, non-root runtime image.
#
# The image deliberately contains NO `.env`, NO local database and NO secrets —
# configuration is injected at runtime (see ../../compose.yaml and README.md).
# ---------------------------------------------------------------------------

ARG PYTHON_VERSION=3.13
# Pinned uv release; keeps dependency resolution reproducible.
ARG UV_VERSION=0.14.0

# uv binary provider stage (pinned image, referenced by name below so the tag
# is never expanded inside a COPY --from reference).
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv


# ---------------------------------------------------------------------------
# Stage 1 — builder: resolve and install locked dependencies.
# ---------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS builder

COPY --from=uv /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies first so this layer is cached until the lockfile changes.
# `--no-dev` keeps pytest/ruff (the `dev` dependency-group) out of the image.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Application source, migration scripts and Alembic config.
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./

RUN uv sync --frozen --no-dev


# ---------------------------------------------------------------------------
# Stage 2 — runtime: minimal, non-root.
# ---------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}"

# Unprivileged system account; it only ever needs to read /app.
RUN groupadd --system --gid 1001 agentos \
    && useradd --system --uid 1001 --gid agentos --no-create-home --shell /usr/sbin/nologin agentos

WORKDIR /app

COPY --from=builder --chown=agentos:agentos /app /app

USER agentos

EXPOSE 8000

# Uses the interpreter already present in the image (no curl/wget required).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3).status == 200 else 1)"]

# Migrations are intentionally NOT run here — see `compose.yaml` (the `migrate`
# service) and the README, so they never fire unexpectedly against an existing
# production database.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
