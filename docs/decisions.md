# Implementation decisions

**Thin views, all rules in services.** Views only parse input and shape output. `WalletService`,
`RechargeService`, `SessionService`/`state_machine` and `BillingService` hold every rule, so the
same code runs from the API, the management command and the tests. Only `WalletService.credit`
and `WalletService.debit` change a balance, and both refuse to run outside a transaction.

**Locks, with one lock order.** Every write runs in `transaction.atomic()` and takes
`select_for_update()` row locks: the session row first, then the wallet row. With a single order,
a billing tick and an end request for the same session queue up instead of deadlocking, and the
second one sees the first one's result.

**Idempotent recharge callbacks.** The callback locks the recharge row and applies only from
`pending`. A repeat of the same status returns `applied: false` and changes nothing; a different
status after a final one returns 409. The ledger reference `recharge:<reference>` is unique, so
even a bug could not credit the same recharge twice.

**Billing comes from timestamps, not tick counts.** Minutes due = full minutes between
`started_at` and now, minus `billed_minutes`. Each charge writes a `BillingCharge` row with
`UNIQUE(session, minute_index)` and a ledger entry `session:<id>:minute:<n>`. A repeated tick finds
nothing due; a missed tick is caught up by the next one.

**Full minutes only.** A partial last minute is free (2 min 30 s costs 2 minutes). Charging per
started minute would be a one-line change in `full_minutes_between`.

**When the money runs out.** The wallet is never debited below zero. A tick stops at the last
minute the wallet can pay for. If after charging the balance cannot cover the next minute, the
session ends immediately as `completed`, `ended_by=system`, `end_reason=insufficient_balance`,
with `billed_minutes` and `talk_seconds` saved. With ₹290 at ₹50/min, the session ends after
5 minutes with ₹40 left.

**Rate frozen at start.** `per_minute_rate` is copied from the provider when the session starts
and is never read from the provider again for that session.

**Start guard.** Starting needs balance ≥ 5 × rate (`BILLING["MIN_START_MINUTES"]`) and no other
session in progress. A partial unique index enforces the second rule in the database too.

**Database constraints as a backstop.** `CHECK(balance >= 0)`, unique recharge and ledger
references, `UNIQUE(session, minute_index)` and the in-progress index repeat the service rules.
If a race slips past the service checks, the database raises `IntegrityError`, which the API
returns as 409 instead of storing bad data.

**Explicit transition endpoints.** One `POST /sessions/{id}/<action>/` per transition, with the
allowed moves in one table in `consultations/state_machine.py`. Invalid moves return 400 with code
`invalid_transition` and a message naming the allowed source states. Wrong role → 403; not a
participant → 404, so session ids aren't leaked.

**Synchronous billing.** `POST /sessions/{id}/bill/` and `python manage.py bill_active_sessions
[--loop 60]` call the same function. Celery beat or a cron job could call it in production without
changes to the billing code.

**Dropped calls (extra).** Clients may send `POST /sessions/{id}/heartbeat/`. Once a session has
received one, a gap of more than 60 s ends it as `connection_lost`, billed only up to the last
heartbeat. Sessions whose client never sends heartbeats are not monitored, so the required flows
work without them.

**Money is `Decimal(12, 2)`** in models and serializers and goes over JSON as a string, so there are
no float rounding errors.

**Testable time.** Services take an optional `now`; tests swap `django.utils.timezone.now` for a
controllable clock, so "2 minutes of billing" runs instantly.

**SQLite vs PostgreSQL.** On SQLite, `select_for_update()` does nothing, but SQLite serialises
writes, so local development stays correct. Use PostgreSQL (`DATABASE_URL`) to get real row-level
locking under concurrency.
