from django.conf import settings
from django.utils.crypto import constant_time_compare
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import generics, permissions, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsUserRole

from .models import Wallet
from .serializers import (
    RechargeCallbackResultSerializer,
    RechargeCallbackSerializer,
    RechargeInitiateSerializer,
    RechargeSerializer,
    WalletSerializer,
)
from .services import RechargeService


@extend_schema(tags=["Wallet"], summary="Current balance and recent ledger entries")
class WalletView(generics.RetrieveAPIView):
    serializer_class = WalletSerializer

    def get_object(self):
        wallet, _ = Wallet.objects.get_or_create(user=self.request.user)
        return wallet


class RechargeListCreateView(APIView):
    permission_classes = [IsUserRole]

    @extend_schema(tags=["Recharge"], summary="List my recharges", responses=RechargeSerializer(many=True))
    def get(self, request):
        return Response(RechargeSerializer(request.user.recharges.all()[:50], many=True).data)

    @extend_schema(
        tags=["Recharge"],
        summary="Initiate a mock recharge",
        description=(
            "Creates a **pending** recharge and returns its `reference`. The balance does not change "
            "until the gateway callback reports success."
        ),
        request=RechargeInitiateSerializer,
        responses={201: RechargeSerializer},
        examples=[OpenApiExample("Add ₹500", value={"amount": "500.00"}, request_only=True)],
    )
    def post(self, request):
        data = RechargeInitiateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        tx = RechargeService.initiate(request.user, data.validated_data["amount"])
        return Response(RechargeSerializer(tx).data, status=status.HTTP_201_CREATED)


class RechargeCallbackView(APIView):
    """Called by the (mock) payment gateway, not by end users."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        tags=["Recharge"],
        summary="Mock gateway callback (webhook)",
        description=(
            "Completes a pending recharge. Safe to deliver more than once: the wallet is credited "
            "only the first time a `success` arrives, and repeats return `applied: false`.\n\n"
            "Authenticate with the `X-Webhook-Secret` header (default in development: `dev-webhook-secret`)."
        ),
        auth=[],
        parameters=[
            OpenApiParameter(
                "X-Webhook-Secret", str, OpenApiParameter.HEADER, required=True,
                description="Shared secret of the mock gateway.", default="dev-webhook-secret",
            )
        ],
        request=RechargeCallbackSerializer,
        responses={
            200: RechargeCallbackResultSerializer,
            403: OpenApiResponse(description="Missing or wrong webhook secret."),
            404: OpenApiResponse(description="Unknown reference."),
            409: OpenApiResponse(description="Recharge already finished with a different status."),
        },
        examples=[OpenApiExample("Success", value={"reference": "RCH-1A2B3C4D5E6F", "status": "success"}, request_only=True)],
    )
    def post(self, request):
        secret = request.headers.get("X-Webhook-Secret", "")
        if not constant_time_compare(secret, settings.RECHARGE_WEBHOOK_SECRET):
            raise PermissionDenied("Invalid webhook secret.")
        data = RechargeCallbackSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        tx, applied = RechargeService.handle_callback(**data.validated_data)
        return Response({"applied": applied, "recharge": RechargeSerializer(tx).data})
