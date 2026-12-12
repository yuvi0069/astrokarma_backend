from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from rest_framework.exceptions import NotFound


# Limit of the user's intro/comments on a session request.
NOTE_MAX_LENGTH = 500


class SessionQuerySet(models.QuerySet):
    def for_participant(self, user):
        return self.filter(Q(user=user) | Q(provider=user))

    def lock(self, pk, actor=None) -> "ConsultationSession":
        """Fetch one session and lock its row. Non-participants get a 404."""
        try:
            session = self.select_for_update().get(pk=pk)
        except self.model.DoesNotExist:
            raise NotFound("Session not found.")
        if actor is not None and actor.pk not in (session.user_id, session.provider_id):
            raise NotFound("Session not found.")
        return session


class ConsultationSession(models.Model):
    class Status(models.TextChoices):
        UNASSIGNED = "unassigned", "Unassigned"
        ASSIGNED = "assigned", "Assigned"
        ACCEPTED_BY_PROVIDER = "accepted_by_provider", "Accepted by provider"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    class EndedBy(models.TextChoices):
        USER = "user", "User"
        PROVIDER = "provider", "Provider"
        SYSTEM = "system", "System"

    class EndReason(models.TextChoices):
        USER_ENDED = "user_ended", "Ended by user"
        PROVIDER_ENDED = "provider_ended", "Ended by provider"
        INSUFFICIENT_BALANCE = "insufficient_balance", "Insufficient balance"
        CONNECTION_LOST = "connection_lost", "Connection lost"
        CANCELLED = "cancelled", "Cancelled before start"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="consultations")
    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="provider_consultations",
    )
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.UNASSIGNED)

    # What the user asked for. Informational: nothing schedules or enforces this time.
    requested_start_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=NOTE_MAX_LENGTH, blank=True)  # the user's intro and comments

    # Copied from the provider when the session starts and never changed afterwards.
    per_minute_rate = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)

    billed_minutes = models.PositiveIntegerField(default=0)
    amount_billed = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    talk_seconds = models.PositiveIntegerField(null=True, blank=True)
    ended_by = models.CharField(max_length=10, choices=EndedBy.choices, blank=True)
    end_reason = models.CharField(max_length=24, choices=EndReason.choices, blank=True)

    objects = SessionQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # Backstop for SessionService.start: one in-progress session per user.
            models.UniqueConstraint(
                fields=["user"], condition=Q(status="in_progress"), name="one_in_progress_session_per_user"
            ),
        ]

    def __str__(self):
        return f"Session {self.pk} ({self.status})"


class SessionRejection(models.Model):
    """A provider turning down a session, with their reason and an optional new time.

    Rejecting sends the session back to unassigned; these rows keep the history.
    """

    session = models.ForeignKey(ConsultationSession, on_delete=models.CASCADE, related_name="rejections")
    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="session_rejections"
    )
    reason = models.CharField(max_length=500)
    suggested_start_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"Session {self.session_id} rejected by {self.provider_id}"


class BillingCharge(models.Model):
    """One row per billed minute. The unique key makes a double charge impossible."""

    session = models.ForeignKey(ConsultationSession, on_delete=models.CASCADE, related_name="charges")
    minute_index = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["session_id", "minute_index"]
        constraints = [
            models.UniqueConstraint(fields=["session", "minute_index"], name="one_charge_per_session_minute"),
        ]
