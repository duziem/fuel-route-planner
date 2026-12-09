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
