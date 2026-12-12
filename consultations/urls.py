from django.urls import path
from rest_framework.routers import DefaultRouter

from .profiles import ProviderPublicProfileView, UserProfileView
from .views import SessionViewSet

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("sessions", SessionViewSet, basename="session")

urlpatterns = router.urls + [
    path("users/<int:pk>/profile/", UserProfileView.as_view(), name="user-profile"),
    path("providers/<int:pk>/profile/", ProviderPublicProfileView.as_view(), name="provider-profile"),
]
