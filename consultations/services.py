from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from accounts.models import ProviderProfile, User
from config.exceptions import ActiveSessionExists, InsufficientBalance, InvalidTransition
from wallet.services import WalletService

from .billing import BillingResult, BillingService
from .models import ConsultationSession
from .state_machine import ensure_allowed, transition

Session = ConsultationSession


def _check_provider(provider: User) -> None:
    if provider.role != User.Role.PROVIDER or not ProviderProfile.objects.filter(user=provider).exists():
        raise ValidationError({"provider_id": "This account is not a provider with a per-minute rate."})


def _role_of(session: ConsultationSession, actor: User) -> str:
    return Session.EndedBy.USER if actor.pk == session.user_id else Session.EndedBy.PROVIDER


class SessionService:
    @staticmethod
    @transaction.atomic
    def create(user: User, provider: User | None = None) -> ConsultationSession:
        session = Session.objects.create(user=user)
        if provider is not None:
            _check_provider(provider)
            session.provider = provider
            transition(session, "assign")
            session.save()
        return session

    @staticmethod
    @transaction.atomic
    def assign(session_id: int, actor: User, provider: User) -> ConsultationSession:
        session = Session.objects.lock(session_id, actor)
        if actor.pk != session.user_id:
            raise PermissionDenied("Only the session's user can assign a provider.")
        _check_provider(provider)
        transition(session, "assign")
        session.provider = provider
        session.save()
        return session

    @staticmethod
    @transaction.atomic
    def accept(session_id: int, actor: User, now: datetime | None = None) -> ConsultationSession:
        session = Session.objects.lock(session_id, actor)
        if actor.pk != session.provider_id:
            raise PermissionDenied("Only the assigned provider can accept this session.")
        transition(session, "accept")
        session.accepted_at = now or timezone.now()
        session.save()
        return session

    @staticmethod
    @transaction.atomic
    def start(session_id: int, actor: User, now: datetime | None = None) -> ConsultationSession:
        now = now or timezone.now()
        session = Session.objects.lock(session_id, actor)
        if actor.pk != session.user_id:
            raise PermissionDenied("Only the session's user can start it.")
        target = ensure_allowed(session, "start")

        if Session.objects.filter(user_id=session.user_id, status=Session.Status.IN_PROGRESS).exists():
            raise ActiveSessionExists("You already have a session in progress. End it before starting another.")

        rate = session.provider.provider_profile.per_minute_rate
        required = rate * settings.BILLING["MIN_START_MINUTES"]
        wallet = WalletService.lock(session.user)
        if wallet.balance < required:
            raise InsufficientBalance(
                f"Starting needs at least {required} ({settings.BILLING['MIN_START_MINUTES']} minutes at "
                f"{rate}/min); the wallet has {wallet.balance}."
            )

        session.status = target
        session.per_minute_rate = rate  # frozen for the rest of the session
        session.started_at = now
        session.save()
        return session

    @staticmethod
    @transaction.atomic
    def end(session_id: int, actor: User, now: datetime | None = None) -> BillingResult:
        """Bill the minutes still due, then complete the session."""
        now = now or timezone.now()
        session = Session.objects.lock(session_id, actor)
        ensure_allowed(session, "end")
        return BillingService.settle(session, now, closing_actor=_role_of(session, actor))

    @staticmethod
    @transaction.atomic
    def cancel(session_id: int, actor: User, now: datetime | None = None) -> ConsultationSession:
        session = Session.objects.lock(session_id, actor)
        transition(session, "cancel")
        session.ended_by = _role_of(session, actor)
        session.end_reason = Session.EndReason.CANCELLED
        session.ended_at = now or timezone.now()
        session.save()
        return session

    @staticmethod
    @transaction.atomic
    def heartbeat(session_id: int, actor: User, now: datetime | None = None) -> ConsultationSession:
        """Record that the call is still connected.

        A heartbeat that arrives after the timeout cannot revive the session: it is
        billed up to the last heartbeat and ended as connection_lost.
        """
        now = now or timezone.now()
        session = Session.objects.lock(session_id, actor)
        if session.status != Session.Status.IN_PROGRESS:
            raise InvalidTransition(f"Heartbeats are only accepted for in_progress sessions; this one is '{session.status}'.")
        if BillingService.heartbeat_lost(session, now):
            return BillingService.settle(session, now).session
        session.last_heartbeat_at = now
        session.save(update_fields=["last_heartbeat_at", "updated_at"])
        return session
