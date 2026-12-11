# Data Model: Кредиты и генерации

PostgreSQL 16. Все суммы — `BIGINT` (принцип VII). Перечисления — `TEXT` + `CHECK`
(проще миграций, чем `ENUM`). Создаётся одной миграцией `0001_initial`.

## users

| Колонка | Тип | Ограничения |
|---------|-----|-------------|
| `id` | `UUID` | PK; внешний `user_id` от клиента (сервис не генерирует) |
| `balance` | `BIGINT` | `NOT NULL DEFAULT 0`, `CHECK (balance >= 0)` |

- Создаётся только при пополнении (`INSERT ... ON CONFLICT DO NOTHING`), FR-005.
- `balance` — материализованное значение; инвариант `balance = SUM(ledger.amount)` по
  пользователю проверяется в тестах (принцип VIII).

## payments

| Колонка | Тип | Ограничения |
|---------|-----|-------------|
| `payment_id` | `TEXT` | PK (уникальность платежа, FR-003) |
| `user_id` | `UUID` | `NOT NULL`, FK → `users.id` |
| `amount` | `BIGINT` | `NOT NULL`, `CHECK (amount > 0)` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

- Повтор с теми же `user_id`/`amount` → duplicate (200); с другими → conflict (409).

## generations

| Колонка | Тип | Ограничения |
|---------|-----|-------------|
| `id` | `UUID` | PK, `DEFAULT gen_random_uuid()` |
| `user_id` | `UUID` | `NOT NULL`, FK → `users.id` |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending'`, `CHECK (status IN ('pending','done','failed'))` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()`; обновляется в том же `UPDATE`, что и статус |

### Переходы статуса

```text
pending ──ok=true──▶ done
pending ──ok=false─▶ failed   (+ возврат суммы списания этой задачи)
done/failed ── тот же результат ──▶ без изменений (200)
done/failed ── другой результат ──▶ 409
```

Переход выполняется только условным `UPDATE ... WHERE status = 'pending' RETURNING`
(принцип XI); решение для пустого результата — чистая функция `decide_complete(status, ok)`:

| status \ ok | `true` | `false` |
|-------------|--------|---------|
| `pending` | apply → `done` | apply → `failed` + refund |
| `done` | noop | conflict |
| `failed` | conflict | noop |

## ledger (журнал операций)

| Колонка | Тип | Ограничения |
|---------|-----|-------------|
| `id` | `BIGINT` | PK, `GENERATED ALWAYS AS IDENTITY` (порядок истории) |
| `user_id` | `UUID` | `NOT NULL`, FK → `users.id` |
| `type` | `TEXT` | `NOT NULL`, `CHECK (type IN ('topup','charge','refund'))` |
| `amount` | `BIGINT` | `NOT NULL`, сумма со знаком |
| `payment_id` | `TEXT` | NULL, FK → `payments.payment_id` |
| `generation_id` | `UUID` | NULL, FK → `generations.id` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

Ограничения целостности:

- `CHECK` согласованности типа, знака и ссылки:
  - `topup`: `amount > 0`, `payment_id IS NOT NULL`, `generation_id IS NULL`;
  - `charge`: `amount < 0`, `generation_id IS NOT NULL`, `payment_id IS NULL`;
  - `refund`: `amount > 0`, `generation_id IS NOT NULL`, `payment_id IS NULL`.
- Частичные уникальные индексы — однократность операций на уровне БД (принцип IX):
  - `UNIQUE (payment_id) WHERE type = 'topup'`;
  - `UNIQUE (generation_id) WHERE type = 'charge'`;
  - `UNIQUE (generation_id) WHERE type = 'refund'`.
- Индекс `(user_id, id DESC)` — история пользователя (`GET /balance`).
- Только `INSERT`; `UPDATE`/`DELETE` в коде нет.

## Связи

```text
users 1──* payments
users 1──* generations
users 1──* ledger
payments 1──0..1 ledger(topup)
generations 1──1 ledger(charge), 1──0..1 ledger(refund)
```

## Операции и их SQL (все — в транзакции запроса, принципы VIII, XI)

| Операция | Операторы |
|----------|-----------|
| Пополнение | upsert `users` (DO NOTHING) → `INSERT payments ON CONFLICT DO NOTHING RETURNING` → [нет строки: `SELECT` платежа + `compare_payment`] / [есть: `UPDATE users SET balance = balance + N RETURNING balance` + `INSERT ledger topup`] |
| Списание | `UPDATE users SET balance = balance - :cost WHERE id = :uid AND balance >= :cost RETURNING balance` (`:cost` — `Settings.generation_cost`) → `INSERT generations RETURNING id` → `INSERT ledger charge` |
| Завершение | `UPDATE generations SET status, updated_at WHERE id AND status='pending' RETURNING user_id` → [ok=false: один оператор — CTE `INSERT ledger refund SELECT -amount FROM ledger WHERE generation_id AND type='charge' RETURNING amount` + `UPDATE users SET balance = balance + refund.amount`] / [пусто: `SELECT status` → 404 / `decide_complete`] |
| Баланс | `SELECT u.balance, l.* FROM users u LEFT JOIN ledger l ... WHERE u.id = :uid ORDER BY l.id DESC` |
| Сид | `SELECT pg_advisory_xact_lock(:key)` → пополнения → [carol credited] генерации и завершения |
