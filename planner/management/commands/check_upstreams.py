import time
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from planner.application.deadline import REQUEST_DEADLINE_SECONDS, Deadline
from planner.application.ports import Geocoder, RoutingProvider
from planner.composition import build_routing_provider, geocoder
from planner.domain.models import Coordinate

# A cross-country route, so provider distance limits and response sizes are exercised too.
_NEW_YORK = Coordinate(40.7128, -74.006)
_LOS_ANGELES = Coordinate(34.0522, -118.2437)
_METRES_PER_MILE = 1609.344
_NO_KEY = "ORS_API_KEY is not set"


class Command(BaseCommand):
    help = (
        "Live check that openrouteservice and OSRM accept the exact routing request this service "
        "sends (New York to Los Angeles) and that the fallback geocoder answers. Makes up to "
        "three external calls and uses ORS quota."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        checks: list[tuple[str, Callable[[], str] | None]] = []
        for name in ("ors", "osrm"):
            provider = build_routing_provider(name)
            profile = provider.profile
            label = (
                f"{profile.provider} {profile.profile} avoid={','.join(profile.avoid) or 'none'}"
            )
            needs_key = name == "ors" and not settings.ORS_API_KEY
            checks.append((label, None if needs_key else _route_check(provider)))
        search = geocoder()
        checks.append(("pelias", None if search is None else _geocode_check(search)))

        failed = 0
        for label, check in checks:
            if check is None:
                self.stdout.write(f"{label}: skipped, {_NO_KEY}")
                continue
            started = time.monotonic()
            try:
                summary = check()
            except Exception as error:  # noqa: BLE001 - every failure is reported, then counted
                failed += 1
                self.stdout.write(f"{label}: FAILED {type(error).__name__}: {error}")
                continue
            elapsed_ms = round((time.monotonic() - started) * 1000)
            self.stdout.write(f"{label}: ok, {summary}, {elapsed_ms} ms")
        if failed:
            raise CommandError(f"{failed} of {len(checks)} live checks failed.")


def _route_check(provider: RoutingProvider) -> Callable[[], str]:
    def check() -> str:
        result = provider.route(_NEW_YORK, _LOS_ANGELES, Deadline(REQUEST_DEADLINE_SECONDS))
        return (
            f"{result.route.length_miles:.1f} mi by geometry "
            f"({result.provider_distance_metres / _METRES_PER_MILE:.1f} mi reported), "
            f"{result.duration_seconds / 3600:.1f} h, {len(result.route.points)} points"
        )

    return check


def _geocode_check(search: Geocoder) -> Callable[[], str]:
    def check() -> str:
        place = search.geocode("Chicago", None, Deadline(REQUEST_DEADLINE_SECONDS))
        return f"{place.name} ({place.state}) at {place.location.lat:.4f},{place.location.lng:.4f}"

    return check
