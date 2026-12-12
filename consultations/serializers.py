from django.utils import timezone
from rest_framework import serializers

from accounts.models import User

from .models import NOTE_MAX_LENGTH, ConsultationSession, SessionRejection


def future_only(value):
    if value is not None and value <= timezone.now():
        raise serializers.ValidationError("Must be a time in the future.")
    return value


class ParticipantSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username"]


class SessionRejectionSerializer(serializers.ModelSerializer):
    provider = ParticipantSerializer(read_only=True)

    class Meta:
        model = SessionRejection
        fields = ["id", "provider", "reason", "suggested_start_at", "created_at"]
        read_only_fields = fields


class SessionSerializer(serializers.ModelSerializer):
    user = ParticipantSerializer(read_only=True)
    provider = ParticipantSerializer(read_only=True, allow_null=True)
    rejections = SessionRejectionSerializer(many=True, read_only=True, help_text="Newest first.")

    class Meta:
        model = ConsultationSession
        fields = [
            "id", "user", "provider", "status", "requested_start_at", "note", "per_minute_rate",
            "created_at", "accepted_at", "started_at", "ended_at", "last_heartbeat_at",
            "billed_minutes", "amount_billed", "talk_seconds", "ended_by", "end_reason",
            "rejections",
        ]
        read_only_fields = fields


_providers = User.objects.filter(role=User.Role.PROVIDER)


class SessionCreateSerializer(serializers.Serializer):
    provider_id = serializers.PrimaryKeyRelatedField(
        queryset=_providers, required=False, allow_null=True,
        help_text="Optional. When given, the session is created already assigned to this provider.",
    )
    requested_start_at = serializers.DateTimeField(
        required=False, allow_null=True, validators=[future_only],
        help_text="Optional. When the user would like the session, for the provider's information.",
    )
    note = serializers.CharField(
        required=False, allow_blank=True, max_length=NOTE_MAX_LENGTH, default="",
        help_text="Optional. Your intro and anything the provider should know (up to 500 characters).",
    )


class AssignSerializer(serializers.Serializer):
    provider_id = serializers.PrimaryKeyRelatedField(queryset=_providers, help_text="Provider to assign.")
    requested_start_at = serializers.DateTimeField(
        required=False, allow_null=True, validators=[future_only],
        help_text="Optional. Updates the requested time, e.g. to the time a provider suggested.",
    )
    note = serializers.CharField(
        required=False, allow_blank=True, max_length=NOTE_MAX_LENGTH,
        help_text="Optional. Replaces your intro/comments for this request (up to 500 characters).",
    )


class RejectSerializer(serializers.Serializer):
    reason = serializers.CharField(
        max_length=500, help_text="Why the session is declined. Shown to the user.",
    )
    suggested_start_at = serializers.DateTimeField(
        required=False, allow_null=True, validators=[future_only],
        help_text="Optional. A time that would work for the provider.",
    )


class _ProfileSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    name = serializers.CharField(help_text="Full name, or the username if no name was given.")
    email = serializers.EmailField()
    member_since = serializers.DateTimeField()
    sessions_completed = serializers.IntegerField(help_text="Completed sessions, with anyone.")
    total_minutes = serializers.IntegerField(help_text="Billed minutes across completed sessions.")
    sessions_with_you = serializers.IntegerField(help_text="Completed sessions with the person asking.")


class UserProfileSerializer(_ProfileSerializer):
    """A USER as a provider sees them."""

    open_requests_to_you = serializers.IntegerField(
        help_text="Sessions from this user waiting for you to accept, or accepted and not started yet."
    )


class ProviderPublicProfileSerializer(_ProfileSerializer):
    """A PROVIDER as a user sees them."""

    per_minute_rate = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)


class BillingResultSerializer(serializers.Serializer):
    session = SessionSerializer()
    charged_minutes = serializers.ListField(
        child=serializers.IntegerField(), help_text="Minute numbers charged by this call (empty if none were due)."
    )
    amount_charged = serializers.DecimalField(max_digits=12, decimal_places=2)
    wallet_balance = serializers.DecimalField(max_digits=12, decimal_places=2)
