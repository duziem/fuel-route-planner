import os
from typing import Any

from django.conf import settings

wsgi_app = "fuel_planner.wsgi:application"
# Read from the process environment: this file loads before Django reads .env.
bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")

# One process with threads keeps the in-memory caches, throttles and upstream budgets shared.
# Run more workers only with REDIS_URL set, so those stay shared across processes.
worker_class = "gthread"
workers = int(os.environ.get("GUNICORN_WORKERS", "1"))
threads = 8
# Worker heartbeat timeout; individual requests are bounded by the upstream deadline instead.
timeout = 30

# Django's USE_X_FORWARDED_PROTO is the only switch for trusting a proxy's scheme header.
secure_scheme_headers: dict[str, str] = {}

# The runtime control socket is not used and would be shared by every instance of this user.
control_socket_disable = True

accesslog = "-"
errorlog = "-"

LOCMEM_BACKEND = "django.core.cache.backends.locmem.LocMemCache"


# Runs inside a worker: loading Django settings in the master would pin them across reloads.
# Only the first worker of a start warns; replacement workers after a reload stay quiet.
def post_worker_init(worker: Any) -> None:
    if worker.age != 1:
        return
    per_process = any(cache["BACKEND"] == LOCMEM_BACKEND for cache in settings.CACHES.values())
    if worker.cfg.workers > 1 and per_process:
        worker.log.warning(
            "Running %d workers without REDIS_URL: caches, throttles and upstream budgets "
            "are per process, so limits multiply by the worker count.",
            worker.cfg.workers,
        )
