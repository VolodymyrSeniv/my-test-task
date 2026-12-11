# Research: Кредиты и генерации

Стек и ключевые решения заданы заказчиком (см. plan.md → Technical Context). Здесь — решения
по оставшимся вопросам реализации. Формат: Decision / Rationale / Alternatives.

## R1. Раскладка пакета

- **Decision**: src-layout, пакет `app` в `src/app/`; в `pyproject.toml`
  `packages = [{ include = "app", from = "src" }]`. Миграции — `migrations/` в корне
  (вне пакета и вне порога покрытия).
- **Rationale**: `python -m app.seed` из спеки требует пакет `app`; mypy уже настроен на
  `files = ["src", "tests"]`.
- **Alternatives**: плоский `app/` в корне — расходится с конфигом mypy.

## R2. SQL-слой: декларативные ORM-модели как схема, запросы — одиночные SQL-операторы

- **Decision**: схема описана декларативными моделями SQLAlchemy 2.0 в `app/models.py`
  (`DeclarativeBase`, `Mapped[...]`, `mapped_column`): `User`, `Payment`, `Generation`,
  `LedgerEntry` — с теми же колонками, `CHECK`-ограничениями и частичными индексами, что в
  `migrations/versions/0001_initial.py`. Модели используются **только** для описания схемы и
  построения операторов: `update(User).where(...).values(balance=User.balance - N)
  .returning(...)`, `insert(Payment).on_conflict_do_nothing(...).returning(...)`, `select(...)`,
  исполняемых через `AsyncSession.execute`.
- **Запрещено** (принцип XI): загружать объекты моделей и менять их атрибуты в Python для
  баланса и статусов (`user.balance -= 10`, `generation.status = ...`, `session.add` + flush
  как способ изменить баланс/статус). Identity map и unit-of-work flush не участвуют в
  изменении данных.
- **Соответствие миграции**: интеграционный тест сравнивает `Base.metadata` с БД после
  миграций через `alembic.autogenerate.compare_metadata` и требует пустой diff. Alembic
  сравнивает таблицы, колонки, типы, nullability, внешние ключи и индексы (включая
  уникальные), но не `CHECK`-ограничения и не индексы по выражению (`id DESC` он пропускает с
  предупреждением) — `CHECK` покрыты tests/integration/test_schema.py.
- **Rationale**: типизированные атрибуты (`User.balance`) вместо строк и `Table.c.balance`;
  mypy проверяет имена колонок; при этом каждый запрос остаётся одним явным SQL-оператором.
- **Alternatives**: Core `Table` (исходное решение) — равнозначно по SQL, но менее читаемо и
  хуже типизируется; полноценный ORM с загрузкой объектов — нарушает принцип XI; сырой
  `text()` — теряется типизация.

## R3. Транзакции (Unit of Work)

- **Decision**: сервисные функции принимают `AsyncSession` и никогда не вызывают
  `commit`/`rollback`. В API зависимость `get_session` делает
  `async with sessionmaker() as s, s.begin(): yield s` — commit при успехе, rollback при
  исключении (доменная ошибка → rollback → exception handler → HTTP-код). В сиде —
  один `session.begin()` на весь сид.
- **Rationale**: принцип VIII (баланс + журнал атомарно) и FR-026 (атомарный сид под
  `pg_advisory_xact_lock`, который держится до конца транзакции).
- **Риск, проверяемый тестом**: commit должен завершиться **до** отправки ответа. В FastAPI
  поведение выхода из yield-зависимостей менялось между версиями (0.106, 0.118 —
  `Depends(scope=...)`). Для установленной версии фиксируем вариант, при котором выход
  зависимости выполняется до отправки ответа: в FastAPI 0.167 это `scope="function"`
  (проверено по коду: зависимости scope `"request"` закрываются после `await response(...)`).
  Доказательство — тест с падающим `AsyncSession.commit`: ответ 500 и пустые таблицы (с
  `scope` по умолчанию тест красный). Проверка «данные видны сразу после ответа» этого не
  доказывает: `httpx.ASGITransport` возвращает ответ только после завершения приложения.
- **Создание движка**: `create_app(settings: Settings | None = None)` создаёт движок и
  sessionmaker сразу (не в lifespan) и кладёт их и `settings` в `app.state`; `get_session`
  берёт sessionmaker из `request.app.state`. Без аргумента `Settings()` создаётся здесь же,
  при старте процесса (research.md R10). Модульного `app = create_app()` нет — uvicorn запускается с
  `--factory app.main:create_app`, поэтому импорт `app.main` в тестах не требует
  `DATABASE_URL`. `httpx.ASGITransport` не вызывает lifespan, поэтому от lifespan движок не
  зависит; тестовая фикстура сама вызывает `app.state.engine.dispose()`.
- **Alternatives**: commit в каждом сервисе — ломает атомарность сида и снимает advisory
  lock после первой операции; middleware-транзакция — сложнее, чем зависимость.

## R4. Пополнение (идемпотентность по payment_id)

- **Decision**, в одной транзакции:
  1. `INSERT INTO users (id, balance) VALUES (:uid, 0) ON CONFLICT (id) DO NOTHING`;
  2. `INSERT INTO payments (...) ON CONFLICT (payment_id) DO NOTHING RETURNING payment_id`;
  3. строка не вернулась → `SELECT user_id, amount FROM payments WHERE payment_id = :pid`
     → чистая функция `compare_payment(existing, request)` → `duplicate` (200, без изменений)
     или `conflict` (доменная ошибка → rollback → 409);
  4. вставлено → `UPDATE users SET balance = balance + :amount WHERE id = :uid
     RETURNING balance` + `INSERT INTO ledger (type='topup', amount=+N, payment_id)`.
- **Rationale**: уникальный ключ `payments.payment_id` сериализует одновременные повторы:
  второй `INSERT` ждёт коммита первого и получает `DO NOTHING`; в READ COMMITTED следующий
  `SELECT` уже видит закоммиченную строку. Шаг 1 нужен для FK; при 409 весь rollback
  откатывает и созданного пользователя (FR-005 соблюдён).
- **Alternatives**: «SELECT, потом INSERT» — гонка (запрещено принципом IX); ловить
  `IntegrityError` — прерывает транзакцию в PostgreSQL, нужен savepoint.

## R5. Списание за генерацию

- **Decision**: `UPDATE users SET balance = balance - 10 WHERE id = :uid AND balance >= 10
  RETURNING balance`; нет строки → `InsufficientCredits` (402, записей нет — в том числе
  для неизвестного пользователя); есть → `INSERT INTO generations (user_id, status) VALUES
  (:uid, 'pending') RETURNING id` (id — `gen_random_uuid()` по умолчанию) +
  `INSERT INTO ledger (type='charge', amount=-10, generation_id)`.
- **Rationale**: условный атомарный UPDATE — построчная блокировка, второй конкурент
  перепроверяет `WHERE` после коммита первого (принципы IX, XI). `CHECK (balance >= 0)` —
  страховка на уровне схемы.
- **Alternatives**: `SELECT ... FOR UPDATE` + проверка в Python — запрещено XI.

## R6. Завершение генерации

- **Decision**: `UPDATE generations SET status = :new WHERE id = :id AND status = 'pending'
  RETURNING user_id`. Строка вернулась: `ok=false` → `UPDATE users SET balance = balance + 10`
  + `INSERT INTO ledger (type='refund', amount=+10, generation_id)`. Пусто → `SELECT status`:
  нет задачи → 404; иначе чистая функция `decide_complete(status, ok)` → `noop` (200) или
  `conflict` (409). Для `pending` функция возвращает `apply` (используется в юнит-тестах и
  как защита от ошибочного состояния).
- **Rationale**: переход из `pending` ровно один — конкуренты ждут блокировку строки и
  получают пустой результат. Дополнительно частичный уникальный индекс
  `ledger(generation_id) WHERE type = 'refund'` делает двойной возврат невозможным на уровне БД.
- **Alternatives**: проверка статуса в Python перед UPDATE — гонка.

## R7. Баланс и история одним снимком

- **Decision**: один оператор `SELECT u.balance, l.* FROM users u LEFT JOIN ledger l ON
  l.user_id = u.id WHERE u.id = :uid ORDER BY l.id DESC`. Нет строк → баланс 0, пустой список,
  без записи (FR-017).
- **Rationale**: один оператор — один снимок в READ COMMITTED, баланс всегда согласован с
  выводимой историей; сортировка в SQL (XI). `ledger.id` — identity, монотонен по вставке.
- **Alternatives**: два запроса — возможна несогласованность без REPEATABLE READ.

## R8. Валидация входа

- **Decision**: Pydantic v2: `amount: StrictInt` с `gt=0`; верхняя граница —
  `Settings.max_topup_amount` (R10): схема модульная и не знает настроек, поэтому эндпоинт
  проверяет её сам и отвечает стандартной 422 FastAPI (`RequestValidationError`, тип
  `less_than_equal`, `loc: ["body", "amount"]`); `ok: StrictBool`;
  `user_id` — `UUID` (в теле и в query `GET /balance`; не UUID или отсутствует → 422; любая
  стандартная запись UUID принимается, в ответе — канонический вид),
  `payment_id`: 1–128 символов без NUL (PostgreSQL `TEXT` не хранит NUL; иначе INSERT дал бы
  500); `generation_id` в пути — `UUID` (иначе 422). `users.id` и все `user_id` в БД —
  `UUID`: тип проверяет и база.
- **Rationale**: без `Strict*` Pydantic в lax-режиме превращает `"10"` и `10.0` в `10`, а
  спека требует 422 для строк и дробных. Верхний предел пополнения защищает от переполнения
  `BIGINT` (допущение спеки о пределе пополнения; фиксируется в README).

## R9. Логирование

- **Decision**:
  - JSON-форматтер (stdlib) пишет `ts`, `level`, `logger`, `message`, `request_id`, все поля
    из `extra` и `exc` (traceback) при наличии.
  - Неблокирующий вывод: корневой логгер → `QueueHandler(queue.Queue(-1))`; `QueueListener`
    со `StreamHandler(stdout)` + JSON-форматтер, `respect_handler_level=True`. Подкласс
    `QueueHandler` переопределяет `prepare()` и возвращает запись как есть (очередь
    внутрипроцессная, сериализация не нужна; иначе stdlib склеивает traceback в `message`).
    Listener стартует в lifespan приложения и в `run()` сида, останавливается при выходе.
    В тестах listener не нужен и не запускается (`ASGITransport` не вызывает lifespan):
    `caplog` перехватывает записи на корневом логгере до очереди, а записи в очереди без
    listener просто не выводятся.
  - `request_id` — `ContextVar`; в каждую запись попадает через `logging.setLogRecordFactory`
    (а не через фильтр хендлера) — тогда он есть и в записях, которые видит `caplog` в тестах.
  - Middleware — чистый ASGI (не `BaseHTTPMiddleware`, у которого проблемы с contextvars):
    берёт `X-Request-ID`, если он соответствует `[A-Za-z0-9._-]{1,128}` (значение попадает в
    каждую запись лога и в ответ — длинный или произвольный текст раздувал бы логи и позволял
    подделывать строки), иначе `uuid4().hex`; ставит contextvar, добавляет заголовок в ответ,
    логирует `request.finished` (метод, путь, статус, длительность). Уровень: 2xx — info;
    доменный 4xx — уровень из маппинга ошибок (`errors.py`, contracts/http-api.md), который
    exception handler передаёт middleware через ContextVar; прочие 4xx (422, неизвестный
    маршрут) — warning. Exception handler доменных ошибок сам не логирует — у 4xx один источник
    уровня (маппинг) и одна запись `request.finished` плюс бизнес-событие из сервиса.
    Необработанное исключение middleware ловит сама, логирует `error` с traceback и
    отвечает 500 с `X-Request-ID` (стандартный `ServerErrorMiddleware` Starlette стоит снаружи
    пользовательских middleware и заголовок бы не добавил).
  - Access-лог uvicorn отключён (`--no-access-log`), его заменяет `request.finished`.
  - `configure_logging()` — контекстный менеджер: ставит `QueueHandler` на корневой логгер,
    запускает listener, перенаправляет логгеры `uvicorn*` (их собственные текстовые хендлеры
    снимаются, `propagate=True`) в тот же JSON-вывод; при выходе дожидается очереди и всё
    восстанавливает. 500 от middleware: `{"detail": "Internal Server Error", "code":
    "internal_error"}`; исключение после начала ответа логируется `error` и пробрасывается.
    Уровни бизнес-событий: применённая операция и повтор — info; отказ — уровень его
    HTTP-маппинга (`topup.conflict`, `generation.complete_conflict` — warning;
    `generation.insufficient_credits` — info).
  - Бизнес-события (NFR-003) логируются в сервисных функциях:
    `topup.credited`, `topup.duplicate`, `topup.conflict`, `generation.charged`,
    `generation.insufficient_credits`, `generation.done`, `generation.failed`,
    `credits.refunded`, `generation.complete_noop`, `generation.complete_conflict`.
- **Известное ограничение**: событие пишется до коммита; если коммит упадёт, в логе останется
  событие откатанной операции, а сразу за ним — 5xx с тем же `request_id`. Принято ради
  простоты (сервис не знает о коммите по R3).
- **Alternatives**: structlog / python-json-logger — лишние зависимости (конституция XII:
  stdlib).

## R10. Конфигурация

- **Decision** (конституция XIV): класс `Settings(BaseSettings)` в `src/app/settings.py`:
  - `database_url: PostgresDsn` со схемой только `postgresql+asyncpg` — обязательное, без
    дефолта;
  - `db_pool_size: PositiveInt = 10`;
  - `log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"` (читает
    логирование, T059);
  - `generation_cost: Credits = 10` (FR-006);
  - `max_topup_amount: Credits = 1_000_000_000` (R8);
  - `Credits` — `PositiveInt` не больше 1_000_000_000: одна операция не может переполнить
    `BIGINT` (spec → Assumptions). Это граница валидации, а не значение конфигурации.

  Ошибки валидации не показывают входные значения (`hide_input_in_errors=True`): иначе
  неверный `DATABASE_URL` попал бы в лог вместе с паролем.

  `model_config`: `env_file=".env"`, `extra="forbid"`. Приоритет источников —
  стандартный для pydantic-settings: аргументы конструктора → переменные окружения → `.env`.
  Ошибка валидации — `pydantic.ValidationError` с именем поля; имена переменных
  регистронезависимы, поэтому `database_url` в ошибке и есть имя переменной `DATABASE_URL`.
- **Где создаётся**: один раз при старте процесса — `create_app()` (uvicorn
  `--factory`), `migrations/env.py` (если вызывающий не задал `sqlalchemy.url`, как делают
  тесты), `run()` сида. Код получает значения из этого экземпляра: `GENERATION_COST` и
  `MAX_TOPUP_AMOUNT` больше не константы модулей; сервис `start_generation` принимает
  стоимость аргументом, эндпоинты берут `Settings` из `app.state`.
- **`extra="forbid"` и `TEST_DATABASE_URL`**: pydantic-settings применяет `extra` к
  аргументам конструктора и к ключам `.env`; переменные процесса, не совпадающие с полями,
  источник окружения не читает вовсе (иначе любой `PATH` был бы ошибкой). Поэтому
  `TEST_DATABASE_URL` — переменная тестовой инфраструктуры, не поле `Settings`: тесты читают
  её из `os.environ`, она передаётся в команде запуска тестов (quickstart, CI) и в `.env` не
  записывается — там она была бы лишним ключом и ошибкой. Тесты создают `Settings`
  через `tests/settings.py::make_settings` — только из аргументов конструктора и
  дефолтов: ни `.env`, ни экспортированные переменные разработчика на тесты не влияют.
- **Файлы**: `.env.example` в репозитории — все переменные с комментариями и значениями для
  локального запуска; `.env` — в `.gitignore` и `.dockerignore`. docker compose задаёт
  переменные контейнерам в `environment:` и `.env` не использует: `docker compose up`
  работает на чистом клоне.
- **`SEED_DEMO_DATA`**: переключатель шага `entrypoint.sh`, Python его не читает, поэтому
  в `Settings` не входит.
- **Rationale**: одна типизированная точка конфигурации, ошибка — при старте, а не посреди
  запроса; значения, зависящие от окружения, не спрятаны в коде.
- **Alternatives**: `os.environ` в модуле `config.py` (прежнее решение) — без проверки типов,
  `DB_POOL_SIZE=abc` падал бы не на старте с понятной ошибкой, а при создании движка;
  ленивое создание настроек при первом обращении — ошибка конфигурации всплывала бы на
  первом запросе.

## R11. Миграции и одновременный старт

- **Decision**: Alembic с async-движком (`env.py` через `connection.run_sync`), одна
  рукописная миграция `0001_initial`. В `env.py` до миграций выполняется
  `SELECT pg_advisory_xact_lock(<key>)` в той же транзакции.
- **Rationale**: FR-025 требует безопасного одновременного старта нескольких экземпляров;
  без блокировки два `alembic upgrade head` гонятся на создании таблиц и `alembic_version`.

## R12. Сид

- **Decision**: модуль `app/seed.py`: `async def seed(session)` (один `session.begin()`
  снаружи, первым оператором `pg_advisory_xact_lock(<seed key>)`), фиксированные
  `payment_id` (`demo-alice-1`, `demo-bob-1`, `demo-carol-1`); задачи `carol` создаются,
  только если `topup` вернул `credited=True`: три генерации, вторая → `ok=true`,
  третья → `ok=false` (возврат), первая остаётся `pending`. Итог: alice 100, bob 10,
  carol 45 − 30 + 10 = 25. `async def run()` — конфиг логов, движок, `session.begin()`,
  `seed`; `main()` только вызывает `asyncio.run(run())` (так `run()` тестируется без
  `asyncio.run`). `python -m app.seed` запускает `entrypoint.sh` только при
  `SEED_DEMO_DATA=true`.
- **Rationale**: FR-021…FR-026; advisory lock сериализует экземпляры, проигравший видит
  `credited=False` и ничего не делает.
- **Сигнатура**: `seed(session, generation_cost)` — стоимость берётся из `Settings` (принцип
  XIV), `run()` передаёт `settings.generation_cost`. Суммы пополнений следуют стоимости c:
  bob — c, carol — 3c + 15 (FR-021); при c = 10 итог 100/10/25, при любом c сид проходит
  (провал сида останавливает контейнер `app`). Движок сида — `NullPool` (одно соединение).
- **Сбой сида фатален** (осознанно, `set -e` в entrypoint): если `demo-*` `payment_id` уже
  заняты другими данными, `PaymentConflict` останавливает старт `app` с явной ошибкой —
  fail fast вместо молча поднятого демо без данных. Задачи carol зависят только от
  `credited` в этом запуске — корректно, потому что сид атомарен (FR-026, тест атомарности). Точка входа — `asyncio.run(run())` прямо под `if __name__ == "__main__":`
  (отдельная `main()` была бы непокрытой строкой).
- **Advisory lock и мутационная проверка (T065)**: тесты **не ловят** удаление
  `pg_advisory_xact_lock` — мутант прошёл `test_seed.py` 30 раз из 30, а отдельный прогон
  8 одновременных сидов × 10 раундов дал 100/10/25 и 3 задачи без единой ошибки. Причина:
  при текущих операциях сериализацию уже даёт PostgreSQL — первый же `INSERT … ON CONFLICT
  DO NOTHING` в `users`/`payments` второго экземпляра ждёт на уникальном индексе коммита
  первого и затем ничего не вставляет; все экземпляры идут в одном порядке, поэтому
  дедлока нет. Тест не подгоняется искусственно: наблюдаемое поведение с локом и без него
  одинаково. От чего лок защищает:
  - **явная сериализация запусков целиком** — проигравший ждёт до первого оператора и видит
    уже закоммиченный сид, а не полагается на то, что каждый следующий шаг сида упрётся в
    уникальный ключ;
  - **нет ожидания на уникальных индексах посреди сида** — без лока второй экземпляр держит
    свою транзакцию и строку `users`, блокируясь на чужих незакоммиченных вставках;
  - **нет дедлоков при другом порядке операций** — если сид изменят (другой порядок
    пользователей, шаги без уникального ключа, как генерации), два экземпляра без лока могут
    захватить строки в разном порядке; с локом второй не начинает, пока первый не закончит.

## R13. Тестовая инфраструктура

- **Decision**:
  - `tests/unit` — без БД и без моков БД: Pydantic-схемы, `decide_complete`,
    `compare_payment`, маппинг доменных ошибок в HTTP, JSON-форматтер, record factory.
  - `tests/integration` (маркер `integration`) — против `TEST_DATABASE_URL`; если
    переменная не задана, интеграционные тесты **падают** с понятной ошибкой (а не
    пропускаются), иначе порог покрытия молча проваливается или, хуже, конкурентность не
    проверяется.
  - Схема — один раз за сессию: sync session-фикстура вызывает `alembic upgrade head`
    (так тестируется и миграция; sync-фикстура, потому что `env.py` сам запускает event loop).
  - Перед каждым тестом `TRUNCATE users, payments, generations, ledger RESTART IDENTITY
    CASCADE`; после каждого — autouse-проверка инварианта `balance = SUM(ledger.amount)` по
    всем пользователям (принцип VIII, SC-004).
  - HTTP — `httpx.AsyncClient(transport=ASGITransport(app))`, где
    `app = create_app(database_url=TEST_DATABASE_URL, pool_size=60)`; параллельность —
    `asyncio.gather` (50 запросов для SC-001), поэтому пул ≥ 50.
  - pytest-asyncio: `asyncio_mode = "auto"`, loop scope `session` для фикстур и тестов
    (общий движок на сессию).
  - Покрытие: `addopts = "--cov=app --cov-branch --cov-fail-under=90 --cov-report=term-missing"`;
    исключение — только `if __name__ == "__main__":`.
    Порог включается отдельным коммитом после первого `feat:`, а не в Setup: при нуле тестов
    pytest-cov с `--cov-fail-under` возвращает код 1, а не 5 (проверено на pytest 9.2.0,
    pytest-cov 7.1.0).
  - testcontainers не используются: БД поднимает `docker compose` (`db-test`, tmpfs, порт 5433).
  - Параллельный прогон и CI — R15, R16.
- **Rationale**: принципы I, IV, X; запрет SQLite и моков БД.

## R14. Docker

- **Decision**: multi-stage `Dockerfile` на `python:3.13-slim`:
  - `builder` — Poetry, `poetry install --only main --no-root` в `/app/.venv`;
  - `builder-dev` — от `builder`, `poetry install --no-root` (с dev-группой);
  - `runtime` — чистый slim, копирует `.venv` из `builder`, `src/`, `migrations/`,
    `alembic.ini`, `docker/entrypoint.sh`; `PATH=/app/.venv/bin:$PATH`; без Poetry;
    `ENTRYPOINT ["docker/entrypoint.sh"]`, `CMD ["uvicorn", "--factory",
    "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]`.
    entrypoint: миграции → [сид] → `exec "$@"` — порядок старта из спеки сохраняется, а
    `docker compose run app <cmd>` выполняет `<cmd>` после миграций и сида;
  - `test` — от `builder-dev` (Poetry есть), копирует `src/`, `tests/`, `migrations/`;
    команда `poetry run pytest -n 4`.
  - `docker-compose.yml`: `db` (postgres:16, volume, healthcheck `pg_isready`), `app`
    (target `runtime`, порт 8000, `SEED_DEMO_DATA=true`, `depends_on: db: service_healthy`),
    `db-test` (postgres:16, tmpfs, порт 5433, healthcheck) и `tests` (target `test`,
    `TEST_DATABASE_URL` на `db-test`, `depends_on: db-test: service_healthy`) — последние два
    в профиле `test`, чтобы `docker compose up` их не поднимал.
- **Проверено при реализации (T055, Compose v5.5.0)**: `docker compose run --rm tests`
  активирует профиль `test` и для зависимости `db-test` — поднимает её и ждёт healthcheck;
  `docker compose --profile test run --rm tests` работает так же. `docker compose down -v`
  без `--profile test` не останавливает `db-test`; полный сброс —
  `docker compose --profile test down -v`.
- **Пакет `app` в образе**: в `builder` после `COPY src` выполняется
  `poetry install --only-root` — Poetry ставит пакет в `.venv` в editable-режиме (`.pth` на
  `/app/src`); `src/` во всех стадиях лежит по тому же пути, поэтому `uvicorn` и `alembic`
  находят `app` без `PYTHONPATH`.

## R15. Параллельные тесты (pytest-xdist)

- **Decision**: `pytest -n 4` локально, в контейнере `tests` и в CI. Каждый xdist-воркер
  работает в своей БД: имя из `TEST_DATABASE_URL` + `_<worker_id>` (`credits_test_gw0…gw3`).
  Фикстура `database_url` (`worker_id` из pytest-xdist; без xdist — `master`) строит URL
  чистой функцией `worker_database_url` (tests/integration/databases.py), через
  AUTOCOMMIT-соединение к базовой БД создаёт базу воркера, если её нет (`CREATE DATABASE`
  нельзя внутри транзакции), затем как раньше — `DROP SCHEMA public CASCADE` и миграции, но
  уже в базе воркера. Без xdist используется базовая БД как есть.
- **Защита**: проверка «имя оканчивается на `_test`» выполняется по базовому имени до
  суффикса — суффикс `_gw0` не должен ни ломать проверку, ни обходить её.
- **Соединения**: на воркер — пул приложения 60 (+10 overflow) и тестовый движок (~15), т.е.
  ≈ 85, на 4 воркера ≈ 340 при `max_connections` PostgreSQL по умолчанию 100. Поэтому
  `db-test` запускается с `postgres -c max_connections=500`.
- **Rationale**: прогон с 50-кратными параллельными запросами и миграциями на каждый
  воркер; изоляция по базам (а не по схемам или транзакциям) не требует изменений в коде
  приложения и не мешает тестам конкурентности, которым нужны настоящие параллельные
  транзакции.
- **Alternatives**: одна БД на всех воркеров — `TRUNCATE` одного воркера стирает данные
  другого; схема на воркера (`search_path`) — миграции и приложение пришлось бы учить схеме;
  транзакция с откатом на тест — несовместима с тестами конкурентности.

## R16. CI (GitHub Actions), fail fast

- **Decision**: `.github/workflows/ci.yml`, jobs по цепочке `needs`: `lint` (ruff check,
  ruff format --check) → `typecheck` (mypy) → `test` → `docker` (сборка образов `runtime` и
  `test`). Следующий job не стартует, если упал предыдущий.
- **БД в CI**: `docker compose --profile test up -d --wait db-test`, а не service container —
  одна и та же конфигурация (образ, tmpfs, `max_connections`, healthcheck) локально и в CI.
- **Шаг Tests**: `poetry run pytest -n 4 --maxfail=1 --cov-fail-under=0` — остановка на
  первом упавшем тесте; порог покрытия в этом шаге отключён, потому что при досрочной
  остановке покрытие заведомо неполное и ошибка порога только маскирует настоящую причину.
- **Шаг Coverage summary** (`if: always()`, между Tests и Coverage gate):
  `poetry run coverage report --format=markdown >> $GITHUB_STEP_SUMMARY` — таблица покрытия
  видна в сводке запуска и при упавших тестах.
- **Шаг Coverage gate** (сразу после Tests, тот же job): `poetry run coverage report
  --fail-under=90` по данным этого прогона (pytest-cov объединяет данные воркеров). Выполняется
  только если тесты прошли — порог конституции IV в CI проверяется на каждом push.
- **Concurrency**: `concurrency: {group: ci-${{ github.workflow }}-${{ github.ref }},
  cancel-in-progress: true}` — новый push в ту же ветку отменяет устаревший запуск.
- **Кеш**: Poetry ставится `pipx install poetry`, затем `actions/setup-python` с
  `cache: poetry` кеширует зависимости по `poetry.lock`.
- **Rationale**: быстрый отказ на дешёвых проверках; одинаковая БД в CI и локально.
- **Alternatives**: service container `postgres:16` — вторая, расходящаяся конфигурация БД;
  один job со всеми шагами — нет видимой цепочки и параллелизма раннеров.
