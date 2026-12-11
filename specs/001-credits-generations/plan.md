# Implementation Plan: Кредиты и генерации

**Branch**: `001-credits-generations` | **Date**: 2026-12-11 | **Spec**: [spec.md](./spec.md)

**Note**: This template is filled in by the `/speckit-plan` command; its definition describes the execution workflow.

## Summary

Асинхронный HTTP-сервис с четырьмя эндпоинтами: пополнение (идемпотентно по `payment_id`),
запуск генерации со списанием 10 кредитов, завершение генерации провайдером (с возвратом при
сбое) и баланс с историей. Вся корректность при конкуренции — в PostgreSQL: условные
атомарные `UPDATE ... RETURNING`, `INSERT ... ON CONFLICT DO NOTHING`, `CHECK` и частичные
уникальные индексы; баланс и журнал меняются в одной транзакции, которую открывает зависимость
на запрос (Unit of Work). Демо-данные создаёт отдельный идемпотентный сид под
`pg_advisory_xact_lock`. Логи — JSON через `QueueHandler`/`QueueListener` с `request_id`.
Детали решений — [research.md](./research.md).

## Technical Context

**Language/Version**: Python 3.13

**Primary Dependencies**: FastAPI (async), uvicorn, SQLAlchemy 2.0 async (декларативные модели только как схема, запросы — одиночные операторы) + asyncpg,
Alembic, Pydantic v2 (+ плагин `pydantic.mypy`). Dev: pytest, pytest-asyncio, pytest-cov,
httpx, ruff, mypy, pre-commit. Управление — Poetry.

**Storage**: PostgreSQL 16 (`db` для приложения, `db-test` на tmpfs для тестов)

**Testing**: pytest + pytest-asyncio; `tests/unit` без БД (без моков БД), `tests/integration`
(маркер `integration`) против `db-test` через `TEST_DATABASE_URL`; `pytest -n 4` (pytest-xdist, своя БД на воркер, research.md R15); параллельность —
`asyncio.gather` + `httpx.AsyncClient(ASGITransport)`; `--cov-branch --cov-fail-under=90`.
testcontainers и SQLite не используются.

**Target Platform**: Linux-контейнер (`python:3.13-slim`, multi-stage), docker compose

**Project Type**: web-service (один проект, src-layout)

**Performance Goals**: целевых RPS нет; корректность при 50 одновременных запросах (SC-001)

**Constraints**: деньги — `BIGINT`/`int`; никаких «прочитать → посчитать → записать»;
никаких хранимых процедур и триггеров; никакого блокирующего I/O в event loop; ответ
отправляется только после коммита.

**Scale/Scope**: тестовое задание на 2–4 часа: 4 эндпоинта, 4 таблицы, 1 миграция, 1 сид.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| # | Принцип | Как выполняется | Статус |
|---|---------|-----------------|--------|
| I | Test-first | tasks.md упорядочивает каждый шаг как «тест (red) → код (green) → рефакторинг»; красные тесты — коммиты `test:` | ✅ |
| II | Зелёные коммиты | pre-commit: ruff check/format, mypy; `pytest -n 4` перед каждым не-`test:` коммитом; CI lint → typecheck → test → docker на каждый push (research.md R16); `test:` — только `SKIP=mypy` | ✅ |
| III | Простота | модели только как схема (без загрузки объектов и unit-of-work для изменений), без репозиториев/DI-контейнеров; модули по одному на ответственность | ✅ |
| IV | Покрытие ≥ 90% | `addopts` с `--cov=app --cov-branch --cov-fail-under=90`; исключение только `if __name__ == "__main__"` | ✅ |
| V | Python 3.13, Poetry, Docker | Poetry для зависимостей и всех команд разработчика и тестового контейнера; образ `python:3.13-slim`; тесты в контейнере `tests` | ⚠️ см. Complexity Tracking |
| VI | README | запуск, тесты, демо-пользователи и curl, письменная часть, допущения, что не сделано | ✅ (задача в tasks) |
| VII | Целые деньги | `BIGINT` в схеме, `StrictInt` на входе, `int` в коде | ✅ |
| VIII | Баланс + журнал в одной транзакции | UoW: транзакция на запрос / на сид; autouse-проверка `balance = SUM(ledger)` после каждого интеграционного теста | ✅ |
| IX | Конкурентность — в БД | условные `UPDATE`, `ON CONFLICT`, `CHECK (balance >= 0)`, частичные `UNIQUE` на `ledger`, advisory locks для миграций и сида | ✅ |
| X | Только настоящий PostgreSQL | `db-test` (postgres:16); без `TEST_DATABASE_URL` интеграционные тесты падают | ✅ |
| XI | Вычисления в PostgreSQL | `balance = balance ± N` в `UPDATE`, переход статуса `WHERE status='pending' RETURNING`, история и сортировка — одним `SELECT`; без процедур и триггеров | ✅ |
| XII | Async + логирование | async-эндпоинты, SQLAlchemy async + asyncpg; JSON-логи через `QueueHandler`/`QueueListener`; ASGI-middleware `request_id`; 10 бизнес-событий; 4xx info/warning, 5xx error + traceback | ✅ |
| XIV | Конфигурация через pydantic-settings | `Settings` в `settings.py`, создаётся в `create_app`, `migrations/env.py`, сиде; `.env.example` в репозитории; compose — `environment:` (research.md R10) | ✅ |

**Gate (до Phase 0)**: пройден, одно обоснованное отклонение (V).

**Re-check после Phase 1**: дизайн (data-model, contracts) не добавил абстракций и не
нарушил принципы; частичные уникальные индексы и advisory lock для миграций усиливают IX.
Пройден.

## Project Structure

### Documentation (this feature)

```text
specs/001-credits-generations/
├── plan.md              # этот файл
├── research.md          # Phase 0: решения R1–R14
├── data-model.md        # Phase 1: таблицы, ограничения, переходы, SQL операций
├── quickstart.md        # Phase 1: запуск и сценарии проверки
├── contracts/
│   └── http-api.md      # Phase 1: HTTP-контракт
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/app/
├── __init__.py
├── main.py          # create_app(database_url, pool_size): движок, роуты, handlers, middleware, lifespan (логи)
├── api.py           # 4 эндпоинта; тонкие: схема → сервис → ответ
├── schemas.py       # Pydantic-модели запросов/ответов (StrictInt, StrictBool, длины)
├── services.py      # topup, start_generation, complete_generation, get_balance (AsyncSession, без commit)
├── domain.py        # чистые функции decide_complete, compare_payment; доменные исключения
├── errors.py        # маппинг доменных исключений → HTTP + уровень лога
├── db.py            # движок, sessionmaker, зависимость get_session (транзакция на запрос)
├── models.py        # декларативные модели User, Payment, Generation, LedgerEntry (Base.metadata)
├── log.py           # JSON-форматтер, QueueHandler/QueueListener, request_id ContextVar, record factory
├── middleware.py    # ASGI RequestIdMiddleware: X-Request-ID, request.finished, 500 с traceback
├── settings.py      # Settings (pydantic-settings): DATABASE_URL, DB_POOL_SIZE, LOG_LEVEL, GENERATION_COST, MAX_TOPUP_AMOUNT
└── seed.py          # seed(session) + main(); python -m app.seed

migrations/
├── env.py           # async env + pg_advisory_xact_lock перед миграциями
└── versions/0001_initial.py
alembic.ini

tests/
├── conftest.py
├── unit/            # schemas, domain, errors, log
└── integration/     # conftest (миграции, TRUNCATE, инвариант), topup, generations, complete,
                     # balance, concurrency, logging/request_id, seed


.github/workflows/ci.yml  # lint → typecheck → test (БД через docker compose) → docker, fail fast
docker/entrypoint.sh # alembic upgrade head → [SEED_DEMO_DATA] python -m app.seed → exec "$@" (CMD uvicorn)
Dockerfile           # builder / builder-dev / runtime / test
docker-compose.yml   # app, db, db-test (profile test), tests (profile test)
.env.example         # все переменные Settings с комментариями; .env — локально, вне git/Docker
.dockerignore
README.md
```

**Structure Decision**: один проект в src-layout (пакет `app`), плоский набор модулей —
4 эндпоинта не оправдывают подпакетов. Миграции вне пакета.

## Implementation Notes (для /speckit-tasks)

- **Порядок**: инфраструктура (зависимости, pyproject, compose `db-test`, conftest) →
  домен (юнит, чистые функции) → схема и миграция → US1 topup → CI и параллельные тесты → US2 generations →
  US3 complete → US4 balance → логирование и request_id → сид → Docker/compose app → README.
- **Обязательные интеграционные тесты** (FR-020, SC-001…SC-009): недостаток кредитов,
  повторный `payment_id` (последовательно и 20 параллельно), возврат при ошибке, повторный
  `complete` (последовательно и 20 параллельных `ok=false`), противоречащие параллельные
  `complete`, 50 параллельных списаний, ответ после коммита, `X-Request-ID` в 2xx/4xx/5xx,
  `request_id` во всех записях запроса и события charge/refund/complete_conflict, двойной и
  параллельный запуск сида.
- **Не забыть в pyproject**: `packages`, зависимости, `plugins = ["pydantic.mypy"]`,
  `[tool.pytest.ini_options]` (markers, asyncio, addopts с покрытием),
  `[tool.coverage.report] exclude_also`.
- **Проверить на установленных версиях** (research R3, R14): момент выхода yield-зависимости
  FastAPI относительно отправки ответа; активацию профиля compose через `run`.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| V: в runtime-образе нет Poetry, команды (`alembic`, `python -m app.seed`, `uvicorn`) запускаются из `.venv` напрямую, а не через `poetry run` | Требование заказчика: multi-stage, Poetry только на этапе сборки — меньше образ и поверхность атаки | Poetry в runtime-образе — лишние ~50 МБ и зависимости в продакшене ради обёртки над тем же `.venv`. Тестовый контейнер Poetry содержит и запускает `poetry run pytest` |
