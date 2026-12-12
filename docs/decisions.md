# Key implementation decisions

The rules that move money live in one place, and the database enforces each one a second time.
Duplicate requests, retries and late billing calls can therefore never double-charge a user or
push a wallet below zero.

## Architecture

1. **Thin views, rules in services.** Views only validate input and format output. All rules live
   in four services: `WalletService` / `RechargeService`, the session state machine, and
   `BillingService`. The API, the admin and the billing command all call the same code.

2. **One code path for money.** Only `WalletService.credit()` and `debit()` change a balance. They
   refuse to run outside a database transaction, and every change writes a ledger entry with the
   balance afterwards, so any balance can be explained line by line.

## Money safety

3. **Row locks in a fixed order.** Every write takes `select_for_update()` locks: the session row
   first, then the wallet row. Two simultaneous requests for the same session wait in line instead
   of deadlocking or both succeeding.

4. **Idempotent recharge callbacks.** A callback applies only to a `pending` recharge. A repeat
   returns `applied: false` and changes nothing; a conflicting status returns 409.

5. **Billing comes from timestamps, not call counts.** Minutes due = full minutes since
   `started_at` minus `billed_minutes`. A late call catches up and a repeated call charges nothing.
   Three layers stop a double charge:
   - the session lock
   - `UNIQUE(session, minute_index)` on `billing_charge`
   - a unique ledger reference for each minute

6. **Database constraints as a backstop.** These repeat the service rules:
   - `CHECK(balance >= 0)`
   - unique recharge and ledger references
   - one charge per minute
   - one `in_progress` session per user

   If a race ever slips past a service check, the database rejects it (409) rather than storing
   bad data. Money is `Decimal(12, 2)`, never float.

## Session rules

7. **One transition table.** `consultations/state_machine.py` lists every allowed
   `(state, action)` pair. Anything else returns **400** `invalid_transition`, naming the states the
   action is allowed from. A wrong role gets 403; a session you're not part of gets 404.

8. **Balance guards and a frozen rate.**
   - Sending a request needs 2 × the provider's current rate.
   - Starting needs 5 × the rate, as the brief requires.
   - At start the rate is copied onto the session, so a later price change never affects a
     running session.

9. **Running out of money.** A minute is charged only if the wallet can pay for it. When the next
   minute can't be covered, the session ends as `completed` with `ended_by=system` and
   `end_reason=insufficient_balance`, and the billed minutes and talk time are saved. With ₹290 at
   ₹50/min, the session ends after 5 minutes with ₹40 left.

10. **Rejection returns the session to `unassigned`.** It doesn't go to a separate dead-end state.
    The provider's reason and suggested time are kept in `session_rejection`, so the user can
    re-request.

## Operations and testing

11. **Event-driven billing scheduler on top of synchronous billing.** Billing is one synchronous
    function, `BillingService.bill()`. An APScheduler job calls it for each running session just
    after every full minute. A `post_save` signal adds the job when the session starts and removes
    it when the session ends, so it stops on time with no client polling. A 15-second sync job picks
    up sessions it missed and survives restarts. `/bill/`, `/end/`, the admin and
    `bill_active_sessions` call the same function, and idempotency makes any overlap harmless.

12. **Testable time.** Services accept `now`, and tests replace the clock, so "two minutes of
    billing" runs instantly. 123 tests cover the six required scenarios and the edge cases.

## Trade-offs and known limits

- **Full minutes only:** a partial last minute is free. Charging per started minute is a one-line change.
- **The scheduler runs in-process and keeps jobs in memory.** It runs inside `runserver` and holds
  its jobs in memory; the sync job rebuilds them after a restart. With several web processes, run
  one `manage.py run_scheduler` instead (`BILLING_SCHEDULER=off` on the web servers). For large
  scale, a dedicated queue (Celery beat) is the natural next step, calling the same function.
- **SQLite for development.** `select_for_update()` has no effect there. Row locking under real
  concurrency needs PostgreSQL (`DATABASE_URL`), which is supported but wasn't part of the test run.
- **`requested_start_at` is for information only.** Nothing schedules or enforces it.
- **The mock gateway uses a shared secret header.** A real gateway would sign the request body
  (HMAC).
- **Extras beyond the brief:** an admin portal, a provider rate endpoint, profiles, rejection with
  a suggested time, login by email, and connection heartbeats (opt-in).
