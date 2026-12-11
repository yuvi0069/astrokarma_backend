"""Shared OpenAPI pieces so every endpoint documents the same error shape."""

from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from rest_framework import serializers


class ErrorBodySerializer(serializers.Serializer):
    code = serializers.CharField(help_text="Machine-readable code, e.g. invalid_transition.")
    message = serializers.CharField(help_text="Human-readable explanation.")
    details = serializers.JSONField(required=False, help_text="Field errors, for validation_error only.")


class ErrorSerializer(serializers.Serializer):
    error = ErrorBodySerializer()


def error(description: str, code: str, message: str) -> OpenApiResponse:
    return OpenApiResponse(
        ErrorSerializer,
        description=description,
        examples=[OpenApiExample(code, value={"error": {"code": code, "message": message}}, response_only=True)],
    )


INVALID_TRANSITION = error(
    "Invalid state transition or broken business rule.",
    "invalid_transition",
    "Cannot end a session that is 'accepted_by_provider'. 'end' is only allowed from: in_progress.",
)
FORBIDDEN = error("Wrong role, or not the participant allowed to do this.", "permission_denied",
                  "Only the assigned provider can accept this session.")
NOT_FOUND = error("No such session, or you are not a participant.", "not_found", "Session not found.")
