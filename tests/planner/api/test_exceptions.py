import json

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.test import RequestFactory
from rest_framework.exceptions import ValidationError

from planner.api.exceptions import describe, server_error


def test_django_not_found_and_forbidden_keep_their_status() -> None:
    assert (describe(Http404()).status, describe(Http404()).code) == (404, "not_found")
    denied = describe(PermissionDenied())
    assert (denied.status, denied.code) == (403, "forbidden")


def test_validation_errors_without_fields_are_listed_together() -> None:
    described = describe(ValidationError(["Bad combination."]))
    assert described.status == 400
    assert described.details == {"non_field_errors": ["Bad combination."]}


def test_failures_outside_the_api_views_use_the_envelope() -> None:
    response = server_error(RequestFactory().get("/anything"))
    assert response.status_code == 500
    assert response["Cache-Control"] == "no-store"
    assert json.loads(response.content) == {
        "error": {"code": "internal_error", "message": "Internal server error.", "details": {}}
    }
