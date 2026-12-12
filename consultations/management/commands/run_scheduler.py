import logging
from datetime import timezone as dt_timezone

from apscheduler.schedulers.blocking import BlockingScheduler
from django.conf import settings
from django.core.management.base import BaseCommand

from consultations import scheduler


class Command(BaseCommand):
    help = (
        "Run the billing scheduler in its own process (use with BILLING_SCHEDULER=off on the web servers). "
        "Every in-progress session is billed just after each full minute; sessions are picked up within "
        "BILLING_SCHEDULER_SYNC_SECONDS. Stop with Ctrl+C."
    )

    def handle(self, *args, **options):
        logging.getLogger("consultations.scheduler").setLevel(logging.INFO)
        self.stdout.write(
            f"Billing scheduler running; syncing with the database every "
            f"{settings.BILLING['SCHEDULER_SYNC_SECONDS']} s. Ctrl+C to stop."
        )
        try:
            scheduler.start(BlockingScheduler(timezone=dt_timezone.utc))
        except (KeyboardInterrupt, SystemExit):
            pass
        finally:
            scheduler.shutdown()
            self.stdout.write("Billing scheduler stopped.")
