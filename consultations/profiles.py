"""Profiles of the other side of a session.

- A provider can view a USER who has sent them a request (now or in the past,
  including requests they rejected). Anyone else gets a 404.
- Any signed-in account can view a PROVIDER, the same people GET /api/providers/ lists.
"""

from django.db.models import Count, Q, Sum
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from accounts.permissions import IsProviderRole
from config.openapi import FORBIDDEN, ErrorSerializer

from .models import ConsultationSession
from .serializers import ProviderPublicProfileSerializer, UserProfileSerializer

S = ConsultationSession.Status
OPEN = [S.ASSIGNED, S.ACCEPTED_BY_PROVIDER]
NOT_VISIBLE = OpenApiResponse(ErrorSerializer, description="No such account, or you have no session with them.")


def _base_profile(person: User, completed_filter: Q, with_you_filter: Q) -> dict:
    stats = ConsultationSession.objects.filter(completed_filter, status=S.COMPLETED).aggregate(
        sessions=Count("id"),
        minutes=Sum("billed_minutes"),
        with_you=Count("id", filter=with_you_filter),
    )
    return {
        "id": person.pk,
        "username": person.username,
        "name": person.get_full_name() or person.username,
        "email": person.email,
        "member_since": person.date_joined,
        "sessions_completed": stats["sessions"],
        "total_minutes": stats["minutes"] or 0,
        "sessions_with_you": stats["with_you"],
    }


class UserProfileView(APIView):
    permission_classes = [IsProviderRole]

    @extend_schema(
        tags=["Profiles"],
        summary="View a user's profile (PROVIDER only)",
        description=(
            "Name, email, how many sessions they have completed and for how long, and how many with you. "
            "Visible only if this user has sent you a session request (including ones you rejected)."
        ),
        responses={200: UserProfileSerializer, 403: FORBIDDEN, 404: NOT_VISIBLE},
    )
    def get(self, request, pk: int):
        me = request.user
        person = User.objects.filter(pk=pk, role=User.Role.USER).first()
        has_link = person and ConsultationSession.objects.filter(
            Q(provider=me) | Q(rejections__provider=me), user=person
        ).exists()
        if not has_link:
            raise NotFound("User not found.")

        data = _base_profile(person, Q(user=person), Q(provider=me))
        data["open_requests_to_you"] = ConsultationSession.objects.filter(
            user=person, provider=me, status__in=OPEN
        ).count()
        return Response(UserProfileSerializer(data).data)


class ProviderPublicProfileView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Profiles"],
        summary="View a provider's profile",
        description=(
            "Name, email, current per-minute rate, how many sessions they have completed and for how long, "
            "and how many with you."
        ),
        responses={200: ProviderPublicProfileSerializer, 404: NOT_VISIBLE},
    )
    def get(self, request, pk: int):
        person = (
            User.objects.filter(pk=pk, role=User.Role.PROVIDER).select_related("provider_profile").first()
        )
        if person is None:
            raise NotFound("Provider not found.")

        data = _base_profile(person, Q(provider=person), Q(user=request.user))
        profile = getattr(person, "provider_profile", None)
        data["per_minute_rate"] = profile.per_minute_rate if profile else None
        return Response(ProviderPublicProfileSerializer(data).data)
