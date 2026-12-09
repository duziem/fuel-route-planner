import logging
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import override_settings

CONF_PATH = Path(__file__).resolve().parents[1] / "gunicorn.conf.py"
REDIS_CACHES = {
    alias: {"BACKEND": "django_redis.cache.RedisCache", "LOCATION": "redis://cache:6379/0"}
    for alias in ("default", "counters")
}


@pytest.fixture(autouse=True)
def _clean_gunicorn_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GUNICORN_WORKERS", raising=False)
    monkeypatch.delenv("GUNICORN_BIND", raising=False)


@pytest.fixture
def conf() -> dict[str, Any]:
    return runpy.run_path(str(CONF_PATH))


def fake_worker(workers: int, age: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        cfg=SimpleNamespace(workers=workers), log=logging.getLogger("gunicorn"), age=age
    )


def test_serving_model_is_one_threaded_worker(conf: dict[str, Any]) -> None:
    assert conf["worker_class"] == "gthread"
    assert conf["workers"] == 1
    assert conf["threads"] == 8
    assert conf["timeout"] == 30
    assert conf["bind"] == "127.0.0.1:8000"
    assert conf["control_socket_disable"] is True
    assert conf["secure_scheme_headers"] == {}
    assert conf["wsgi_app"] == "fuel_planner.wsgi:application"


def test_bind_and_workers_come_from_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GUNICORN_WORKERS", "3")
    monkeypatch.setenv("GUNICORN_BIND", "0.0.0.0:9000")
    conf = runpy.run_path(str(CONF_PATH))
    assert conf["workers"] == 3
    assert conf["bind"] == "0.0.0.0:9000"


def test_warns_when_several_workers_share_no_cache(
    conf: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="gunicorn"):
        conf["post_worker_init"](fake_worker(workers=2))
    assert "REDIS_URL" in caplog.text


def test_single_worker_does_not_warn(
    conf: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="gunicorn"):
        conf["post_worker_init"](fake_worker(workers=1))
    assert caplog.text == ""


@override_settings(CACHES=REDIS_CACHES)
def test_several_workers_with_redis_do_not_warn(
    conf: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="gunicorn"):
        conf["post_worker_init"](fake_worker(workers=4))
    assert caplog.text == ""


def test_only_the_first_worker_warns(
    conf: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="gunicorn"):
        conf["post_worker_init"](fake_worker(workers=2, age=2))
    assert caplog.text == ""


def test_master_never_loads_django_settings() -> None:
    # Workers are forked from the master; settings loaded there would survive a graceful reload.
    script = (
        "import runpy, sys; from django.conf import settings; "
        f"conf = runpy.run_path({str(CONF_PATH)!r}); "
        "assert 'on_starting' not in conf and 'when_ready' not in conf; "
        "sys.exit(1 if settings.configured else 0)"
    )
    subprocess.run([sys.executable, "-c", script], check=True)  # noqa: S603 - fixed arguments
