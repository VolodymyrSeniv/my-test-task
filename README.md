[![CI](https://github.com/VolodymyrSeniv/my-test-task/actions/workflows/ci.yml/badge.svg)](https://github.com/VolodymyrSeniv/my-test-task/actions/workflows/ci.yml)

# Кредиты и генерации

HTTP-сервис на FastAPI и PostgreSQL. Через него пользователь пополняет баланс кредитов, запускает «генерацию» за 10 кредитов и смотрит баланс с историей операций. Внешний провайдер сообщает результат генерации; при неудаче кредиты возвращаются. Корректность при параллельных запросах обеспечивает база данных: условные `UPDATE`, ограничения и уникальные индексы. Каждая операция с балансом попадает в журнал `ledger` в той же транзакции.

Спецификация и решения: [specs/001-credits-generations/](specs/001-credits-generations/) (spec, plan, research, data-model, contracts, tasks).

## Запуск

Нужен Docker с Compose v2.

```bash
docker compose up --build
```

Поднимаются `db` (PostgreSQL 16) и `app` (порт 8000). При старте контейнер `app` применяет миграции (`alembic upgrade head`) и создаёт демо-данные (`SEED_DEMO_DATA=true`, только у `app`). После этого запускается uvicorn. Повторный старт ничего не дублирует: сид идемпотентен.

В фоне, с ожиданием готовности (у `app` есть healthcheck):

```bash
docker compose up --build -d --wait
```

Сброс всех данных, включая тестовую БД:

```bash
docker compose --profile test down -v
```

Без `--profile test` команда не остановит `db-test`.

## Тесты

В контейнере (`db-test` поднимается автоматически):

```bash
docker compose --profile test run --rm tests
```

Локально (Python 3.13, Poetry):

```bash
poetry install
docker compose --profile test up -d --wait db-test
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5433/credits_test poetry run pytest -n 4
```

- Интеграционные тесты идут против настоящего PostgreSQL, SQLite не используется. Без `TEST_DATABASE_URL` они падают с понятной ошибкой, а не пропускаются.
- `-n 4` включает pytest-xdist: каждый воркер работает в своей БД `credits_test_gw0…gw3`, создаёт её сам и пересоздаёт схему настоящими миграциями.
- Порог покрытия 90% по строкам и ветвям (`--cov-fail-under=90`), сейчас покрытие 100%.
- Линтеры: `poetry run pre-commit install` ставит хуки, а `poetry run pre-commit run --all-files` прогоняет ruff check, ruff format и mypy (strict) по всему проекту.

## CI

GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) запускается на pull request и на push в `main`. Jobs идут цепочкой fail fast: каждая начинается, только если предыдущая прошла.

`lint` (ruff) → `typecheck` (mypy) → `test` (pytest -n 4 + порог покрытия) → `docker` (сборка образов `runtime` и `test`)

БД для тестов в CI поднимается тем же `docker compose --profile test up -d --wait db-test`, что и локально.

## Конфигурация

Вся конфигурация задаётся классом `Settings` (pydantic-settings, [src/app/settings.py](src/app/settings.py)). Значения берутся из переменных окружения и файла `.env`, переменная окружения важнее. Ошибка в значении останавливает процесс при старте и называет переменную.

| Переменная | Обязательна | По умолчанию | Что задаёт |
|---|---|---|---|
| `DATABASE_URL` | да | — | PostgreSQL, схема `postgresql+asyncpg://` |
| `DB_POOL_SIZE` | нет | `10` | постоянных соединений в пуле, > 0; под нагрузкой SQLAlchemy открывает ещё до 10 сверх него (`max_overflow`), итого до `DB_POOL_SIZE + 10` на процесс |
| `LOG_LEVEL` | нет | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL` |
| `GENERATION_COST` | нет | `10` | стоимость генерации, 1…1 000 000 000 |
| `MAX_TOPUP_AMOUNT` | нет | `1000000000` | максимум одного пополнения, 1…1 000 000 000 |

Все переменные с комментариями перечислены в [.env.example](.env.example); `.env` в git не коммитится. В контейнерах `.env` не используется: `docker compose` задаёт переменные в `environment:`, поэтому всё работает на чистом клоне. `TEST_DATABASE_URL` читают только тесты, поэтому в `.env` её не кладут.

## Демо-данные и примеры запросов

| Пользователь | `user_id` | Баланс |
|---|---|---|
| alice | `a11ce000-0000-4000-8000-000000000001` | 100 (пополнение +100) |
| bob | `b0b00000-0000-4000-8000-000000000002` | 10 (ровно на одну генерацию) |
| carol | `ca201000-0000-4000-8000-000000000003` | 25: +45, три генерации по −10 (одна `pending`, одна `done`, одна `failed` с возвратом +10) |

```bash
ALICE=a11ce000-0000-4000-8000-000000000001
BOB=b0b00000-0000-4000-8000-000000000002
CAROL=ca201000-0000-4000-8000-000000000003
```

Ниже реальные ответы сразу после `docker compose up` на чистой базе. `id` генераций и время у вас будут другими.

### GET /balance: баланс и история (новые операции сверху)

```bash
curl -s "localhost:8000/balance?user_id=$ALICE"
```
```json
{"user_id":"a11ce000-0000-4000-8000-000000000001","balance":100,"operations":[{"id":1,"type":"topup","amount":100,"payment_id":"demo-alice-1","generation_id":null,"created_at":"2026-12-11T18:48:15.385781Z"}]}
```

```bash
curl -s "localhost:8000/balance?user_id=$CAROL"
```
```json
{"user_id":"ca201000-0000-4000-8000-000000000003","balance":25,"operations":[{"id":7,"type":"refund","amount":10,"payment_id":null,"generation_id":"d980e31c-96bf-451d-9831-0a10de96dd92","created_at":"2026-12-11T18:48:15.385781Z"},{"id":6,"type":"charge","amount":-10,"payment_id":null,"generation_id":"d980e31c-96bf-451d-9831-0a10de96dd92","created_at":"2026-12-11T18:48:15.385781Z"},{"id":5,"type":"charge","amount":-10,"payment_id":null,"generation_id":"299ae1d4-babd-4a85-b8e7-911c3b709db5","created_at":"2026-12-11T18:48:15.385781Z"},{"id":4,"type":"charge","amount":-10,"payment_id":null,"generation_id":"29bc2eca-4ecb-4c0d-bf9a-54309e47badb","created_at":"2026-12-11T18:48:15.385781Z"},{"id":3,"type":"topup","amount":45,"payment_id":"demo-carol-1","generation_id":null,"created_at":"2026-12-11T18:48:15.385781Z"}]}
```

Неизвестный пользователь получает `balance: 0` и `operations: []`, и в базу при этом ничего не записывается.

### POST /generations: запуск генерации со списанием

У bob ровно 10 кредитов: первая генерация проходит, вторая получает 402.

```bash
curl -s -X POST localhost:8000/generations -H 'content-type: application/json' -d "{\"user_id\":\"$BOB\"}"
```
```json
{"id":"41e15747-73b3-48ab-9771-3803b98d5894","user_id":"b0b00000-0000-4000-8000-000000000002","status":"pending","balance":0}
```
HTTP 201. Повторный запрос:
```json
{"detail":"not enough credits to start a generation","code":"insufficient_credits"}
```
HTTP 402.

### POST /topup: пополнение, идемпотентное по `payment_id`

```bash
curl -s -X POST localhost:8000/topup -H 'content-type: application/json' \
  -d "{\"user_id\":\"$ALICE\",\"payment_id\":\"pay-1\",\"amount\":50}"
```
```json
{"user_id":"a11ce000-0000-4000-8000-000000000001","payment_id":"pay-1","credited":true,"balance":150}
```

Тот же запрос ещё раз даёт HTTP 200 и `credited: false`: второй раз деньги не зачисляются.
```json
{"user_id":"a11ce000-0000-4000-8000-000000000001","payment_id":"pay-1","credited":false,"balance":150}
```

Тот же `payment_id` с другим пользователем или суммой даёт HTTP 409:
```bash
curl -s -X POST localhost:8000/topup -H 'content-type: application/json' \
  -d "{\"user_id\":\"$BOB\",\"payment_id\":\"pay-1\",\"amount\":50}"
```
```json
{"detail":"payment_id was already used with a different user_id or amount","code":"payment_conflict"}
```

Невалидное тело (`amount` не больше 0, дробная сумма, строка, `user_id` не UUID) даёт HTTP 422:
```json
{"detail":[{"type":"greater_than","loc":["body","amount"],"msg":"Input should be greater than 0","input":0,"ctx":{"gt":0}}]}
```

### POST /generations/{id}/complete: результат от провайдера

```bash
GEN=$(curl -s -X POST localhost:8000/generations -H 'content-type: application/json' \
  -d "{\"user_id\":\"$ALICE\"}" | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
curl -s -X POST localhost:8000/generations/$GEN/complete -H 'content-type: application/json' -d '{"ok":false}'
```
```json
{"id":"e3c65db1-e9ed-40b7-9334-8bd1f3bf608a","user_id":"a11ce000-0000-4000-8000-000000000001","status":"failed"}
```

- Ответ HTTP 200; 10 кредитов вернулись, в истории появилась операция `refund`.
- Повтор `{"ok":false}` возвращает тот же ответ (200) без второго возврата.
- Противоречащий результат `{"ok":true}` даёт HTTP 409:
  ```json
  {"detail":"generation is already failed","code":"generation_conflict"}
  ```
- Неизвестный `id` даёт HTTP 404:
  ```json
  {"detail":"no generation with this id","code":"generation_not_found"}
  ```

### X-Request-ID и логи

Каждый ответ содержит заголовок `X-Request-ID`. Если клиент прислал свой id (1–128 символов `[A-Za-z0-9._-]`), сервис возвращает его. Если id нет или он другого формата, сервис генерирует новый.

```bash
curl -si -H 'X-Request-ID: demo-123' "localhost:8000/balance?user_id=$ALICE" | grep -i x-request-id
```
```text
x-request-id: demo-123
```

Логи пишутся в stdout в JSON, одна запись на строку. В каждой записи есть `request_id`, а у бизнес-событий ещё и идентификаторы пользователя, платежа или задачи.

```bash
docker compose logs app --no-log-prefix | grep demo-123
```
```json
{"ts": "2026-12-11T18:48:18.767075+00:00", "level": "INFO", "logger": "app.request", "message": "request.finished", "request_id": "demo-123", "method": "GET", "path": "/balance", "status": 200, "duration_ms": 2.1}
```

## Гонка двух списаний и как она закрыта

Два одновременных запроса на генерацию при балансе 10 могут оба увидеть «хватает» и оба списать, если проверять баланс в Python, а потом записывать. Поэтому проверка и списание сделаны одним условным оператором `UPDATE users SET balance = balance - :cost WHERE id = :uid AND balance >= :cost RETURNING balance`. Второй запрос ждёт блокировку строки, после коммита первого заново вычисляет `WHERE`, не находит строку и получает 402. На уровне схемы стоит `CHECK (balance >= 0)`, так что отрицательный баланс невозможен даже при ошибке в коде. Частичные `UNIQUE`-индексы в `ledger` (одно списание и один возврат на задачу, одно зачисление на платёж) и `UNIQUE` на `payment_id` не дают провести одну операцию дважды. Статус задачи тоже меняется условным `UPDATE … WHERE status = 'pending'`, поэтому при 20 одновременных `ok: false` возврат один. Тест `test_concurrent_generations_never_overspend` шлёт 50 параллельных запросов при балансе на 3 генерации и проверяет: ровно 3 ответа 201, 47 ответов 402, баланс 0. После каждого интеграционного теста проверяется инвариант `balance = SUM(ledger.amount)`.

## Что проверено вручную

- **С нуля по quickstart** (`docker compose --profile test down -v`, `docker compose up --build`): все сценарии `curl` из раздела выше дают ожидаемые ответы, после `docker compose restart app` балансы и история те же (повторный сид пишет только `topup.duplicate`), ошибок в логах нет.
- **Одновременный старт двух экземпляров** (FR-025): на свежей базе (`docker compose up -d db`) два параллельных `docker compose run --rm --no-deps app true` выполнили миграции и сид и оба завершились с кодом 0. Сид записал один из них, второй увидел только повторы пополнений. После `docker compose up -d app` балансы 100/10/25, генераций 3, схема на ревизии `0001`.

## Допущения

- Авторизации нет. `user_id` присылает клиент (в теле изменяющих запросов, в query у `GET /balance`), и сервис ему доверяет. `user_id` принимается как UUID в любой стандартной записи; в ответе он всегда в каноническом виде. Невалидный UUID даёт 422.
- Пользователь появляется только при первом пополнении. До этого он считается пользователем с балансом 0: генерация отвечает 402, `GET /balance` возвращает 0 и `[]`, в базу ничего не пишется.
- Кредиты хранятся целыми числами (`BIGINT`), без перевода из денег. Одно пополнение не больше `MAX_TOPUP_AMOUNT` (по умолчанию 1 000 000 000, сумма больше даёт 422), чтобы баланс гарантированно помещался в 64-битное целое.
- Генерация стоит 10 кредитов по умолчанию; стоимость задаётся `GENERATION_COST` и через API не меняется. Возврат равен фактическому списанию этой задачи: если цену поменяли между запуском и возвратом, вернётся сумма, которую списали.
- `payment_id` уникален глобально. Повтор с теми же `user_id` и `amount` отвечает 200 без зачисления. Тот же `payment_id` с другими данными отвечает 409 `payment_conflict`: скорее всего, это ошибка интеграции, и молча её проглатывать опасно.
- `complete` вызывает только провайдер, проверки вызывающего нет. Повтор с тем же результатом отвечает текущим состоянием задачи.
- История отдаётся целиком, без пагинации и фильтров.
- Ответ 402 приходит и при обычной нехватке кредитов, и при проигранной гонке.
- У демо-данных фиксированные `user_id` и `payment_id` (`demo-alice-1` и т. д.). Сид атомарен: при сбое откатывается целиком и не оставляет частичного состояния. Если `GENERATION_COST` отличается от 10, суммы bob и carol пересчитываются от стоимости, чтобы сценарий сохранился.
- Логи пишутся в stdout; хранить, ротировать и собирать их должно окружение.

## Что не сделано и почему

- Вне скоупа задания: авторизация, очереди, реальный провайдер, отмена и таймаут зависших `pending`-задач, получение задачи по id, пагинация, ограничение частоты запросов.
- Событие пишется до коммита ([research.md R9](specs/001-credits-generations/research.md)). Бизнес-события логируются в сервисе, а транзакция коммитится позже. Если коммит упадёт, в логе останется событие откатанной операции, а за ним сразу запись 5xx с тем же `request_id`. Это принято ради простоты: сервисы не знают о коммите, иначе пришлось бы переносить логирование после него.
- Тесты сида не замечают отсутствия advisory lock ([research.md R12](specs/001-credits-generations/research.md)). Если удалить `pg_advisory_xact_lock`, тесты сида всё равно проходят, и отдельный прогон 8 одновременных запусков тоже даёт правильные балансы: сериализацию уже обеспечивает `INSERT … ON CONFLICT` на уникальных ключах. Лок оставлен как явная сериализация запусков целиком: без ожиданий на чужих незакоммиченных вставках и без риска дедлоков, если порядок операций в сиде поменяется.
- Две первые и две последние строки uvicorn выводятся текстом, а не JSON. Это «Started server process» и «Waiting for application startup» при старте, «Application shutdown complete.» и «Finished server process» при остановке. JSON-логирование живёт внутри lifespan приложения: первые строки пишутся до его старта, последние — после выхода из него.
