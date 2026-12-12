from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from config.openapi import ErrorSerializer

from .models import ProviderProfile, User
from .permissions import IsProviderRole
from .serializers import (
    LoginRequestSerializer,
    LoginSerializer,
    ProviderRateUpdateSerializer,
    ProviderSerializer,
    RegisterSerializer,
    TokenPairSerializer,
    UserSerializer,
)


@extend_schema(
    tags=["Auth"],
    summary="Log in with username or email",
    description=(
        "Send `password` plus either `username` or `email`. The email is matched ignoring case, and "
        "the `username` field also accepts an email. Returns a JWT pair; press **Authorize** and paste `access`."
    ),
    request=LoginRequestSerializer,
    responses={
        200: TokenPairSerializer,
        400: OpenApiResponse(ErrorSerializer, description="Neither username nor email was sent."),
        401: OpenApiResponse(ErrorSerializer, description="Wrong credentials or inactive account."),
    },
    examples=[
        OpenApiExample("With email", value={"email": "alice@example.com", "password": "alice-pass-123"}, request_only=True),
        OpenApiExample("With username", value={"username": "alice", "password": "alice-pass-123"}, request_only=True),
    ],
)
class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer


@extend_schema(
    tags=["Auth"],
    summary="Register a USER or PROVIDER",
    description=(
        "Creates the account and its wallet. `email` is required and must be unique. "
        "Providers must also send `per_minute_rate`."
    ),
    examples=[
        OpenApiExample(
            "User",
            value={"username": "alice", "email": "alice@example.com", "password": "alice-pass-123", "role": "USER"},
            request_only=True,
        ),
        OpenApiExample(
            "Provider",
            value={"username": "dr_rao", "email": "rao@example.com", "password": "rao-pass-123",
                   "role": "PROVIDER", "per_minute_rate": "50.00"},
            request_only=True,
        ),
    ],
)
class RegisterView(generics.CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    authentication_classes = []


@extend_schema(tags=["Auth"], summary="The signed-in account")
class MeView(generics.RetrieveAPIView):
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


class MyProviderRateView(APIView):
    """A provider reads or changes their own per-minute rate."""

    permission_classes = [IsProviderRole]

    def _me(self, request):
        return User.objects.select_related("provider_profile").get(pk=request.user.pk)

    @extend_schema(
        tags=["Providers"],
        summary="My profile and per-minute rate (PROVIDER only)",
        description=(
            "Your current rate as users see it in `GET /api/providers/`. `per_minute_rate` is `null` if you "
            "have not set one yet; set it with `PATCH`."
        ),
        responses={200: UserSerializer, 403: OpenApiResponse(ErrorSerializer, description="Not a provider.")},
    )
    def get(self, request):
        return Response(UserSerializer(self._me(request)).data)

    @extend_schema(
        tags=["Providers"],
        summary="Change my per-minute rate (PROVIDER only)",
        description=(
            "Updates the rate on your provider profile. Sessions already **in progress keep the rate they "
            "started with**; the new rate applies to sessions that start after this call, including the "
            "5 × rate balance check at start."
        ),
        request=ProviderRateUpdateSerializer,
        responses={
            200: UserSerializer,
            400: OpenApiResponse(ErrorSerializer, description="Missing rate, or rate not greater than 0."),
            403: OpenApiResponse(ErrorSerializer, description="Not a provider."),
        },
        examples=[OpenApiExample("Raise to ₹80", value={"per_minute_rate": "80.00"}, request_only=True)],
    )
    def patch(self, request):
        data = ProviderRateUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        ProviderProfile.objects.update_or_create(
            user=request.user, defaults={"per_minute_rate": data.validated_data["per_minute_rate"]}
        )
        return Response(UserSerializer(self._me(request)).data)


@extend_schema_view(get=extend_schema(tags=["Providers"], summary="List providers and their per-minute rates"))
class ProviderListView(generics.ListAPIView):
    serializer_class = ProviderSerializer
    queryset = (
        User.objects.filter(role=User.Role.PROVIDER, provider_profile__isnull=False)
        .select_related("provider_profile")
        .order_by("id")
    )
