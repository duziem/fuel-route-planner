from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from planner.api.exceptions import error_response
from planner.application.errors import ServiceNotReadyError
from planner.composition import station_index_source


class HealthView(APIView):
    # Probes must never be blocked by credentials or rate limits.
    authentication_classes = ()
    permission_classes = ()
    throttle_classes = ()

    @extend_schema(exclude=True)
    def get(self, request: Request) -> Response:
        # Building the index here lets a load balancer gate traffic on a warm process.
        try:
            dataset = station_index_source().get()
        except ServiceNotReadyError as error:
            return error_response(
                status.HTTP_503_SERVICE_UNAVAILABLE, "service_not_ready", str(error)
            )
        body = {
            "status": "ok",
            "stations": dataset.station_count,
            "dataset_checksum": dataset.checksum,
        }
        return Response(body, headers={"Cache-Control": "no-store"})
