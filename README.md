# Wallet-based per-minute session billing

A Django + Django REST Framework backend for paid 1:1 consultations: prepaid wallets, a mock
recharge gateway with idempotent callbacks, a session state machine and per-minute billing that
ends the session when the wallet cannot pay for the next minute.

- Interactive API docs (Swagger UI): <http://localhost:8000/api/docs/>
- ReDoc: <http://localhost:8000/api/redoc/> · OpenAPI schema: `/api/schema/` (also saved as [docs/openapi.yaml](docs/openapi.yaml))
- State diagram: [docs/state-diagram.svg](docs/state-diagram.svg) · ER diagram: [docs/er-diagram.svg](docs/er-diagram.svg) · both with notes: [docs/diagrams.md](docs/diagrams.md)
- Key implementation decisions (one page): [docs/decisions.md](docs/decisions.md)
- Architecture diagram: [docs/architecture-diagram.svg](docs/architecture-diagram.svg) · all three diagrams plus implementation notes in one PDF: [docs/design-and-implementation.pdf](docs/design-and-implementation.pdf)

![Session state machine](docs/state-diagram.svg)

## Assignment focus areas

Where each focus area of the assignment is implemented, and the tests that check it.

### 1. Structured, scalable architecture (Django + DRF)

- **Three apps with clear boundaries:** `accounts` (users, roles, provider pricing), `wallet` (money) and `consultations` (sessions and billing).
- **Thin views over services.** Views only validate input and shape output. Every rule lives in a service: [wallet/services.py](wallet/services.py), [consultations/services.py](consultations/services.py), [consultations/billing.py](consultations/billing.py) and [consultations/state_machine.py](consultations/state_machine.py). The API, the admin and the billing command all call the same code.
- **One error format** from [config/exceptions.py](config/exceptions.py), and OpenAPI docs generated from the code.
- **Ready to scale out:**
  - every write runs in a transaction with row locks taken in one fixed order (session, then wallet)
  - database constraints back up each money rule
  - configuration comes from environment variables
  - it runs on PostgreSQL by changing `DATABASE_URL`
  - billing is one function, called by the API, the admin and the APScheduler billing scheduler alike

### 2. Wallet management, recharge and transaction handling

- **Wallets and ledger:** each user gets a wallet automatically, and every balance change writes a `LedgerEntry` with the balance afterwards ([wallet/models.py](wallet/models.py)).
- **One code path for money:** only `WalletService.credit` / `debit` change a balance, and both refuse to run outside a transaction.
- **Mock recharge:** initiate (`pending`), then a gateway callback marks it `success` or `failed`, authenticated by `X-Webhook-Secret`. A duplicate callback is a no-op (`applied: false`), and a unique ledger reference blocks a second credit.
- **Tests:** `test_duplicate_success_callback_credits_once`, `test_failed_callback_credits_nothing_and_cannot_flip_to_success`, `test_callback_needs_the_webhook_secret`, `test_debit_beyond_balance_is_refused`, `test_database_rejects_negative_balance`.

### 3. Session lifecycle through defined state transitions

- **One table of allowed moves** in [consultations/state_machine.py](consultations/state_machine.py): `unassigned → assigned → accepted_by_provider → in_progress → completed`, plus provider `reject` (back to `unassigned`) and `cancel` before start.
- **Invalid moves** return **400** `invalid_transition`, naming the states the move is allowed from. A wrong role returns 403; a session you're not part of returns 404.
- **One in-progress session per user,** checked in the service and enforced by a partial unique index.
- **Tests:** `test_end_before_start_returns_400`, `test_actions_on_unassigned_session_return_400`, `test_only_one_session_in_progress_per_user`, `test_cannot_reject_once_in_progress`, `test_cancel_before_start_then_start_is_rejected`.

### 4. Accurate per-minute billing with safeguards against duplicate deductions

- **Minutes come from timestamps,** not tick counts: minutes due = full minutes since `started_at` minus `billed_minutes`. A late call catches up and a repeated call charges nothing.
- **Three layers stop a double charge:**
  1. the session row lock
  2. `UNIQUE(session, minute_index)` on `BillingCharge`
  3. a unique ledger reference `session:<id>:minute:<n>`
- **The rate is frozen at start,** so later price changes don't affect a running session. Money is `Decimal(12, 2)`, never float.
- **Tests:** `test_happy_path_bills_two_minutes`, `test_billing_same_minute_twice_charges_once`, `test_missed_ticks_are_caught_up_in_one_call`, `test_rate_is_frozen_once_started`, `test_database_rejects_second_charge_for_same_minute`.

### 5. Insufficient balance and automatic session termination

- **Guards before money is spent:** sending a request needs 2 × the rate, and starting needs 5 × the rate.
- **During a session:**
  - a minute is charged only if the wallet can pay for it
  - when the next minute can't be covered, the session ends as `completed`, `ended_by=system`, `end_reason=insufficient_balance`, with billed minutes and talk time saved
  - the wallet never goes negative (service check plus `CHECK(balance >= 0)`)
- **It happens on its own:** the [billing scheduler](#automatic-billing-apscheduler) bills each running session just after every full minute, so the session ends at the minute the money runs out, with no client polling.
- **Tests:** `test_start_rejected_below_5x_rate`, `test_request_needs_two_minutes_of_balance`, `test_session_ends_when_next_minute_unaffordable`, `test_late_tick_stops_at_last_affordable_minute`, `test_job_ends_the_session_when_money_runs_out_and_removes_itself`.

### 6. Automated tests for functionality and edge cases

- **123 pytest tests**, about 10 seconds, using a controllable clock instead of sleeping:
  - [tests/test_required.py](tests/test_required.py): the six required scenarios
  - [tests/test_rules.py](tests/test_rules.py): roles, edge cases, rejections, profiles, heartbeats, admin, and the database constraints
  - [tests/test_scheduler.py](tests/test_scheduler.py): the billing scheduler: jobs follow session events, bill once per minute, end the session when money runs out, and recover after a restart
- **[scripts/smoke_flow.ps1](scripts/smoke_flow.ps1)** runs the whole flow against a live server (31 checks).

## Submission checklist

| Deliverable | Where |
|---|---|
| Git repository with the implementation | This repository |
| README with setup instructions | This file: [Setup](#setup), [Run the tests](#run-the-tests), [Try it in Swagger UI](#try-it-in-swagger-ui) |
| Automated test cases | [tests/](tests/), run with `pytest` |
| State diagram or ER diagram | Both: [docs/state-diagram.svg](docs/state-diagram.svg), [docs/er-diagram.svg](docs/er-diagram.svg), explained in [docs/diagrams.md](docs/diagrams.md) |
| Brief note on key implementation decisions | [docs/decisions.md](docs/decisions.md): 12 decisions plus trade-offs, one page |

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
| `BILLING_SCHEDULER` | `auto` | Automatic billing: `auto` runs it inside `runserver`, `on` inside any server process (e.g. gunicorn), `off` disables it |
| `BILLING_SCHEDULER_SYNC_SECONDS` | `15` | How often the scheduler re-checks the database for running sessions |


## Run the tests

```bash
pytest
```

123 tests run in about 10 seconds. The six required scenarios are in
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
rate, the request and start balance guards, rejections, profiles, cancellation, heartbeats,
webhook auth, the admin and the database constraints.

To check a running server end to end (it creates its own users and takes about 70 seconds, because
billing waits for a real minute):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\smoke_flow.ps1
```

## Try it in Swagger UI

1. `POST /api/auth/register/` twice: a USER (`alice`, `alice@example.com`) and a PROVIDER
   (`dr_rao`, `rao@example.com`, `per_minute_rate: "50.00"`). Email is required and unique.
2. `POST /api/auth/token/` as alice, with `{"email": "alice@example.com", "password": ...}` or
   `{"username": "alice", "password": ...}`. Copy `access`, press **Authorize** and paste it.
3. `POST /api/wallet/recharges/` with `{"amount": "500.00"}` and copy the `reference`.
4. `POST /api/wallet/recharges/callback/` with that reference and `"status": "success"`
   (header `X-Webhook-Secret: dev-webhook-secret`). Send it again: `applied` is `false`.
5. `POST /api/sessions/` with `{"provider_id": <dr_rao's id>, "note": "Hi, I'm Alice ..."}`
   (see `GET /api/providers/`). The wallet must already hold at least 2 × the rate.
6. Authorize as dr_rao. `GET /api/sessions/?status=assigned` is the inbox, and
   `GET /api/users/{alice's id}/profile/` shows who is asking. Then `POST /api/sessions/{id}/accept/`,
   or `POST /api/sessions/{id}/reject/` with a `reason` and `suggested_start_at`.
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

## Automatic billing (APScheduler)

`python manage.py runserver` also starts a billing scheduler
([consultations/scheduler.py](consultations/scheduler.py)), so running sessions are charged and
ended without anyone calling `/bill/`. It is driven by session events:

| Event | What the scheduler does |
|---|---|
| A session starts (`in_progress`) | Adds a job for it that bills just after each full minute: `started_at` + 1:01, 2:01, 3:01, ... |
| Each job run | Calls `BillingService.bill()`, the same code as `POST /bill/`. When the wallet can't cover the next minute, the session ends (`ended_by=system`, `insufficient_balance`) at that minute mark |
| A session completes or is cancelled | Removes its job |
| Every 15 s (sync) | Adds jobs for running sessions that have none (changed by another process, or after a restart), bills minutes missed meanwhile, and removes stale jobs |

The events come from a `post_save` signal on the session, after the transaction commits
([consultations/signals.py](consultations/signals.py)), so they fire whatever made the change:
the API, the admin or a billing run. Billing stays idempotent, so a scheduler run that coincides
with a `/bill/` or `/end/` call never charges a minute twice.

The server console shows what it does:

```
INFO consultations.scheduler: Session 1: billing job scheduled (every minute after 2026-12-12T13:52:10+00:00).
INFO consultations.scheduler: Session 1: charged minute(s) [1] at 50.00, wallet now 450.00.
INFO consultations.scheduler: Session 1: ended by the system (insufficient_balance).
INFO consultations.scheduler: Session 1: billing job removed.
```

Other ways to run it:

```bash
python manage.py run_scheduler                    # its own process; set BILLING_SCHEDULER=off on the web servers
python manage.py bill_active_sessions [--loop 60] # one-off or looping sweep, e.g. from cron
```

With several web processes, prefer one `run_scheduler` process (`BILLING_SCHEDULER=off` on the
web servers). Running more than one scheduler is still safe, because billing is idempotent, but it
does the work twice.

## API

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/api/auth/register/` | anyone | Create USER or PROVIDER with email (+ wallet) |
| POST | `/api/auth/token/`, `/token/refresh/` | anyone | JWT login with username or email |
| GET | `/api/auth/me/` | signed in | Current account |
| GET | `/api/providers/` | signed in | Providers and rates |
| GET, PATCH | `/api/providers/me/` | PROVIDER | View / change own per-minute rate (new sessions only) |
| GET | `/api/providers/{id}/profile/` | signed in | Provider's name, email, rate, sessions completed |
| GET | `/api/users/{id}/profile/` | PROVIDER | Name, email, sessions taken of a user who requested you |
| GET | `/api/wallet/` | signed in | Balance + recent ledger |
| GET, POST | `/api/wallet/recharges/` | USER | List / initiate recharge (pending) |
| POST | `/api/wallet/recharges/callback/` | mock gateway | Complete recharge, credits once |
| GET, POST | `/api/sessions/` | participants / USER | List (`?status=assigned` = provider inbox) / create with intro `note` (≤ 500); needs balance ≥ 2 × rate |
| GET | `/api/sessions/{id}/` | participants | Details |
| POST | `/api/sessions/{id}/assign/` | session user | unassigned → assigned (balance ≥ 2 × rate) |
| POST | `/api/sessions/{id}/accept/` | assigned provider | assigned → accepted_by_provider |
| POST | `/api/sessions/{id}/reject/` | assigned provider | → unassigned, with reason and optional suggested time |
| POST | `/api/sessions/{id}/start/` | session user | → in_progress (balance ≥ 5 × rate) |
| POST | `/api/sessions/{id}/bill/` | participants | Charge due full minutes |
| POST | `/api/sessions/{id}/heartbeat/` | participants | Optional connection keep-alive |
| POST | `/api/sessions/{id}/end/` | participants | Bill, then → completed |
| POST | `/api/sessions/{id}/cancel/` | participants | → cancelled (before start) |

Errors always have the shape `{"error": {"code": "...", "message": "..."}}`.

## Project layout

```
config/          settings, urls, error handler, shared OpenAPI pieces
accounts/        User (role), ProviderProfile, email/username login backend, permissions,
                 register / login / me / provider rate
wallet/          Wallet, LedgerEntry, RechargeTransaction; WalletService, RechargeService
consultations/   ConsultationSession, SessionRejection, BillingCharge; state_machine, billing,
                 services, views, profiles, scheduler (APScheduler) + signals
                 management/commands/run_scheduler.py, bill_active_sessions.py
tests/           required scenarios + rule tests
scripts/         smoke_flow.ps1 (end-to-end check against a running server)
docs/            state-diagram.svg, er-diagram.svg, diagrams.md, decisions.md, openapi.yaml
```

## Use of AI tools

This project was built with help from Claude (Anthropic) via Claude Code, which was used to draft
the architecture, code, tests and documentation. I reviewed the code, ran the test suite and can
explain each design decision.
