from typing import Any

from django.conf import settings
from django.core.checks import Error, register


# Deploy-only so commands that never route (migrate, data loading) still run; the WSGI entry
# point runs it before serving.
@register("routing", deploy=True)
def routing_provider_credentials(**kwargs: Any) -> list[Error]:
    if settings.ROUTING_PROVIDER == "ors" and not settings.ORS_API_KEY:
        return [
            Error(
                "ORS_API_KEY is not set but ROUTING_PROVIDER is 'ors'.",
                hint="Set ORS_API_KEY, or use ROUTING_PROVIDER=osrm, which needs no key.",
                id="planner.E001",
            )
        ]
    return []
