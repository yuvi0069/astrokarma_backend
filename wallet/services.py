"""The only code that changes a wallet balance.

Callers must hold the wallet row lock (WalletService.lock inside transaction.atomic)
before calling credit or debit. Lock order everywhere in the project is
session row first, then wallet row, which rules out deadlocks.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from config.exceptions import Conflict, InsufficientBalance

from .models import LedgerEntry, RechargeTransaction, Wallet


def _require_atomic():
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Wallet changes must run inside transaction.atomic().")


class WalletService:
    @staticmethod
    def lock(user) -> Wallet:
        """Fetch the user's wallet and lock its row until the transaction ends."""
        _require_atomic()
        wallet, _ = Wallet.objects.select_for_update().get_or_create(user=user)
        return wallet

    @staticmethod
    def credit(wallet: Wallet, amount: Decimal, reference: str) -> LedgerEntry:
        _require_atomic()
        if amount <= 0:
            raise ValueError("Credit amount must be positive.")
        wallet.balance += amount
        wallet.save(update_fields=["balance", "updated_at"])
        return LedgerEntry.objects.create(
            wallet=wallet, kind=LedgerEntry.Kind.CREDIT, amount=amount,
            balance_after=wallet.balance, reference=reference,
        )

    @staticmethod
    def debit(wallet: Wallet, amount: Decimal, reference: str) -> LedgerEntry:
        _require_atomic()
        if amount <= 0:
            raise ValueError("Debit amount must be positive.")
        if wallet.balance < amount:
            raise InsufficientBalance(f"Balance {wallet.balance} cannot cover a debit of {amount}.")
        wallet.balance -= amount
        wallet.save(update_fields=["balance", "updated_at"])
        return LedgerEntry.objects.create(
            wallet=wallet, kind=LedgerEntry.Kind.DEBIT, amount=amount,
            balance_after=wallet.balance, reference=reference,
        )


class RechargeService:
    @staticmethod
    def initiate(user, amount: Decimal) -> RechargeTransaction:
        return RechargeTransaction.objects.create(user=user, amount=amount)

    @staticmethod
    @transaction.atomic
    def handle_callback(reference: str, status: str) -> tuple[RechargeTransaction, bool]:
        """Apply a gateway callback. Returns (transaction, applied).

        The recharge row is locked first, so two identical callbacks run one after
        the other: the first applies, the second sees a final status and does nothing.
        """
        try:
            tx = RechargeTransaction.objects.select_for_update().get(reference=reference)
        except RechargeTransaction.DoesNotExist:
            raise NotFound(f"No recharge with reference {reference}.")

        if tx.status != RechargeTransaction.Status.PENDING:
            if tx.status == status:
                return tx, False  # duplicate delivery: already applied
            raise Conflict(f"Recharge {reference} is already {tx.status}; it cannot become {status}.")

        tx.status = status
        tx.completed_at = timezone.now()
        tx.save(update_fields=["status", "completed_at"])

        if status == RechargeTransaction.Status.SUCCESS:
            wallet = WalletService.lock(tx.user)
            WalletService.credit(wallet, tx.amount, reference=f"recharge:{tx.reference}")
        return tx, True
