from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from planner.api.exceptions import error_response


class HealthView(APIView):
    # Probes must never be blocked by credentials or rate limits.
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = ()

    @extend_schema(exclude=True)
    def get(self, request: Request) -> Response:
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "service_not_ready",
            "Station data is not loaded.",
        )
