from rest_framework.routers import DefaultRouter

from .views import SessionViewSet

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("sessions", SessionViewSet, basename="session")

urlpatterns = router.urls
