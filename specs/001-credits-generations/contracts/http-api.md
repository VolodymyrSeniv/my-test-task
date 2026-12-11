# HTTP API Contract

Все тела — JSON. Каждый ответ (включая ошибки) содержит заголовок `X-Request-ID`: входящий
значение возвращается как есть, иначе генерируется (NFR-002). Ошибки валидации — стандартный
формат FastAPI `422 {"detail": [...]}`. Доменные ошибки — `{"detail": "<текст>", "code": "<код>"}`.

## POST /topup

Request:

```json
{ "user_id": "alice", "payment_id": "pay-123", "amount": 100 }
```

- `user_id`: строка 1–64; `payment_id`: строка 1–128; `amount`: строго целое, `1..1_000_000_000`.

| Статус | Когда | Тело |
|--------|-------|------|
| 200 | зачислено | `{"user_id","payment_id","credited": true,"balance"}` |
| 200 | повтор того же платежа (те же `user_id`/`amount`) | `{"user_id","payment_id","credited": false,"balance"}` |
| 409 | `payment_id` уже использован с другими `user_id`/`amount` | `{"detail", "code": "payment_conflict"}` |
| 422 | невалидное тело (`amount` ≤ 0, дробное, строка, нет поля и т.д.) | FastAPI validation |

## POST /generations

Request: `{ "user_id": "alice" }`

| Статус | Когда | Тело |
|--------|-------|------|
| 201 | списано 10, задача создана | `{"id": "<uuid>","user_id","status": "pending","balance"}` |
| 402 | баланс < 10 или пользователь неизвестен | `{"detail", "code": "insufficient_credits"}` |
| 422 | невалидное тело | FastAPI validation |

## POST /generations/{id}/complete

- `id` — UUID (иначе 422). Request: `{ "ok": true }` — `ok` строго boolean.

| Статус | Когда | Тело |
|--------|-------|------|
| 200 | переход применён (`done` или `failed` + возврат) | `{"id","user_id","status"}` |
| 200 | повтор с тем же результатом — без изменений | `{"id","user_id","status"}` |
| 404 | задачи нет | `{"detail", "code": "generation_not_found"}` |
| 409 | результат противоречит финальному статусу | `{"detail", "code": "generation_conflict"}` |
| 422 | невалидный `id` или тело | FastAPI validation |

## GET /balance?user_id=alice

| Статус | Когда | Тело |
|--------|-------|------|
| 200 | всегда для валидного `user_id` (неизвестный → 0 и `[]`, без записи) | см. ниже |
| 422 | нет `user_id` | FastAPI validation |

```json
{
  "user_id": "carol",
  "balance": 25,
  "operations": [
    { "id": 5, "type": "refund", "amount": 10, "payment_id": null,
      "generation_id": "…", "created_at": "2026-12-11T10:00:04Z" },
    { "id": 4, "type": "charge", "amount": -10, "payment_id": null,
      "generation_id": "…", "created_at": "2026-12-11T10:00:03Z" },
    { "id": 1, "type": "topup", "amount": 45, "payment_id": "demo-carol-1",
      "generation_id": null, "created_at": "2026-12-11T10:00:00Z" }
  ]
}
```

`operations` — от новых к старым (`ORDER BY id DESC`), без пагинации.

## Маппинг доменных ошибок

Единственный источник уровня лога для доменных 4xx: его использует запись `request.finished`;
exception handler сам не логирует.

| Исключение | HTTP | `code` | Уровень лога |
|------------|------|--------|--------------|
| `PaymentConflict` | 409 | `payment_conflict` | warning |
| `InsufficientCredits` | 402 | `insufficient_credits` | info |
| `GenerationNotFound` | 404 | `generation_not_found` | info |
| `GenerationConflict` | 409 | `generation_conflict` | warning |
| необработанное | 500 | `internal_error` | error + traceback |
