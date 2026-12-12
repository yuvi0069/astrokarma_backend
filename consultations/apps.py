from django.apps import AppConfig


class ConsultationsConfig(AppConfig):
    name = 'consultations'

    def ready(self):
        from . import scheduler, signals  # noqa: F401  (connects the post_save handler)

        if scheduler.should_autostart():
            scheduler.start()
