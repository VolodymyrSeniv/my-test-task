# syntax=docker/dockerfile:1
# Multi-stage build on python:3.13-slim (research.md R14).
#   builder     - Poetry, runtime dependencies and the app package in /app/.venv
#   builder-dev - builder plus the dev group (pytest, ruff, mypy, ...)
#   runtime     - slim image with the .venv only, no Poetry (plan.md, Complexity Tracking)
#   test        - builder-dev with the tests; runs `poetry run pytest -n 4`

ARG PYTHON_IMAGE=python:3.13-slim

FROM ${PYTHON_IMAGE} AS builder
# Same Poetry as in CI (.github/workflows/ci.yml, POETRY_VERSION).
ARG POETRY_VERSION=2.5.1
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_CACHE_DIR=/root/.cache/pypoetry
RUN pip install "poetry==${POETRY_VERSION}"
WORKDIR /app
# Dependencies first: this layer is rebuilt only when the lock file changes.
COPY pyproject.toml poetry.lock poetry.toml ./
RUN --mount=type=cache,target=/root/.cache/pypoetry \
    poetry install --only main --no-root
# Then the app package itself. Poetry installs it in editable mode: a .pth file in
# /app/.venv points at /app/src, so `app` is importable by uvicorn and alembic as long as
# src stays at the same path, which every later stage keeps.
COPY src ./src
RUN poetry install --only-root

FROM builder AS builder-dev
RUN --mount=type=cache,target=/root/.cache/pypoetry \
    poetry install --no-root

FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/app/.venv/bin:$PATH
WORKDIR /app
RUN useradd --create-home --uid 1000 app
COPY --from=builder /app/.venv ./.venv
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
COPY docker/entrypoint.sh ./docker/entrypoint.sh
USER app
EXPOSE 8000
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM builder-dev AS test
COPY tests ./tests
COPY migrations ./migrations
COPY alembic.ini ./
CMD ["poetry", "run", "pytest", "-n", "4"]
