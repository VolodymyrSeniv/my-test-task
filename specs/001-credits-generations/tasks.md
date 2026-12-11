---

description: "Task list for feature implementation"
---

# Tasks: Кредиты и генерации

**Input**: Design documents from `/specs/001-credits-generations/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/http-api.md, quickstart.md

**Tests**: обязательны — TDD по конституции (принцип I). В каждой фазе задача на тест (red)
строго предшествует задаче на реализацию (green).

**Organization**: фазы Setup → Foundational → US1…US5 → логирование/request_id → сид →
README → Polish.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: можно выполнять параллельно (другие файлы, нет зависимости от незавершённых задач)
- **[Story]**: к какой user story относится задача (US1…US5)
- **Commit**: точное сообщение коммита; задачи без строки Commit не коммитят

## Правила коммитов и проверок

- Conventional Commits, один коммит = одна логическая единица; коммит делается сразу по
  завершении задачи, не в конце фазы. Каждое сообщение заканчивается строкой
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Последовательность для поведения: `test: …` (красный, `SKIP=mypy git commit`) →
  `feat: …` (зелёный, все хуки) → при необходимости `refactor: …` (зелёный, все хуки).
  `--no-verify` запрещён; в `test:` ruff обязан проходить.
- Инфраструктура и конфиги — отдельными `build:`/`chore:` коммитами, без кода поведения.
- Перед каждым не-`test:` коммитом — полный прогон (покрытие считается по всему набору,
  частичный прогон уронит `--cov-fail-under=90`):

  ```bash
  docker compose --profile test up -d --wait db-test
  TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5433/credits_test poetry run pytest -n 4
  ```

  `-n 4` (pytest-xdist, каждый воркер — своя БД `credits_test_gwN`) — с задачи T028 (фаза
  CI); до неё — тот же прогон без `-n 4`.

- **Чекпойнт фазы**: `poetry run pytest -n 4` (с `TEST_DATABASE_URL`) зелёный и
  `poetry run pre-commit run --all-files` проходит.

## Path Conventions

Один проект, src-layout: `src/app/`, `tests/unit/`, `tests/integration/`, `migrations/`,
`docker/` в корне (см. plan.md → Project Structure).

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: раскладка пакета, зависимости, конфигурация mypy, pytest и тестовой БД.

- [X] T001 Создать каркас src-layout: src/app/__init__.py, tests/__init__.py,
  tests/unit/__init__.py, tests/integration/__init__.py; в pyproject.toml —
  `packages = [{ include = "app", from = "src" }]` (research.md R1). С этого коммита
  каталоги из `[tool.mypy] files` существуют и mypy-хук проходит без `SKIP`.
  Commit: `chore: src layout package skeleton`
- [X] T002 Добавить зависимости через Poetry в pyproject.toml и poetry.lock: runtime —
  `fastapi`, `uvicorn`, `sqlalchemy[asyncio]` (2.x), `asyncpg`, `alembic`, `pydantic` (v2);
  dev — `pytest-asyncio`, `httpx` (research.md R2, R13).
  Commit: `build: add FastAPI, SQLAlchemy async, asyncpg, Alembic and test dependencies`
- [X] T003 Подключить плагин mypy: `plugins = ["pydantic.mypy"]` в `[tool.mypy]`
  pyproject.toml (после T002 — плагину нужен установленный pydantic).
  Commit: `chore: enable pydantic mypy plugin`
- [X] T004 Настроить pytest в pyproject.toml: `[tool.pytest.ini_options]` — `testpaths`,
  маркер `integration`, `asyncio_mode = "auto"`, loop scope `session` для фикстур и тестов
  (research.md R13). Порог покрытия здесь НЕ включать: проверено (pytest 9.2.0, pytest-cov
  7.1.0), что при нуле тестов `--cov-fail-under=90` даёт код 1 вместо 5 — Setup-коммиты
  нарушили бы конституцию II. Порог включается в T008.
  Commit: `chore: configure pytest and pytest-asyncio`
- [X] T005 Создать docker-compose.yml с сервисом `db-test` (postgres:16, БД
  `credits_test`, tmpfs для данных, порт 5433:5432, healthcheck `pg_isready`, профиль `test`)
  (research.md R14).
  Commit: `build: compose service db-test for integration tests`

**Checkpoint**: `poetry run pre-commit run --all-files` проходит; `poetry run pytest`
завершается «no tests collected» (код 5) — по конституции II это прохождение, пока в
репозитории нет ни одного теста; после T006 (первый тест) код 5 — провал.

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: доменные исключения и их HTTP-маппинг, схема БД с ограничениями целостности,
тестовая инфраструктура интеграционных тестов.

**⚠️ CRITICAL**: работа над user stories начинается только после этой фазы.

- [X] T006 [P] Юнит-тесты маппинга в tests/unit/test_errors.py: `PaymentConflict` → 409
  `payment_conflict` warning, `InsufficientCredits` → 402 `insufficient_credits` info,
  `GenerationNotFound` → 404 `generation_not_found` info, `GenerationConflict` → 409
  `generation_conflict` warning (contracts/http-api.md → «Маппинг доменных ошибок»).
  Commit: `test: domain errors map to HTTP status, code and log level`
- [X] T007 Реализовать доменные исключения и `GENERATION_COST = 10` в src/app/domain.py и
  чистую функцию маппинга исключение → (status, code, log level) в src/app/errors.py —
  единственный источник уровня лога для доменных 4xx (contracts/http-api.md; его использует
  `request.finished`, обработчик ошибки сам не логирует, research.md R9).
  Commit: `feat: domain exceptions and HTTP error mapping`
- [X] T008 Включить порог покрытия в pyproject.toml: `addopts = "--cov=app --cov-branch
  --cov-fail-under=90 --cov-report=term-missing"` в `[tool.pytest.ini_options]` и
  `[tool.coverage.report] exclude_also = ['if __name__ == .__main__.:']` (research.md R13,
  конституция IV). Первый момент, когда есть код и тесты к нему; с этого коммита порог
  проверяется при каждом прогоне.
  Commit: `chore: enable coverage gate (branch, fail-under 90)`
- [X] T009 Интеграционная инфраструктура и тесты схемы: tests/integration/conftest.py —
  падение с понятной ошибкой без `TEST_DATABASE_URL`; sync session-фикстура
  `alembic upgrade head`; async-движок на сессию; autouse `TRUNCATE users, payments,
  generations, ledger RESTART IDENTITY CASCADE` перед тестом и проверка инварианта
  `users.balance = SUM(ledger.amount)` по всем пользователям после теста.
  tests/integration/test_schema.py: БД отвергает `users.balance < 0`, `payments.amount <= 0`,
  дубликат `payments.payment_id`, `generations.status` вне перечня, `ledger` с несогласованным
  типом/знаком/ссылкой, второй `refund`/`charge` на ту же генерацию и второй `topup` на тот же
  платёж (data-model.md).
  Commit: `test: schema constraints for users, payments, generations and ledger`
- [X] T010 Реализовать схему. *При реализации:* src/app/config.py и src/app/tables.py перенесены
  в T019 (позже tables.py заменён на src/app/models.py — T013) — в этой фазе их никто не использует (принцип III), а непокрытый модуль уронил бы
  порог; migrations/env.py читает `DATABASE_URL` напрямую. Исходно: src/app/config.py (`DATABASE_URL`, `DB_POOL_SIZE`
  из `os.environ`; без `SEED_DEMO_DATA` и `LOG_LEVEL`, research.md R10); src/app/tables.py (Core
  `Table`); alembic.ini; migrations/env.py (async, `pg_advisory_xact_lock` до миграций,
  research.md R11); migrations/versions/0001_initial.py. Колонки и ограничения — по
  data-model.md: `users.id`, `users.balance`; `payments.payment_id`, `payments.user_id`,
  `payments.amount`, `payments.created_at`; `generations.id`, `generations.user_id`,
  `generations.status`, `generations.created_at`, `generations.updated_at`; `ledger.id`,
  `ledger.user_id`, `ledger.type`, `ledger.amount`, `ledger.payment_id`,
  `ledger.generation_id`, `ledger.created_at`; CHECK согласованности `ledger`, частичные
  уникальные индексы и индекс `(user_id, id DESC)` — data-model.md → «ledger».
  Commit: `feat: initial schema migration with integrity constraints`

**Checkpoint**: полный прогон зелёный, pre-commit проходит.

---

## Phase 3: User Story 1 — Пополнение баланса (Priority: P1) 🎯 MVP

**Goal**: `POST /topup` зачисляет кредиты ровно один раз на `payment_id`.

**Independent Test**: пополнить, повторить с тем же `payment_id` (последовательно и 20
параллельно) — баланс вырос один раз, в истории одна операция; тот же `payment_id` с другими
данными — 409.

- [X] T011 [US1] Защитить интеграционные фикстуры в tests/integration/conftest.py: до
  `DROP SCHEMA public CASCADE` проверить, что имя базы в `TEST_DATABASE_URL` оканчивается на
  `_test`, иначе `pytest.fail` с понятным сообщением (защита от случайного стирания
  настоящей базы). Проверка вручную: URL на `credits` → падение без изменений в БД.
  Commit: `test: refuse to reset a database whose name does not end with _test`
- [X] T012 [US1] Интеграционный тест в tests/integration/test_models.py:
  `alembic.autogenerate.compare_metadata(MigrationContext.configure(conn), Base.metadata)`
  после миграций возвращает пустой список (research.md R2).
  Commit: `test: ORM metadata matches the migrated schema`
- [X] T013 [US1] Реализовать src/app/models.py: `Base(DeclarativeBase)` и модели `User`,
  `Payment`, `Generation`, `LedgerEntry` (`Mapped[...]`, `mapped_column`) с колонками,
  `CHECK`-ограничениями и частичными индексами как в migrations/versions/0001_initial.py — по
  data-model.md `users.id`, `users.balance`, `payments.payment_id`, `payments.user_id`,
  `payments.amount`, `payments.created_at`, `generations.id`, `generations.user_id`,
  `generations.status`, `generations.created_at`, `generations.updated_at`, `ledger.id`,
  `ledger.user_id`, `ledger.type`, `ledger.amount`, `ledger.payment_id`,
  `ledger.generation_id`, `ledger.created_at`. Модели — только схема и построение
  операторов (research.md R2).
  Commit: `feat: declarative ORM models matching the schema`
- [X] T014 [P] [US1] Юнит-тесты `compare_payment(existing, request)` в
  tests/unit/test_domain.py: те же `user_id`/`amount` → duplicate; другой `user_id` или
  `amount` → conflict (research.md R4).
  Commit: `test: compare_payment detects duplicate and conflicting payment replays`
- [X] T015 [US1] Реализовать `compare_payment` в src/app/domain.py.
  Commit: `feat: compare_payment for payment_id replays`
- [X] T016 [P] [US1] Юнит-тесты схемы `TopupRequest` в tests/unit/test_schemas.py: 422-кейсы
  — `amount` 0, отрицательный, дробный (`10.5` и `10.0`), строка `"10"`, `true`,
  > 1_000_000_000; пустые/слишком длинные/отсутствующие `user_id` и `payment_id`
  (contracts/http-api.md → POST /topup, research.md R8).
  Commit: `test: topup request validation`
- [X] T017 [US1] Реализовать `TopupRequest`/`TopupResponse` в src/app/schemas.py:
  `user_id` — по data-model.md `users.id` (1–64; позже заменено на UUID), `payment_id` — data-model.md
  `payments.payment_id` (1–128 на входе), `amount` — data-model.md `payments.amount`,
  сужено до `StrictInt` 1..1_000_000_000 (research.md R8).
  Commit: `feat: topup request and response schemas`
- [X] T018 [US1] Интеграционные тесты в tests/integration/test_topup.py (+ фикстура
  `client` в tests/integration/conftest.py — `app = create_app(database_url=TEST_DATABASE_URL,
  pool_size=60)` (пул ≥ 50 для SC-001), `httpx.AsyncClient(transport=ASGITransport(app))`,
  по завершении `await app.state.engine.dispose()`; lifespan не требуется, research.md R3):
  пополнение +100 → 200, `credited: true`, баланс 100, одна запись `ledger` `topup`;
  невалидное тело → 422 без изменений в БД; сразу после ответа данные видны из отдельного
  соединения (ответ после коммита, research.md R3).
  Commit: `test: topup credits balance and records ledger entry`
- [X] T019 [US1] Реализовать: src/app/config.py (`DATABASE_URL`, `DB_POOL_SIZE` из `os.environ`,
  research.md R10); src/app/db.py (фабрика движка и sessionmaker, зависимость
  `get_session` — sessionmaker из `request.app.state`, `session.begin()` на запрос, выход до
  отправки ответа; при
  необходимости `Depends(..., scope="function")`, research.md R3); src/app/services.py
  `topup(session, …)` без commit, операторами по моделям из src/app/models.py: upsert `User`
  → `insert(Payment)` → `update(User).values(balance=User.balance + amount).returning(...)` →
  `insert(LedgerEntry)` (data-model.md → «Операции»; без загрузки объектов, research.md R2); src/app/api.py `POST /topup`; src/app/main.py `create_app(database_url: str |
  None = None, pool_size: int | None = None)` — движок создаётся сразу, не в lifespan, и
  кладётся в `app.state` (без аргументов — из config.py); роутер и exception handlers из
  src/app/errors.py; модульного `app = create_app()` нет (uvicorn `--factory`).
  Commit: `feat: POST /topup credits balance in one transaction`
- [X] T020 [US1] Тесты повтора в tests/integration/test_topup.py: повтор того же запроса →
  200, `credited: false`, баланс и история без изменений; 20 одновременных одинаковых
  пополнений (`asyncio.gather`) → зачислено ровно один раз (SC-002).
  Commit: `test: topup replay with same payment_id does not credit twice`
- [X] T021 [US1] Реализовать идемпотентность в src/app/services.py:
  `INSERT … ON CONFLICT (payment_id) DO NOTHING RETURNING`; нет строки → `SELECT` платежа →
  `compare_payment` → duplicate → ответ с текущим балансом без записи (research.md R4).
  Commit: `feat: idempotent topup by payment_id`
- [X] T022 [US1] Тесты конфликта в tests/integration/test_topup.py: тот же `payment_id` с
  другим `user_id` или `amount` → 409 `payment_conflict`, балансы и история без изменений;
  если `user_id` новый — пользователь не создан (FR-004, FR-005).
  Commit: `test: topup with reused payment_id and different data returns 409`
- [X] T023 [US1] Реализовать ветку conflict в src/app/services.py: `compare_payment` →
  `PaymentConflict` → rollback транзакции → 409.
  Commit: `feat: reject conflicting payment_id reuse with 409`

- [X] T024 [US1] Настоящий тест «коммит до ответа» в tests/integration/test_topup.py:
  проверка «читать сразу после ответа» ложноположительна — `httpx.ASGITransport` отдаёт
  ответ только после полного завершения приложения, поэтому она проходит и без
  `scope="function"`. Новый тест: `monkeypatch` подменяет `AsyncSession.commit` на падающий,
  клиент на `ASGITransport(raise_app_exceptions=False)`; `POST /topup` → 500, таблицы
  `users`, `payments`, `ledger` пусты. Проверить вручную: с `Depends(get_session)` без scope
  в src/app/db.py тест красный, с `scope="function"` — зелёный. Старую проверку оставить, но
  не ссылаться на неё как на доказательство research.md R3.
  Commit: `test: failed commit never returns 200`

**Checkpoint**: полный прогон зелёный, pre-commit проходит; US1 работает самостоятельно.

---

## Phase CI: Параллельные тесты и fail-fast CI

**Goal**: `pytest -n 4` — каждый воркер на своей БД; CI на каждый push: lint → typecheck →
test (→ docker), падение на первой ошибке. Фаза идёт сразу после US1, чтобы параллельный
прогон и CI работали для всех остальных фаз; docker-job добавляется в фазе Docker (T054).

**Independent Test**: `poetry run pytest -n 4` и `poetry run pytest` (без xdist) зелёные;
под `-n 4` каждый воркер видит `current_database() = credits_test_gwN`.

- [X] T025 Добавить dev-зависимость `pytest-xdist` через Poetry (pyproject.toml, poetry.lock)
  (research.md R15).
  Commit: `build: add pytest-xdist`
- [X] T026 В docker-compose.yml у `db-test` — `command: postgres -c max_connections=500`
  (4 воркера × (пул приложения 60 + overflow 10 + тестовый движок) ≈ 340 соединений,
  research.md R15).
  Commit: `build: raise db-test max_connections for parallel test workers`
- [X] T027 Тесты изоляции воркеров (red): tests/unit/test_test_databases.py — чистая функция
  `worker_database_url(base_url, worker_id)` из tests/integration/databases.py: `gw0` →
  имя базы `credits_test_gw0`, остальное в URL без изменений; `master` → URL как есть;
  проверка `_test` выполняется по базовому имени (до суффикса): `credits` → отказ,
  `credits_test` → ок. tests/integration/test_workers.py — `SELECT current_database()`
  равно `credits_test` + `_<worker_id>` под xdist и базовому имени без него (красный под
  `pytest -n 4`: до T028 все воркеры делят одну БД).
  Commit: `test: each xdist worker uses its own test database`
- [X] T028 Реализовать tests/integration/databases.py (`worker_database_url`, проверка `_test`
  по базовому имени) и использовать в tests/integration/conftest.py: фикстура берёт
  `worker_id` (pytest-xdist; `master` без xdist), через AUTOCOMMIT-соединение к базовой БД
  создаёт `credits_test_<worker>`, если её нет (`CREATE DATABASE` вне транзакции), затем
  `DROP SCHEMA`/миграции уже в базе воркера (research.md R15).
  Commit: `chore: per-worker databases for pytest-xdist`
- [X] T029 Создать .github/workflows/ci.yml: jobs `lint` (ruff check, ruff format --check) →
  `typecheck` (`needs: lint`, mypy) → `test` (`needs: typecheck`): Python 3.13, Poetry,
  `poetry install`; БД — `docker compose --profile test up -d --wait db-test` (не service
  container — одна конфигурация локально и в CI); шаг Tests —
  `poetry run pytest -n 4 --maxfail=1 --cov-fail-under=0` с `TEST_DATABASE_URL`; следующий
  шаг Coverage summary (`if: always()`) —
  `poetry run coverage report --format=markdown >> $GITHUB_STEP_SUMMARY`; затем шаг
  Coverage gate — `poetry run coverage report --fail-under=90` (порог конституции IV
  проверяется в том же job, только если тесты прошли). На уровне workflow — `concurrency`
  (группа по workflow и ref, `cancel-in-progress: true`); кеш Poetry —
  `actions/setup-python` с `cache: poetry` (Poetry ставится до setup-python) (research.md
  R16).
  Commit: `ci: fail-fast workflow with lint, typecheck and test jobs`
- [X] T030 Проверить: `poetry run pytest -n 4` и `poetry run pytest` зелёные, покрытие ≥ 90%;
  `docker compose --profile test exec db-test psql -U postgres -lqt` показывает
  `credits_test_gw0…gw3`; workflow — валидный YAML (`python -c "import yaml…"`); прогон в
  GitHub Actions — после push ветки. Без коммита.

**Checkpoint**: `poetry run pytest -n 4` зелёный, pre-commit проходит.

---

## Phase 4: User Story 2 — Запуск генерации со списанием (Priority: P1)

**Goal**: `POST /generations` атомарно списывает 10 кредитов и создаёт задачу `pending`,
иначе 402 без изменений.

**Independent Test**: баланс 10 → генерация 201 (баланс 0) → вторая 402; 50 параллельных
запросов при балансе на N генераций — успешно ровно N.

- [X] T031 [P] [US2] Юнит-тесты `GenerationRequest` в tests/unit/test_schemas.py: пустой,
  слишком длинный, отсутствующий `user_id` → ошибка валидации.
  Commit: `test: generation request validation`
- [X] T032 [US2] Реализовать `GenerationRequest`/`GenerationResponse` в src/app/schemas.py:
  `user_id` — data-model.md `users.id`; `id` — data-model.md `generations.id`; `status` —
  data-model.md `generations.status`.
  Commit: `feat: generation request and response schemas`
- [X] T033 [US2] Интеграционные тесты в tests/integration/test_generations.py: баланс 25 →
  201, `status: pending`, баланс 15, запись `ledger` `charge` −10 со ссылкой на задачу;
  баланс 9 → 402 `insufficient_credits`, задача не создана, история без изменений;
  неизвестный пользователь → 402 и ни одной записи в БД; 50 одновременных запросов при
  балансе 30 → ровно 3 × 201, 47 × 402, итоговый баланс 0 (SC-001).
  Commit: `test: start generation charges 10 credits atomically or returns 402`
- [X] T034 [US2] Реализовать `start_generation(session, user_id)` в src/app/services.py:
  `UPDATE users SET balance = balance - :cost WHERE id = :uid AND balance >= :cost
  RETURNING balance`; нет строки → `InsufficientCredits`; иначе `INSERT generations
  RETURNING id` + `INSERT ledger` `charge` (research.md R5); `POST /generations` → 201 в
  src/app/api.py.
  Commit: `feat: POST /generations with atomic conditional charge`

**Checkpoint**: полный прогон зелёный, pre-commit проходит.

---

## Phase 5: User Story 3 — Завершение генерации провайдером (Priority: P1)

**Goal**: `POST /generations/{id}/complete` переводит `pending` в `done`/`failed` (с
возвратом), повторы безопасны, противоречия — 409, неизвестная задача — 404.

**Independent Test**: создать задачу, дважды `ok: false` — баланс восстановлен на 10 один
раз; затем `ok: true` — 409.

- [X] T035 [P] [US3] Юнит-тесты `decide_complete(status, ok)` в tests/unit/test_domain.py —
  все шесть клеток таблицы из data-model.md → «Переходы статуса».
  Commit: `test: decide_complete covers all status and result combinations`
- [X] T036 [US3] Реализовать `decide_complete` в src/app/domain.py (apply/noop/conflict).
  Commit: `feat: decide_complete for generation results`
- [X] T037 [P] [US3] Юнит-тесты `CompleteRequest` в tests/unit/test_schemas.py: `ok`
  отсутствует, `"true"`, `1`, `null` → ошибка валидации; `true`/`false` → валидно.
  Commit: `test: complete request validation`
- [X] T038 [US3] Реализовать `CompleteRequest` (`ok: StrictBool`) и `CompleteResponse` в
  src/app/schemas.py: `id` — data-model.md `generations.id`, `status` — data-model.md
  `generations.status`.
  Commit: `feat: complete request and response schemas`
- [X] T039 [US3] Интеграционный тест в tests/integration/test_complete.py: `pending` +
  `ok: true` → 200 `done`, баланс без изменений; невалидный UUID в пути → 422.
  Commit: `test: complete with ok true marks generation done`
- [X] T040 [US3] Реализовать `complete_generation` в src/app/services.py — `UPDATE
  generations SET status = :new, updated_at = now() WHERE id = :id AND status = 'pending'
  RETURNING user_id` (research.md R6) — и `POST /generations/{id}/complete` с `id: UUID` в
  src/app/api.py.
  Commit: `feat: complete generation with ok true`
- [X] T041 [US3] Интеграционный тест: `pending` + `ok: false` → 200 `failed`, баланс +10,
  запись `ledger` `refund` +10 со ссылкой на задачу. Плюс тест (бывшая T077): задача запущена
  приложением с `generation_cost=10`, `complete` с `ok: false` приходит в приложение с
  `generation_cost=25` → возврат ровно +10 (сумма списания), инвариант баланса соблюдён.
  Commit: `test: complete with ok false fails generation and refunds credits`
- [X] T042 [US3] Реализовать возврат в src/app/services.py: при `ok=false` и вернувшейся
  строке — сумма возврата = `-amount` записи `charge` этой генерации в `ledger`, а не
  `Settings.generation_cost` (бывшая T077). Одним SQL-оператором, без чтения суммы в Python
  (конституция XI): CTE `refund AS (INSERT INTO ledger (user_id, type, amount, generation_id)
  SELECT user_id, 'refund', -amount, generation_id FROM ledger WHERE generation_id = :id AND
  type = 'charge' RETURNING user_id, amount)` + `UPDATE users SET balance = balance +
  refund.amount FROM refund WHERE users.id = refund.user_id RETURNING balance`.
  Commit: `feat: refund credits when generation fails`
- [X] T043 [US3] Интеграционные тесты повтора: повтор того же результата для `done` и
  `failed` → 200 без изменений; 20 одновременных `ok: false` → ровно один возврат (SC-003).
  Commit: `test: repeated complete with same result is a no-op`
- [X] T044 [US3] Реализовать ветку пустого результата в src/app/services.py: `SELECT
  status` → `decide_complete` → noop → ответ с текущим состоянием.
  Commit: `feat: treat repeated complete as no-op`
- [X] T045 [US3] Интеграционные тесты конфликта: `done` + `ok: false` и `failed` +
  `ok: true` → 409 `generation_conflict` без изменений; одновременные `ok: true` и
  `ok: false` для `pending` → один 200, второй 409, возврат только если победил `ok: false`.
  Commit: `test: conflicting complete returns 409`
- [X] T046 [US3] Реализовать в src/app/services.py: `decide_complete` → conflict →
  `GenerationConflict`.
  Commit: `feat: reject conflicting complete with 409`
- [X] T047 [US3] Интеграционный тест: `complete` для несуществующего UUID → 404
  `generation_not_found`.
  Commit: `test: complete for unknown generation returns 404`
- [X] T048 [US3] Реализовать в src/app/services.py: `SELECT` не нашёл задачу →
  `GenerationNotFound`.
  Commit: `feat: return 404 for unknown generation on complete`
  *При реализации:* 404/409 у `complete` описаны в OpenAPI отдельной парой
  `test: OpenAPI documents complete 404 and 409 responses` →
  `fix: document complete 404 and 409 responses in OpenAPI`. `UPDATE users … FROM refund`
  выполняется с `synchronize_session=False`: со стратегией ORM по умолчанию результат
  приходит без строк `RETURNING`.

**Checkpoint**: полный прогон зелёный, pre-commit проходит.

---

## Phase 6: User Story 4 — Баланс и история операций (Priority: P2)

**Goal**: `GET /balance?user_id=` возвращает баланс и все операции от новых к старым.

**Independent Test**: пополнение +100, генерация, `ok: false` → баланс 100 и три операции
(refund, charge, topup) в этом порядке.

- [X] T049 [US4] Интеграционные тесты в tests/integration/test_balance.py: сценарий
  topup → charge → refund → баланс 100, три операции новые сверху с `id`, `type`, `amount`
  со знаком, `payment_id`/`generation_id`, `created_at`; неизвестный `user_id` → 0 и `[]`,
  в БД не появилось ни одной строки; без `user_id` → 422 (contracts/http-api.md →
  GET /balance).
  Commit: `test: balance returns current balance and operation history`
- [X] T050 [US4] Реализовать `BalanceResponse`/`Operation` в src/app/schemas.py (`type` —
  data-model.md `ledger.type`, `amount` — data-model.md `ledger.amount`, `id` —
  data-model.md `ledger.id`), `get_balance(session, user_id)` в src/app/services.py одним
  `SELECT u.balance, l.* FROM users u LEFT JOIN ledger l … ORDER BY l.id DESC` (research.md
  R7) и `GET /balance` в src/app/api.py.
  Commit: `feat: GET /balance with operation history in one query`

**Checkpoint**: полный прогон зелёный, pre-commit проходит; все четыре эндпоинта работают.

---

## Phase 7: User Story 5 — Запуск в Docker (Priority: P2)

**Goal**: сервис, БД и тесты поднимаются командами из quickstart.md. README и демо-данные
этой story — в фазах 9 и 10.

**Independent Test**: `docker compose up --build` → `curl "localhost:8000/balance?user_id=a11ce000-0000-4000-8000-000000000001"`
отвечает 200; `docker compose run --rm tests` зелёный.

- [X] T051 [P] [US5] Создать Dockerfile со стадиями `builder` (Poetry, `poetry install
  --only main --no-root`), `builder-dev` (`poetry install --no-root`), `runtime` (slim,
  `.venv` из `builder`, src/, migrations/, alembic.ini, docker/entrypoint.sh, без Poetry;
  `ENTRYPOINT ["docker/entrypoint.sh"]`, `CMD ["uvicorn", "--factory", "app.main:create_app",
  "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]`) и
  `test` (от `builder-dev`, `poetry run pytest -n 4`) на `python:3.13-slim`, плюс .dockerignore
  (research.md R14).
  Commit: `build: multi-stage Dockerfile on python:3.13-slim`
- [X] T052 [P] [US5] Создать docker/entrypoint.sh (исполняемый): `set -e`;
  `alembic upgrade head`; `exec "$@"` — команду (uvicorn) задаёт `CMD` из T051, а
  `docker compose run app <cmd>` выполнит `<cmd>` после миграций (шаг сида добавляется в
  T066).
  Commit: `build: container entrypoint runs migrations then exec command`
- [X] T053 [US5] Дополнить docker-compose.yml: `db` (postgres:16, volume, healthcheck
  `pg_isready`), `app` (target `runtime`, порт 8000, все переменные `Settings` явно в
  `environment:`, без `env_file` — `.env` в контейнерах не используется, `depends_on: db:
  condition: service_healthy`), `tests` (target `test`, профиль `test`, `TEST_DATABASE_URL`
  на `db-test`, `depends_on: db-test: condition: service_healthy`).
  Commit: `build: compose services app, db and tests`
- [X] T054 [US5] Добавить в .github/workflows/ci.yml job `docker` (`needs: test`): сборка
  образов `docker build --target runtime .` и `--target test .` (research.md R16).
  Commit: `ci: docker image build job`
- [X] T055 [US5] Проверить: `docker compose up --build -d` → `curl` баланса 200;
  `docker compose run --rm tests` зелёный; если профиль `test` не активировался
  автоматически — зафиксировать `docker compose --profile test run --rm tests` для README.
  Без коммита (исправления — отдельным `fix:`/`build:` коммитом).
  *Результат (Compose v5.5.0):* после `docker compose --profile test down -v` и
  `docker compose up --build -d` — `GET /balance` для alice 200 `{"balance":0,"operations":[]}`,
  `POST /topup` 200 `credited: true`, затем баланс 100. `docker compose run --rm tests` сам
  поднимает `db-test` (профиль активируется) — 155 passed; с `--profile test` — так же.
  Замечено: `docker compose down -v` без `--profile test` не останавливает `db-test`
  (quickstart → «Сброс» исправлен). По `/code-review` PR #8: healthcheck Postgres — по TCP
  (сокетный `pg_isready` принимал за готовый временный сервер initdb), у `app` —
  healthcheck по HTTP (`up --wait` ждёт готовности API), ENTRYPOINT — абсолютный путь.

**Checkpoint**: полный прогон зелёный (локально и в контейнере), pre-commit проходит.

---

## Phase 8: Логирование и request_id (NFR-001…NFR-005, конституция XII)

**Goal**: JSON-логи через очередь, `X-Request-ID` в каждом ответе, бизнес-события.

**Independent Test**: запрос с `X-Request-ID: abc` → тот же заголовок в ответе, все записи
лога запроса содержат `request_id: abc`; 402/409 — warning/info, 500 — error с traceback.

- [X] T056 [P] Юнит-тесты JSON-форматтера в tests/unit/test_log.py: одна строка — валидный
  JSON с `ts`, `level`, `logger`, `message`, `request_id`, полями из `extra`; при исключении
  — поле `exc` с traceback (research.md R9).
  Commit: `test: JSON log formatter output`
- [X] T057 Реализовать JSON-форматтер в src/app/log.py.
  Commit: `feat: JSON log formatter`
- [X] T058 Юнит-тесты в tests/unit/test_log.py: record factory добавляет `request_id` из
  ContextVar в каждую запись (и значение по умолчанию вне запроса); `configure_logging` с
  потоком `io.StringIO` — запись проходит через `QueueHandler` → `QueueListener`, после
  `stop()` в потоке JSON-строка, traceback не склеен в `message`.
  Commit: `test: non-blocking logging pipeline with request_id`
- [X] T059 Реализовать в src/app/log.py ContextVar `request_id`, record factory, подкласс
  `QueueHandler` с `prepare()` без изменений записи, `configure_logging()` → `QueueListener`;
  уровень — `Settings.log_level` (поле уже есть, T076); запуск/остановка listener в lifespan src/app/main.py. В
  интеграционных тестах listener не нужен и не запускается (`ASGITransport` не вызывает
  lifespan; `caplog` перехватывает записи до очереди, research.md R9).
  Commit: `feat: non-blocking JSON logging with request_id context`
- [X] T060 Интеграционные тесты в tests/integration/test_request_id.py: входящий
  `X-Request-ID` возвращается без изменений; без заголовка — сгенерированный; заголовок есть
  в 200, 402, 422 и 500 (тестовый роут, бросающий исключение, добавляется к приложению в
  тесте); 500 логируется `error` с traceback; `request.finished`: 2xx — info, доменные 4xx —
  уровень из маппинга (402 → info, 409 → warning), 422 — warning; на доменный 4xx нет
  отдельной записи от exception handler (SC-008, NFR-004, research.md R9).
  Commit: `test: X-Request-ID on every response and request.finished log levels`
- [X] T061 Реализовать ASGI `RequestIdMiddleware` в src/app/middleware.py (не
  `BaseHTTPMiddleware`): ContextVar, заголовок ответа, `request.finished`, перехват
  необработанного исключения → лог error + 500 `internal_error` с заголовком; уровень
  `request.finished` для доменного 4xx — из маппинга src/app/errors.py (exception handler
  передаёт его через ContextVar); подключить в src/app/main.py.
  Commit: `feat: request id middleware with request.finished logging`
- [X] T062 Интеграционные тесты в tests/integration/test_events.py (`caplog`): все записи
  одного запроса содержат его `request_id`; события `generation.charged`,
  `credits.refunded`, `generation.complete_conflict` пишутся с идентификаторами из NFR-003
  (SC-007).
  *Расширено (принцип I):* тесты на **все 10** событий NFR-003 — имя, уровень, поля из
  таблицы NFR-003 и `request_id` вызвавшего запроса, ровно одна запись на событие; иначе
  7 событий из T063 были бы кодом без падающего теста. Уровни: применённая операция и
  безвредный повтор — info; отказ — уровень его HTTP-маппинга (402 info, 409 warning).
  Commit: `test: business events logged with request and entity ids`
- [X] T063 Логировать все 10 событий NFR-003 в src/app/services.py: `topup.credited`,
  `topup.duplicate`, `topup.conflict`, `generation.charged`,
  `generation.insufficient_credits`, `generation.done`, `generation.failed`,
  `credits.refunded`, `generation.complete_noop`, `generation.complete_conflict` — с полями
  из таблицы NFR-003 через `extra`.
  Commit: `feat: structured business event logging`
  *При реализации фазы 8:* `configure_logging(level, stream=None)` — контекстный менеджер
  (запуск listener, перенаправление логгеров uvicorn в тот же JSON-конвейер, полное
  восстановление при выходе); lifespan оборачивает в него работу приложения. Доп. пара
  `test: lifespan passes the middleware stack and a handled 5xx logs as error` — тесты на
  пропуск ASGI lifespan через middleware и уровень error для 5xx без исключения. Тест
  `test: empty X-Request-ID is replaced by a generated id` зелёный сразу (фиксирует
  поведение `or uuid4().hex`).
  По живому прогону в `docker compose`: логгер `uvicorn.access` не перенаправляется (иначе
  он включался обратно вопреки `--no-access-log`), `color_message` uvicorn не пишется в JSON,
  healthcheck `app` — раз в секунду на старте и раз в 10 с после (каждая проверка — строка
  `request.finished`). Известное ограничение: первые две строки uvicorn («Started server
  process», «Waiting for application startup») — текст, до запуска lifespan.
  По `/code-review` PR #9 (пары `test:` → `fix:`): поля `extra` не перетирают `ts`/`level`/
  `logger`/`message`/`request_id`; `LOG_LEVEL` стоит и на `QueueHandler` (фильтрует логгеры
  со своим уровнем, как `uvicorn.error`); сообщение рендерится в потоке вызова (`prepare()`
  копирует запись, `msg` готов, `args=None`); запрос без `http.response.start` — `warning`
  со `status: null`, без падения; `X-Request-ID` принимается только `[A-Za-z0-9._-]{1,128}`
  (контракт, NFR-002, R9 обновлены). Не исправлено: события пишутся до коммита (R9,
  известное ограничение).

**Checkpoint**: полный прогон зелёный, pre-commit проходит.

---

## Phase 9: Демо-данные (FR-021…FR-026)

**Goal**: идемпотентный атомарный сид alice/bob/carol при старте `app`.

**Independent Test**: двойной и параллельный запуск сида против `db-test` не меняет
балансы (100/10/25), количество задач и журнал.

- [X] T064 Интеграционные тесты в tests/integration/test_seed.py: `seed(session)` в одной
  транзакции → балансы 100/10/25, у carol по одной задаче `pending`/`done`/`failed`, в
  журнале carol 5 операций; второй запуск → балансы, число задач и журнал те же; два
  одновременных запуска в разных сессиях (`asyncio.gather`) → то же; `run()` (точка входа
  без `asyncio.run`) с `DATABASE_URL` тестовой БД отрабатывает (SC-009); атомарность —
  `seed(session)` внутри `session.begin()`, затем исключение в том же блоке → в `users`,
  `payments`, `generations`, `ledger` 0 строк (seed и сервисы не коммитят сами, FR-026).
  Commit: `test: demo seed creates data once, atomically and idempotently`
- [X] T065 Реализовать src/app/seed.py: `seed(session)` — первым оператором
  `pg_advisory_xact_lock`, пополнения `demo-alice-1`/`demo-bob-1`/`demo-carol-1` через
  `services.topup`, задачи carol только при `credited=True` (три генерации, вторая
  `ok=true`, третья `ok=false`); `async def run()` — `Settings()` первым делом (конституция
  XIV), логи, движок из `settings.database_url`, `session.begin()`,
  `seed`; `main()` → `asyncio.run(run())` под `if __name__ == "__main__":` (research.md R12).
  Commit: `feat: idempotent demo seed under advisory lock`
  *При реализации:* `seed(session, generation_cost)` — стоимость из `Settings` (XIV);
  `asyncio.run(run())` прямо под `if __name__`. Удаление advisory lock тесты не ловят
  (мутант: 30/30 зелёных, 8×10 одновременных сидов без ошибок) — почему и от чего лок всё
  равно защищает, записано в research.md R12. Доп. тест FR-023: сид проходит через сервисы
  (их бизнес-события в логе; повтор — только `topup.duplicate` ×3).
- [X] T066 Добавить в docker/entrypoint.sh после миграций шаг
  `if [ "$SEED_DEMO_DATA" = "true" ]; then python -m app.seed; fi` (не `&&`: явное ветвление
  читается однозначно и не зависит от тонкостей `set -e` в списках команд) и `SEED_DEMO_DATA: "true"` у сервиса `app` в docker-compose.yml
  (у `tests`/`db-test` — нет).
  Commit: `build: run demo seed on app start when SEED_DEMO_DATA is true`
  *Проверено вручную:* `docker compose down -v && docker compose up --build -d --wait` →
  `GET /balance` alice/bob/carol = 100/10/25 (операций 1/1/5); `docker compose restart app`
  → те же балансы и число операций, в логе повторного сида `topup.duplicate` ×3.
  По `/code-review` PR #10: суммы bob/carol следуют `GENERATION_COST` (пара `test:` →
  `fix:`; при 20 сид раньше падал на третьей генерации), тест `run()` не зависит от
  экспортированных переменных `Settings`, у сида `NullPool`. Оставлено осознанно: фатальный
  сбой сида и зависимость задач carol от `credited` (research.md R12); константы UUID в
  тестах — отдельные (сверка с FR-021, а не с кодом).

**Checkpoint**: полный прогон зелёный, pre-commit проходит; `docker compose up --build` →
балансы alice/bob/carol = 100/10/25.

---

## Phase 10: README (US5, FR-019)

**Goal**: проверяющий запускает и понимает решение без автора.

- [X] T067 [US5] Написать README.md: badge CI (статус workflow `ci.yml`) в начале; запуск (`docker compose up --build`), тесты (в контейнере и
  локально: `docker compose --profile test up -d --wait db-test` +
  `TEST_DATABASE_URL=… poetry run pytest -n 4`; каждый воркер — своя БД `credits_test_gwN`),
  CI (lint → typecheck → test → docker, fail fast; БД в CI поднимается тем же
  `docker compose`), демо-пользователи с балансами и примеры `curl` ко всем эндпоинтам
  (quickstart.md), письменная часть 5–10 строк (гонка двух списаний и как она закрыта
  условным `UPDATE`, `CHECK`, уникальными ключами, тестом на 50 запросов), допущения из
  spec.md → Assumptions (включая предел пополнения 1_000_000_000 и коды 409 для конфликта
  `payment_id`), что не сделано и почему (spec.md → «Вне скоупа», ограничение «событие
  пишется до коммита» из research.md R9).
  Commit: `docs: README with run instructions, demo data, concurrency notes and assumptions`
  *Проверено:* все команды README выполнены на чистом состоянии (`docker compose --profile
  test down -v`), ответы `curl` в README — реальные из этого прогона.

**Checkpoint**: pre-commit проходит; README покрывает все пункты FR-019 и конституции VI.

---

## Phase 11: Polish & Cross-Cutting Concerns

- [X] T068 Проверка с нуля по quickstart.md: `docker compose down -v && docker compose up
  --build`, все сценарии `curl`; `docker compose restart app` — данные те же (SC-009).
  Без коммита (найденные проблемы — `fix:`, сначала красный тест `test:`, если поведение
  тестируемо).
- [X] T069 Ручная проверка одновременного старта (FR-025): `docker compose down -v &&
  docker compose up -d db`, затем два одновременных `docker compose run --rm --no-deps app
  true` (entrypoint выполнит миграции и сид, затем `exec true` завершит контейнер) — оба
  завершились с кодом 0, без ошибок миграций; затем `docker compose up -d app` — балансы
  100/10/25.
  Без коммита; результат — строка в README («что проверено вручную»), коммит
  `docs: note manual concurrent startup check`.
- [X] T070 Рефакторинг по итогам (дублирование в services.py, имена, длинные функции) без
  изменения поведения, только если есть что улучшать.
  Commit (если изменения есть): `refactor: simplify services after feature completion`
- [X] T071 Финальная проверка ветки: `poetry run pytest -n 4` локально, `docker compose run
  --rm tests` и CI в GitHub Actions зелёные, покрытие ≥ 90% по ветвям, `poetry run pre-commit run --all-files` без
  `SKIP`, в истории нет `--no-verify`. Без коммита.
  *Результаты фазы 11:* T068 — все сценарии quickstart с нуля и после `restart app`
  совпали; найдено одно расхождение в quickstart (миграции не пишут в лог, а обещались
  «JSON-записи миграций») — исправлено `docs:`. T069 — два одновременных `run --no-deps app
  true` на свежей БД: оба с кодом 0, сид записал один, второй — `topup.duplicate` ×3; после
  `up -d app` 100/10/25, генераций 3, ревизия `0001`; строка в README. T070 — ветка
  «задача уже не pending» вынесена из `complete_generation` в `_answer_finished`. T071 —
  `pytest -n 4` 219 passed, покрытие 100% по строкам и ветвям; `docker compose run --rm
  tests` 219 passed; `pre-commit run --all-files` без `SKIP` зелёный, в том числе на дереве
  каждого коммита ветки `chore/final-check`.

**Checkpoint**: ветка полностью зелёная (конституция II).

---

## Phase 12: Изменения по ходу работы и отложенные поручения

**Purpose**: работа, которой не было в исходном плане: смена требований, исправления по
`/code-review` (принцип XIII) и поручения, ещё не начатые. Выполненное смерджено в `main`.

- [X] T072 [US1] `user_id` — UUID (смена требований до мерджа PR #1): spec/data-model/contract/
  quickstart/research, миграция 0001 исправлена на месте, модели, схемы, сервисы; демо-UUID
  alice/bob/carol в spec.md FR-021. Коммиты `docs: user_id is a UUID`,
  `test: user_id must be a UUID`, `feat!: user_id is a UUID` (PR #1).
- [X] T073 Исправления по первому `/code-review` PR #1: NUL в `payment_id` → 422; явный
  `pool_size=0` не заменяется дефолтом; `engine.dispose()` в lifespan (пары `test:` → `fix:`,
  PR #1).
- [X] T074 Исправления по второму `/code-review` PR #1: `%` в URL тестовой БД для alembic;
  подклассы доменных ошибок маппятся по MRO, незамапленная — `LookupError`; контракт: любая
  стандартная запись UUID на входе, канонический вид в ответе; понятная ошибка без
  `DATABASE_URL`; CI запускается на `pull_request` и `push` в `main` без дублей (PR #1).
- [X] T075 [US2] Исправления по `/code-review` PR #2: случай «слишком длинный `user_id`»;
  402-тест сверяет журнал и платежи целиком; 402/409 описаны в OpenAPI (`ErrorResponse`)
  (PR #2).
- [X] T076 Ветка `feat/settings`: вся конфигурация через `Settings` (pydantic-settings) в
  src/app/settings.py (конституция XIV, research.md R10). Коммиты по порядку:
  `docs: constitution v1.4.0 (configuration via pydantic-settings)`;
  `docs: constitution v1.4.1 (merge only after explicit owner approval)`;
  `docs: configuration via Settings in spec, plan, research and tasks`;
  `build: add pydantic-settings`;
  `chore: .env.example, ignore .env in git and Docker`;
  `test: Settings validate configuration and read env over .env` (нет `DATABASE_URL` →
  ошибка с именем; невалидный URL и не-asyncpg схема, `DB_POOL_SIZE=0`, неизвестный
  `LOG_LEVEL`, лишний ключ в `.env` и в аргументах → ошибка; чтение из `.env`; env важнее
  `.env`) → `feat: Settings with pydantic-settings`;
  `test: create_app and migrations take configuration from Settings` →
  `feat: create_app and migrations use Settings` (config.py и tests/unit/test_config.py
  удалены);
  `test: generation cost comes from Settings` → `feat: generation cost from Settings`;
  `test: topup limit comes from Settings` → `feat: topup limit from Settings`.
- [X] T077 Перенесена в US3 как требование к T041/T042: сумма возврата = `-amount` записи
  `charge` этой генерации, одним SQL, плюс тест на смену `GENERATION_COST` между списанием и
  возвратом.
- [X] T078 Ветка `ci/bump-actions`: обновить мажорные версии `actions/checkout` и
  `actions/setup-python` в .github/workflows/ci.yml до актуальных на момент выполнения
  (проверить по релизам).
  Commit: `ci: bump GitHub Actions to current major versions`
  *Сделано:* `actions/checkout` v4→v7 (последний релиз v7.0.1), `actions/setup-python`
  v5→v7 (последний релиз v7.1.0). Причина — предупреждение CI «Node.js 20 is deprecated»
  для `actions/checkout@v4` и `actions/setup-python@v5`. Проверено по релизам (единственное
  ломающее изменение — Node 24, нужен runner ≥ 2.327.1, у `ubuntu-latest` есть) и по
  запуску CI PR #6: предупреждения о Node.js 20 нет, кэш Poetry сохраняется в `lint` и
  восстанавливается в `typecheck` и `test`.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (1)** → **Foundational (2)** → **US1 (3)** → **CI** → **US2 (4)** → **US3 (5)** →
  **US4 (6)** → **US5 Docker (7)** → **Логирование (8)** → **Сид (9)** → **README (10)** →
  **Polish (11)**.
- Фазы выполняются последовательно: один исполнитель, атомарные коммиты в одной ветке.

### User Story Dependencies

- **US1**: после Foundational. Создаёт `db.py`, `main.py`, `api.py`, `services.py` и
  фикстуру `client`, на которые опираются остальные.
- **US2**: после US1 (пользователь с балансом появляется только через пополнение, FR-005).
- **US3**: после US2 (задачу создаёт `start_generation`).
- **US4**: после US1; полный сценарий теста использует US2 и US3.
- **US5**: после US1–US4 (контейнер запускает готовое приложение); README — фаза 10.
- **Логирование**: после US4 (события пишутся в существующих сервисах).
- **Сид**: после логирования (сид использует `configure_logging` и сервисы US1–US3).

### Within Each Phase

- Задача `test:` (red) → задача `feat:` (green) → опционально `refactor:`.
- Схемы и чистые функции (юнит) — до интеграционных тестов эндпоинта той же story.

### Parallel Opportunities

- Setup: последовательно (T001 создаёт каталоги, без которых не проходит mypy-хук остальных коммитов).
- Foundational: T006 параллельно с T009 (разные файлы); T007 и T010 — после своих тестов.
- US1: T014 и T016 параллельно (разные тестовые файлы); затем T015, T017.
- US3: T035 и T037 параллельно.
- US5: T051 и T052 параллельно.
- Логирование и сид: последовательно — задачи трогают одни и те же файлы
  (src/app/log.py, src/app/services.py, docker/entrypoint.sh).

Параллельность здесь — про независимость задач; коммиты всё равно делаются по одному, в
порядке ID, чтобы каждая пара `test:` → `feat:` шла подряд.

---

## Parallel Example: User Story 1

```bash
# Юнит-тесты US1 можно писать одновременно (разные файлы):
Task: "T014 Юнит-тесты compare_payment в tests/unit/test_domain.py"
Task: "T016 Юнит-тесты TopupRequest в tests/unit/test_schemas.py"
```

---

## Implementation Strategy

### MVP First (User Story 1)

1. Phase 1 Setup → Phase 2 Foundational.
2. Phase 3 US1 → **STOP and VALIDATE**: пополнение и идемпотентность работают, полный
   прогон зелёный.

### Incremental Delivery

1. US1 (пополнение) → US2 (списание) → US3 (завершение) — ядро задания и все обязательные
   тесты FR-020.
2. US4 (баланс) → US5 (Docker) — сервис готов к ручной проверке.
3. Логирование → сид → README → Polish.

---

## Notes

- **Тесты конкурентности** (20 параллельных пополнений, 50 списаний, 20 возвратов,
  противоречащие `complete`, параллельный сид) входят в `test:` коммит того поведения,
  которое они защищают: после корректной реализации они проходят сразу, отдельным красным
  коммитом их не сделать.
- **Advisory lock сида** (T065) задан спекой («Ограничения поставки»); тест параллельного
  сида проходит и без него (уникальный `payment_id` уже сериализует), поэтому lock не
  управляется отдельной парой test → feat.
- **US2 — одна пара test → feat**: успешное списание и 402 — два исхода одного условного
  `UPDATE`; разделить их на два красных шага без искусственной реализации нельзя.
- Блокировка миграций в env.py (T010) автотестом не проверяется — ручная проверка T069.
- Перед `feat:`/`build:`/`chore:`/`docs:`/`refactor:` коммитом — полный прогон и все хуки;
  `test:` — только `SKIP=mypy`, ruff обязан проходить.
