#!/bin/sh
# Container start: migrations, the demo seed if enabled, then the command (research.md R14).
# CMD runs uvicorn; `docker compose run app <cmd>` runs <cmd> after migrations and seed.
# Several instances may start at once: migrations/env.py serializes them with an
# advisory lock.
set -e

# alembic.ini and migrations/ live in /app, whatever the caller's working directory.
cd /app

alembic upgrade head

# Demo data (FR-022), only where compose enables it; an explicit if rather than && so the
# outcome does not depend on how set -e treats command lists.
if [ "$SEED_DEMO_DATA" = "true" ]; then
    python -m app.seed
fi

exec "$@"
