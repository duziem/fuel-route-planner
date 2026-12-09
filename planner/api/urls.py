from django.urls import path

from planner.api.health import HealthView

urlpatterns = [
    # No trailing slash, so load balancer probes never receive a redirect.
    path("healthz", HealthView.as_view(), name="healthz"),
]
