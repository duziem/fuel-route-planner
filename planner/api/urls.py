from django.urls import path
from django.utils.csp import CSP
from django.views.decorators.csp import csp_override
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerSplitView

from planner.api.health import HealthView
from planner.api.views import RoutePlanMapView, RoutePlanView

# Swagger UI loads its script and styles from this server; its styles include inline ones.
DOCS_CSP: dict[str, list[str]] = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:"],
    "connect-src": [CSP.SELF],
    "base-uri": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}

urlpatterns = [
    # No trailing slash, so load balancer probes never receive a redirect.
    path("healthz", HealthView.as_view(), name="healthz"),
    path("api/v1/route-plan/", RoutePlanView.as_view(), name="route-plan"),
    path("api/v1/route-plan/map/", RoutePlanMapView.as_view(), name="route-plan-map"),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/docs/",
        csp_override(DOCS_CSP)(SpectacularSwaggerSplitView.as_view(url_name="schema")),
        name="docs",
    ),
]
