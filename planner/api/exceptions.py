"""The error envelope and the mapping from every failure to its status and code.

Rule: 400 is a malformed request, 422 a well-formed one that cannot be fulfilled, 5xx our fault
or an upstream's.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404, HttpRequest, JsonResponse
from rest_framework import exceptions
from rest_framework.response import Response

from planner.application.errors import (
    GeocoderUnavailableError,
    InvalidLocationError,
    ServiceNotReadyError,
    UnsupportedLocationFormatError,
    UpstreamError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)
from planner.domain.errors import (
    LocationNotFoundError,
    LocationNotRoutableError,
    LocationOutsideUsaError,
    NoFeasiblePlanError,
    RouteNotFoundError,
    RouteTooLongError,
    SameLocationError,
)

logger = logging.getLogger(__name__)

Details = dict[str, Any]


@dataclass(frozen=True, slots=True)
class ApiError:
    status: int
    code: str
    message: str
    details: Details
    headers: dict[str, str]


def error_response(
    status: int,
    code: str,
    message: str,
    details: Details | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    """Build the error envelope shared by every API endpoint."""
    body = {"error": {"code": code, "message": message, "details": details or {}}}
    return Response(body, status=status, headers={"Cache-Control": "no-store", **(headers or {})})


def _end(error: Any) -> Details:
    return {"end": error.end}


def _gap(error: Any) -> Details:
    return {"gap_start_mile": error.gap_start_miles, "gap_end_mile": error.gap_end_miles}


def _no_details(error: Any) -> Details:
    return {}


# Checked in order, so a subclass must come before its base class.
_FAILURES: list[tuple[type[Exception], int, str, Callable[[Any], Details]]] = [
    (LocationOutsideUsaError, 422, "location_outside_usa", _end),
    (LocationNotFoundError, 422, "location_not_found", _end),
    (UnsupportedLocationFormatError, 422, "unsupported_location_format", _end),
    (LocationNotRoutableError, 422, "location_not_routable", _end),
    (SameLocationError, 422, "same_location", _no_details),
    (RouteNotFoundError, 422, "route_not_found", _no_details),
    (RouteTooLongError, 422, "route_too_long", _no_details),
    (NoFeasiblePlanError, 422, "no_feasible_fuel_plan", _gap),
    (GeocoderUnavailableError, 503, "geocoder_unavailable", _no_details),
    (UpstreamTimeoutError, 504, "upstream_timeout", _no_details),
    (UpstreamError, 502, "upstream_error", _no_details),
    (ServiceNotReadyError, 503, "service_not_ready", _no_details),
]

# Django REST framework's own failures, by their default code.
_FRAMEWORK_CODES = {
    "not_authenticated": "unauthorized",
    "authentication_failed": "unauthorized",
    "permission_denied": "forbidden",
    "throttled": "rate_limited",
    "not_found": "not_found",
    "method_not_allowed": "method_not_allowed",
    "unsupported_media_type": "unsupported_media_type",
}


def describe(error: Exception) -> ApiError:
    """The status, code and message the client sees for a failure."""
    if isinstance(error, InvalidLocationError):
        return ApiError(400, "invalid_request", str(error), {error.end: [str(error)]}, {})
    if isinstance(error, UpstreamUnavailableError):
        hint = error.retry_after
        return ApiError(
            503,
            "upstream_unavailable",
            str(error),
            {} if hint is None else {"retry_after_seconds": hint},
            {} if hint is None else {"Retry-After": str(hint)},
        )
    for kind, status_code, code, details in _FAILURES:
        if isinstance(error, kind):
            return ApiError(status_code, code, str(error), details(error), {})
    if isinstance(error, Http404):
        error = exceptions.NotFound()
    elif isinstance(error, DjangoPermissionDenied):
        error = exceptions.PermissionDenied()
    if isinstance(error, exceptions.APIException):
        return _framework_error(error)
    logger.error("event=unhandled_error", exc_info=error)
    return ApiError(500, "internal_error", "Internal server error.", {}, {})


def _framework_error(error: exceptions.APIException) -> ApiError:
    headers = {}
    if auth_header := getattr(error, "auth_header", None):
        headers["WWW-Authenticate"] = auth_header
    if (wait := getattr(error, "wait", None)) is not None:
        headers["Retry-After"] = str(max(1, round(wait)))
    if isinstance(error, exceptions.ValidationError):
        return ApiError(
            400, "invalid_request", "The request parameters are invalid.", _fields(error), headers
        )
    code = _FRAMEWORK_CODES.get(error.default_code, "invalid_request")
    return ApiError(error.status_code, code, str(error.detail), {}, headers)


def _fields(error: exceptions.ValidationError) -> Details:
    detail = error.detail
    if isinstance(detail, dict):
        return {
            str(name): [str(message) for message in messages] for name, messages in detail.items()
        }
    return {"non_field_errors": [str(message) for message in detail]}


def handle_exception(error: Exception, context: dict[str, Any]) -> Response:
    """Django REST framework's exception handler: every failure becomes the error envelope."""
    described = describe(error)
    return error_response(
        described.status, described.code, described.message, described.details, described.headers
    )


def not_found(request: HttpRequest, exception: Exception) -> JsonResponse:
    """For paths no view answers."""
    return _json(describe(exceptions.NotFound()))


def server_error(request: HttpRequest) -> JsonResponse:
    """For failures outside any API view."""
    return _json(ApiError(500, "internal_error", "Internal server error.", {}, {}))


def _json(error: ApiError) -> JsonResponse:
    body = {"error": {"code": error.code, "message": error.message, "details": error.details}}
    response = JsonResponse(body, status=error.status)
    response["Cache-Control"] = "no-store"
    return response
