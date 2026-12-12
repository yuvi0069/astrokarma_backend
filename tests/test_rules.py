"""Rules beyond the six required scenarios: roles, constraints, heartbeats, docs."""

from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from accounts.models import ProviderProfile, User
from consultations.models import BillingCharge, ConsultationSession
from consultations.services import SessionService
from wallet.models import Wallet
from wallet.services import WalletService
from config.exceptions import InsufficientBalance

from .conftest import WEBHOOK_HEADERS, accepted_session, balance, fund, started_session

pytestmark = pytest.mark.django_db
S = ConsultationSession.Status


# Session rules -------------------------------------------------------------------
def test_only_one_session_in_progress_per_user(user_client, user, provider, clock):
    fund(user, "1000.00")
    started_session(user, provider)
    second = accepted_session(user, provider)

    r = user_client.post(f"/api/sessions/{second.pk}/start/")

    assert r.status_code == 400
    assert r.json()["error"]["code"] == "active_session_exists"


def test_rate_is_frozen_once_started(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    ProviderProfile.objects.filter(user=provider).update(per_minute_rate=Decimal("100.00"))

    clock.advance(minutes=2)
    body = user_client.post(f"/api/sessions/{session.pk}/bill/").json()

    assert body["amount_charged"] == "100.00"  # 2 x 50, not 2 x 100
    assert balance(user) == Decimal("400.00")


def test_missed_ticks_are_caught_up_in_one_call(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(minutes=3, seconds=30)
    assert user_client.post(f"/api/sessions/{session.pk}/bill/").json()["charged_minutes"] == [1, 2, 3]


def test_ending_within_first_minute_charges_nothing(provider_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(seconds=59)

    body = provider_client.post(f"/api/sessions/{session.pk}/end/").json()

    assert body["session"]["status"] == S.COMPLETED
    assert body["session"]["ended_by"] == "provider"
    assert body["session"]["billed_minutes"] == 0
    assert balance(user) == Decimal("500.00")


def test_end_bills_minutes_still_due(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(minutes=3, seconds=10)
    body = user_client.post(f"/api/sessions/{session.pk}/end/").json()
    assert body["charged_minutes"] == [1, 2, 3]
    assert balance(user) == Decimal("350.00")


def test_cancel_before_start_then_start_is_rejected(user_client, user, provider, clock):
    fund(user, "500.00")
    session = accepted_session(user, provider)
    r = user_client.post(f"/api/sessions/{session.pk}/cancel/")
    assert r.json()["status"] == S.CANCELLED and r.json()["end_reason"] == "cancelled"
    assert user_client.post(f"/api/sessions/{session.pk}/start/").status_code == 400


def test_completed_session_cannot_be_ended_or_billed_again(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(minutes=1)
    user_client.post(f"/api/sessions/{session.pk}/end/")
    assert user_client.post(f"/api/sessions/{session.pk}/end/").status_code == 400
    assert user_client.post(f"/api/sessions/{session.pk}/bill/").status_code == 400
    assert balance(user) == Decimal("450.00")


def test_assign_flow_from_unassigned(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {}).json()["id"]
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": provider.pk})
    assert r.json()["status"] == S.ASSIGNED
    assert provider_client.post(f"/api/sessions/{sid}/accept/").json()["status"] == S.ACCEPTED_BY_PROVIDER


def test_cannot_assign_a_non_provider(user_client, user, clock):
    other = User.objects.create_user(username="bob", password="bob-pass-123")
    sid = user_client.post("/api/sessions/", {}).json()["id"]
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": other.pk})
    assert r.status_code == 400


# Roles and visibility --------------------------------------------------------------
def test_user_cannot_accept_and_provider_cannot_start(user_client, provider_client, user, provider, clock):
    fund(user, "500.00")
    session = SessionService.create(user, provider)
    assert user_client.post(f"/api/sessions/{session.pk}/accept/").status_code == 403
    SessionService.accept(session.pk, provider)
    assert provider_client.post(f"/api/sessions/{session.pk}/start/").status_code == 403


def test_other_provider_cannot_accept(user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    other = User.objects.create_user(username="dr_x", password="x-pass-1234", role=User.Role.PROVIDER)
    ProviderProfile.objects.create(user=other, per_minute_rate=Decimal("10.00"))
    session = SessionService.create(user, provider)
    from rest_framework.test import APIClient

    c = APIClient()
    c.force_authenticate(other)
    assert c.post(f"/api/sessions/{session.pk}/accept/").status_code == 404


def test_strangers_cannot_see_sessions(user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    stranger = User.objects.create_user(username="eve", password="eve-pass-123")
    session = SessionService.create(user, provider)
    from rest_framework.test import APIClient

    c = APIClient()
    c.force_authenticate(stranger)
    assert c.get(f"/api/sessions/{session.pk}/").status_code == 404
    assert c.get("/api/sessions/").json() == []


def test_requests_without_token_are_rejected(anon_client):
    assert anon_client.get("/api/wallet/").status_code == 401


# Provider rejection ----------------------------------------------------------------------
# The clock fixture starts at 2026-01-01 10:00 UTC, so these times are in the future.
LATER = "2026-01-02T15:00:00Z"
EARLIER = "2025-12-31T09:00:00Z"


def test_provider_rejects_with_reason_and_suggested_time(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk, "requested_start_at": "2026-01-02T09:00:00Z",
                                              "note": "Career advice"}).json()["id"]

    r = provider_client.post(f"/api/sessions/{sid}/reject/",
                             {"reason": "Busy that morning, afternoon works.", "suggested_start_at": LATER})

    assert r.status_code == 200
    body = r.json()
    assert body["status"] == S.UNASSIGNED
    assert body["provider"] is None
    assert body["note"] == "Career advice"
    assert len(body["rejections"]) == 1
    rej = body["rejections"][0]
    assert rej["provider"]["username"] == "dr_rao"
    assert rej["reason"] == "Busy that morning, afternoon works."
    assert rej["suggested_start_at"] == LATER


def test_user_sees_rejection_and_reassigns_at_suggested_time(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "Not today", "suggested_start_at": LATER})

    seen = user_client.get(f"/api/sessions/{sid}/").json()
    suggested = seen["rejections"][0]["suggested_start_at"]
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": provider.pk, "requested_start_at": suggested})

    assert r.json()["status"] == S.ASSIGNED
    assert r.json()["requested_start_at"] == LATER
    assert provider_client.post(f"/api/sessions/{sid}/accept/").json()["status"] == S.ACCEPTED_BY_PROVIDER


def test_provider_can_withdraw_after_accepting(provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    session = accepted_session(user, provider)
    r = provider_client.post(f"/api/sessions/{session.pk}/reject/", {"reason": "Emergency came up."})
    assert r.json()["status"] == S.UNASSIGNED
    assert r.json()["accepted_at"] is None
    assert r.json()["rejections"][0]["suggested_start_at"] is None


def test_rejections_accumulate_newest_first(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    other = User.objects.create_user(username="dr_lee", password="lee-pass-123", role=User.Role.PROVIDER)
    ProviderProfile.objects.create(user=other, per_minute_rate=Decimal("40.00"))
    from rest_framework.test import APIClient

    other_client = APIClient()
    other_client.force_authenticate(other)

    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "first"})
    clock.advance(minutes=5)
    user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": other.pk})
    other_client.post(f"/api/sessions/{sid}/reject/", {"reason": "second"})

    reasons = [r["reason"] for r in user_client.get(f"/api/sessions/{sid}/").json()["rejections"]]
    assert reasons == ["second", "first"]


def test_reject_requires_reason(provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    session = SessionService.create(user, provider)
    r = provider_client.post(f"/api/sessions/{session.pk}/reject/", {"suggested_start_at": LATER})
    assert r.status_code == 400
    assert "reason" in r.json()["error"]["details"]


def test_suggested_time_must_be_in_future(provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    session = SessionService.create(user, provider)
    r = provider_client.post(f"/api/sessions/{session.pk}/reject/", {"reason": "x", "suggested_start_at": EARLIER})
    assert r.status_code == 400
    assert "suggested_start_at" in r.json()["error"]["details"]
    session.refresh_from_db()
    assert session.status == S.ASSIGNED  # nothing changed


def test_requested_time_must_be_in_future(user_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk, "requested_start_at": EARLIER})
    assert r.status_code == 400
    assert "requested_start_at" in r.json()["error"]["details"]


def test_user_cannot_reject(user_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    session = SessionService.create(user, provider)
    assert user_client.post(f"/api/sessions/{session.pk}/reject/", {"reason": "x"}).status_code == 403


def test_unassigned_provider_cannot_reject(user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    other = User.objects.create_user(username="dr_z", password="z-pass-1234", role=User.Role.PROVIDER)
    session = SessionService.create(user, provider)
    from rest_framework.test import APIClient

    c = APIClient()
    c.force_authenticate(other)
    assert c.post(f"/api/sessions/{session.pk}/reject/", {"reason": "x"}).status_code == 404


def test_cannot_reject_once_in_progress(provider_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    r = provider_client.post(f"/api/sessions/{session.pk}/reject/", {"reason": "too late"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_transition"


def test_rejected_provider_no_longer_sees_session(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "no"})
    assert provider_client.get(f"/api/sessions/{sid}/").status_code == 404


# Provider rate endpoint ----------------------------------------------------------------
RATE_URL = "/api/providers/me/"


def test_provider_reads_own_rate(provider_client, provider):
    body = provider_client.get(RATE_URL).json()
    assert body["username"] == "dr_rao" and body["role"] == "PROVIDER"
    assert body["per_minute_rate"] == "50.00"


def test_provider_changes_rate_and_list_shows_it(provider_client, user_client, provider):
    r = provider_client.patch(RATE_URL, {"per_minute_rate": "80.00"})
    assert r.status_code == 200 and r.json()["per_minute_rate"] == "80.00"
    listed = {p["username"]: p["per_minute_rate"] for p in user_client.get("/api/providers/").json()}
    assert listed["dr_rao"] == "80.00"


def test_new_rate_applies_to_later_sessions_only(provider_client, user_client, user, provider, clock):
    fund(user, "1000.00")
    running = started_session(user, provider)  # starts at ₹50

    provider_client.patch(RATE_URL, {"per_minute_rate": "80.00"})
    clock.advance(minutes=2)
    body = user_client.post(f"/api/sessions/{running.pk}/end/").json()
    assert body["amount_charged"] == "100.00"  # 2 x ₹50: the running session kept its rate

    later = started_session(user, provider)
    assert later.per_minute_rate == Decimal("80.00")
    assert balance(user) == Decimal("900.00")


def test_higher_rate_raises_the_start_requirement(provider_client, user_client, user, provider, clock):
    fund(user, "300.00")  # enough for 5 x ₹50, not for 5 x ₹80
    provider_client.patch(RATE_URL, {"per_minute_rate": "80.00"})
    session = accepted_session(user, provider)
    r = user_client.post(f"/api/sessions/{session.pk}/start/")
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"


@pytest.mark.parametrize("body", [{}, {"per_minute_rate": "0"}, {"per_minute_rate": "-5"}, {"per_minute_rate": "abc"}])
def test_invalid_rate_is_rejected(provider_client, provider, body):
    r = provider_client.patch(RATE_URL, body)
    assert r.status_code == 400
    assert "per_minute_rate" in r.json()["error"]["details"]
    assert provider_client.get(RATE_URL).json()["per_minute_rate"] == "50.00"


def test_users_cannot_use_the_rate_endpoint(user_client):
    assert user_client.get(RATE_URL).status_code == 403
    assert user_client.patch(RATE_URL, {"per_minute_rate": "10.00"}).status_code == 403


def test_rate_endpoint_needs_login(anon_client):
    assert anon_client.patch(RATE_URL, {"per_minute_rate": "10.00"}).status_code == 401


def test_provider_without_profile_can_set_first_rate(db):
    from rest_framework.test import APIClient

    bare = User.objects.create_user(username="dr_bare", password="bare-pass-123", role=User.Role.PROVIDER)
    c = APIClient()
    c.force_authenticate(bare)
    assert c.get(RATE_URL).json()["per_minute_rate"] is None
    assert c.patch(RATE_URL, {"per_minute_rate": "25.00"}).json()["per_minute_rate"] == "25.00"


# Heartbeats --------------------------------------------------------------------------
def test_lost_connection_bills_only_until_last_heartbeat(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    for _ in range(5):  # heartbeats every 30 s up to 2:30
        clock.advance(seconds=30)
        assert user_client.post(f"/api/sessions/{session.pk}/heartbeat/").status_code == 200

    clock.advance(seconds=90)  # 4:00, silent for 90 s > 60 s timeout
    body = user_client.post(f"/api/sessions/{session.pk}/bill/").json()

    assert body["charged_minutes"] == [1, 2]  # up to 2:30, not 4:00
    assert body["session"]["end_reason"] == "connection_lost"
    assert body["session"]["ended_by"] == "system"
    assert body["session"]["talk_seconds"] == 150
    assert balance(user) == Decimal("400.00")


def test_late_heartbeat_does_not_revive_session(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(seconds=10)
    user_client.post(f"/api/sessions/{session.pk}/heartbeat/")
    clock.advance(seconds=80)
    r = user_client.post(f"/api/sessions/{session.pk}/heartbeat/")
    assert r.json()["status"] == S.COMPLETED
    assert r.json()["end_reason"] == "connection_lost"


def test_sessions_without_heartbeats_are_not_monitored(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(minutes=3)
    body = user_client.post(f"/api/sessions/{session.pk}/bill/").json()
    assert body["session"]["status"] == S.IN_PROGRESS


# Wallet and recharge -------------------------------------------------------------
def test_callback_needs_the_webhook_secret(user_client, anon_client, user):
    ref = user_client.post("/api/wallet/recharges/", {"amount": "100.00"}).json()["reference"]
    r = anon_client.post("/api/wallet/recharges/callback/", {"reference": ref, "status": "success"},
                         HTTP_X_WEBHOOK_SECRET="wrong")
    assert r.status_code == 403
    assert balance(user) == Decimal("0.00")


def test_failed_callback_credits_nothing_and_cannot_flip_to_success(user_client, anon_client, user):
    ref = user_client.post("/api/wallet/recharges/", {"amount": "100.00"}).json()["reference"]
    url = "/api/wallet/recharges/callback/"
    assert anon_client.post(url, {"reference": ref, "status": "failed"}, **WEBHOOK_HEADERS).json()["applied"]
    r = anon_client.post(url, {"reference": ref, "status": "success"}, **WEBHOOK_HEADERS)
    assert r.status_code == 409
    assert balance(user) == Decimal("0.00")


def test_unknown_reference_returns_404(anon_client):
    r = anon_client.post("/api/wallet/recharges/callback/", {"reference": "RCH-NOPE", "status": "success"},
                         **WEBHOOK_HEADERS)
    assert r.status_code == 404


def test_recharge_amount_must_be_positive(user_client):
    r = user_client.post("/api/wallet/recharges/", {"amount": "0"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "validation_error"


def test_debit_beyond_balance_is_refused(user):
    fund(user, "30.00")
    with pytest.raises(InsufficientBalance), transaction.atomic():
        WalletService.debit(WalletService.lock(user), Decimal("50.00"), reference="x")
    assert balance(user) == Decimal("30.00")


@pytest.mark.django_db(transaction=True)  # run outside the per-test transaction wrapper
def test_wallet_changes_require_a_transaction(user):
    wallet = Wallet.objects.get(user=user)
    with pytest.raises(RuntimeError):
        WalletService.credit(wallet, Decimal("1.00"), reference="y")


# Database backstops --------------------------------------------------------------
def test_database_rejects_negative_balance(user):
    with pytest.raises(IntegrityError), transaction.atomic():
        Wallet.objects.filter(user=user).update(balance=Decimal("-1.00"))


def test_database_rejects_second_charge_for_same_minute(user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    BillingCharge.objects.create(session=session, minute_index=1, amount=Decimal("50.00"))
    with pytest.raises(IntegrityError), transaction.atomic():
        BillingCharge.objects.create(session=session, minute_index=1, amount=Decimal("50.00"))


def test_database_rejects_second_in_progress_session(user, provider, clock):
    fund(user, "1000.00")
    started_session(user, provider)
    with pytest.raises(IntegrityError), transaction.atomic():
        ConsultationSession.objects.create(user=user, provider=provider, status=S.IN_PROGRESS)


# Auth, docs and tooling ------------------------------------------------------------
def test_register_login_and_call_with_jwt(anon_client):
    r = anon_client.post("/api/auth/register/", {"username": "dr_new", "email": "Dr.New@Example.com",
                                                 "password": "new-pass-123", "role": "PROVIDER",
                                                 "per_minute_rate": "20.00"})
    assert r.status_code == 201
    assert r.json()["email"] == "dr.new@example.com"  # stored lower-case
    r = anon_client.post("/api/auth/token/", {"username": "dr_new", "password": "new-pass-123"})
    token = r.json()["access"]
    anon_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    me = anon_client.get("/api/auth/me/").json()
    assert me["role"] == "PROVIDER" and me["per_minute_rate"] == "20.00"
    assert me["email"] == "dr.new@example.com"
    assert anon_client.get("/api/wallet/").json()["balance"] == "0.00"


@pytest.fixture
def carol(db):
    return User.objects.create_user(username="carol", email="carol@example.com", password="carol-pass-123")


def _login(client, body):
    return client.post("/api/auth/token/", body)


@pytest.mark.parametrize("body", [
    {"username": "carol", "password": "carol-pass-123"},
    {"email": "carol@example.com", "password": "carol-pass-123"},
    {"email": "Carol@Example.COM", "password": "carol-pass-123"},
    {"username": "carol@example.com", "password": "carol-pass-123"},  # email in the username field
], ids=["username", "email", "email-any-case", "email-in-username-field"])
def test_login_with_username_or_email(anon_client, carol, body):
    r = _login(anon_client, body)
    assert r.status_code == 200, r.json()
    anon_client.credentials(HTTP_AUTHORIZATION=f"Bearer {r.json()['access']}")
    assert anon_client.get("/api/auth/me/").json()["username"] == "carol"


@pytest.mark.parametrize("body", [
    {"email": "carol@example.com", "password": "wrong-pass"},
    {"username": "carol", "password": "wrong-pass"},
    {"email": "nobody@example.com", "password": "carol-pass-123"},
])
def test_login_with_bad_credentials_returns_401(anon_client, carol, body):
    r = _login(anon_client, body)
    assert r.status_code == 401
    assert "access" not in r.json()


def test_login_needs_username_or_email(anon_client, carol):
    r = _login(anon_client, {"password": "carol-pass-123"})
    assert r.status_code == 400
    assert "username" in r.json()["error"]["details"]


def test_inactive_account_cannot_log_in_by_email(anon_client, carol):
    carol.is_active = False
    carol.save()
    assert _login(anon_client, {"email": "carol@example.com", "password": "carol-pass-123"}).status_code == 401


def test_admin_login_accepts_email(client, db):
    User.objects.create_superuser(username="boss", email="boss@example.com", password="boss-pass-123")
    r = client.post("/admin/login/?next=/admin/", {"username": "BOSS@example.com", "password": "boss-pass-123"})
    assert r.status_code == 302 and r["Location"] == "/admin/"
    assert client.get("/admin/").status_code == 200


def test_provider_registration_requires_rate(anon_client):
    r = anon_client.post("/api/auth/register/", {"username": "dr_norate", "email": "norate@example.com",
                                                 "password": "pass-12345", "role": "PROVIDER"})
    assert r.status_code == 400
    assert "per_minute_rate" in r.json()["error"]["details"]


def test_registration_requires_email(anon_client):
    r = anon_client.post("/api/auth/register/", {"username": "noemail", "password": "pass-12345", "role": "USER"})
    assert r.status_code == 400
    assert "email" in r.json()["error"]["details"]


@pytest.mark.parametrize("email", ["not-an-email", ""])
def test_registration_rejects_invalid_email(anon_client, email):
    r = anon_client.post("/api/auth/register/", {"username": "bademail", "email": email,
                                                 "password": "pass-12345", "role": "USER"})
    assert r.status_code == 400
    assert "email" in r.json()["error"]["details"]


def test_registration_rejects_duplicate_email_any_case(anon_client):
    body = {"username": "first", "email": "same@example.com", "password": "pass-12345", "role": "USER"}
    assert anon_client.post("/api/auth/register/", body).status_code == 201
    r = anon_client.post("/api/auth/register/", {**body, "username": "second", "email": "SAME@example.com"})
    assert r.status_code == 400
    assert "email" in r.json()["error"]["details"]


def test_database_rejects_duplicate_email(db):
    User.objects.create_user(username="a1", email="dup@example.com", password="pass-12345")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user(username="a2", email="DUP@example.com", password="pass-12345")


# Admin portal ------------------------------------------------------------------------
@pytest.fixture
def admin_client(client, db):
    admin_user = User.objects.create_superuser(username="admin", email="admin@example.com", password="admin-pass-123")
    client.force_login(admin_user)
    return client


def test_admin_login_page_is_served(client, db):
    r = client.get("/admin/login/")
    assert r.status_code == 200
    assert b"Wallet Billing admin" in r.content


def test_admin_requires_login(client, db):
    r = client.get("/admin/")
    assert r.status_code == 302 and "/admin/login/" in r["Location"]


def test_admin_pages_load_for_superuser(admin_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    for url in ["/admin/", "/admin/accounts/user/", f"/admin/accounts/user/{user.pk}/change/",
                "/admin/wallet/wallet/", f"/admin/wallet/wallet/{user.wallet.pk}/change/",
                "/admin/wallet/ledgerentry/", "/admin/wallet/rechargetransaction/",
                "/admin/consultations/consultationsession/",
                f"/admin/consultations/consultationsession/{session.pk}/change/"]:
        assert admin_client.get(url).status_code == 200, url


def test_admin_mark_success_action_credits_once(admin_client, user):
    from wallet.services import RechargeService

    tx = RechargeService.initiate(user, Decimal("200.00"))
    url = "/admin/wallet/rechargetransaction/"
    for _ in range(2):  # running the action twice must still credit once
        admin_client.post(url, {"action": "mark_success", "_selected_action": [tx.pk]})
    assert balance(user) == Decimal("200.00")


def test_admin_bill_now_action(admin_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(minutes=2, seconds=5)
    admin_client.post("/admin/consultations/consultationsession/",
                      {"action": "bill_now", "_selected_action": [session.pk]})
    session.refresh_from_db()
    assert session.billed_minutes == 2
    assert balance(user) == Decimal("400.00")


def test_api_docs_are_served(anon_client):
    assert anon_client.get("/api/schema/").status_code == 200
    assert anon_client.get("/api/docs/").status_code == 200
    assert anon_client.get("/api/redoc/").status_code == 200


def test_bill_active_sessions_command(user, provider, clock, capsys):
    fund(user, "500.00")
    session = started_session(user, provider)
    clock.advance(minutes=2, seconds=1)
    call_command("bill_active_sessions")
    session.refresh_from_db()
    assert session.billed_minutes == 2
    assert "Billed 1 in-progress session" in capsys.readouterr().out


# Intro / comments on a request --------------------------------------------------------
def test_note_up_to_500_characters_is_accepted(user_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk, "note": "a" * 500})
    assert r.status_code == 201 and len(r.json()["note"]) == 500


def test_note_over_500_characters_is_rejected(user_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk, "note": "a" * 501})
    assert r.status_code == 400
    assert "note" in r.json()["error"]["details"]


def test_note_can_be_updated_when_reassigning(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk, "note": "first intro"}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "more detail please"})
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": provider.pk, "note": "better intro"})
    assert r.json()["note"] == "better intro"


def test_reassigning_without_note_keeps_it(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk, "note": "keep me"}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "no"})
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": provider.pk})
    assert r.json()["note"] == "keep me"


# Names on registration ----------------------------------------------------------------
def test_register_with_name_shows_on_me(anon_client):
    anon_client.post("/api/auth/register/", {"username": "ann", "email": "ann@example.com", "password": "ann-pass-123",
                                             "role": "USER", "first_name": "Ann", "last_name": "Lee"})
    token = anon_client.post("/api/auth/token/", {"username": "ann", "password": "ann-pass-123"}).json()["access"]
    anon_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    me = anon_client.get("/api/auth/me/").json()
    assert (me["first_name"], me["last_name"]) == ("Ann", "Lee")


# Profiles -----------------------------------------------------------------------------
def _named_user(db_user):
    db_user.first_name, db_user.last_name, db_user.email = "Alice", "Sharma", "alice@example.com"
    db_user.save()
    return db_user


def test_provider_views_profile_of_user_who_requested(provider_client, user, provider, clock):
    _named_user(user)
    fund(user, "500.00")
    done = started_session(user, provider)
    clock.advance(minutes=3)
    SessionService.end(done.pk, user)
    SessionService.create(user, provider)  # an open request

    r = provider_client.get(f"/api/users/{user.pk}/profile/")

    assert r.status_code == 200
    p = r.json()
    assert p["name"] == "Alice Sharma" and p["email"] == "alice@example.com" and p["username"] == "alice"
    assert p["sessions_completed"] == 1
    assert p["total_minutes"] == 3
    assert p["sessions_with_you"] == 1
    assert p["open_requests_to_you"] == 1


def test_provider_cannot_view_user_without_a_request(provider_client, user, provider, clock):
    assert provider_client.get(f"/api/users/{user.pk}/profile/").status_code == 404


def test_provider_can_still_view_user_after_rejecting(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "no"})
    assert provider_client.get(f"/api/users/{user.pk}/profile/").status_code == 200


def test_users_cannot_use_user_profile_endpoint(user_client, user, clock):
    assert user_client.get(f"/api/users/{user.pk}/profile/").status_code == 403


def test_user_views_provider_profile(user_client, user, provider, clock):
    provider.first_name, provider.last_name, provider.email = "Ravi", "Rao", "rao@example.com"
    provider.save()
    fund(user, "500.00")
    s = started_session(user, provider)
    clock.advance(minutes=2, seconds=30)
    SessionService.end(s.pk, user)

    p = user_client.get(f"/api/providers/{provider.pk}/profile/").json()

    assert p["name"] == "Ravi Rao" and p["email"] == "rao@example.com"
    assert p["per_minute_rate"] == "50.00"
    assert p["sessions_completed"] == 1 and p["total_minutes"] == 2 and p["sessions_with_you"] == 1


def test_provider_profile_endpoint_only_shows_providers(user_client, user, clock):
    assert user_client.get(f"/api/providers/{user.pk}/profile/").status_code == 404


def test_profile_falls_back_to_username(user_client, provider, clock):
    assert user_client.get(f"/api/providers/{provider.pk}/profile/").json()["name"] == "dr_rao"


# Provider inbox filter ------------------------------------------------------------------
def test_provider_inbox_lists_requests_waiting_for_answer(provider_client, user, provider, clock):
    fund(user, "100.00")  # 2 minutes at 50: enough to send a request
    waiting = SessionService.create(user, provider)
    accepted = accepted_session(user, provider)

    inbox = provider_client.get("/api/sessions/?status=assigned").json()
    assert [s["id"] for s in inbox] == [waiting.pk]
    later = provider_client.get("/api/sessions/?status=accepted_by_provider").json()
    assert [s["id"] for s in later] == [accepted.pk]
    assert len(provider_client.get("/api/sessions/").json()) == 2


def test_unknown_status_filter_is_rejected(user_client, clock):
    r = user_client.get("/api/sessions/?status=pending")
    assert r.status_code == 400


# Minimum balance to request ------------------------------------------------------------
def test_request_needs_two_minutes_of_balance(user_client, user, provider, clock):
    fund(user, "99.99")  # 2 x 50 = 100 needed
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk, "note": "hello"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "insufficient_balance"
    assert "100.00" in r.json()["error"]["message"]
    assert ConsultationSession.objects.count() == 0  # nothing was created


def test_request_allowed_at_exactly_two_minutes(user_client, user, provider, clock):
    fund(user, "100.00")
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk})
    assert r.status_code == 201 and r.json()["status"] == S.ASSIGNED


def test_request_check_uses_the_providers_current_rate(user_client, provider_client, user, provider, clock):
    fund(user, "150.00")  # enough at 50 (needs 100), not at 80 (needs 160)
    provider_client.patch("/api/providers/me/", {"per_minute_rate": "80.00"})
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk})
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"


def test_assign_also_needs_two_minutes_of_balance(user_client, user, provider, clock):
    sid = user_client.post("/api/sessions/", {}).json()["id"]  # no provider yet: no rate, no check
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": provider.pk})
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"
    assert user_client.get(f"/api/sessions/{sid}/").json()["status"] == S.UNASSIGNED


def test_re_request_after_rejection_needs_balance_too(user_client, provider_client, user, provider, clock):
    fund(user, "100.00")
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/reject/", {"reason": "later"})
    provider_client.patch("/api/providers/me/", {"per_minute_rate": "60.00"})  # now needs 120
    r = user_client.post(f"/api/sessions/{sid}/assign/", {"provider_id": provider.pk})
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"


def test_start_still_needs_five_minutes_after_a_valid_request(user_client, provider_client, user, provider, clock):
    fund(user, "200.00")  # passes the 2-minute request check, fails the 5-minute start check
    sid = user_client.post("/api/sessions/", {"provider_id": provider.pk}).json()["id"]
    provider_client.post(f"/api/sessions/{sid}/accept/")
    r = user_client.post(f"/api/sessions/{sid}/start/")
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"
