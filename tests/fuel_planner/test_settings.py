import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import environ
import pytest
from django.core.exceptions import ImproperlyConfigured

SETTINGS_PATH = Path(__file__).resolve().parents[2] / "fuel_planner" / "settings.py"

LoadSettings = Callable[..., dict[str, Any]]
STRONG_KEY = "test-0123456789-abcdefghijklmnopqrstuvwxyz-ABCDEFGHIJ"


@pytest.fixture
def load_settings(monkeypatch: pytest.MonkeyPatch) -> LoadSettings:
    """Execute the settings module against an explicit environment."""

    def load(**variables: str) -> dict[str, Any]:
        env = {"DJANGO_ENV_FILE": "", "ALLOWED_HOSTS": "localhost", **variables}
        monkeypatch.setattr(environ.Env, "ENVIRON", env)
        return runpy.run_path(str(SETTINGS_PATH))

    return load


def test_debug_is_off_by_default(load_settings: LoadSettings) -> None:
    assert load_settings(SECRET_KEY=STRONG_KEY)["DEBUG"] is False


def test_secret_key_is_required_when_debug_is_off(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY"):
        load_settings()


def test_blank_secret_key_counts_as_missing(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY"):
        load_settings(SECRET_KEY="  ")


@pytest.mark.parametrize(
    "key", ["short-but-varied-key", "x" * 60, "django-insecure-" + "abcdefghij" * 5]
)
def test_weak_secret_key_is_rejected_when_debug_is_off(
    load_settings: LoadSettings, key: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match="SECRET_KEY"):
        load_settings(SECRET_KEY=key)


def test_debug_without_secret_key_uses_a_random_key(load_settings: LoadSettings) -> None:
    first = load_settings(DEBUG="True")["SECRET_KEY"]
    second = load_settings(DEBUG="True")["SECRET_KEY"]
    assert len(first) >= 50
    assert first != second


def test_allowed_hosts_come_from_env_and_are_trimmed(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY, ALLOWED_HOSTS=" api.example.com, localhost ,")
    assert settings["ALLOWED_HOSTS"] == ["api.example.com", "localhost"]


def test_allowed_hosts_are_required_when_debug_is_off(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="ALLOWED_HOSTS"):
        load_settings(SECRET_KEY=STRONG_KEY, ALLOWED_HOSTS=" , ")


def test_debug_allows_empty_hosts(load_settings: LoadSettings) -> None:
    assert load_settings(DEBUG="True", ALLOWED_HOSTS="")["ALLOWED_HOSTS"] == []


def test_env_file_is_read_without_overriding_real_environment(
    load_settings: LoadSettings, tmp_path: Path
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET_KEY=from-file-" + "x" * 40 + "\nALLOWED_HOSTS=file.example\n")
    settings = load_settings(DJANGO_ENV_FILE=str(env_file), ALLOWED_HOSTS="real.example")
    assert settings["SECRET_KEY"].startswith("from-file-")
    assert settings["ALLOWED_HOSTS"] == ["real.example"]


def test_explicit_env_file_must_exist(load_settings: LoadSettings, tmp_path: Path) -> None:
    with pytest.raises(ImproperlyConfigured, match="DJANGO_ENV_FILE"):
        load_settings(DJANGO_ENV_FILE=str(tmp_path / "absent.env"), SECRET_KEY=STRONG_KEY)


def test_caches_default_to_separate_local_memory_stores(load_settings: LoadSettings) -> None:
    caches = load_settings(SECRET_KEY=STRONG_KEY)["CACHES"]
    locmem = "django.core.cache.backends.locmem.LocMemCache"
    assert caches["default"]["BACKEND"] == locmem
    assert caches["default"]["OPTIONS"]["MAX_ENTRIES"] == 1000
    assert caches["counters"]["BACKEND"] == locmem
    assert caches["throttles"]["BACKEND"] == locmem
    assert caches["throttles"]["OPTIONS"]["MAX_ENTRIES"] == 10000
    locations = {caches[alias]["LOCATION"] for alias in ("default", "counters", "throttles")}
    assert len(locations) == 3


@pytest.mark.parametrize(
    ("url", "plans", "counters", "throttles"),
    [
        (
            "redis://cache:6379/0",
            "redis://cache:6379/0",
            "redis://cache:6379/1",
            "redis://cache:6379/2",
        ),
        (
            "redis://cache:6379",
            "redis://cache:6379/0",
            "redis://cache:6379/1",
            "redis://cache:6379/2",
        ),
        (
            "rediss://:pw@cache:6380/4",
            "rediss://:pw@cache:6380/4",
            "rediss://:pw@cache:6380/5",
            "rediss://:pw@cache:6380/6",
        ),
        (
            "redis://cache:6379/2#x",
            "redis://cache:6379/2",
            "redis://cache:6379/3",
            "redis://cache:6379/4",
        ),
    ],
)
def test_redis_url_switches_every_cache_to_separate_redis_databases(
    load_settings: LoadSettings, url: str, plans: str, counters: str, throttles: str
) -> None:
    caches = load_settings(SECRET_KEY=STRONG_KEY, REDIS_URL=url)["CACHES"]
    assert caches["default"]["LOCATION"] == plans
    assert caches["counters"]["LOCATION"] == counters
    assert caches["throttles"]["LOCATION"] == throttles
    for alias in ("default", "counters", "throttles"):
        assert caches[alias]["BACKEND"] == "django_redis.cache.RedisCache"
        assert caches[alias]["OPTIONS"]["SERIALIZER"] == (
            "django_redis.serializers.json.JSONSerializer"
        )


@pytest.mark.parametrize(
    "url",
    [
        "unix:///tmp/redis.sock",
        "redis://cache:6379/x",
        "redis://cache:6379/\u00b3",
        "redis://cache:6379/0?db=5",
        "redis://cache:6379/0?d%62=5",
        "redis://cache:6379/14",
        "redis://cache:6379/15",
    ],
)
def test_unsupported_redis_url_is_rejected(load_settings: LoadSettings, url: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="REDIS_URL"):
        load_settings(SECRET_KEY=STRONG_KEY, REDIS_URL=url)


def test_routing_defaults(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY)
    assert settings["ROUTING_PROVIDER"] == "ors"
    assert settings["ORS_BASE_URL"] == "https://api.heigit.org/openrouteservice"
    assert settings["ORS_GEOCODE_BASE_URL"] == "https://api.heigit.org/pelias/v1"
    assert settings["OSRM_BASE_URL"] == "https://router.project-osrm.org"


def test_osrm_can_be_selected(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY, ROUTING_PROVIDER=" OSRM ")
    assert settings["ROUTING_PROVIDER"] == "osrm"


def test_ors_api_key_is_trimmed(load_settings: LoadSettings) -> None:
    assert load_settings(SECRET_KEY=STRONG_KEY, ORS_API_KEY=" abc \n")["ORS_API_KEY"] == "abc"


def test_unknown_routing_provider_is_rejected(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="ROUTING_PROVIDER"):
        load_settings(SECRET_KEY=STRONG_KEY, ROUTING_PROVIDER="google")


def test_proxy_and_hsts_settings_are_env_driven(load_settings: LoadSettings) -> None:
    settings = load_settings(
        SECRET_KEY=STRONG_KEY,
        USE_X_FORWARDED_PROTO="True",
        NUM_PROXIES="1",
        SECURE_SSL_REDIRECT="True",
        SECURE_HSTS_SECONDS="31536000",
        SECURE_HSTS_INCLUDE_SUBDOMAINS="True",
        SECURE_HSTS_PRELOAD="True",
    )
    assert settings["SECURE_PROXY_SSL_HEADER"] == ("HTTP_X_FORWARDED_PROTO", "https")
    assert settings["REST_FRAMEWORK"]["NUM_PROXIES"] == 1
    assert settings["SECURE_SSL_REDIRECT"] is True
    assert settings["SECURE_HSTS_SECONDS"] == 31536000
    assert settings["SECURE_HSTS_INCLUDE_SUBDOMAINS"] is True
    assert settings["SECURE_HSTS_PRELOAD"] is True


def test_proxy_headers_are_not_trusted_by_default(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY)
    assert settings["SECURE_PROXY_SSL_HEADER"] is None
    # 0 means the throttle keys on REMOTE_ADDR; None would trust a client-sent X-Forwarded-For.
    assert settings["REST_FRAMEWORK"]["NUM_PROXIES"] == 0
    assert settings["SECURE_HSTS_SECONDS"] == 0


def test_auth_app_is_not_installed(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY)
    assert "django.contrib.auth" not in settings["INSTALLED_APPS"]
    assert settings["REST_FRAMEWORK"]["UNAUTHENTICATED_USER"] is None
    assert settings["REST_FRAMEWORK"]["DEFAULT_METADATA_CLASS"] is None


def test_json_responses_are_gzipped_and_static_files_served_by_whitenoise(
    load_settings: LoadSettings,
) -> None:
    middleware = load_settings(SECRET_KEY=STRONG_KEY)["MIDDLEWARE"]
    assert middleware[:3] == [
        "django.middleware.security.SecurityMiddleware",
        "whitenoise.middleware.WhiteNoiseMiddleware",
        "django.middleware.gzip.GZipMiddleware",
    ]
    assert middleware[-1] == "django.middleware.common.CommonMiddleware"


def test_logging_level_is_env_driven_and_django_logs_once(load_settings: LoadSettings) -> None:
    logging = load_settings(SECRET_KEY=STRONG_KEY, LOG_LEVEL="warning")["LOGGING"]
    assert logging["root"] == {"handlers": ["console"], "level": "WARNING"}
    # ISO timestamps without spaces keep every field a single key=value token.
    assert logging["formatters"]["keyvalue"]["datefmt"] == "%Y-%m-%dT%H:%M:%S%z"
    # Django ships its own console handler; replacing it avoids every line being printed twice.
    assert logging["loggers"]["django"] == {
        "handlers": ["console"],
        "level": "WARNING",
        "propagate": False,
    }


def test_unknown_log_level_is_rejected(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="LOG_LEVEL"):
        load_settings(SECRET_KEY=STRONG_KEY, LOG_LEVEL="bogus")


def test_negative_proxy_count_is_rejected(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="NUM_PROXIES"):
        load_settings(SECRET_KEY=STRONG_KEY, NUM_PROXIES="-1")


def test_rejected_hosts_are_not_logged_as_errors(load_settings: LoadSettings) -> None:
    logging = load_settings(SECRET_KEY=STRONG_KEY)["LOGGING"]
    assert logging["handlers"]["null"] == {"class": "logging.NullHandler"}
    assert logging["loggers"]["django.security.DisallowedHost"] == {
        "handlers": ["null"],
        "propagate": False,
    }


def test_blank_database_url_falls_back_to_sqlite(load_settings: LoadSettings) -> None:
    database = load_settings(SECRET_KEY=STRONG_KEY, DATABASE_URL=" ")["DATABASES"]["default"]
    assert database["ENGINE"] == "django.db.backends.sqlite3"


def test_unusable_database_url_is_rejected(load_settings: LoadSettings) -> None:
    with pytest.raises(ImproperlyConfigured, match="DATABASE_URL"):
        load_settings(SECRET_KEY=STRONG_KEY, DATABASE_URL="nonsense")


def test_upstream_limits_default_below_the_provider_quotas(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY)
    assert settings["ROUTING_SNAP_RADIUS_METRES"] == 5000
    assert settings["GEOCODE_MIN_CONFIDENCE"] == 0.6
    assert settings["DIRECTIONS_BUDGET_PER_MINUTE"] == 35
    assert settings["DIRECTIONS_BUDGET_PER_DAY"] == 1900
    assert settings["GEOCODE_BUDGET_PER_MINUTE"] == 90
    assert settings["GEOCODE_BUDGET_PER_DAY"] == 900


def test_upstream_limits_are_env_driven(load_settings: LoadSettings) -> None:
    settings = load_settings(
        SECRET_KEY=STRONG_KEY,
        ROUTING_SNAP_RADIUS_METRES="2500",
        GEOCODE_MIN_CONFIDENCE="0.8",
        DIRECTIONS_BUDGET_PER_MINUTE="10",
        DIRECTIONS_BUDGET_PER_DAY="100",
        GEOCODE_BUDGET_PER_MINUTE="5",
        GEOCODE_BUDGET_PER_DAY="50",
    )
    assert settings["ROUTING_SNAP_RADIUS_METRES"] == 2500
    assert settings["GEOCODE_MIN_CONFIDENCE"] == 0.8
    assert settings["DIRECTIONS_BUDGET_PER_MINUTE"] == 10
    assert settings["DIRECTIONS_BUDGET_PER_DAY"] == 100
    assert settings["GEOCODE_BUDGET_PER_MINUTE"] == 5
    assert settings["GEOCODE_BUDGET_PER_DAY"] == 50


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("ROUTING_SNAP_RADIUS_METRES", "0"),
        ("ROUTING_SNAP_RADIUS_METRES", "5001"),
        ("GEOCODE_MIN_CONFIDENCE", "0"),
        ("GEOCODE_MIN_CONFIDENCE", "1.5"),
        ("GEOCODE_MIN_CONFIDENCE", "-0.5"),
        ("DIRECTIONS_BUDGET_PER_MINUTE", "0"),
        ("DIRECTIONS_BUDGET_PER_DAY", "-1"),
        ("GEOCODE_BUDGET_PER_MINUTE", "0"),
        ("GEOCODE_BUDGET_PER_DAY", "0"),
    ],
)
def test_out_of_range_upstream_limits_are_rejected(
    load_settings: LoadSettings, name: str, value: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match=name):
        load_settings(SECRET_KEY=STRONG_KEY, **{name: value})


def test_provider_urls_lose_a_trailing_slash(load_settings: LoadSettings) -> None:
    settings = load_settings(
        SECRET_KEY=STRONG_KEY,
        ORS_BASE_URL=" https://ors.example/openrouteservice/ ",
        OSRM_BASE_URL="https://osrm.example/",
    )
    assert settings["ORS_BASE_URL"] == "https://ors.example/openrouteservice"
    assert settings["OSRM_BASE_URL"] == "https://osrm.example"


@pytest.mark.parametrize("name", ["ORS_BASE_URL", "ORS_GEOCODE_BASE_URL", "OSRM_BASE_URL"])
@pytest.mark.parametrize(
    "url",
    [
        "http://ors.example",
        "ftp://ors.example",
        "https://",
        "ors.example/path",
        "https://user:pass@ors.example",
        "https://ors.example/?api_key=x",
        "https://ors.example/#frag",
    ],
)
def test_unsafe_provider_urls_are_rejected(
    load_settings: LoadSettings, name: str, url: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match=name):
        load_settings(SECRET_KEY=STRONG_KEY, **{name: url})


def test_plain_http_provider_urls_are_allowed_in_debug(load_settings: LoadSettings) -> None:
    settings = load_settings(DEBUG="True", OSRM_BASE_URL="http://localhost:5000")
    assert settings["OSRM_BASE_URL"] == "http://localhost:5000"


@pytest.mark.parametrize("key", ["abc def", "abc\ndef", "abc\u201cdef", "abc\x00def"])
def test_a_malformed_ors_key_is_rejected_without_echoing_it(
    load_settings: LoadSettings, key: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match="ORS_API_KEY") as raised:
        load_settings(SECRET_KEY=STRONG_KEY, ORS_API_KEY=key)
    assert "def" not in str(raised.value)


def test_planning_and_api_defaults(load_settings: LoadSettings) -> None:
    settings = load_settings(SECRET_KEY=STRONG_KEY)
    assert settings["CORRIDOR_MILES"] == 5.0
    assert settings["API_KEYS"] == []
    assert settings["ROUTE_PLAN_THROTTLE_RATE"] == "30/min"
    assert (
        settings["REST_FRAMEWORK"]["EXCEPTION_HANDLER"] == "planner.api.exceptions.handle_exception"
    )


def test_planning_and_api_settings_are_env_driven(load_settings: LoadSettings) -> None:
    settings = load_settings(
        SECRET_KEY=STRONG_KEY,
        CORRIDOR_MILES="2.5",
        API_KEYS=" key-one-0123456789abcdef , ,key-two-0123456789abcdef ",
        ROUTE_PLAN_THROTTLE_RATE=" 100/hour ",
    )
    assert settings["CORRIDOR_MILES"] == 2.5
    assert settings["API_KEYS"] == ["key-one-0123456789abcdef", "key-two-0123456789abcdef"]
    assert settings["ROUTE_PLAN_THROTTLE_RATE"] == "100/hour"


@pytest.mark.parametrize("value", ["0.4", "10.5", "0"])
def test_out_of_range_corridor_is_rejected(load_settings: LoadSettings, value: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="CORRIDOR_MILES"):
        load_settings(SECRET_KEY=STRONG_KEY, CORRIDOR_MILES=value)


@pytest.mark.parametrize(
    "key", ["too-short", "key with a space in it 0123", "k\u00e9y-0123456789abcdef"]
)
def test_weak_or_malformed_api_keys_are_rejected_without_echoing_them(
    load_settings: LoadSettings, key: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match="API_KEYS") as caught:
        load_settings(SECRET_KEY=STRONG_KEY, API_KEYS=key)
    assert key not in str(caught.value)


@pytest.mark.parametrize("rate", ["30", "0/min", "30/fortnight", "abc/min", "-1/min", "30/ min"])
def test_malformed_throttle_rates_are_rejected(load_settings: LoadSettings, rate: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="ROUTE_PLAN_THROTTLE_RATE"):
        load_settings(SECRET_KEY=STRONG_KEY, ROUTE_PLAN_THROTTLE_RATE=rate)
