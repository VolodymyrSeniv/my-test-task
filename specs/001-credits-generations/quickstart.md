# Quickstart: проверка фичи

Требуется Docker с Compose v2. Контракт — [contracts/http-api.md](./contracts/http-api.md),
схема — [data-model.md](./data-model.md).

## 1. Запуск с демо-данными

```bash
docker compose up --build
```

Ожидается: `db` healthy → в логах `app` JSON-записи миграций и сида (`topup.credited` ×3,
`generation.charged` ×3, `generation.done`, `generation.failed`, `credits.refunded`) →
uvicorn слушает `:8000`.

```bash
curl -s 'localhost:8000/balance?user_id=alice'   # balance 100
curl -s 'localhost:8000/balance?user_id=bob'     # balance 10
curl -s 'localhost:8000/balance?user_id=carol'   # balance 25, 5 операций
```

## 2. Идемпотентность сида (SC-009)

```bash
docker compose restart app
curl -s 'localhost:8000/balance?user_id=carol'   # те же 25 и те же 5 операций
```

## 3. Ручные сценарии

```bash
# 402: у bob ровно на одну генерацию
curl -si -X POST localhost:8000/generations -H 'content-type: application/json' -d '{"user_id":"bob"}'   # 201
curl -si -X POST localhost:8000/generations -H 'content-type: application/json' -d '{"user_id":"bob"}'   # 402

# повторный payment_id
curl -s -X POST localhost:8000/topup -H 'content-type: application/json' \
  -d '{"user_id":"alice","payment_id":"demo-alice-1","amount":100}'      # credited: false
curl -si -X POST localhost:8000/topup -H 'content-type: application/json' \
  -d '{"user_id":"bob","payment_id":"demo-alice-1","amount":100}'        # 409

# возврат и повторный complete
GEN=$(curl -s -X POST localhost:8000/generations -H 'content-type: application/json' \
  -d '{"user_id":"alice"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
curl -s -X POST localhost:8000/generations/$GEN/complete -H 'content-type: application/json' -d '{"ok":false}'  # failed
curl -s -X POST localhost:8000/generations/$GEN/complete -H 'content-type: application/json' -d '{"ok":false}'  # failed, без 2-го возврата
curl -si -X POST localhost:8000/generations/$GEN/complete -H 'content-type: application/json' -d '{"ok":true}'  # 409

# request id
curl -si -H 'X-Request-ID: demo-123' 'localhost:8000/balance?user_id=alice' | grep -i x-request-id   # demo-123
```

## 4. Тесты в контейнере

```bash
docker compose run --rm tests
# если профиль не активировался автоматически:
docker compose --profile test run --rm tests
```

Ожидается: все unit- и integration-тесты зелёные (включая 50 параллельных списаний против
PostgreSQL), покрытие ≥ 90% по ветвям, иначе `--cov-fail-under` роняет прогон.

## 5. Тесты локально

```bash
docker compose --profile test up -d --wait db-test
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5433/credits_test poetry run pytest -n 4
```

Каждый xdist-воркер работает в своей БД (`credits_test_gw0…gw3`). Без `TEST_DATABASE_URL`
интеграционные тесты падают с явной ошибкой (не пропускаются).

## 6. Сброс

```bash
docker compose down -v
```
