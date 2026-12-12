"""Django settings for the wallet billing service.

Configuration comes from environment variables with development defaults, so
`python manage.py runserver` works with no setup. Set DATABASE_URL to use
PostgreSQL, e.g. postgres://user:pass@localhost:5432/wallet_billing.
"""

import os
from datetime import timedelta
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-secret-key-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "accounts",
    "wallet",
    "consultations",
]

# Session, CSRF, auth and messages middleware serve the Django admin only.
# The API authenticates with JWT and never uses the session cookie.
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=60,
    )
}

AUTH_USER_MODEL = "accounts.User"
# Lets people log in with their username or their email, in the API and the admin.
AUTHENTICATION_BACKENDS = ["accounts.backends.EmailOrUsernameBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "config.exceptions.api_exception_handler",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=1),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Wallet & Per-Minute Session Billing API",
    "DESCRIPTION": """
Prepaid wallets, a mock recharge gateway and per-minute billing for paid 1:1 consultation sessions.

### Getting started
1. `POST /api/auth/register/`: create a **USER** and a **PROVIDER** (providers send `per_minute_rate`). Email is required and unique; `first_name` / `last_name` are optional and shown on profiles.
2. `POST /api/auth/token/`: log in with **username or email** and copy `access`.
3. Press **Authorize** and paste the token. Swagger remembers it across reloads.

### User flow
1. **Add money:** `POST /api/wallet/recharges/`, then `POST /api/wallet/recharges/callback/` (mock gateway, header `X-Webhook-Secret: dev-webhook-secret`).
2. **Pick a provider:** `GET /api/providers/` lists providers and rates; `GET /api/providers/{id}/profile/` shows one provider's name, email, rate and sessions completed.
3. **Send a request:** `POST /api/sessions/` with `provider_id`, an optional `requested_start_at`, and an optional `note`: your intro and comments, up to **500 characters**.
4. **Wait for the answer:** the session becomes `accepted_by_provider`, or goes back to `unassigned` with an entry in `rejections` (reason and suggested time). To try again, `POST /api/sessions/{id}/assign/`.
5. **Start** once accepted, then **bill** about once a minute and **end** when done.

### Provider flow
- **Set or change your rate:** `GET` / `PATCH /api/providers/me/`. A new rate applies to sessions that start afterwards; sessions in progress keep their rate.
- **Inbox:** `GET /api/sessions/?status=assigned` lists requests waiting for your answer, with each user's `note`.
- **Who is asking:** `GET /api/users/{id}/profile/` shows the requester's name, email, sessions taken and minutes. Only users who have sent you a request are visible.
- **Answer:** `POST /api/sessions/{id}/accept/`, or `POST /api/sessions/{id}/reject/` with a `reason` and an optional `suggested_start_at`.

### Balance rules (at the provider's rate)
| Step | Needs at least | Example at ₹50/min |
|---|---|---|
| Send a request (create with a provider, or assign) | 2 minutes | ₹100 |
| Start the session | 5 minutes | ₹250 |
| Keep the session running | 1 more minute after each charge | ends automatically below ₹50 |

Failing a check returns **400** `insufficient_balance` and changes nothing. No money is held before start.

### How billing runs
Billing is **automatic**. The server runs a billing scheduler (APScheduler). When a session starts it gets a job that bills it just after each full minute (1:01, 2:01, ...). When the wallet can't cover the next minute, the session ends with `ended_by=system` and `end_reason=insufficient_balance` at that minute mark. When the session ends, its job is removed. A sync every 15 s picks up sessions it has missed.

You can also bill on demand: `POST /api/sessions/{id}/bill/` and `POST /api/sessions/{id}/end/` run the same code.

Charges come from timestamps (full minutes since start, minus minutes already billed). A scheduler run, a `/bill/` call and an `/end/` call can overlap without charging a minute twice.

### Conventions
- Money values are decimal strings in **INR (₹)**, e.g. `"50.00"`.
- Times are ISO 8601. Send any offset (e.g. `+05:30`); responses are in UTC.
- Errors always look like `{"error": {"code": "...", "message": "..."}}`. Invalid state transitions return **400** `invalid_transition`; wrong role **403**; someone else's session or profile **404**.

### What's new in 1.3
- **Automatic billing:** an APScheduler job per running session bills each minute and ends the session when money runs out; no client polling needed.

### Earlier in 1.2
- **Minimum balance to request:** 2 minutes at the provider's current rate.
- **Profiles:** `GET /api/users/{id}/profile/` (providers) and `GET /api/providers/{id}/profile/`.
- **Provider inbox:** `GET /api/sessions/?status=assigned`.
- **Intro and comments:** `note` (up to 500 characters) on requests, editable when re-requesting.
- **Names:** optional `first_name` and `last_name` at registration.

### In 1.1
- Provider rate updates (`/api/providers/me/`), rejection with reason and suggested time, `requested_start_at`, and login with email.
""",
    "VERSION": "1.3.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "displayRequestDuration": True},
    "TAGS": [
        {"name": "Auth", "description": "Registration (email required) and JWT login with username or email."},
        {
            "name": "Providers",
            "description": "Browse providers and their rates. Providers manage their own rate at `/api/providers/me/`; "
                           "changes apply to sessions that start afterwards.",
        },
        {
            "name": "Profiles",
            "description": "See who is on the other side: providers view users who sent them a request, "
                           "and anyone can view a provider.",
        },
        {"name": "Wallet", "description": "Balance and ledger of the signed-in user."},
        {"name": "Recharge", "description": "Mock recharge: initiate, then complete through the gateway callback."},
        {
            "name": "Sessions",
            "description": "Request, assign, accept or reject, start, end and cancel sessions. Rejections carry a "
                           "reason and an optional suggested time, and are listed on the session.",
        },
        {"name": "Billing", "description": "Per-minute billing and connection heartbeats for in-progress sessions."},
    ],
}

# Business rules -----------------------------------------------------------------
BILLING = {
    # A user may request (create with a provider, or assign) only with this many minutes of balance.
    "MIN_REQUEST_MINUTES": 2,
    # A session may start only if the wallet covers this many minutes up front.
    "MIN_START_MINUTES": 5,
    # Once a client has sent a heartbeat, the session ends if none arrives for this long.
    "HEARTBEAT_TIMEOUT_SECONDS": 60,
    # Automatic billing (consultations/scheduler.py, APScheduler):
    #   "auto": runs inside `manage.py runserver`;  "on": inside any server process (e.g. gunicorn);
    #   "off": not in the web process (run `manage.py run_scheduler` separately, or call /bill/).
    "SCHEDULER": os.environ.get("BILLING_SCHEDULER", "auto"),
    # How often the scheduler re-checks the database for sessions it has no job for.
    "SCHEDULER_SYNC_SECONDS": int(os.environ.get("BILLING_SCHEDULER_SYNC_SECONDS", "15")),
}

# Show the billing scheduler's activity in the server console.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"short": {"format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s", "datefmt": "%H:%M:%S"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "short"}},
    "loggers": {
        "consultations.scheduler": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "apscheduler": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

# Shared secret the mock payment gateway sends in the X-Webhook-Secret header.
RECHARGE_WEBHOOK_SECRET = os.environ.get("RECHARGE_WEBHOOK_SECRET", "dev-webhook-secret")
