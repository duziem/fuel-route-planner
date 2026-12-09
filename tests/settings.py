"""Test settings, isolated from the developer's shell environment and .env file."""

import environ

environ.Env.ENVIRON = {
    "DJANGO_ENV_FILE": "",
    "SECRET_KEY": "test-only-secret-key-with-enough-length-to-look-real-0123456789",
    "ORS_API_KEY": "test-only-ors-key",
    "ALLOWED_HOSTS": "testserver",
}

from fuel_planner.settings import *  # noqa: E402, F403 - must follow the environment override

# Serve static files straight from the finders so tests do not depend on collectstatic output.
WHITENOISE_AUTOREFRESH = True
WHITENOISE_USE_FINDERS = True
STORAGES = {
    **STORAGES,  # noqa: F405 - defined by the star import above
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
