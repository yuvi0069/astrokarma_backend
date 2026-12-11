"""Per-minute billing.

Billing is derived from timestamps, not from how often it runs: the minutes due are
the full minutes between started_at and now, minus the minutes already billed. A
missed tick is caught up by the next one, and a repeated tick finds nothing due.
Only full minutes are charged, so a partial last minute is free.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from config.exceptions import InvalidTransition
from wallet.services import WalletService

from .models import BillingCharge, ConsultationSession
from .state_machine import transition

Session = ConsultationSession


@dataclass
class BillingResult:
    session: ConsultationSession
    charged_minutes: list[int]
    amount_charged: Decimal
    wallet_balance: Decimal


def full_minutes_between(start: datetime, end: datetime) -> int:
    if end <= start:
        return 0
    return int((end - start).total_seconds() // 60)


class BillingService:
    @staticmethod
    def heartbeat_lost(session: ConsultationSession, now: datetime) -> bool:
        """True if the client sent heartbeats and then went quiet past the timeout.

        Sessions whose client never sends a heartbeat are not monitored.
        """
        if session.last_heartbeat_at is None:
            return False
        timeout = settings.BILLING["HEARTBEAT_TIMEOUT_SECONDS"]
        return (now - session.last_heartbeat_at).total_seconds() > timeout

    @staticmethod
    @transaction.atomic
    def bill(session_id: int, actor=None, now: datetime | None = None) -> BillingResult:
        """Charge every unbilled full minute of an in-progress session."""
        now = now or timezone.now()
        session = Session.objects.lock(session_id, actor)
        if session.status != Session.Status.IN_PROGRESS:
            raise InvalidTransition(f"Only in_progress sessions can be billed; this one is '{session.status}'.")
        return BillingService.settle(session, now)

    @staticmethod
    def settle(session: ConsultationSession, now: datetime, closing_actor: str | None = None) -> BillingResult:
        """Bill due minutes and end the session when a rule says so.

        The caller holds the session row lock; this takes the wallet lock (session
        first, then wallet: the project's single lock order).
        closing_actor is "user" or "provider" when a participant is ending the session.
        """
        wallet = WalletService.lock(session.user)
        lost = BillingService.heartbeat_lost(session, now)
        cutoff = session.last_heartbeat_at if lost else now

        charged, ran_out = BillingService._charge_due_minutes(session, wallet, cutoff)

        if ran_out:
            BillingService._finish(session, Session.EndedBy.SYSTEM, Session.EndReason.INSUFFICIENT_BALANCE, cutoff)
        elif lost:
            BillingService._finish(session, Session.EndedBy.SYSTEM, Session.EndReason.CONNECTION_LOST, cutoff)
        elif closing_actor:
            reason = Session.EndReason.USER_ENDED if closing_actor == Session.EndedBy.USER else Session.EndReason.PROVIDER_ENDED
            BillingService._finish(session, closing_actor, reason, now)
        elif wallet.balance < session.per_minute_rate:
            # The next minute cannot be paid for: end now rather than let it run unpaid.
            BillingService._finish(session, Session.EndedBy.SYSTEM, Session.EndReason.INSUFFICIENT_BALANCE, now)
        else:
            session.save(update_fields=["billed_minutes", "amount_billed", "updated_at"])

        return BillingResult(
            session=session,
            charged_minutes=charged,
            amount_charged=session.per_minute_rate * len(charged),
            wallet_balance=wallet.balance,
        )

    @staticmethod
    def _charge_due_minutes(session, wallet, until: datetime) -> tuple[list[int], bool]:
        """Charge each unbilled full minute up to `until`. Returns (minutes charged, ran out of money)."""
        rate = session.per_minute_rate
        due = full_minutes_between(session.started_at, until)
        charged: list[int] = []
        while session.billed_minutes < due:
            if wallet.balance < rate:
                return charged, True
            minute = session.billed_minutes + 1
            BillingCharge.objects.create(session=session, minute_index=minute, amount=rate)
            WalletService.debit(wallet, rate, reference=f"session:{session.pk}:minute:{minute}")
            session.billed_minutes = minute
            session.amount_billed += rate
            charged.append(minute)
        return charged, False

    @staticmethod
    def _finish(session, ended_by: str, reason: str, ended_at: datetime) -> None:
        transition(session, "end")
        session.ended_by = ended_by
        session.end_reason = reason
        session.ended_at = ended_at
        session.talk_seconds = max(0, int((ended_at - session.started_at).total_seconds()))
        session.save()
