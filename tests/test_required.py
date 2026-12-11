"""The six scenarios the assignment requires, exercised through the HTTP API."""

from decimal import Decimal

import pytest

from consultations.models import BillingCharge, ConsultationSession
from wallet.models import LedgerEntry

from .conftest import WEBHOOK_HEADERS, accepted_session, balance, fund, started_session

pytestmark = pytest.mark.django_db
S = ConsultationSession.Status


# 1. Insufficient balance --------------------------------------------------------
def test_start_rejected_below_5x_rate(user_client, user, provider, clock):
    fund(user, "249.99")  # 5 x 50 = 250 needed
    session = accepted_session(user, provider)

    r = user_client.post(f"/api/sessions/{session.pk}/start/")

    assert r.status_code == 400
    assert r.json()["error"]["code"] == "insufficient_balance"
    session.refresh_from_db()
    assert session.status == S.ACCEPTED_BY_PROVIDER
    assert session.started_at is None
    assert balance(user) == Decimal("249.99")


def test_start_allowed_at_exactly_5x_rate(user_client, user, provider, clock):
    fund(user, "250.00")
    session = accepted_session(user, provider)
    r = user_client.post(f"/api/sessions/{session.pk}/start/")
    assert r.status_code == 200
    assert r.json()["status"] == S.IN_PROGRESS


# 2. Happy path ------------------------------------------------------------------
def test_happy_path_bills_two_minutes(user_client, provider_client, anon_client, user, provider, clock):
    # Recharge wallet
    r = user_client.post("/api/wallet/recharges/", {"amount": "500.00"})
    assert r.status_code == 201 and r.json()["status"] == "pending"
    ref = r.json()["reference"]
    r = anon_client.post("/api/wallet/recharges/callback/", {"reference": ref, "status": "success"}, **WEBHOOK_HEADERS)
    assert r.status_code == 200 and r.json()["applied"] is True
    assert user_client.get("/api/wallet/").json()["balance"] == "500.00"

    # Create session -> provider accepts -> start
    r = user_client.post("/api/sessions/", {"provider_id": provider.pk})
    assert r.status_code == 201 and r.json()["status"] == S.ASSIGNED
    sid = r.json()["id"]
    assert provider_client.post(f"/api/sessions/{sid}/accept/").json()["status"] == S.ACCEPTED_BY_PROVIDER
    r = user_client.post(f"/api/sessions/{sid}/start/")
    assert r.json()["status"] == S.IN_PROGRESS
    assert r.json()["per_minute_rate"] == "50.00"

    # Billing occurs for 2 minutes
    clock.advance(minutes=1, seconds=5)
    assert user_client.post(f"/api/sessions/{sid}/bill/").json()["charged_minutes"] == [1]
    clock.advance(minutes=1, seconds=5)  # 2:10
    assert user_client.post(f"/api/sessions/{sid}/bill/").json()["charged_minutes"] == [2]

    # End session (2:30: the partial third minute is not charged)
    clock.advance(seconds=20)
    r = user_client.post(f"/api/sessions/{sid}/end/")
    assert r.status_code == 200
    body = r.json()
    assert body["charged_minutes"] == []
    assert body["session"]["status"] == S.COMPLETED
    assert body["session"]["ended_by"] == "user"
    assert body["session"]["end_reason"] == "user_ended"
    assert body["session"]["billed_minutes"] == 2
    assert body["session"]["amount_billed"] == "100.00"
    assert body["session"]["talk_seconds"] == 150

    # Wallet debited correctly
    assert balance(user) == Decimal("400.00")
    assert LedgerEntry.objects.filter(kind="debit").count() == 2
    assert BillingCharge.objects.filter(session_id=sid).count() == 2


# 3. Balance runs out ------------------------------------------------------------
def test_session_ends_when_next_minute_unaffordable(user_client, user, provider, clock):
    fund(user, "290.00")
    session = started_session(user, provider)

    clock.advance(minutes=5, seconds=1)
    r = user_client.post(f"/api/sessions/{session.pk}/bill/")

    assert r.status_code == 200
    body = r.json()
    assert body["charged_minutes"] == [1, 2, 3, 4, 5]
    assert body["wallet_balance"] == "40.00"  # ₹40 left cannot pay a ₹50 minute
    session.refresh_from_db()
    assert session.status == S.COMPLETED
    assert session.ended_by == "system"
    assert session.end_reason == "insufficient_balance"
    assert session.billed_minutes == 5
    assert session.talk_seconds == 301
    assert balance(user) == Decimal("40.00")


def test_late_tick_stops_at_last_affordable_minute(user_client, user, provider, clock):
    fund(user, "260.00")
    session = started_session(user, provider)

    clock.advance(minutes=8)  # 8 minutes due, money for 5
    body = user_client.post(f"/api/sessions/{session.pk}/bill/").json()

    assert body["charged_minutes"] == [1, 2, 3, 4, 5]
    assert body["session"]["end_reason"] == "insufficient_balance"
    assert balance(user) == Decimal("10.00")
    assert balance(user) >= 0
    assert not BillingCharge.objects.filter(session=session, minute_index=6).exists()


# 4. Invalid state transition ----------------------------------------------------
def test_end_before_start_returns_400(user_client, user, provider, clock):
    fund(user, "500.00")
    session = accepted_session(user, provider)

    r = user_client.post(f"/api/sessions/{session.pk}/end/")

    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_transition"
    assert "in_progress" in r.json()["error"]["message"]
    session.refresh_from_db()
    assert session.status == S.ACCEPTED_BY_PROVIDER


@pytest.mark.parametrize("action", ["accept", "start", "end", "bill"])
def test_actions_on_unassigned_session_return_400(user_client, provider_client, user, provider, action, clock):
    session = ConsultationSession.objects.create(user=user)
    client = provider_client if action == "accept" else user_client
    if action == "accept":  # provider must be assigned to see it at all; give them the session
        session.provider = provider
        session.save()
    r = client.post(f"/api/sessions/{session.pk}/{action}/")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_transition"


# 5. Duplicate recharge callback -------------------------------------------------
def test_duplicate_success_callback_credits_once(user_client, anon_client, user, clock):
    ref = user_client.post("/api/wallet/recharges/", {"amount": "300.00"}).json()["reference"]
    payload = {"reference": ref, "status": "success"}

    first = anon_client.post("/api/wallet/recharges/callback/", payload, **WEBHOOK_HEADERS)
    second = anon_client.post("/api/wallet/recharges/callback/", payload, **WEBHOOK_HEADERS)

    assert first.status_code == 200 and first.json()["applied"] is True
    assert second.status_code == 200 and second.json()["applied"] is False
    assert balance(user) == Decimal("300.00")
    assert LedgerEntry.objects.filter(kind="credit", reference=f"recharge:{ref}").count() == 1


# 6. Duplicate billing -----------------------------------------------------------
def test_billing_same_minute_twice_charges_once(user_client, user, provider, clock):
    fund(user, "500.00")
    session = started_session(user, provider)

    clock.advance(minutes=1, seconds=5)
    first = user_client.post(f"/api/sessions/{session.pk}/bill/").json()
    second = user_client.post(f"/api/sessions/{session.pk}/bill/").json()
    clock.advance(seconds=30)  # 1:35, still inside minute 2
    third = user_client.post(f"/api/sessions/{session.pk}/bill/").json()

    assert first["charged_minutes"] == [1]
    assert second["charged_minutes"] == [] and third["charged_minutes"] == []
    assert balance(user) == Decimal("450.00")
    assert BillingCharge.objects.filter(session=session).count() == 1
    assert LedgerEntry.objects.filter(kind="debit").count() == 1
