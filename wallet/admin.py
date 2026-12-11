"""Admin for wallets and recharges.

Balances and ledger rows are read-only here: changing them by hand would bypass
WalletService and leave the ledger unable to explain the balance. Money moves
only through recharges and billing.
"""

from django.contrib import admin, messages

from .models import LedgerEntry, RechargeTransaction, Wallet
from .services import RechargeService


class ReadOnlyAdminMixin:
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class LedgerEntryInline(ReadOnlyAdminMixin, admin.TabularInline):
    model = LedgerEntry
    fields = ["created_at", "kind", "amount", "balance_after", "reference"]
    readonly_fields = fields
    extra = 0
    max_num = 0
    ordering = ["-created_at", "-id"]


@admin.register(Wallet)
class WalletAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = ["user", "balance", "updated_at"]
    search_fields = ["user__username", "user__email"]
    readonly_fields = ["user", "balance", "updated_at"]
    inlines = [LedgerEntryInline]

    def has_view_permission(self, request, obj=None):
        return True


@admin.register(LedgerEntry)
class LedgerEntryAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = ["created_at", "wallet", "kind", "amount", "balance_after", "reference"]
    list_filter = ["kind"]
    search_fields = ["reference", "wallet__user__username"]


@admin.register(RechargeTransaction)
class RechargeTransactionAdmin(ReadOnlyAdminMixin, admin.ModelAdmin):
    list_display = ["reference", "user", "amount", "status", "created_at", "completed_at"]
    list_filter = ["status"]
    search_fields = ["reference", "user__username", "user__email"]
    actions = ["mark_success", "mark_failed"]

    def _apply(self, request, queryset, status):
        applied = skipped = 0
        for tx in queryset:
            try:
                _, did_apply = RechargeService.handle_callback(tx.reference, status)
            except Exception as exc:  # e.g. already finished with the other status
                self.message_user(request, f"{tx.reference}: {exc}", messages.WARNING)
                continue
            applied += did_apply
            skipped += not did_apply
        self.message_user(request, f"{applied} applied, {skipped} already {status}.", messages.SUCCESS)

    @admin.action(description="Mock gateway: mark as success (credits wallet once)")
    def mark_success(self, request, queryset):
        self._apply(request, queryset, RechargeTransaction.Status.SUCCESS)

    @admin.action(description="Mock gateway: mark as failed")
    def mark_failed(self, request, queryset):
        self._apply(request, queryset, RechargeTransaction.Status.FAILED)

    def has_change_permission(self, request, obj=None):
        # Needed for actions to show; every field stays read-only.
        return request.user.is_superuser

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]
