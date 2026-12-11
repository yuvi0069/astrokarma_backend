# Wallet-based per-minute session billing

A Django + Django REST Framework backend for paid 1:1 consultations: prepaid wallets, a mock
recharge gateway with idempotent callbacks, a session state machine and per-minute billing that
ends the session when the wallet cannot pay for the next minute.

- Interactive API docs (Swagger UI): <http://localhost:8000/api/docs/>
- ReDoc: <http://localhost:8000/api/redoc/> · OpenAPI schema: `/api/schema/` (also saved as [docs/openapi.yaml](docs/openapi.yaml))
- Diagrams (state machine, ER, request path): [docs/diagrams.md](docs/diagrams.md)
- Implementation decisions: [docs/decisions.md](docs/decisions.md)

## Setup

Python 3.12+.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open <http://localhost:8000/> (it redirects to Swagger UI).

SQLite is used by default. For PostgreSQL:

```bash
pip install "psycopg[binary]"
export DATABASE_URL=postgres://user:password@localhost:5432/wallet_billing
python manage.py migrate
```

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///db.sqlite3` | Database |
| `DJANGO_SECRET_KEY` | dev key | Set in any shared environment |
| `DJANGO_DEBUG` | `1` | `0` in production |
| `RECHARGE_WEBHOOK_SECRET` | `dev-webhook-secret` | Header value the mock gateway must send |


## Run the tests

```bash
pytest
```

61 tests run in a few seconds. The six required scenarios are in
[tests/test_required.py](tests/test_required.py):

| Scenario | Test |
|---|---|
| Insufficient balance | `test_start_rejected_below_5x_rate` |
| Happy path | `test_happy_path_bills_two_minutes` |
| Balance runs out | `test_session_ends_when_next_minute_unaffordable`, `test_late_tick_stops_at_last_affordable_minute` |
| Invalid state transition | `test_end_before_start_returns_400` |
| Duplicate recharge callback | `test_duplicate_success_callback_credits_once` |
| Duplicate billing | `test_billing_same_minute_twice_charges_once` |

[tests/test_rules.py](tests/test_rules.py) covers roles, the one-active-session rule, the frozen
rate, cancellation, heartbeats, webhook auth and the database constraints.

## Try it in Swagger UI

1. `POST /api/auth/register/` twice: a USER (`alice`, `alice@example.com`) and a PROVIDER
   (`dr_rao`, `rao@example.com`, `per_minute_rate: "50.00"`). Email is required and unique.
2. `POST /api/auth/token/` as alice, with `{"email": "alice@example.com", "password": ...}` or
   `{"username": "alice", "password": ...}`. Copy `access`, press **Authorize** and paste it.
3. `POST /api/wallet/recharges/` with `{"amount": "500.00"}` and copy the `reference`.
4. `POST /api/wallet/recharges/callback/` with that reference and `"status": "success"`
   (header `X-Webhook-Secret: dev-webhook-secret`). Send it again: `applied` is `false`.
5. `POST /api/sessions/` with `{"provider_id": <dr_rao's id>}` (see `GET /api/providers/`).
6. Authorize as dr_rao and `POST /api/sessions/{id}/accept/`.
7. Back as alice: `POST /api/sessions/{id}/start/`.
8. Wait a minute or two, then `POST /api/sessions/{id}/bill/`. Call it again to see that nothing is charged twice.
9. `POST /api/sessions/{id}/end/`, then `GET /api/wallet/`.

## Admin portal

```bash
python manage.py createsuperuser
```

Then log in at <http://localhost:8000/admin/>. You can view users (with role, rate and balance),
wallets with their ledger, recharges and sessions with their per-minute charges. Balances and
ledger rows are read-only, because money only moves through recharges and billing. Two actions help
when testing by hand:

- **Recharges → "Mock gateway: mark as success"** runs the same code as the callback, so it credits
  the wallet only once.
- **Sessions → "Bill due minutes now"** runs a billing tick.

The admin uses Django's session login; the API stays JWT-only.

To bill all running sessions automatically while you test:

```bash
python manage.py bill_active_sessions --loop 60
```

## API

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/api/auth/register/` | anyone | Create USER or PROVIDER with email (+ wallet) |
| POST | `/api/auth/token/`, `/token/refresh/` | anyone | JWT login with username or email |
| GET | `/api/auth/me/` | signed in | Current account |
| GET | `/api/providers/` | signed in | Providers and rates |
| GET | `/api/wallet/` | signed in | Balance + recent ledger |
| GET, POST | `/api/wallet/recharges/` | USER | List / initiate recharge (pending) |
| POST | `/api/wallet/recharges/callback/` | mock gateway | Complete recharge, credits once |
| GET, POST | `/api/sessions/` | participants / USER | List / create |
| GET | `/api/sessions/{id}/` | participants | Details |
| POST | `/api/sessions/{id}/assign/` | session user | unassigned → assigned |
| POST | `/api/sessions/{id}/accept/` | assigned provider | assigned → accepted_by_provider |
| POST | `/api/sessions/{id}/start/` | session user | → in_progress (balance ≥ 5 × rate) |
| POST | `/api/sessions/{id}/bill/` | participants | Charge due full minutes |
| POST | `/api/sessions/{id}/heartbeat/` | participants | Optional connection keep-alive |
| POST | `/api/sessions/{id}/end/` | participants | Bill, then → completed |
| POST | `/api/sessions/{id}/cancel/` | participants | → cancelled (before start) |

Errors always have the shape `{"error": {"code": "...", "message": "..."}}`.

## Project layout

```
config/          settings, urls, error handler, shared OpenAPI pieces
accounts/        User (role), ProviderProfile, permissions, register/me/providers
wallet/          Wallet, LedgerEntry, RechargeTransaction; WalletService, RechargeService
consultations/   ConsultationSession, BillingCharge; state_machine, billing, services, views
                 management/commands/bill_active_sessions.py
tests/           required scenarios + rule tests
docs/            diagrams, decisions, openapi.yaml
```

## Use of AI tools

This project was built with help from Claude (Anthropic) via Claude Code, which was used to draft
the architecture, code, tests and documentation. I reviewed the code, ran the test suite and can
explain each design decision.
