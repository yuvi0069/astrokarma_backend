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
    "DESCRIPTION": (
        "Prepaid wallets, a mock recharge gateway and per-minute billing for paid 1:1 "
        "consultation sessions.\n\n"
        "**Try it:** register a USER and a PROVIDER, call `POST /api/auth/token/`, press "
        "**Authorize** and paste the `access` token. Money values are decimal strings in INR.\n\n"
        "**Errors** always look like `{\"error\": {\"code\": \"...\", \"message\": \"...\"}}`. "
        "Invalid state transitions return **400** with code `invalid_transition`."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SWAGGER_UI_SETTINGS": {"persistAuthorization": True, "displayRequestDuration": True},
    "TAGS": [
        {"name": "Auth", "description": "Registration and JWT tokens."},
        {"name": "Providers", "description": "Providers a user can book, with their per-minute rate."},
        {"name": "Wallet", "description": "Balance and ledger of the signed-in user."},
        {"name": "Recharge", "description": "Mock recharge: initiate, then complete through the gateway callback."},
        {"name": "Sessions", "description": "Consultation sessions and their state transitions."},
        {"name": "Billing", "description": "Per-minute billing and connection heartbeats for in-progress sessions."},
    ],
}

# Business rules -----------------------------------------------------------------
BILLING = {
    # A session may start only if the wallet covers this many minutes up front.
    "MIN_START_MINUTES": 5,
    # Once a client has sent a heartbeat, the session ends if none arrives for this long.
    "HEARTBEAT_TIMEOUT_SECONDS": 60,
}

# Shared secret the mock payment gateway sends in the X-Webhook-Secret header.
RECHARGE_WEBHOOK_SECRET = os.environ.get("RECHARGE_WEBHOOK_SECRET", "dev-webhook-secret")
