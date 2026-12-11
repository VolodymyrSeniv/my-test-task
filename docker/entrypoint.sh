#!/bin/sh
# Container start: migrations, then the command (research.md R14).
# CMD runs uvicorn; `docker compose run app <cmd>` runs <cmd> after the migrations.
# Several instances may start at once: migrations/env.py serializes them with an
# advisory lock.
set -e

# alembic.ini and migrations/ live in /app, whatever the caller's working directory.
cd /app

alembic upgrade head

exec "$@"
