import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import ProviderProfile, User
from consultations.services import SessionService
from wallet.models import Wallet
from wallet.services import WalletService

WEBHOOK_HEADERS = {"HTTP_X_WEBHOOK_SECRET": "dev-webhook-secret"}
RATE = Decimal("50.00")


class Clock:
    """A controllable replacement for django.utils.timezone.now."""

    def __init__(self):
        self.now = datetime(2026, 1, 1, 10, 0, 0, tzinfo=dt_timezone.utc)

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def fast_password_hashing(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(timezone, "now", c)
    return c


@pytest.fixture
def user(db):
    return User.objects.create_user(username="alice", password="alice-pass-123", role=User.Role.USER)


@pytest.fixture
def provider(db):
    p = User.objects.create_user(username="dr_rao", password="rao-pass-123", role=User.Role.PROVIDER)
    ProviderProfile.objects.create(user=p, per_minute_rate=RATE)
    return p


def _client_for(u):
    c = APIClient()
    c.force_authenticate(u)
    return c


@pytest.fixture
def user_client(user):
    return _client_for(user)


@pytest.fixture
def provider_client(provider):
    return _client_for(provider)


@pytest.fixture
def anon_client():
    return APIClient()


def fund(user, amount) -> None:
    with transaction.atomic():
        wallet = WalletService.lock(user)
        WalletService.credit(wallet, Decimal(amount), reference=f"test:{uuid.uuid4().hex}")


def balance(user) -> Decimal:
    return Wallet.objects.get(user=user).balance


def accepted_session(user, provider):
    session = SessionService.create(user, provider)
    return SessionService.accept(session.pk, provider)


def started_session(user, provider):
    session = accepted_session(user, provider)
    return SessionService.start(session.pk, user)
