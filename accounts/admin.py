from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import ProviderProfile, User


class ProviderProfileInline(admin.StackedInline):
    model = ProviderProfile
    can_delete = False
    extra = 0
    verbose_name_plural = "Provider pricing"


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ["username", "email", "role", "provider_rate", "wallet_balance", "is_staff", "date_joined"]
    list_filter = ["role", "is_staff", "is_active"]
    search_fields = ["username", "email"]
    ordering = ["-date_joined"]
    inlines = [ProviderProfileInline]
    fieldsets = BaseUserAdmin.fieldsets + (("Role", {"fields": ["role"]}),)
    add_fieldsets = (
        (None, {"classes": ["wide"], "fields": ["username", "email", "role", "password1", "password2"]}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("wallet", "provider_profile")

    @admin.display(description="Rate / min")
    def provider_rate(self, obj):
        profile = getattr(obj, "provider_profile", None)
        return profile.per_minute_rate if profile else "—"

    @admin.display(description="Wallet")
    def wallet_balance(self, obj):
        wallet = getattr(obj, "wallet", None)
        return wallet.balance if wallet else "—"
