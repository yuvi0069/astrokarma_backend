from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.functions import Lower


class User(AbstractUser):
    class Role(models.TextChoices):
        USER = "USER", "User"
        PROVIDER = "PROVIDER", "Provider"

    role = models.CharField(max_length=10, choices=Role.choices, default=Role.USER)

    class Meta(AbstractUser.Meta):
        constraints = [
            # One account per email, ignoring case. Blank emails are exempt so old or
            # script-created accounts without an email don't collide.
            models.UniqueConstraint(
                Lower("email"), condition=~models.Q(email=""), name="unique_user_email_ci"
            ),
        ]

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    @property
    def is_provider(self) -> bool:
        return self.role == self.Role.PROVIDER


class ProviderProfile(models.Model):
    """Pricing for a provider. The rate is copied onto a session when it starts."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="provider_profile")
    per_minute_rate = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))]
    )

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(per_minute_rate__gt=0), name="provider_rate_positive"),
        ]

    def __str__(self):
        return f"{self.user.username} @ {self.per_minute_rate}/min"
