from decimal import Decimal

from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import ProviderProfile, User


class RegisterSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=254, help_text="Required and unique (case-insensitive).")
    password = serializers.CharField(write_only=True, min_length=8, style={"input_type": "password"})
    per_minute_rate = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        write_only=True,
        help_text="Required when role is PROVIDER. Price of one minute in INR.",
    )

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "password", "role", "per_minute_rate"]
        read_only_fields = ["id"]
        extra_kwargs = {
            "first_name": {"required": False, "max_length": 150, "help_text": "Optional. Shown on profiles."},
            "last_name": {"required": False, "max_length": 150, "help_text": "Optional. Shown on profiles."},
        }

    def validate_email(self, value):
        email = value.strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return email

    def validate_password(self, value):
        validate_password(value)
        return value

    def validate(self, attrs):
        is_provider = attrs.get("role") == User.Role.PROVIDER
        if is_provider and attrs.get("per_minute_rate") is None:
            raise serializers.ValidationError({"per_minute_rate": "Providers must set a per-minute rate."})
        if not is_provider and "per_minute_rate" in attrs:
            raise serializers.ValidationError({"per_minute_rate": "Only providers have a per-minute rate."})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        rate = validated_data.pop("per_minute_rate", None)
        user = User.objects.create_user(**validated_data)  # wallet is created by a post_save signal
        if rate is not None:
            ProviderProfile.objects.create(user=user, per_minute_rate=rate)
        return user


class ProviderRateUpdateSerializer(serializers.Serializer):
    per_minute_rate = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        help_text="New price of one minute in INR. Applies to sessions that start after this change.",
    )


class LoginSerializer(TokenObtainPairSerializer):
    """SimpleJWT login that takes a username or an email.

    Send {"username", "password"} or {"email", "password"}. The username field also
    accepts an email, because EmailOrUsernameBackend resolves either.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields[self.username_field].required = False
        self.fields["email"] = serializers.EmailField(required=False, write_only=True)

    def validate(self, attrs):
        email = attrs.pop("email", None)
        if not attrs.get(self.username_field):
            if not email:
                raise serializers.ValidationError({"username": "Send a username or an email."})
            attrs[self.username_field] = email
        return super().validate(attrs)


class LoginRequestSerializer(serializers.Serializer):
    """Request body of the login endpoint, for the API docs."""

    username = serializers.CharField(required=False, help_text="Username or email. Send this or `email`.")
    email = serializers.EmailField(required=False, help_text="Email (any case). Send this or `username`.")
    password = serializers.CharField(write_only=True, style={"input_type": "password"})


class TokenPairSerializer(serializers.Serializer):
    access = serializers.CharField(help_text="Send as `Authorization: Bearer <access>`. Valid for 1 hour.")
    refresh = serializers.CharField(help_text="Use at /api/auth/token/refresh/ for a new access token. Valid for 1 day.")


class UserSerializer(serializers.ModelSerializer):
    per_minute_rate = serializers.DecimalField(
        source="provider_profile.per_minute_rate", max_digits=12, decimal_places=2, read_only=True, allow_null=True
    )

    class Meta:
        model = User
        fields = ["id", "username", "email", "first_name", "last_name", "role", "per_minute_rate"]


class ProviderSerializer(serializers.ModelSerializer):
    per_minute_rate = serializers.DecimalField(
        source="provider_profile.per_minute_rate", max_digits=12, decimal_places=2, read_only=True
    )

    class Meta:
        model = User
        fields = ["id", "username", "per_minute_rate"]
