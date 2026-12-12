from django.contrib import admin, messages

from config.exceptions import InvalidTransition

from .billing import BillingService
from .models import BillingCharge, ConsultationSession, SessionRejection


class SessionRejectionInline(admin.TabularInline):
    model = SessionRejection
    fields = ["created_at", "provider", "reason", "suggested_start_at"]
    readonly_fields = fields
    extra = 0
    max_num = 0
    can_delete = False


class BillingChargeInline(admin.TabularInline):
    model = BillingCharge
    fields = ["minute_index", "amount", "created_at"]
    readonly_fields = fields
    extra = 0
    max_num = 0
    can_delete = False


@admin.register(ConsultationSession)
class ConsultationSessionAdmin(admin.ModelAdmin):
    """Sessions are viewed here and changed only through the state machine (API or actions)."""

    list_display = [
        "id", "user", "provider", "status", "per_minute_rate", "started_at",
        "billed_minutes", "amount_billed", "ended_by", "end_reason",
    ]
    list_filter = ["status", "ended_by", "end_reason"]
    search_fields = ["user__username", "provider__username"]
    inlines = [SessionRejectionInline, BillingChargeInline]
    actions = ["bill_now"]

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Bill due minutes now")
    def bill_now(self, request, queryset):
        for session in queryset:
            try:
                result = BillingService.bill(session.pk)
            except InvalidTransition as exc:
                self.message_user(request, f"Session {session.pk}: {exc.detail}", messages.WARNING)
                continue
            s = result.session
            ended = f", ended ({s.end_reason})" if s.status == ConsultationSession.Status.COMPLETED else ""
            self.message_user(
                request,
                f"Session {s.pk}: charged minutes {result.charged_minutes or 'none'}, wallet {result.wallet_balance}{ended}",
                messages.SUCCESS,
            )
