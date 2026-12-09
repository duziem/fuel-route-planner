"""The route plan endpoint (JSON) and its map page (HTML). Both run the same use case."""

import logging
import time
import uuid
from typing import Any
from urllib.parse import urlencode

from django.urls import reverse
from django.utils.csp import CSP
from django.utils.decorators import method_decorator
from django.views.decorators.csp import csp_override
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse, extend_schema
from rest_framework.renderers import TemplateHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from planner import composition
from planner.api.auth import (
    ApiKeyAuthentication,
    HasApiKey,
    HasApiKeyOrMapToken,
    api_keys_enabled,
    issue_map_token,
)
from planner.api.examples import ROUTE_PLAN_EXAMPLE
from planner.api.presenters import plan_body, route_plan_body
from planner.api.serializers import (
    ErrorSerializer,
    MapQuerySerializer,
    RoutePlanQuerySerializer,
    RoutePlanSerializer,
)
from planner.api.throttles import RoutePlanThrottle
from planner.application.locations import ResolvedLocation
from planner.application.plan_route import PlanResult, PlanTrace

logger = logging.getLogger(__name__)

PRIVATE = "private, no-store"
LEAFLET = {
    "css": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
    "css_integrity": "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=",
    "js": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
    "js_integrity": "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=",
}
_TILES = "https://tile.openstreetmap.org"
MAP_CSP: dict[str, list[str]] = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.NONCE, LEAFLET["js"]],
    "style-src": [CSP.NONCE, LEAFLET["css"]],
    "img-src": [_TILES, "https://unpkg.com/leaflet@1.9.4/dist/images/", "data:"],
    "connect-src": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}

_ERRORS = {
    status: OpenApiResponse(ErrorSerializer, description=description)
    for status, description in {
        400: "invalid_request: a missing, empty, too long or malformed parameter, coordinates "
        "out of range or swapped (the message says which).",
        401: "unauthorized: API keys are enabled and no valid key (or map token) was sent.",
        422: "location_not_found, location_outside_usa, unsupported_location_format, "
        "same_location, location_not_routable, route_not_found, route_too_long or "
        "no_feasible_fuel_plan.",
        429: "rate_limited: too many requests from this client; see Retry-After.",
        502: "upstream_error: the routing provider failed or answered with something unusable.",
        503: "upstream_unavailable (see Retry-After), geocoder_unavailable or service_not_ready.",
        504: "upstream_timeout: the routing provider did not answer in time.",
    }.items()
}


class _PlanView(APIView):
    """Runs the use case for `start` and `finish`, and logs one line per request."""

    authentication_classes = (ApiKeyAuthentication,)
    permission_classes = (HasApiKey,)
    throttle_classes = (RoutePlanThrottle,)

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        self.request_id = uuid.uuid4().hex
        self.started = time.perf_counter()
        self.trace = PlanTrace()
        self.http_attempts = 0
        super().initial(request, *args, **kwargs)

    def run_plan(self, request: Request) -> tuple[PlanResult, str, str]:
        query = RoutePlanQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        start: str = query.validated_data["start"]
        finish: str = query.validated_data["finish"]
        with composition.counting_http_attempts() as attempts:
            try:
                return composition.plan_route().execute(start, finish, self.trace), start, finish
            finally:
                self.http_attempts = attempts.count

    def elapsed_ms(self) -> int:
        return round((time.perf_counter() - self.started) * 1000)

    def finalize_response(
        self, request: Request, response: Response, *args: Any, **kwargs: Any
    ) -> Response:
        response = super().finalize_response(request, response, *args, **kwargs)
        response["X-Request-ID"] = self.request_id
        self._log(request, response)
        return response

    def _log(self, request: Request, response: Response) -> None:
        trace = self.trace
        error = response.data.get("error") if isinstance(response.data, dict) else None
        logger.info(
            "event=request request_id=%s method=%s path=%s status=%d error=%s start=%s "
            "finish=%s resolved_by=%s/%s provider=%s logical_calls=%d http_attempts=%d "
            "cache=%s stops=%s duration_ms=%d",
            self.request_id,
            request.method,
            request.path,
            response.status_code,
            error["code"] if error else "-",
            _point(trace.start),
            _point(trace.finish),
            trace.start.resolved_by if trace.start else "-",
            trace.finish.resolved_by if trace.finish else "-",
            trace.routing.provider if trace.routing else "-",
            trace.logical_calls,
            self.http_attempts,
            trace.cache or "-",
            "-" if trace.stops is None else trace.stops,
            self.elapsed_ms(),
        )


def _point(location: ResolvedLocation | None) -> str:
    if location is None:
        return "-"
    return f"{location.location.lat:.4f},{location.location.lng:.4f}"


class RoutePlanView(_PlanView):
    @extend_schema(
        operation_id="route_plan",
        summary="Plan the cheapest fuel stops between two US locations",
        description=(
            "Routes from `start` to `finish` (one routing call, none when the plan is cached), "
            "then picks the cheapest fuel purchases for a truck with a 500-mile range at "
            "10 miles per gallon that leaves with a full tank. Costs count fuel bought on the "
            "way. Stations are the supplied OPIS truck stops within the corridor of the route."
        ),
        parameters=[RoutePlanQuerySerializer],
        responses={200: RoutePlanSerializer, **_ERRORS},
        examples=[
            OpenApiExample(
                "Chicago to Buffalo through Ontario", value=ROUTE_PLAN_EXAMPLE, response_only=True
            )
        ],
    )
    def get(self, request: Request) -> Response:
        result, start, finish = self.run_plan(request)
        body = route_plan_body(result, _map_url(request, start, finish), self.elapsed_ms())
        return Response(body, headers={"Cache-Control": PRIVATE})


def _map_url(request: Request, start: str, finish: str) -> str:
    params = {"start": start, "finish": finish}
    if api_keys_enabled():
        params["token"] = issue_map_token(start, finish)
    return f"{request.build_absolute_uri(reverse('route-plan-map'))}?{urlencode(params)}"


class MapRenderer(TemplateHTMLRenderer):
    exception_template_names = ("planner/map_error.html",)


@method_decorator(csp_override(MAP_CSP), name="dispatch")
class RoutePlanMapView(_PlanView):
    permission_classes = (HasApiKeyOrMapToken,)
    renderer_classes = (MapRenderer,)
    template_name = "planner/map.html"

    @extend_schema(
        operation_id="route_plan_map",
        summary="The route plan drawn on a map (HTML)",
        description="Open `map.url` from a route plan. The page draws the route and fuel stops "
        "on OpenStreetMap tiles; errors are HTML pages with the same status and code.",
        parameters=[MapQuerySerializer],
        responses={
            (200, "text/html"): OpenApiResponse(OpenApiTypes.STR, description="The map page."),
            **{
                (status, "text/html"): OpenApiResponse(
                    OpenApiTypes.STR,
                    description=f"An HTML page naming the error code. {response.description}",
                )
                for status, response in _ERRORS.items()
            },
        },
    )
    def get(self, request: Request) -> Response:
        result, _, _ = self.run_plan(request)
        return Response(
            {"plan": plan_body(result), "leaflet": LEAFLET},
            headers={
                "Cache-Control": PRIVATE,
                # The tile servers' usage policy needs a Referer; send only the origin.
                "Referrer-Policy": "strict-origin-when-cross-origin",
            },
        )
