from rest_framework import serializers

from accounts.models import User

from .models import ConsultationSession


class ParticipantSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username"]


class SessionSerializer(serializers.ModelSerializer):
    user = ParticipantSerializer(read_only=True)
    provider = ParticipantSerializer(read_only=True, allow_null=True)

    class Meta:
        model = ConsultationSession
        fields = [
            "id", "user", "provider", "status", "per_minute_rate",
            "created_at", "accepted_at", "started_at", "ended_at", "last_heartbeat_at",
            "billed_minutes", "amount_billed", "talk_seconds", "ended_by", "end_reason",
        ]
        read_only_fields = fields


_providers = User.objects.filter(role=User.Role.PROVIDER)


class SessionCreateSerializer(serializers.Serializer):
    provider_id = serializers.PrimaryKeyRelatedField(
        queryset=_providers, required=False, allow_null=True,
        help_text="Optional. When given, the session is created already assigned to this provider.",
    )


class AssignSerializer(serializers.Serializer):
    provider_id = serializers.PrimaryKeyRelatedField(queryset=_providers, help_text="Provider to assign.")


class BillingResultSerializer(serializers.Serializer):
    session = SessionSerializer()
    charged_minutes = serializers.ListField(
        child=serializers.IntegerField(), help_text="Minute numbers charged by this call (empty if none were due)."
    )
    amount_charged = serializers.DecimalField(max_digits=12, decimal_places=2)
    wallet_balance = serializers.DecimalField(max_digits=12, decimal_places=2)
