"""Keep the billing scheduler in step with sessions.

Whenever a session is saved (by the API, the admin or a billing run), the scheduler is
told after the transaction commits: a session that went in_progress gets a billing job,
and one that completed or was cancelled loses it. Nothing happens if no scheduler is
running in this process.
"""

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from . import scheduler
from .models import ConsultationSession


@receiver(post_save, sender=ConsultationSession, dispatch_uid="consultations.billing_job_in_step")
def keep_billing_job_in_step(sender, instance, **kwargs):
    if scheduler.get_scheduler() is None:
        return
    session_id, status, started_at = instance.pk, instance.status, instance.started_at
    # After commit: a rolled-back start must not leave a job behind.
    transaction.on_commit(lambda: scheduler.on_session_saved(session_id, status, started_at))
