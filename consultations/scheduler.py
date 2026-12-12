"""Automatic per-minute billing with APScheduler.

Event-driven, with a safety net:

- When a session goes in_progress, it gets its own job that bills it just after every
  full minute since started_at (1:01, 2:01, 3:01, ...). So when the wallet runs out, the
  session ends at that minute boundary without anyone calling /bill/.
- When the session completes or is cancelled, its job is removed.
- These two reactions come from a post_save signal on ConsultationSession (see
  signals.py), so they fire whatever made the change: the API, the admin, a billing run.
- A sync job runs every SCHEDULER_SYNC_SECONDS and brings the jobs in line with the
  database. It picks up sessions changed by another process, restores the jobs after a
  restart and bills any minutes missed while the scheduler was down.

Billing itself is unchanged: every job calls BillingService.bill(), the same function as
POST /sessions/{id}/bill/. It is idempotent (row lock, UNIQUE(session, minute_index),
unique ledger reference), so a late, repeated or duplicate run never charges a minute twice.
"""

import logging
import sys
import threading
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from django.conf import settings
from django.db import close_old_connections, connection
from rest_framework.exceptions import NotFound

from config.exceptions import InvalidTransition

from .billing import BillingService
from .models import ConsultationSession

log = logging.getLogger(__name__)

Session = ConsultationSession
SYNC_JOB_ID = "billing-sync"
JOB_PREFIX = "bill-session-"
# Run just after the minute boundary, so the minute is certainly complete.
GRACE = timedelta(seconds=1)

_scheduler = None
_lock = threading.Lock()


def job_id(session_id: int) -> str:
    return f"{JOB_PREFIX}{session_id}"


def get_scheduler():
    """The scheduler running in this process, or None."""
    return _scheduler


# Starting and stopping ----------------------------------------------------------------
def should_autostart(argv: list[str] | None = None, environ: dict | None = None) -> bool:
    """Whether this process should start the scheduler when Django loads.

    BILLING["SCHEDULER"]:
      "auto" (default): only in the serving process of `manage.py runserver`
                        (not the autoreloader parent, not migrate, shell or tests);
      "on":   any server process, e.g. gunicorn; still not other manage.py commands;
      "off":  never (use `manage.py run_scheduler`, or call /bill/ yourself).
    """
    import os

    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    mode = str(settings.BILLING.get("SCHEDULER", "auto")).lower()
    if mode in ("off", "false", "0", "no"):
        return False

    is_manage_py = bool(argv) and Path(argv[0]).name == "manage.py"
    command = argv[1] if is_manage_py and len(argv) > 1 else None
    is_runserver_child = command == "runserver" and (environ.get("RUN_MAIN") == "true" or "--noreload" in argv)

    if mode in ("on", "true", "1", "yes"):
        return not is_manage_py or is_runserver_child
    return is_runserver_child


def configure(scheduler) -> None:
    """Add the sync job. It runs shortly after start, then every SCHEDULER_SYNC_SECONDS."""
    scheduler.add_job(
        sync,
        IntervalTrigger(seconds=settings.BILLING["SCHEDULER_SYNC_SECONDS"], timezone=dt_timezone.utc),
        id=SYNC_JOB_ID,
        # Not during Django start-up itself: give it a moment before touching the database.
        next_run_time=datetime.now(dt_timezone.utc) + timedelta(seconds=2),
        coalesce=True,
        max_instances=1,
        replace_existing=True,
    )


def start(scheduler=None):
    """Start the scheduler for this process (once) and return it."""
    global _scheduler
    with _lock:
        if _scheduler is not None:
            return _scheduler
        scheduler = scheduler or BackgroundScheduler(timezone=dt_timezone.utc, daemon=True)
        configure(scheduler)
        _scheduler = scheduler
    log.info("Billing scheduler started (%s).", type(scheduler).__name__)
    scheduler.start()  # returns at once for BackgroundScheduler; blocks for BlockingScheduler
    return scheduler


def shutdown(wait: bool = False) -> None:
    global _scheduler
    with _lock:
        scheduler, _scheduler = _scheduler, None
    if scheduler is not None and scheduler.running:
        scheduler.shutdown(wait=wait)


# Jobs for one session --------------------------------------------------------------------
def schedule_session(session_id: int, started_at: datetime, scheduler=None) -> bool:
    """Give an in-progress session its billing job. Returns False if it already has one."""
    scheduler = scheduler or _scheduler
    if scheduler is None or started_at is None:
        return False
    if scheduler.get_job(job_id(session_id)) is not None:
        return False
    scheduler.add_job(
        bill_session,
        # Fires at started_at + 1:01, + 2:01, ... A start date in the past (after a restart)
        # still lines up with the session's own minute boundaries.
        IntervalTrigger(minutes=1, start_date=started_at + timedelta(minutes=1) + GRACE, timezone=dt_timezone.utc),
        args=[session_id],
        id=job_id(session_id),
        coalesce=True,            # several missed runs become one; billing catches up anyway
        max_instances=1,
        misfire_grace_time=None,  # a late run still runs
        replace_existing=True,
    )
    log.info("Session %s: billing job scheduled (every minute after %s).", session_id, started_at.isoformat())
    return True


def unschedule_session(session_id: int, scheduler=None) -> bool:
    """Remove a session's billing job. Returns False if it had none."""
    scheduler = scheduler or _scheduler
    if scheduler is None:
        return False
    try:
        scheduler.remove_job(job_id(session_id))
    except JobLookupError:
        return False
    log.info("Session %s: billing job removed.", session_id)
    return True


def on_session_saved(session_id: int, status: str, started_at: datetime | None) -> None:
    """React to a saved session (called after the transaction commits)."""
    if status == Session.Status.IN_PROGRESS:
        schedule_session(session_id, started_at)
    elif status in (Session.Status.COMPLETED, Session.Status.CANCELLED):
        unschedule_session(session_id)


def _fresh_connection() -> None:
    # Scheduler threads keep their own database connection; drop it if it is stale.
    # Never inside a transaction (as in tests), where closing would break it.
    if not connection.in_atomic_block:
        close_old_connections()


def bill_session(session_id: int) -> None:
    """The per-session job: bill the minutes due, exactly as POST /bill/ does."""
    _fresh_connection()
    try:
        result = BillingService.bill(session_id)
    except (InvalidTransition, NotFound):
        unschedule_session(session_id)  # ended or deleted since the job was added
        return
    except Exception:
        log.exception("Session %s: billing failed; will retry at the next minute.", session_id)
        return
    finally:
        _fresh_connection()

    session = result.session
    if result.charged_minutes:
        log.info(
            "Session %s: charged minute(s) %s at %s, wallet now %s.",
            session_id, result.charged_minutes, session.per_minute_rate, result.wallet_balance,
        )
    if session.status != Session.Status.IN_PROGRESS:
        log.info("Session %s: ended by the system (%s).", session_id, session.end_reason)
        unschedule_session(session_id)


# Safety net ----------------------------------------------------------------------------------
def sync(scheduler=None) -> dict:
    """Bring the jobs in line with the database.

    Adds a job (and bills what is already due) for every in-progress session without one,
    and removes jobs whose session is no longer in progress.
    """
    scheduler = scheduler or _scheduler
    if scheduler is None:
        return {"added": [], "removed": []}
    _fresh_connection()
    running = dict(Session.objects.filter(status=Session.Status.IN_PROGRESS).values_list("id", "started_at"))

    added = []
    for session_id, started_at in running.items():
        if schedule_session(session_id, started_at, scheduler):
            added.append(session_id)
            bill_session(session_id)  # catch up on minutes missed while there was no job

    removed = []
    for job in scheduler.get_jobs():
        if job.id.startswith(JOB_PREFIX):
            session_id = int(job.id[len(JOB_PREFIX):])
            if session_id not in running:
                unschedule_session(session_id, scheduler)
                removed.append(session_id)
    _fresh_connection()

    if added or removed:
        log.info("Billing sync: added jobs for %s, removed jobs for %s.", added or "none", removed or "none")
    return {"added": added, "removed": removed}
