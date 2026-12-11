import time

from django.core.management.base import BaseCommand

from config.exceptions import InvalidTransition
from consultations.billing import BillingService
from consultations.models import ConsultationSession


class Command(BaseCommand):
    help = "Bill every in-progress session once, or keep doing it with --loop SECONDS."

    def add_arguments(self, parser):
        parser.add_argument("--loop", type=int, metavar="SECONDS", help="Repeat every SECONDS until stopped.")

    def handle(self, *args, **options):
        interval = options.get("loop")
        while True:
            self.bill_once()
            if not interval:
                return
            time.sleep(interval)

    def bill_once(self):
        ids = list(
            ConsultationSession.objects.filter(status=ConsultationSession.Status.IN_PROGRESS).values_list("id", flat=True)
        )
        for session_id in ids:
            try:
                result = BillingService.bill(session_id)
            except InvalidTransition:
                continue  # ended by someone else since we listed it
            s = result.session
            note = f" -> ended ({s.end_reason})" if s.status == ConsultationSession.Status.COMPLETED else ""
            self.stdout.write(
                f"session {s.pk}: charged minutes {result.charged_minutes or 'none'}, "
                f"wallet {result.wallet_balance}{note}"
            )
        self.stdout.write(self.style.SUCCESS(f"Billed {len(ids)} in-progress session(s)."))
