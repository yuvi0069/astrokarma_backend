from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, permissions
from rest_framework_simplejwt.views import TokenObtainPairView

from config.openapi import ErrorSerializer

from .models import User
from .serializers import (
    LoginRequestSerializer,
    LoginSerializer,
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


@extend_schema_view(get=extend_schema(tags=["Providers"], summary="List providers and their per-minute rates"))
class ProviderListView(generics.ListAPIView):
    serializer_class = ProviderSerializer
    queryset = (
        User.objects.filter(role=User.Role.PROVIDER, provider_profile__isnull=False)
        .select_related("provider_profile")
        .order_by("id")
    )
