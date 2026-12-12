# Diagrams

The pictures are standalone SVG files that open in any browser or editor:
[architecture-diagram.svg](architecture-diagram.svg), [state-diagram.svg](state-diagram.svg) and [er-diagram.svg](er-diagram.svg). Under each picture is the same
diagram as Mermaid source, which GitHub also renders.

## System architecture

![System architecture](architecture-diagram.svg)

- **Layers:** client → DRF edge (JWT, roles, validation, errors) → thin views → services → database.
- **Billing scheduler:** APScheduler keeps one job per running session. A `post_save` signal adds the job when the session starts and removes it when the session ends. The job calls the same `BillingService.bill()` as `POST /bill/`.
- **Locking:** every write is a transaction that locks the session row, then the wallet row. Database constraints repeat the money rules.

<details><summary>Mermaid source</summary>

```mermaid
flowchart TB
    U[User app] & P[Provider app] & G[Mock gateway] --> E
    E["DRF edge: JWT auth, role permission, serializer, exception handler"] --> V
    V["Thin views: accounts, wallet, consultations"] --> S
    T["Billing scheduler (APScheduler): 1 job per running session"] -- "every minute" --> B
    A[Django admin] --> S
    subgraph S [Services: transaction.atomic + select_for_update]
      SM[state_machine] --- SS[SessionService]
      SS -- settle --> B[BillingService]
      B -- debits --> W[WalletService]
      R[RechargeService] -- credits --> W
    end
    SS -. "post_save: start adds job, end removes it" .-> T
    S --> DB[(PostgreSQL / SQLite)]
```

</details>

## Session state machine

![Session state machine](state-diagram.svg)

- **Happy path:** `unassigned → assigned → accepted_by_provider → in_progress → completed`.
- **Guards:** a request (assign, or create with a provider) needs a balance of 2 × the rate; start needs 5 × the rate and freezes it.
- **Reject:** the provider sends the session back to `unassigned` with a reason and an optional suggested time.
- **Cancel:** either side can cancel before start.
- **Endings:** a session ends by the user, the provider, or the system (`insufficient_balance` or `connection_lost`).
- **Billing ticks:** the APScheduler billing scheduler bills each running session just after every full minute (1:01, 2:01, ...), so a system end happens at the minute mark the money runs out. `/bill/`, `/end/` and heartbeats run the same code on demand.

<details><summary>Mermaid source</summary>

```mermaid
stateDiagram-v2
    [*] --> unassigned: create
    [*] --> assigned: create with provider_id
    unassigned --> assigned: assign (user)\nbalance >= 2 x rate
    assigned --> accepted_by_provider: accept (assigned provider)
    assigned --> unassigned: reject (provider)\nreason + suggested time
    accepted_by_provider --> unassigned: reject (provider)
    accepted_by_provider --> in_progress: start (user)\nbalance >= 5 x rate, rate frozen
    in_progress --> in_progress: billing tick every minute (scheduler, /bill/, heartbeat)
    in_progress --> completed: end (user | provider)
    in_progress --> completed: system: insufficient_balance
    in_progress --> completed: system: connection_lost
    unassigned --> cancelled: cancel
    assigned --> cancelled: cancel
    accepted_by_provider --> cancelled: cancel
    completed --> [*]
    cancelled --> [*]
```

</details>

Any other (state, action) pair returns **HTTP 400** with code `invalid_transition`.

## Entity relationships

![Data model](er-diagram.svg)

<details><summary>Mermaid source</summary>

```mermaid
erDiagram
    USER ||--o| PROVIDER_PROFILE : "has (providers)"
    USER ||--|| WALLET : owns
    WALLET ||--o{ LEDGER_ENTRY : records
    USER ||--o{ RECHARGE_TRANSACTION : initiates
    USER ||--o{ CONSULTATION_SESSION : "books (user_id)"
    USER ||--o{ CONSULTATION_SESSION : "serves (provider_id)"
    CONSULTATION_SESSION ||--o{ BILLING_CHARGE : "billed per minute"
    CONSULTATION_SESSION ||--o{ SESSION_REJECTION : "declined by"
    USER ||--o{ SESSION_REJECTION : "rejects (provider)"

    USER { bigint id PK
           string username
           string role "USER | PROVIDER" }
    PROVIDER_PROFILE { bigint user_id FK
                       decimal per_minute_rate "> 0" }
    WALLET { bigint user_id FK "unique"
             decimal balance "CHECK >= 0" }
    LEDGER_ENTRY { bigint wallet_id FK
                   string kind "credit | debit"
                   decimal amount
                   decimal balance_after
                   string reference "UNIQUE" }
    RECHARGE_TRANSACTION { bigint user_id FK
                           decimal amount
                           string reference "UNIQUE"
                           string status "pending | success | failed" }
    CONSULTATION_SESSION { bigint user_id FK
                           bigint provider_id FK
                           string status
                           datetime requested_start_at
                           string note
                           decimal per_minute_rate "frozen at start"
                           datetime started_at
                           datetime ended_at
                           datetime last_heartbeat_at
                           int billed_minutes
                           decimal amount_billed
                           int talk_seconds
                           string ended_by "user | provider | system"
                           string end_reason }
    SESSION_REJECTION { bigint session_id FK
                        bigint provider_id FK
                        string reason
                        datetime suggested_start_at }
    BILLING_CHARGE { bigint session_id FK
                     int minute_index "UNIQUE with session"
                     decimal amount }
```

</details>

`consultation_session` also has a partial unique index: one row per user where `status = 'in_progress'`.
