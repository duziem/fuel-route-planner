"""Per-client request rate for the route plan endpoints."""

import logging
from typing import cast

from django.conf import settings
from django.core.cache import BaseCache, caches
from django.utils.connection import ConnectionProxy
from rest_framework.request import Request
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from planner.api.auth import ApiClient
from planner.composition import cache_backend_errors

logger = logging.getLogger(__name__)


class RoutePlanThrottle(SimpleRateThrottle):
    """Counts requests per API key when one was presented, otherwise per client address
    (behind NUM_PROXIES proxies, the address they forward).

    History lives in its own cache so it can never crowd out the upstream quota counters. If
    that store fails, requests are let through with a warning: throttles keep clients fair,
    while the upstream budgets, which refuse when their store fails, protect the quota.
    """

    scope = "route_plan"
    cache = cast(BaseCache, ConnectionProxy(caches, "throttles"))

    def get_rate(self) -> str:
        rate: str = settings.ROUTE_PLAN_THROTTLE_RATE
        return rate

    def get_cache_key(self, request: Request, view: APIView) -> str:
        if isinstance(request.auth, ApiClient):
            client = f"key:{request.auth.fingerprint}"
        else:
            client = f"ip:{self.get_ident(request)}"
        return f"throttle:{self.scope}:{client}"

    def allow_request(self, request: Request, view: APIView) -> bool:
        try:
            return super().allow_request(request, view)
        except cache_backend_errors as error:
            logger.warning("event=throttle_store_unavailable error=%s", type(error).__name__)
            return True
