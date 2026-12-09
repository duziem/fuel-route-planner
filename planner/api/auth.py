"""Optional API keys, and the signed map link that stands in for a key on the map page."""

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core import signing
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView

API_KEY_HEADER = "X-API-Key"
MAP_TOKEN_MAX_AGE_SECONDS = 15 * 60
_MAP_LINK_SALT = "planner.map-token"
# Tokens sign a digest of the locations, so a genuine one is ~100 characters whatever they are.
_MAX_TOKEN_LENGTH = 256
_FINGERPRINT_LENGTH = 16


class InvalidApiKeyError(AuthenticationFailed):
    default_detail = "The API key is not valid."


@dataclass(frozen=True, slots=True)
class ApiClient:
    """A caller that presented a valid key. Only a fingerprint of the key is kept."""

    fingerprint: str


def api_keys_enabled() -> bool:
    return bool(settings.API_KEYS)


class ApiKeyAuthentication(BaseAuthentication):
    """Accepts a key from API_KEYS in the X-API-Key header. With no keys configured the API is
    open and the header is ignored. An absent header is anonymous; a wrong one is refused."""

    def authenticate(self, request: Request) -> tuple[None, ApiClient] | None:
        supplied = request.headers.get(API_KEY_HEADER)
        if not api_keys_enabled() or supplied is None:
            return None
        supplied_bytes = supplied.encode()
        matched = None
        # Every key is compared, so the time taken does not reveal which one matched.
        for key in settings.API_KEYS:
            if hmac.compare_digest(supplied_bytes, key.encode()):
                matched = key
        if matched is None:
            raise InvalidApiKeyError
        digest = hashlib.sha256(matched.encode()).hexdigest()
        return None, ApiClient(digest[:_FINGERPRINT_LENGTH])

    def authenticate_header(self, request: Request) -> str:
        return "ApiKey"


class HasApiKey(BasePermission):
    message = f"A valid {API_KEY_HEADER} header is required."

    def has_permission(self, request: Request, view: APIView) -> bool:
        return not api_keys_enabled() or isinstance(request.auth, ApiClient)


class HasApiKeyOrMapToken(HasApiKey):
    message = f"A valid {API_KEY_HEADER} header or an unexpired map link is required."

    def has_permission(self, request: Request, view: APIView) -> bool:
        params = request.query_params
        return super().has_permission(request, view) or map_token_allows(
            params.get("token", ""),
            params.get("start", "").strip(),
            params.get("finish", "").strip(),
        )


def issue_map_token(start: str, finish: str) -> str:
    """A signed, expiring token for the map of exactly this start and finish."""
    return signing.dumps(_digest(start, finish), salt=_MAP_LINK_SALT)


def map_token_allows(token: str, start: str, finish: str) -> bool:
    if not token or len(token) > _MAX_TOKEN_LENGTH:
        return False
    try:
        signed: Any = signing.loads(token, salt=_MAP_LINK_SALT, max_age=MAP_TOKEN_MAX_AGE_SECONDS)
    except signing.BadSignature:  # also raised for an expired token
        return False
    return hmac.compare_digest(str(signed), _digest(start, finish))


def _digest(start: str, finish: str) -> str:
    # The locations are hashed so the token stays short however long or non-ASCII they are.
    return hashlib.sha256(json.dumps([start, finish]).encode()).hexdigest()


class ApiKeyScheme(OpenApiAuthenticationExtension):
    """Documents the key, the map link token, and that neither is needed while keys are off."""

    target_class = ApiKeyAuthentication
    name = ["apiKey", "mapToken"]  # noqa: RUF012 - the base class types this as a list

    def get_security_definition(self, auto_schema: Any) -> list[dict[str, str]]:
        return [
            {"type": "apiKey", "in": "header", "name": API_KEY_HEADER},
            {"type": "apiKey", "in": "query", "name": "token"},
        ]

    def get_security_requirement(self, auto_schema: Any) -> list[dict[str, list[str]]]:
        requirements: list[dict[str, list[str]]] = [{"apiKey": []}]
        if HasApiKeyOrMapToken in auto_schema.view.permission_classes:
            requirements.append({"mapToken": []})
        return [*requirements, {}]
