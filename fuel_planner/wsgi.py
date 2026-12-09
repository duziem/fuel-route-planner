import logging
import os

from django.core.checks import run_checks
from django.core.exceptions import ImproperlyConfigured
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fuel_planner.settings")

application = get_wsgi_application()

# Refuse to serve with a configuration that would fail every request.
_errors = [
    message
    for message in run_checks(tags=["routing"], include_deployment_checks=True)
    if message.is_serious()
]
if _errors:
    raise ImproperlyConfigured(
        " ".join(f"{message.msg} {message.hint or ''}".strip() for message in _errors)
    )

# Imported once Django is set up; the composition root imports the ORM models.
from planner.application.errors import ServiceNotReadyError  # noqa: E402
from planner.composition import station_index_source, usa_boundary  # noqa: E402

# Read the USA outline (~0.1 s) now rather than on the first request.
usa_boundary()

# Build the station index before the first request. Without data the server still starts and
# answers 503 until data is loaded.
try:
    station_index_source().get()
except ServiceNotReadyError:
    logging.getLogger(__name__).warning(
        "event=station_index_not_ready hint=%r",
        "run `make load-data`; requests answer 503 until then",
    )
