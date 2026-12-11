from decimal import Decimal

from rest_framework import serializers

from .models import LedgerEntry, RechargeTransaction, Wallet


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = ["id", "kind", "amount", "balance_after", "reference", "created_at"]


class WalletSerializer(serializers.ModelSerializer):
    recent_entries = serializers.SerializerMethodField(help_text="The 20 most recent ledger entries.")

    class Meta:
        model = Wallet
        fields = ["balance", "updated_at", "recent_entries"]

    def get_recent_entries(self, wallet) -> list[dict]:
        return LedgerEntrySerializer(wallet.entries.all()[:20], many=True).data


class RechargeSerializer(serializers.ModelSerializer):
    class Meta:
        model = RechargeTransaction
        fields = ["id", "reference", "amount", "status", "created_at", "completed_at"]


class RechargeInitiateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("1.00"), max_value=Decimal("100000.00"),
        help_text="Amount to add, in INR.",
    )


class RechargeCallbackSerializer(serializers.Serializer):
    reference = serializers.CharField(max_length=40, help_text="Reference returned when the recharge was initiated.")
    status = serializers.ChoiceField(
        choices=[RechargeTransaction.Status.SUCCESS, RechargeTransaction.Status.FAILED],
        help_text="Outcome reported by the gateway.",
    )


class RechargeCallbackResultSerializer(serializers.Serializer):
    applied = serializers.BooleanField(help_text="False when this callback was a duplicate and changed nothing.")
    recharge = RechargeSerializer()
