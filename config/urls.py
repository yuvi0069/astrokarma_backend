from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from accounts.views import MyProviderRateView, ProviderListView

admin.site.site_header = "Wallet Billing admin"
admin.site.site_title = "Wallet Billing admin"
admin.site.index_title = "Users, wallets and sessions"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("api/providers/", ProviderListView.as_view(), name="provider-list"),
    path("api/providers/me/", MyProviderRateView.as_view(), name="provider-me"),
    path("api/wallet/", include("wallet.urls")),
    path("api/", include("consultations.urls")),
    # OpenAPI schema and interactive docs
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
    path("", RedirectView.as_view(pattern_name="swagger-ui", permanent=False)),
]
