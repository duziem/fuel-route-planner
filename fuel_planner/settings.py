import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import environ
from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent
# Committed reference data: the fuel price list, US places and the US boundary.
DATA_DIR = BASE_DIR / "data"

env = environ.Env()

# DJANGO_ENV_FILE points at another file, or disables the file when empty. Values already
# present in the process environment win over the file.
if "DJANGO_ENV_FILE" in env.ENVIRON:
    _env_file = env.str("DJANGO_ENV_FILE")
    if _env_file and not Path(_env_file).is_file():
        raise ImproperlyConfigured(f"DJANGO_ENV_FILE points to a missing file: {_env_file}")
else:
    _env_file = str(BASE_DIR / ".env") if (BASE_DIR / ".env").is_file() else ""
if _env_file:
    environ.Env.read_env(_env_file)

DEBUG = env.bool("DEBUG", default=False)

SECRET_KEY = env.str("SECRET_KEY", default="").strip()
if DEBUG and not SECRET_KEY:
    SECRET_KEY = get_random_secret_key()
elif not DEBUG and (
    len(SECRET_KEY) < 50  # noqa: PLR2004 - Django's own minimum for a production key
    or len(set(SECRET_KEY)) < 5  # noqa: PLR2004 - same rule as Django's security.W009
    or SECRET_KEY.startswith("django-insecure-")
):
    raise ImproperlyConfigured(
        "SECRET_KEY must be set to a strong value (50+ varied characters) when DEBUG is False."
    )

ALLOWED_HOSTS = [host.strip() for host in env.list("ALLOWED_HOSTS", default=[]) if host.strip()]
if not ALLOWED_HOSTS and not DEBUG:
    raise ImproperlyConfigured("ALLOWED_HOSTS must be set when DEBUG is False.")

INSTALLED_APPS = [
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    # Above CommonMiddleware so error responses such as a rejected Host still get the headers.
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "fuel_planner.urls"
WSGI_APPLICATION = "fuel_planner.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
            ],
        },
    },
]

_database_url = (
    env.str("DATABASE_URL", default="").strip() or f"sqlite:///{BASE_DIR / 'db.sqlite3'}"
)
if urlsplit(_database_url).scheme not in environ.Env.DB_SCHEMES:
    raise ImproperlyConfigured("DATABASE_URL is not a supported database URL.")
DATABASES = {"default": environ.Env.db_url_config(_database_url)}

# Counters get their own store so culling or clearing plan entries never touches a quota counter,
# and client throttle history gets a third, so many clients can never cull a quota counter.
# On Redis the databases still share one memory limit; see .env.example for the eviction policy.
REDIS_URL = env.str("REDIS_URL", default="").strip()
# Redis has databases 0-15 by default and the next two are used too, so the base stops at 13.
_HIGHEST_BASE_REDIS_DB = 13
if REDIS_URL:
    _redis = urlsplit(REDIS_URL)
    _db = _redis.path.strip("/") or "0"
    # redis-py lets a ?db= parameter override the path, which would merge the databases.
    if (
        _redis.scheme not in {"redis", "rediss"}
        or not (_db.isascii() and _db.isdigit() and int(_db) <= _HIGHEST_BASE_REDIS_DB)
        or "db" in parse_qs(_redis.query)
    ):
        raise ImproperlyConfigured("REDIS_URL must look like redis[s]://host:port/<db 0-13>.")
    _redis_options = {
        "SERIALIZER": "django_redis.serializers.json.JSONSerializer",
        "SOCKET_CONNECT_TIMEOUT": 2,
        "SOCKET_TIMEOUT": 2,
    }
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": _redis._replace(path=f"/{_db}", fragment="").geturl(),
            "OPTIONS": _redis_options,
        },
        "counters": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": _redis._replace(path=f"/{int(_db) + 1}", fragment="").geturl(),
            "OPTIONS": _redis_options,
        },
        "throttles": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": _redis._replace(path=f"/{int(_db) + 2}", fragment="").geturl(),
            "OPTIONS": _redis_options,
        },
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "plans",
            "OPTIONS": {"MAX_ENTRIES": 1000},
        },
        "counters": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "counters",
            # Upstream budgets create up to ~17,300 keys a day; culling drops the least recently
            # used third, so this keeps a whole day of keys out of its reach.
            "OPTIONS": {"MAX_ENTRIES": 30000},
        },
        "throttles": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "throttles",
            # One entry per client seen in the last throttle window.
            "OPTIONS": {"MAX_ENTRIES": 10000},
        },
    }

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# No cookies or sessions are used and clients authenticate with a header, so CSRF does not apply.
SILENCED_SYSTEM_CHECKS = ["security.W003"]

# Security
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
# Load balancers usually probe over plain HTTP and treat a redirect as unhealthy.
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False)
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)
# Only enable behind a proxy that overwrites X-Forwarded-Proto; otherwise clients can spoof it.
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env.bool("USE_X_FORWARDED_PROTO", default=False)
    else None
)
SECURE_CSP = {
    "default-src": [CSP.NONE],
    "frame-ancestors": [CSP.NONE],
}

NUM_PROXIES = env.int("NUM_PROXIES", default=0)
if NUM_PROXIES < 0:
    raise ImproperlyConfigured("NUM_PROXIES must be 0 or a positive number of proxies.")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_CONTENT_NEGOTIATION_CLASS": "planner.api.negotiation.FallbackNegotiation",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
    "DEFAULT_METADATA_CLASS": None,
    "EXCEPTION_HANDLER": "planner.api.exceptions.handle_exception",
    "NUM_PROXIES": NUM_PROXIES,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route Planner API",
    "DESCRIPTION": "Cost-optimal fuel stops along a driving route within the USA.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_AUTHENTICATION": [],
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {"deepLinking": True, "validatorUrl": None},
}

LOG_LEVEL = env.str("LOG_LEVEL", default="INFO").upper()
if LOG_LEVEL not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
    raise ImproperlyConfigured("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL.")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "keyvalue": {
            "format": "time=%(asctime)s level=%(levelname)s logger=%(name)s %(message)s",
            "datefmt": "%Y-%m-%dT%H:%M:%S%z",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "keyvalue"},
        "null": {"class": "logging.NullHandler"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        # Scanners send arbitrary Host headers; the 400 is already in the access log.
        "django.security.DisallowedHost": {"handlers": ["null"], "propagate": False},
    },
}

# Routing and geocoding providers
ROUTING_PROVIDER = env.str("ROUTING_PROVIDER", default="ors").strip().lower()
if ROUTING_PROVIDER not in {"ors", "osrm"}:
    raise ImproperlyConfigured("ROUTING_PROVIDER must be 'ors' or 'osrm'.")
# A missing key is reported by a system check so management commands that never route still run.
ORS_API_KEY = env.str("ORS_API_KEY", default="").strip()
# The key is sent as a header; anything but visible ASCII would break or leak through the HTTP
# library's error messages. The message never repeats the value.
if not all("!" <= character <= "~" for character in ORS_API_KEY):
    raise ImproperlyConfigured("ORS_API_KEY may only contain visible ASCII characters.")


def _provider_url(name: str, default: str) -> str:
    """A provider base URL without a trailing slash. HTTPS is required outside DEBUG because
    the ORS key travels in a header."""
    url: str = env.str(name, default=default).strip().rstrip("/")
    parts = urlsplit(url)
    schemes = {"https", "http"} if DEBUG else {"https"}
    if (
        parts.scheme not in schemes
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise ImproperlyConfigured(
            f"{name} must be an https:// URL with no credentials, query or fragment."
        )
    return url


def _bounded[N: (int, float)](name: str, value: N, low: N, high: N) -> N:
    # Written so NaN fails the check as well.
    if not low <= value <= high:
        raise ImproperlyConfigured(f"{name} must be between {low} and {high}.")
    return value


ORS_BASE_URL = _provider_url("ORS_BASE_URL", "https://api.heigit.org/openrouteservice")
ORS_GEOCODE_BASE_URL = _provider_url("ORS_GEOCODE_BASE_URL", "https://api.heigit.org/pelias/v1")
OSRM_BASE_URL = _provider_url("OSRM_BASE_URL", "https://router.project-osrm.org")

# How far from each end the provider may look for a road (metres). 5,000 m is the largest
# radius verified against hosted openrouteservice.
ROUTING_SNAP_RADIUS_METRES = _bounded(
    "ROUTING_SNAP_RADIUS_METRES", env.int("ROUTING_SNAP_RADIUS_METRES", default=5000), 1, 5000
)
# Fallback geocoder results below this Pelias confidence count as "not found".
GEOCODE_MIN_CONFIDENCE = _bounded(
    "GEOCODE_MIN_CONFIDENCE", env.float("GEOCODE_MIN_CONFIDENCE", default=0.6), 0.01, 1.0
)

# Logical external calls allowed across the whole service, kept below the ORS free plan
# (directions 40/min and 2,000/day; geocoding is metered separately). The margin covers retries.
_MAX_BUDGET = 1_000_000
DIRECTIONS_BUDGET_PER_MINUTE = _bounded(
    "DIRECTIONS_BUDGET_PER_MINUTE",
    env.int("DIRECTIONS_BUDGET_PER_MINUTE", default=35),
    1,
    _MAX_BUDGET,
)
DIRECTIONS_BUDGET_PER_DAY = _bounded(
    "DIRECTIONS_BUDGET_PER_DAY", env.int("DIRECTIONS_BUDGET_PER_DAY", default=1900), 1, _MAX_BUDGET
)
GEOCODE_BUDGET_PER_MINUTE = _bounded(
    "GEOCODE_BUDGET_PER_MINUTE", env.int("GEOCODE_BUDGET_PER_MINUTE", default=90), 1, _MAX_BUDGET
)
GEOCODE_BUDGET_PER_DAY = _bounded(
    "GEOCODE_BUDGET_PER_DAY", env.int("GEOCODE_BUDGET_PER_DAY", default=900), 1, _MAX_BUDGET
)

# Route planning: how far from the route (miles) a station may be and still count as on it.
CORRIDOR_MILES = _bounded("CORRIDOR_MILES", env.float("CORRIDOR_MILES", default=5.0), 0.5, 10.0)

# Client access. With no keys the API is open and X-API-Key is ignored.
_MIN_API_KEY_LENGTH = 16
API_KEYS = [key.strip() for key in env.list("API_KEYS", default=[]) if key.strip()]
if not all(
    len(key) >= _MIN_API_KEY_LENGTH and all("!" <= character <= "~" for character in key)
    for key in API_KEYS
):
    raise ImproperlyConfigured(
        f"API_KEYS must be comma-separated keys of at least {_MIN_API_KEY_LENGTH} visible ASCII "
        "characters."
    )
# Requests per client (per API key, else per IP), in Django REST framework's rate format.
ROUTE_PLAN_THROTTLE_RATE = env.str("ROUTE_PLAN_THROTTLE_RATE", default="30/min").strip()
if not re.fullmatch(r"[1-9][0-9]{0,8}/(s|sec|m|min|h|hour|d|day)", ROUTE_PLAN_THROTTLE_RATE):
    raise ImproperlyConfigured(
        "ROUTE_PLAN_THROTTLE_RATE must look like 30/min (a number, then s, min, hour or day)."
    )
