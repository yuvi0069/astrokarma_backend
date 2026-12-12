"""The APScheduler billing scheduler: jobs follow session events, and each job bills
exactly like POST /bill/. The scheduler is started paused, so jobs are stored but only
run when a test calls them, against the test clock."""

from datetime import timedelta, timezone as dt_timezone
from decimal import Decimal

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from consultations import scheduler
from consultations.models import BillingCharge, ConsultationSession
from consultations.services import SessionService

from .conftest import accepted_session, balance, fund, started_session

Session = ConsultationSession


@pytest.fixture
def sched(monkeypatch):
    s = BackgroundScheduler(timezone=dt_timezone.utc)
    s.start(paused=True)
    monkeypatch.setattr(scheduler, "_scheduler", s)
    yield s
    s.shutdown(wait=False)


def job_for(sched, session):
    return sched.get_job(scheduler.job_id(session.pk))


# Events -------------------------------------------------------------------------------------
def test_starting_a_session_schedules_its_billing_job(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "500.00")
    session = accepted_session(user, provider)
    assert job_for(sched, session) is None

    with django_capture_on_commit_callbacks(execute=True):
        session = SessionService.start(session.pk, user)

    job = job_for(sched, session)
    assert job is not None
    # Lined up on the session's own minutes: started_at + 1:01, + 2:01, ...
    assert job.trigger.start_date == session.started_at + timedelta(minutes=1, seconds=1)
    assert job.trigger.interval == timedelta(minutes=1)


def test_ending_a_session_removes_its_job(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "500.00")
    with django_capture_on_commit_callbacks(execute=True):
        session = started_session(user, provider)
    assert job_for(sched, session) is not None

    clock.advance(minutes=1, seconds=5)
    with django_capture_on_commit_callbacks(execute=True):
        SessionService.end(session.pk, user)
    assert job_for(sched, session) is None


def test_no_job_before_start_or_for_cancelled_sessions(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "500.00")
    with django_capture_on_commit_callbacks(execute=True):
        session = accepted_session(user, provider)
        SessionService.cancel(session.pk, user)
    assert sched.get_jobs() == []


def test_a_failed_start_schedules_nothing(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "100.00")  # enough to request (2 min), not to start (5 min)
    session = accepted_session(user, provider)
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(Exception):
            SessionService.start(session.pk, user)
    assert sched.get_jobs() == []


def test_nothing_is_scheduled_without_a_running_scheduler(user, provider, clock, django_capture_on_commit_callbacks):
    assert scheduler.get_scheduler() is None
    fund(user, "500.00")
    with django_capture_on_commit_callbacks(execute=True):
        session = started_session(user, provider)
    assert session.status == Session.Status.IN_PROGRESS  # the API works the same without it


# The job ------------------------------------------------------------------------------------
def test_job_bills_each_minute_once(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "500.00")
    with django_capture_on_commit_callbacks(execute=True):
        session = started_session(user, provider)

    clock.advance(minutes=1, seconds=1)
    scheduler.bill_session(session.pk)
    scheduler.bill_session(session.pk)  # a duplicate run in the same minute
    clock.advance(minutes=1)
    scheduler.bill_session(session.pk)

    session.refresh_from_db()
    assert session.billed_minutes == 2
    assert BillingCharge.objects.filter(session=session).count() == 2
    assert balance(user) == Decimal("400.00")
    assert job_for(sched, session) is not None  # still running, job stays


def test_job_ends_the_session_when_money_runs_out_and_removes_itself(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "290.00")  # 5 minutes at 50, with 40 left over
    with django_capture_on_commit_callbacks(execute=True):
        session = started_session(user, provider)

    for _ in range(5):
        clock.advance(minutes=1)
        scheduler.bill_session(session.pk)

    session.refresh_from_db()
    assert session.status == Session.Status.COMPLETED
    assert session.ended_by == Session.EndedBy.SYSTEM
    assert session.end_reason == Session.EndReason.INSUFFICIENT_BALANCE
    assert session.billed_minutes == 5
    assert balance(user) == Decimal("40.00")
    assert job_for(sched, session) is None


def test_job_for_a_session_ended_elsewhere_just_removes_itself(user, provider, clock, sched, django_capture_on_commit_callbacks):
    fund(user, "500.00")
    with django_capture_on_commit_callbacks(execute=True):
        session = started_session(user, provider)
    clock.advance(minutes=1, seconds=5)
    SessionService.end(session.pk, user)  # on_commit not run: the job is still there
    assert job_for(sched, session) is not None

    scheduler.bill_session(session.pk)
    assert job_for(sched, session) is None
    session.refresh_from_db()
    assert session.billed_minutes == 1


# Safety net ---------------------------------------------------------------------------------
def test_sync_adds_missing_jobs_bills_missed_minutes_and_drops_stale_jobs(user, provider, clock, sched):
    fund(user, "500.00")
    session = started_session(user, provider)  # on_commit not run: as if started by another process
    scheduler.schedule_session(999_999, clock.now, sched)  # a job whose session does not exist
    clock.advance(minutes=3, seconds=10)

    result = scheduler.sync(sched)

    assert result == {"added": [session.pk], "removed": [999_999]}
    assert job_for(sched, session) is not None
    session.refresh_from_db()
    assert session.billed_minutes == 3  # caught up straight away
    assert scheduler.sync(sched) == {"added": [], "removed": []}  # nothing left to fix


# When it starts -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "mode, argv, environ, expected",
    [
        ("auto", ["manage.py", "runserver"], {"RUN_MAIN": "true"}, True),   # runserver's serving process
        ("auto", ["manage.py", "runserver"], {}, False),                    # the autoreloader parent
        ("auto", ["manage.py", "runserver", "--noreload"], {}, True),
        ("auto", ["manage.py", "migrate"], {}, False),
        ("auto", ["gunicorn", "config.wsgi"], {}, False),
        ("auto", ["pytest"], {}, False),
        ("on", ["gunicorn", "config.wsgi"], {}, True),
        ("on", ["manage.py", "migrate"], {}, False),
        ("on", ["manage.py", "run_scheduler"], {}, False),  # that command starts its own
        ("off", ["manage.py", "runserver"], {"RUN_MAIN": "true"}, False),
    ],
)
def test_autostart_rules(settings, mode, argv, environ, expected):
    settings.BILLING = {**settings.BILLING, "SCHEDULER": mode}
    assert scheduler.should_autostart(argv, environ) is expected


def test_start_is_idempotent_and_adds_the_sync_job(monkeypatch):
    monkeypatch.setattr(scheduler, "_scheduler", None)
    s = BackgroundScheduler(timezone=dt_timezone.utc)
    try:
        first = scheduler.start(s)
        assert scheduler.start() is first
        assert first.get_job(scheduler.SYNC_JOB_ID) is not None
    finally:
        scheduler.shutdown()
    assert scheduler.get_scheduler() is None
