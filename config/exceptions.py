"""Domain errors and the API error format.

Services raise these exceptions; the handler below turns every error into
{"error": {"code": "...", "message": "...", "details": ...}} with the right status.
"""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.db import IntegrityError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.views import exception_handler as drf_exception_handler


class DomainError(exceptions.APIException):
    """A request that is well-formed but breaks a business rule."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "domain_error"
    default_detail = "The request breaks a business rule."


class InvalidTransition(DomainError):
    default_code = "invalid_transition"
    default_detail = "This action is not allowed in the session's current state."


class InsufficientBalance(DomainError):
    default_code = "insufficient_balance"
    default_detail = "The wallet balance is too low for this action."


class ActiveSessionExists(DomainError):
    default_code = "active_session_exists"
    default_detail = "The user already has a session in progress."


class Conflict(DomainError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
    default_detail = "The request conflicts with the current state of the resource."


def api_exception_handler(exc, context):
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, IntegrityError):
        # A database constraint caught a race the service checks missed.
        exc = Conflict()

    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    detail = exc.detail
    if isinstance(detail, (dict, list)):
        body = {"code": "validation_error", "message": "The request data is invalid.", "details": detail}
    else:
        code = exc.get_codes()
        body = {"code": code if isinstance(code, str) else exc.default_code, "message": str(detail)}
    response.data = {"error": body}
    return response
