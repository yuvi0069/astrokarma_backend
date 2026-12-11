from drf_spectacular.utils import OpenApiExample, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import IsProviderRole, IsUserRole
from config.openapi import FORBIDDEN, INVALID_TRANSITION, NOT_FOUND

from .billing import BillingService
from .models import ConsultationSession
from .serializers import AssignSerializer, BillingResultSerializer, SessionCreateSerializer, SessionSerializer
from .services import SessionService

ERRORS = {400: INVALID_TRANSITION, 403: FORBIDDEN, 404: NOT_FOUND}


def _transition_schema(summary, description, request=None, response=SessionSerializer, tags=("Sessions",)):
    return extend_schema(
        tags=list(tags), summary=summary, description=description,
        request=request, responses={200: response, **ERRORS},
    )


@extend_schema_view(
    list=extend_schema(tags=["Sessions"], summary="List my sessions (as user or provider)"),
    retrieve=extend_schema(tags=["Sessions"], summary="Get one session", responses={200: SessionSerializer, 404: NOT_FOUND}),
)
class SessionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = SessionSerializer
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        return ConsultationSession.objects.for_participant(self.request.user).select_related("user", "provider")

    def get_permissions(self):
        if self.action in ("create", "assign", "start"):
            return [IsUserRole()]
        if self.action == "accept":
            return [IsProviderRole()]
        return [IsAuthenticated()]

    def _session_response(self, session):
        return Response(SessionSerializer(session).data)

    def _billing_response(self, result):
        return Response(BillingResultSerializer(result).data)

    @extend_schema(
        tags=["Sessions"],
        summary="Create a session",
        description="Creates a session in `unassigned`, or in `assigned` when `provider_id` is given. USER role only.",
        request=SessionCreateSerializer,
        responses={201: SessionSerializer, 403: FORBIDDEN},
        examples=[OpenApiExample("With a provider", value={"provider_id": 2}, request_only=True)],
    )
    def create(self, request):
        data = SessionCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        session = SessionService.create(request.user, data.validated_data.get("provider_id"))
        return Response(SessionSerializer(session).data, status=status.HTTP_201_CREATED)

    @_transition_schema(
        "Assign a provider (unassigned → assigned)", "Only the session's user can assign.", request=AssignSerializer
    )
    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        data = AssignSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return self._session_response(SessionService.assign(pk, request.user, data.validated_data["provider_id"]))

    @_transition_schema("Provider accepts (assigned → accepted_by_provider)", "Only the assigned provider can accept.")
    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        return self._session_response(SessionService.accept(pk, request.user))

    @_transition_schema(
        "Start the session (accepted_by_provider → in_progress)",
        "Needs a wallet balance of at least **5 × the provider's per-minute rate** and no other session "
        "in progress. Freezes the rate for this session and starts the billing clock.",
    )
    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._session_response(SessionService.start(pk, request.user))

    @_transition_schema(
        "End the session (in_progress → completed)",
        "User or provider. Bills any full minutes still due, then completes the session. "
        "The partial last minute is not charged.",
        response=BillingResultSerializer,
    )
    @action(detail=True, methods=["post"])
    def end(self, request, pk=None):
        return self._billing_response(SessionService.end(pk, request.user))

    @_transition_schema("Cancel before it starts (→ cancelled)", "User or provider. Nothing is billed.")
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._session_response(SessionService.cancel(pk, request.user))

    @_transition_schema(
        "Bill due minutes",
        "Charges every full minute since start that is not billed yet. Safe to call any number of times: "
        "a minute is never charged twice. If the wallet cannot cover the next minute the session ends with "
        "`ended_by=system`, `end_reason=insufficient_balance`. Call it about once a minute, or run "
        "`python manage.py bill_active_sessions --loop 60`.",
        response=BillingResultSerializer,
        tags=("Billing",),
    )
    @action(detail=True, methods=["post"])
    def bill(self, request, pk=None):
        return self._billing_response(BillingService.bill(pk, actor=request.user))

    @_transition_schema(
        "Heartbeat: the call is still connected",
        "Optional. Once a client sends one heartbeat, the session is ended as `connection_lost` if no heartbeat "
        "arrives for 60 seconds, and billing stops at the last heartbeat.",
        tags=("Billing",),
    )
    @action(detail=True, methods=["post"])
    def heartbeat(self, request, pk=None):
        return self._session_response(SessionService.heartbeat(pk, request.user))
