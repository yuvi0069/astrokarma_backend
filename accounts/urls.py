from django.urls import path
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework_simplejwt.views import TokenRefreshView

from .views import LoginView, MeView, RegisterView

TokenRefresh = extend_schema_view(post=extend_schema(tags=["Auth"], summary="Get a new access token"))(TokenRefreshView)

urlpatterns = [
    path("register/", RegisterView.as_view(), name="register"),
    path("token/", LoginView.as_view(), name="token-obtain"),
    path("token/refresh/", TokenRefresh.as_view(), name="token-refresh"),
    path("me/", MeView.as_view(), name="me"),
]
